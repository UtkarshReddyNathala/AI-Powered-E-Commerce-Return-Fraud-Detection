"""The agents of the pipeline (the LangGraph nodes), in order, steps 1 to 9.

Each agent is a function that:
1. reads what it needs from the State,
2. does its job (rules, a model call, a tool call or a local ML model),
3. returns only the fields it changes, for example {"intake": {...}}.
"""

from __future__ import annotations

import json
import time

import structlog

from pipeline import audit, mcp_client
from pipeline.nodes.base import RunCtx, record_local_agent, run_llm_agent
from pipeline.state import State

log = structlog.get_logger()

# The exact policy rules (return window, high-value limit) are calculated in
# mcp-server/tools.py `check_policy`, and the pipeline uses its answer. This copy is
# only a safety net, so a high-value refund still escalates if that tool call fails.
HIGH_VALUE_USD = 250

# Return reasons that need a photo as evidence.
REASONS_NEEDING_PHOTO = ("damaged", "defective", "not_as_described", "wrong_item")

# Steps the Planner may choose, and the steps every case must run.
PLANNER_ALLOWED_STEPS = (
    "intake",
    "policy",
    "image",
    "behavior",
    "decision",
    "critic",
    "explanation",
)
PLANNER_REQUIRED_STEPS = (
    "intake",
    "policy",
    "behavior",
    "decision",
    "critic",
    "explanation",
)

# CLIP similarity limits for the image check.
CLIP_MATCH = 0.75  # at or above this: the photo matches the product
CLIP_BORDERLINE = 0.6  # between this and CLIP_MATCH: ask the vision model


# --------------------------------------------------------------- shared helpers
def _elapsed_ms(t0: float) -> int:
    """Milliseconds since t0 (a time.perf_counter() value)."""
    return int((time.perf_counter() - t0) * 1000)


async def _tool(rc: RunCtx, state: dict, agent: str, tool: str, **args) -> dict:
    """Call an MCP tool as `agent`, through ContextForge.

    Every call is shown in the live trace and written to the audit log.
    If the call fails, the agent gets an empty answer and the pipeline goes on.
    """
    try:
        payload = await mcp_client.call(agent, tool, **args)
        ok = True
    except Exception as e:  # noqa: BLE001
        payload = {"error": f"{type(e).__name__}: {e}"}
        ok = False
        log.warning("tool.failed", agent=agent, tool=tool, error=str(payload))

    await rc.emit(
        state,
        "tool_call",
        agent,
        {
            "tool": tool,
            "args": args,
            "ok": ok,
            "via": "contextforge",
            "result_keys": sorted(payload)[:8],
        },
    )
    await audit.append(
        actor_type="agent",
        actor_id=f"agent-{agent}",
        action="call_tool",
        entity_type="return",
        entity_id=rc.return_id,
        data={"tool": tool, "args": args, "ok": ok, "gateway": "contextforge"},
    )

    if ok:
        return payload
    return {}


def _rc(state: State) -> RunCtx:
    """Build the run context (ids, level, policy version) from the state."""
    policy_version = state.get("policy", {}).get("policy_version")
    return RunCtx(
        return_id=state["return_id"],
        graph_run_id=state["graph_run_id"],
        automation_level=state["automation_level"],
        policy_version=policy_version,
    )


def _facts(ctx: dict) -> dict:
    """The basic facts about a return that every agent sees."""
    days_since_order = None
    if ctx.get("age_since_order") is not None:
        seconds = ctx["age_since_order"].total_seconds()
        days_since_order = round(seconds / 86400, 1)

    product_description = ctx.get("product_description") or ""

    facts = {
        "item_name": ctx["item_name"],
        "category": ctx["category"],
        "product_description": product_description[:400],
        "reason_code": ctx["reason_code"],
        "customer_reason_text": ctx["reason_text"],
        "refund_amount_usd": float(ctx["amount"]),
        "order_total_usd": float(ctx["order_total"]),
        "days_since_order": days_since_order,
        "photo_provided": ctx["photo_count"] > 0,
        "customer_lifetime_orders": ctx["user_order_count"],
        "customer_lifetime_returns": ctx["user_return_count"],
    }

    # If a reviewer asked the customer a question and they answered, every agent must
    # see the answer. Otherwise a re-review would run on the same facts as before.
    if ctx.get("info_request_answer"):
        facts["customer_clarification"] = {
            "reviewer_asked": ctx["info_request_question"],
            "customer_answered": ctx["info_request_answer"],
        }
    return facts


# --------------------------------------------------------------- 1. data quality
async def data_quality(state: State) -> State:
    """Step 1: is there enough information to decide? No AI, just rules."""
    rc = _rc(state)
    t0 = time.perf_counter()
    ctx = state["context"]

    problems = []
    if not ctx.get("item_name"):
        problems.append("order item missing")

    needs_photo = ctx["reason_code"] in REASONS_NEEDING_PHOTO
    has_photo = ctx["photo_count"] > 0
    if needs_photo and not has_photo:
        problems.append("evidence photo required for this reason but none provided")

    if not ctx.get("product_description"):
        problems.append("no reference product data")

    ok = len(problems) == 0
    reason = "; ".join(problems) or "inputs sufficient"
    out = {"ok": ok, "reason": reason, "confidence": 0.95}

    await record_local_agent(
        rc,
        state,
        agent="data_quality",
        output=out,
        model="rule:data_quality",
        latency_ms=_elapsed_ms(t0),
    )
    await rc.emit(state, "node_end", "data_quality", {"output": out})
    return {"data_quality": out}


# --------------------------------------------------------------- 2. planner
async def planner(state: State) -> State:
    """Step 2: choose which checks this case needs."""
    rc = _rc(state)
    ctx = state["context"]

    facts = _facts(ctx)
    facts["reference_image_available"] = bool(ctx.get("product_description"))

    schema = {
        "type": "object",
        "required": ["plan"],
        "properties": {
            "plan": {"type": "array", "items": {"type": "string"}},
            "rationale": {"type": "string"},
        },
    }
    out = await run_llm_agent(
        rc,
        state,
        agent="planner",
        prompt_name="planner",
        role="fast",
        facts=facts,
        schema=schema,
        max_tokens=400,
    )

    # Keep only real step names from the model's answer.
    plan = [step for step in out["plan"] if step in PLANNER_ALLOWED_STEPS]

    # Some steps must always run, whatever the model said.
    for step in PLANNER_REQUIRED_STEPS:
        if step not in plan:
            plan.append(step)

    # No photo means nothing for the image check to look at.
    if ctx["photo_count"] == 0 and "image" in plan:
        plan.remove("image")

    return {"plan": plan}


# --------------------------------------------------------------- 3. intake
async def intake(state: State) -> State:
    """Step 3: does the request make sense?"""
    rc = _rc(state)
    ctx = state["context"]

    order = await _tool(rc, state, "intake", "get_order", order_id=ctx["order_id"])
    order_header = order.get("order") or {}

    facts = _facts(ctx)
    facts["order_lookup"] = {
        "found": order.get("found"),
        "line_items": order.get("items"),
        "order_status": order_header.get("status"),
    }

    schema = {
        "type": "object",
        "required": ["complete", "reason"],
        "properties": {
            "complete": {"type": "boolean"},
            "missing": {"type": "array", "items": {"type": "string"}},
            "reason": {"type": "string"},
            "confidence": {"type": "number"},
        },
    }
    out = await run_llm_agent(
        rc,
        state,
        agent="intake",
        prompt_name="intake",
        role="fast",
        facts=facts,
        schema=schema,
    )
    return {"intake": out}


# --------------------------------------------------------------- 4. policy (RAG)
async def policy(state: State) -> State:
    """Step 4: is the return allowed by the current policy? (RAG + policy tool)"""
    from pipeline.policy_index import retrieve

    rc = _rc(state)
    ctx = state["context"]
    facts = _facts(ctx)
    refund_amount = float(ctx["amount"])

    # 1. Search the policy text for the sections that fit this case.
    query = (
        f"{ctx['reason_code']} return of a {ctx['category']} item "
        f"{facts['days_since_order']} days after delivery, "
        f"refund ${refund_amount}. {ctx['reason_text'][:200]}"
    )
    docs, version = retrieve(query, k=3)
    await rc.emit(
        state,
        "rag",
        "policy",
        {
            "query": query,
            "hits": [doc["slug"] for doc in docs],
            "policy_version": version,
        },
    )

    # 2. Exact rules (return window, high-value limit) come from a tool, not the model.
    verdict = await _tool(
        rc,
        state,
        "policy",
        "check_policy",
        category=ctx["category"],
        days_since_order=int(facts["days_since_order"] or 0),
        refund_amount=refund_amount,
    )

    # 3. Give the model the policy text and the tool's answer.
    facts["retrieved_policy"] = [
        {"slug": doc["slug"], "title": doc["title"], "text": doc["body"]}
        for doc in docs
    ]
    facts["policy_tool_verdict"] = {
        "within_standard_window": verdict.get("within_standard_window"),
        "high_value_needs_human": verdict.get("high_value_needs_human"),
        "standard_window_days": verdict.get("standard_window_days"),
    }
    schema = {
        "type": "object",
        "required": ["eligible", "reason"],
        "properties": {
            "eligible": {"enum": ["yes", "no", "unclear"]},
            "reason": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "string"}},
            "high_value_flag": {"type": "boolean"},
            "confidence": {"type": "number"},
        },
    }

    # The high-value flag is a hard fact, so it is set here, never by the model.
    rc.policy_version = version
    tool_says_high_value = bool(verdict.get("high_value_needs_human"))
    high_value = tool_says_high_value or refund_amount > HIGH_VALUE_USD

    out = await run_llm_agent(
        rc,
        state,
        agent="policy",
        prompt_name="policy",
        role="reason",
        facts=facts,
        schema=schema,
        max_tokens=700,
        merge={"high_value_flag": high_value, "policy_version": version},
    )
    return {"policy": out}


# --------------------------------------------------------------- 5. image
async def image(state: State) -> State:
    """Step 5: does the photo match the product, and is it AI-generated?"""
    from pipeline import storage_worker as st
    from pipeline.models_local import ai_generated_score, clip_similarity

    rc = _rc(state)
    t0 = time.perf_counter()
    ctx = state["context"]

    product_photo = await st.product_image_bytes(ctx["return_id"])
    return_photo = await st.return_photo_bytes(ctx["return_id"])

    # Without both photos there is nothing to compare.
    if product_photo is None or return_photo is None:
        out = {"checked": False, "reason": "reference or return image unavailable"}
        await record_local_agent(
            rc,
            state,
            agent="image",
            output=out,
            model="clip:skipped",
            latency_ms=_elapsed_ms(t0),
        )
        await rc.emit(state, "node_end", "image", {"output": out})
        return {"image": out}

    # Compare the two photos, and check if the return photo is AI-generated.
    similarity = clip_similarity(product_photo, return_photo)
    ai = ai_generated_score(return_photo)

    if similarity >= CLIP_MATCH:
        verdict = "match"
    elif similarity >= CLIP_BORDERLINE:
        verdict = "borderline"
    else:
        verdict = "mismatch"

    # Only borderline photos are sent to the (slower) vision model.
    vision_note = None
    if verdict == "borderline":
        vision_note = await _vision_llm(rc, state, ctx)
        if vision_note and vision_note.get("matches") is False:
            verdict = "mismatch"

    out = {
        "checked": True,
        "clip_similarity": round(similarity, 4),
        "ai_generated_score": ai["ai_generated_score"],
        "detector": ai["model"],
        "verdict": verdict,
        "vision_llm": vision_note,
        "reason": _image_reason(similarity, ai["ai_generated_score"], verdict),
        "confidence": 0.8,
    }
    await record_local_agent(
        rc,
        state,
        agent="image",
        output=out,
        model=f"clip+{ai['model']}",
        latency_ms=_elapsed_ms(t0),
    )
    await rc.emit(state, "node_end", "image", {"output": out})
    return {"image": out}


def _image_reason(sim: float, ai_score: float, verdict: str) -> str:
    """A short sentence explaining the image result."""
    parts = [f"photo-vs-product similarity {sim:.2f} ({verdict})"]
    if ai_score >= 0.5:
        parts.append(f"AI-generated likelihood {ai_score:.2f}")
    return "; ".join(parts)


async def _vision_llm(rc: RunCtx, state: dict, ctx: dict) -> dict | None:
    """Ask the vision model about a borderline photo."""
    from pipeline import storage_worker as st
    from pipeline.llm import chat_vision

    photo = await st.return_photo_bytes(ctx["return_id"])
    if not photo:
        return None

    system = (
        "You compare a customer's return photo to the product they ordered. "
        'Answer ONLY JSON: {"matches": true|false, "note": "<short>"}'
    )
    product_description = ctx.get("product_description", "")[:200]
    question = (
        f"The product ordered: {ctx['item_name']} — {product_description}. "
        "Does the attached photo plausibly show this product, its packaging, "
        "or its damage?"
    )

    try:
        answer = chat_vision(
            agent="image",
            role="vision",
            system=system,
            text=question,
            image_bytes=photo,
        )
        # Read the JSON object out of the answer text.
        start = answer.find("{")
        end = answer.rfind("}")
        if start == -1:
            return None
        return json.loads(answer[start : end + 1])
    except Exception as e:  # noqa: BLE001
        log.warning("image.vision_failed", error=str(e))
        return None


# --------------------------------------------------------------- 6. behaviour
async def behavior(state: State) -> State:
    """Step 6: how risky is this customer? (ML model + tools + AI reading)"""
    from pipeline import behavior_model as bm

    rc = _rc(state)
    t0 = time.perf_counter()
    ctx = state["context"]

    # 1. Score the account with the trained risk model.
    await bm.prepare(ctx)
    score, model_version, features = bm.risk_score(ctx)

    # 2. Customer history and fraud-ring check, through the MCP tools.
    history = await _tool(
        rc, state, "behavior", "get_customer_history", user_id=ctx["user_id"]
    )
    ring_result = await _tool(
        rc, state, "behavior", "flag_ring", user_id=ctx["user_id"]
    )
    linked_accounts = ring_result.get("linked_accounts", [])
    ring = [account["user_id"] for account in linked_accounts]

    await record_local_agent(
        rc,
        state,
        agent="behavior",
        output={
            "risk_score": score,
            "model_version": model_version,
            "ring_accounts": ring,
            "customer_history": history,
            "features": features,
        },
        model=f"behavior_risk:{model_version}",
        latency_ms=_elapsed_ms(t0),
    )
    await rc.emit(
        state,
        "node_end",
        "behavior",
        {
            "risk_score": score,
            "model_version": model_version,
            "ring_accounts": ring,
            "return_rate": history.get("return_rate"),
        },
    )

    # 3. A language model reads the overall pattern.
    schema = {
        "type": "object",
        "required": ["pattern", "abuse_likelihood"],
        "properties": {
            "pattern": {"type": "string"},
            "abuse_likelihood": {"enum": ["low", "medium", "high"]},
            "confidence": {"type": "number"},
        },
    }
    facts = {
        "model_risk_score": score,
        "customer_history": history,
        "shared_fingerprint_accounts": ring_result.get(
            "linked_account_count", len(ring)
        ),
        "ring_account_ids": ring[:10],
    }
    reading = await run_llm_agent(
        rc,
        state,
        agent="behavior",
        prompt_name="behavior",
        role="reason",
        facts=facts,
        schema=schema,
        max_tokens=400,
    )

    result = {
        "risk_score": score,
        "model_version": model_version,
        "ring_accounts": ring,
    }
    result.update(reading)
    return {"behavior": result}


# --------------------------------------------------------------- 7. decision
async def decision(state: State) -> State:
    """Step 7: combine everything into approve, deny or escalate."""
    rc = _rc(state)
    facts = {
        "return_facts": _facts(state["context"]),
        "intake": state.get("intake"),
        "policy": state.get("policy"),
        "image": state.get("image"),
        "behavior": state.get("behavior"),
    }
    schema = {
        "type": "object",
        "required": ["decision", "confidence", "risk", "reason"],
        "properties": {
            "decision": {"enum": ["approve", "deny", "escalate"]},
            "confidence": {"type": "number"},
            "risk": {"type": "number"},
            "reason": {"type": "string"},
            "signals": {"type": "array", "items": {"type": "string"}},
        },
    }
    out = await run_llm_agent(
        rc,
        state,
        agent="decision",
        prompt_name="decision",
        role="reason",
        facts=facts,
        schema=schema,
        max_tokens=700,
    )
    return {"decision": out}


# --------------------------------------------------------------- 8. critic
async def critic(state: State) -> State:
    """Step 8: a second model checks the decision and can veto it."""
    rc = _rc(state)
    facts = {
        "proposed_decision": state["decision"],
        "intake": state.get("intake"),
        "policy": state.get("policy"),
        "image": state.get("image"),
        "behavior": state.get("behavior"),
    }
    schema = {
        "type": "object",
        "required": ["agree", "veto", "concern"],
        "properties": {
            "agree": {"type": "boolean"},
            "veto": {"type": "boolean"},
            "concern": {"type": "string"},
            "confidence": {"type": "number"},
        },
    }
    out = await run_llm_agent(
        rc,
        state,
        agent="critic",
        prompt_name="critic",
        role="deep",
        facts=facts,
        schema=schema,
        max_tokens=400,
    )
    return {"critic": out}


# --------------------------------------------------------------- 9. explanation
async def explanation(state: State) -> State:
    """Step 9: write a plain-English reason."""
    rc = _rc(state)
    facts = {
        "decision": state["decision"],
        "critic": state.get("critic"),
        "policy_reason": state.get("policy", {}).get("reason"),
        "image_reason": state.get("image", {}).get("reason"),
        "behavior_pattern": state.get("behavior", {}).get("pattern"),
    }
    schema = {
        "type": "object",
        "required": ["explanation"],
        "properties": {"explanation": {"type": "string"}},
    }
    out = await run_llm_agent(
        rc,
        state,
        agent="explanation",
        prompt_name="explanation",
        role="deep",
        facts=facts,
        schema=schema,
        max_tokens=300,
    )
    return {"explanation": out["explanation"]}
