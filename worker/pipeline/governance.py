"""The Governance Gate: the last node of the LangGraph pipeline.

This is the ONLY place a decision becomes final.
OPA (infra/opa/governance.rego) decides the route, and this file saves the result.
"""

from __future__ import annotations

import random

import structlog

from pipeline import audit, db, opa
from pipeline.nodes.base import RunCtx, record_local_agent
from pipeline.state import State

log = structlog.get_logger()

FLAGS_SQL = (
    "SELECT automation_level, kill_switch, qa_sample_pct, tau_risk, tau_conf "
    "FROM feature_flags WHERE scope = %(s)s"
)


async def _flags(category: str | None) -> dict:
    """Governance settings for this category, or the global ones."""
    row = await db.fetchrow(FLAGS_SQL, {"s": category or "global"})
    if row is None:
        row = await db.fetchrow(FLAGS_SQL, {"s": "global"})
    return row


def _qa_reason(qa_sample_pct: int) -> str:
    """Text like 'QA sample: 1-in-10 auto-approvals reviewed'."""
    one_in = round(100 / max(qa_sample_pct, 1))
    one_in = max(1, one_in)
    return f"QA sample: 1-in-{one_in} auto-approvals reviewed"


async def run(state: State) -> State:
    """Ask OPA for the final route, then save the result.

    The route is either "auto_approve" or "escalate" (send to a human).
    If OPA cannot be reached, the case always goes to a human.
    """
    policy_version = state.get("policy", {}).get("policy_version")
    rc = RunCtx(
        state["return_id"],
        state["graph_run_id"],
        state["automation_level"],
        policy_version,
    )

    # 1. Read the current settings and the agents' results.
    flags = await _flags(state.get("category"))
    level = flags["automation_level"]
    tau_risk = float(flags["tau_risk"])
    tau_conf = float(flags["tau_conf"])

    decision = state.get("decision", {}) or {}
    proposed = decision.get("decision", "escalate")
    confidence = float(decision.get("confidence", 0) or 0)
    risk = float(decision.get("risk", 1) or 1)

    data_check = state.get("data_quality", {}) or {}
    data_ok = data_check.get("ok", True)

    policy = state.get("policy", {})
    critic = state.get("critic", {})

    # 2. Ask OPA. If OPA cannot be reached, fail closed: send it to a human.
    opa_input = {
        "kill_switch": bool(flags["kill_switch"]),
        "dq_ok": bool(data_ok),
        "dq_reason": data_check.get("reason") or "",
        "proposed": proposed,
        "high_value": bool(policy.get("high_value_flag")),
        "critic_veto": bool(critic.get("veto")),
        "critic_concern": critic.get("concern") or "",
        "risk": risk,
        "confidence": confidence,
        "tau_risk": tau_risk,
        "tau_conf": tau_conf,
        "automation_level": level,
    }
    verdict = opa.query("returnguard/governance/decision", opa_input)
    engine = "opa"
    if verdict is None:
        engine = "fallback"
        verdict = {
            "route": "escalate",
            "reasons": ["policy engine (OPA) unavailable — routed to a human"],
        }

    route = verdict.get("route", "escalate")
    reasons = list(verdict.get("reasons") or [])
    auto = route == "auto_approve"
    if not data_ok:
        proposed = "escalate"

    # 3. At the `assist` level, send a random share of auto-approvals to a human.
    qa_sample = False
    if auto and level == "assist":
        chance = flags["qa_sample_pct"] / 100
        if random.random() < chance:
            qa_sample = True
            reasons.append(_qa_reason(flags["qa_sample_pct"]))

    final = {
        "route": route,  # auto_approve | escalate
        "proposed": proposed,  # approve | deny | escalate
        "automation_level": level,
        "kill_switch": bool(flags["kill_switch"]),
        "auto": auto,
        "qa_sample": qa_sample,
        "reason": "; ".join(reasons) or "routed to a human by policy",
        "policy_engine": engine,  # opa | fallback
        "tau_risk": tau_risk,
        "tau_conf": tau_conf,
        "risk": risk,
        "confidence": confidence,
    }

    # 4. Save the result.
    await record_local_agent(
        rc,
        state,
        agent="governance",
        output=final,
        model=f"governance_gate:{engine}",
        latency_ms=0,
    )
    await _apply(rc, state, final)
    await rc.emit(state, "node_end", "governance", final)
    return {"final": final}


async def _apply(rc: RunCtx, state: dict, final: dict) -> None:
    """Write the final result to the return and the audit log."""
    return_id = state["return_id"]
    explanation = state.get("explanation")
    if not explanation:
        explanation = state.get("decision", {}).get("reason", "")

    if final["route"] == "auto_approve":
        await _save_auto_approve(return_id, explanation, state, final)
    else:
        await _save_escalation(return_id, explanation, state, final)


async def _save_auto_approve(
    return_id: str, explanation: str, state: dict, final: dict
) -> None:
    """Approve the return, mark the refund as pending, and audit it."""
    await db.execute(
        "UPDATE returns SET status='approved', decision=%(d)s, "
        "final_decision='approve', decision_reason=%(r)s, refund_state='pending', "
        "review_attempts=review_attempts "
        "WHERE id=%(id)s",
        {"d": final["proposed"], "r": explanation, "id": return_id},
    )
    row_hash = await audit.append(
        actor_type="system",
        actor_id="governance_gate",
        action="auto_approve",
        entity_type="return",
        entity_id=return_id,
        data={
            "final": final,
            "decision": state.get("decision"),
            "graph_run_id": state["graph_run_id"],
        },
    )

    # A QA sample is recorded so a human can check this auto-approval later.
    if final["qa_sample"]:
        await db.execute(
            "INSERT INTO agreement_samples "
            "(return_id, agent, decision_type, agent_decision, human_decision, "
            "agreed, kind) "
            "VALUES (%(r)s, 'decision', 'auto_approve', 'approve', '', true, "
            "'qa_sample')",
            {"r": return_id},
        )
    log.info("governance.auto_approve", return_id=return_id, audit=row_hash[:12])


async def _save_escalation(
    return_id: str, explanation: str, state: dict, final: dict
) -> None:
    """Send the return to the human queue with the agents' proposal, and audit it."""
    await db.execute(
        "UPDATE returns SET status='escalated', decision=%(d)s, decision_reason=%(r)s "
        "WHERE id=%(id)s",
        {"d": final["proposed"], "r": explanation, "id": return_id},
    )
    await audit.append(
        actor_type="system",
        actor_id="governance_gate",
        action="escalate",
        entity_type="return",
        entity_id=return_id,
        data={
            "final": final,
            "decision": state.get("decision"),
            "proposed": final["proposed"],
            "graph_run_id": state["graph_run_id"],
        },
    )
    log.info("governance.escalate", return_id=return_id, proposed=final["proposed"])
