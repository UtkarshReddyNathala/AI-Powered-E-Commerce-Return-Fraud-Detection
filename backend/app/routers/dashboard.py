"""Reviewer and admin APIs: the case queue, case details, decisions, questions to
the customer, governance settings and the policy editor.

Every change made here is saved in the audit log.
"""

from __future__ import annotations

import datetime as dt

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.logging import log
from app.security import Principal, require_role
from app.services import mail, storage
from app.services.audit import append as audit_append
from app.settings import get_settings

router = APIRouter(
    prefix="/dashboard",
    tags=["dashboard"]
)

# Reviewers and admins can use the dashboard. Some APIs are for admins only.
get_reviewer = require_role("reviewer", "admin")
get_admin = require_role("admin")

# A reviewer's claim on a case expires after 15 minutes.
CLAIM_TIMEOUT = dt.timedelta(minutes=15)


def dates_to_text(row: dict, iso: bool = False) -> dict:
    """Turn every date in a row into text, so it can be sent as JSON."""
    result = {}
    for key, value in row.items():
        if isinstance(value, dt.datetime):
            value = value.isoformat() if iso else str(value)
        result[key] = value
    return result


async def get_customer_email(db: AsyncSession, user_id: str) -> str:
    """Find a customer's email address using their user id."""
    return await db.scalar(
        text("SELECT email FROM users WHERE id = :u"),
        {"u": user_id},
    )


# ------------------------------------------------------------------ case queue
@router.get("/queue")
async def get_queue(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db),
    status: str = "escalated",
    mine: bool = False
) -> list[dict]:
    """List returns with a given status, oldest first.

    Example: /dashboard/queue?status=escalated&mine=true
    mine=true shows only the cases this reviewer has claimed.
    """
    query = """
      SELECT r.id::text, r.status, r.decision, r.decision_reason, r.amount,
             r.reason_code, r.created_at, r.claimed_by::text, r.claimed_at,
             r.graph_run_id, u.email AS customer, oi.name_snapshot AS item
      FROM returns r
      JOIN users u ON u.id = r.user_id
      JOIN order_items oi ON oi.id = r.order_item_id
      WHERE r.status = :st
    """
    params = {"st": status}
    if mine:
        query += " AND r.claimed_by = :rev"
        params["rev"] = current_user.reviewer_id
    query += " ORDER BY r.created_at"

    result = await db.execute(text(query), params)
    return [dict(row) for row in result.mappings().all()]


@router.post("/returns/{rid}/claim")
async def claim_case(
    rid: str,
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Let a reviewer take a case, unless another reviewer already holds it."""
    # FOR UPDATE locks the row, so two reviewers cannot claim it at the same time.
    result = await db.execute(
        text("SELECT claimed_by::text, claimed_at FROM returns WHERE id = :r FOR UPDATE"),
        {"r": rid},
    )
    case = result.mappings().one_or_none()
    if case is None:
        raise HTTPException(
            status_code=404,
            detail="Return not found"
        )

    # A claim older than CLAIM_TIMEOUT has expired, so anyone may take the case.
    expired = False
    if case["claimed_at"]:
        claim_age = dt.datetime.now(dt.UTC) - case["claimed_at"]
        expired = claim_age > CLAIM_TIMEOUT

    held_by_someone_else = (
        case["claimed_by"] and case["claimed_by"] != current_user.reviewer_id
    )
    if held_by_someone_else and not expired:
        raise HTTPException(
            status_code=409,
            detail="Already claimed by another reviewer"
        )

    await db.execute(
        text("UPDATE returns SET claimed_by = :rev, claimed_at = now() WHERE id = :r"),
        {"rev": current_user.reviewer_id, "r": rid},
    )
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="claim",
        entity_type="return",
        entity_id=rid,
        data={"reviewer": current_user.reviewer_id},
    )
    await db.commit()
    return {"claimed": True}


# ------------------------------------------------------------------ case details
@router.get("/returns/{rid}")
async def get_case_details(
    rid: str,
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Everything the reviewer sees on one case page.

    This includes the return, every agent's result, the live trace events,
    the photos, the automation level and any questions asked to the customer.
    """
    result = await db.execute(
        text(
            "SELECT r.*, u.email AS customer FROM returns r "
            "JOIN users u ON u.id = r.user_id WHERE r.id = :r"
        ),
        {"r": rid},
    )
    case = result.mappings().one_or_none()
    if case is None:
        raise HTTPException(
            status_code=404,
            detail="not found"
        )

    # What each agent did in the latest review.
    result = await db.execute(
        text(
            "SELECT agent, model, prompt_version, policy_version, confidence, "
            "parsed_output, tokens_in, tokens_out, cost_usd, latency_ms, sa_subject, "
            "langfuse_trace_id, created_at "
            "FROM agent_runs WHERE graph_run_id = :g ORDER BY created_at"
        ),
        {"g": case["graph_run_id"]},
    )
    agent_runs = result.mappings().all()

    # The step-by-step trace of the review.
    result = await db.execute(
        text(
            "SELECT seq, agent, kind, payload FROM agent_run_events "
            "WHERE return_id = :r ORDER BY seq"
        ),
        {"r": rid},
    )
    events = result.mappings().all()

    photo_keys = (
        await db.scalars(
            text("SELECT object_key FROM return_photos WHERE return_id = :r"),
            {"r": rid},
        )
    ).all()

    # At the "suggest" level, the reviewer's screen is pre-filled with the
    # agent's proposal (see CaseActions.tsx).
    automation_level = await db.scalar(
        text("SELECT automation_level FROM feature_flags WHERE scope = 'global'")
    )

    # Questions the reviewer asked, and the customer's answers.
    result = await db.execute(
        text(
            "SELECT question, answer, created_at, answered_at FROM info_requests "
            "WHERE return_id = :r ORDER BY created_at"
        ),
        {"r": rid},
    )
    info_requests = result.mappings().all()

    return {
        "return": dates_to_text(dict(case)),
        "automation_level": automation_level,
        "agent_runs": [dict(row) for row in agent_runs],
        "events": [dict(row) for row in events],
        "photo_urls": [storage.presigned_get(key) for key in photo_keys],
        "info_requests": [dates_to_text(dict(row), iso=True) for row in info_requests],
    }


# ------------------------------------------------------------------ decide
class Decide(BaseModel):
    """What a reviewer sends to approve or deny a case."""

    decision: str  # "approve" or "deny"
    note: str = ""
    confirm: bool = False  # must be true to deny


@router.post("/returns/{rid}/decide")
async def decide_case(
    rid: str,
    data: Decide,
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Save a reviewer's approve or deny decision.

    A denial needs the extra confirm step. We also save whether the reviewer
    agreed with the agents, for the Analytics page.
    """
    if data.decision not in ("approve", "deny"):
        raise HTTPException(
            status_code=422,
            detail="decision must be approve or deny"
        )
    if data.decision == "deny" and not data.confirm:
        raise HTTPException(
            status_code=400,
            detail="A denial needs the confirm step"
        )

    result = await db.execute(
        text(
            "SELECT status, decision, user_id::text, decided_by::text, amount "
            "FROM returns WHERE id = :r FOR UPDATE"
        ),
        {"r": rid},
    )
    case = result.mappings().one_or_none()
    if case is None:
        raise HTTPException(
            status_code=404,
            detail="not found"
        )
    if case["status"] in ("approved", "denied", "refunded"):
        raise HTTPException(
            status_code=409,
            detail=f"Already {case['status']}"
        )
    # A reviewer cannot decide a case they decided before.
    if case["decided_by"] == current_user.reviewer_id:
        raise HTTPException(
            status_code=403,
            detail="Conflict of interest: you already decided this case"
        )

    new_status = "approved" if data.decision == "approve" else "denied"
    refund_state = "pending" if data.decision == "approve" else "none"
    await db.execute(
        text(
            "UPDATE returns SET status = :s, final_decision = :d, refund_state = :rf, "
            "decided_by = :rev, decided_at = now(), "
            "decision_reason = COALESCE(NULLIF(:note, ''), decision_reason) "
            "WHERE id = :r"
        ),
        {
            "s": new_status,
            "d": data.decision,
            "rf": refund_state,
            "rev": current_user.reviewer_id,
            "note": data.note,
            "r": rid,
        },
    )

    # Save whether the human agreed with the agents.
    agent_decision = case["decision"]
    if agent_decision in ("approve", "deny", "escalate"):
        await db.execute(
            text(
                "INSERT INTO agreement_samples (return_id, agent, decision_type, "
                "agent_decision, human_decision, agreed, kind) "
                "VALUES (:r, 'decision', 'human_review', :a, :h, :ag, 'override')"
            ),
            {
                "r": rid,
                "a": agent_decision,
                "h": data.decision,
                "ag": agent_decision == data.decision,
            },
        )

    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action=f"decide_{data.decision}",
        entity_type="return",
        entity_id=rid,
        data={
            "reviewer": current_user.reviewer_id,
            "note": data.note,
            "agent_had_proposed": agent_decision,
            "confirm": data.confirm,
        },
    )
    await db.commit()

    customer_email = await get_customer_email(db, case["user_id"])
    mail.send(
        customer_email,
        f"Your return was {data.decision}d",
        f"Return {rid}: {data.decision}. {data.note}",
    )
    log.info(
        "dashboard.decide",
        return_id=rid,
        decision=data.decision,
        reviewer=current_user.reviewer_id,
    )
    return {
        "status": new_status,
        "agent_agreement": agent_decision == data.decision,
    }


# ------------------------------------------------------------------ ask the customer
class InfoReq(BaseModel):
    """The question a reviewer wants to ask the customer."""

    question: str


@router.post("/returns/{rid}/request-info")
async def request_info(
    rid: str,
    data: InfoReq,
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Ask the customer a question. The case waits until they answer."""
    customer_id = await db.scalar(
        text("SELECT user_id::text FROM returns WHERE id = :r"),
        {"r": rid},
    )
    if customer_id is None:
        raise HTTPException(
            status_code=404,
            detail="not found"
        )

    await db.execute(
        text(
            "INSERT INTO info_requests (return_id, asked_by, question) "
            "VALUES (:r, :by, :q)"
        ),
        {"r": rid, "by": current_user.reviewer_id, "q": data.question},
    )
    await db.execute(
        text("UPDATE returns SET status = 'info_requested' WHERE id = :r"),
        {"r": rid},
    )
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="request_info",
        entity_type="return",
        entity_id=rid,
        data={"question": data.question},
    )
    await db.commit()

    customer_email = await get_customer_email(db, customer_id)
    mail.send(
        customer_email,
        "We need more information about your return",
        f"Return {rid}: {data.question}\nPlease reply in the shop.",
    )
    return {"status": "info_requested"}


# ------------------------------------------------------------------ governance (admin)
class Governance(BaseModel):
    """Governance settings an admin can change. Empty fields are not changed."""

    scope: str = "global"
    automation_level: str | None = None
    kill_switch: bool | None = None
    qa_sample_pct: int | None = None
    tau_risk: float | None = None
    tau_conf: float | None = None


@router.get("/governance")
async def get_governance(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> list[dict]:
    """Show the current governance settings."""
    result = await db.execute(
        text(
            "SELECT scope, automation_level, kill_switch, qa_sample_pct, tau_risk, tau_conf "
            "FROM feature_flags ORDER BY scope"
        )
    )
    return [dict(row) for row in result.mappings().all()]


@router.put("/governance")
async def set_governance(
    data: Governance,
    current_user: Principal = Depends(get_admin),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Change the governance settings (admin only)."""
    # Only the fields the admin filled in are changed.
    fields = {}
    for name, value in data.model_dump().items():
        if name != "scope" and value is not None:
            fields[name] = value
    if not fields:
        raise HTTPException(
            status_code=400,
            detail="Nothing to update"
        )

    # Insert the row, or update it if this scope already exists.
    # The column names come from the Governance model above, never from user text.
    columns = ", ".join(fields)
    placeholders = ", ".join(f":{name}" for name in fields)
    updates = ", ".join(f"{name} = :{name}" for name in fields)
    sql = (
        f"INSERT INTO feature_flags (scope, {columns}) "
        f"VALUES (:scope, {placeholders}) "
        f"ON CONFLICT (scope) DO UPDATE SET {updates}"
    )
    await db.execute(text(sql), {"scope": data.scope, **fields})
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="edit_governance",
        entity_type="feature_flags",
        entity_id=data.scope,
        data=fields,
    )
    await db.commit()
    log.info("dashboard.governance", scope=data.scope, **fields)
    return {"updated": data.scope, **fields}


# ------------------------------------------------------------------ policy editor (admin)
class PolicyEdit(BaseModel):
    """One edited section of the return policy."""

    slug: str
    title: str
    body: str


@router.get("/policy")
async def get_policy(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> list[dict]:
    """Show the newest version of the return policy."""
    result = await db.execute(
        text(
            "SELECT slug, title, body, version FROM policy_docs "
            "WHERE version = (SELECT max(version) FROM policy_docs) ORDER BY slug"
        )
    )
    return [dict(row) for row in result.mappings().all()]


@router.post("/policy")
async def edit_policy(
    edits: list[PolicyEdit],
    current_user: Principal = Depends(get_admin),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Save the edits as a new policy version, then ask the worker to re-embed it.

    Sections that were not edited are copied into the new version as they are.
    """
    current_version = await db.scalar(text("SELECT max(version) FROM policy_docs")) or 0
    new_version = current_version + 1

    result = await db.execute(
        text("SELECT slug, title, body FROM policy_docs WHERE version = :v"),
        {"v": current_version},
    )
    current_sections = {row["slug"]: row for row in result.mappings().all()}
    edited_sections = {edit.slug: edit for edit in edits}

    for slug, section in current_sections.items():
        edit = edited_sections.get(slug)
        title = edit.title if edit else section["title"]
        body = edit.body if edit else section["body"]
        await db.execute(
            text(
                "INSERT INTO policy_docs (version, slug, title, body, active) "
                "VALUES (:v, :s, :t, :b, true)"
            ),
            {"v": new_version, "s": slug, "t": title, "b": body},
        )

    await db.execute(
        text("UPDATE policy_docs SET active = false WHERE version = :v"),
        {"v": current_version},
    )
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="edit_policy",
        entity_type="policy_docs",
        entity_id=str(new_version),
        data={"slugs": [edit.slug for edit in edits], "new_version": new_version},
    )
    await db.commit()

    # Ask the worker to rebuild the policy search index (Qdrant) for the new version.
    pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    await pool.enqueue_job("reembed_policy")

    log.info("dashboard.policy_edit", new_version=new_version)
    return {"new_version": new_version, "reembed": "queued"}
