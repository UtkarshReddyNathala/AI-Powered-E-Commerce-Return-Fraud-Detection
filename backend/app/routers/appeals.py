"""Appeal APIs: a customer can appeal a denied return.

The appeal always goes to a different reviewer than the one who denied it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.security import Principal, get_current_user, require_role
from app.services.audit import append as audit_append

router = APIRouter(
    prefix="/appeals",
    tags=["appeals"]
)

# Only reviewers and admins can see and resolve appeals.
get_reviewer = require_role("reviewer", "admin")


class AppealIn(BaseModel):
    """What a customer sends to open an appeal."""

    reason: str


@router.post("/returns/{rid}")
async def open_appeal(
    rid: str,
    data: AppealIn,
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Open an appeal for a denied return.

    The appeal is given to a different reviewer than the one who denied it.
    """
    result = await db.execute(
        text("SELECT status, user_id::text, decided_by::text FROM returns WHERE id = :r"),
        {"r": rid},
    )
    return_row = result.mappings().one_or_none()

    if return_row is None or return_row["user_id"] != current_user.user_id:
        raise HTTPException(
            status_code=404,
            detail="Return not found"
        )
    if return_row["status"] != "denied":
        raise HTTPException(
            status_code=409,
            detail="Only a denied return can be appealed"
        )

    result = await db.execute(
        text("SELECT 1 FROM appeals WHERE return_id = :r AND status <> 'resolved'"),
        {"r": rid},
    )
    if result.first() is not None:
        raise HTTPException(
            status_code=409,
            detail="An appeal is already open for this return"
        )

    # Pick a random active reviewer who did NOT decide the original case.
    original_reviewer = return_row["decided_by"]
    other_reviewer = await db.scalar(
        text(
            "SELECT rv.id::text FROM reviewers rv WHERE rv.active AND rv.id <> :orig "
            "ORDER BY random() LIMIT 1"
        ),
        {"orig": original_reviewer},
    )

    await db.execute(
        text(
            "INSERT INTO appeals (return_id, reason, status, assigned_to, original_reviewer) "
            "VALUES (:r, :reason, 'assigned', :assigned, :orig)"
        ),
        {
            "r": rid,
            "reason": data.reason,
            "assigned": other_reviewer,
            "orig": original_reviewer,
        },
    )
    await db.execute(
        text(
            "UPDATE returns SET status = 'escalated', claimed_by = NULL, claimed_at = NULL "
            "WHERE id = :r"
        ),
        {"r": rid},
    )
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="appeal_open",
        entity_type="return",
        entity_id=rid,
        data={
            "reason": data.reason,
            "routed_to": other_reviewer,
            "original_reviewer": original_reviewer,
        },
    )
    await db.commit()
    return {
        "appeal": "assigned",
        "assigned_to": other_reviewer,
        "coi_excluded": original_reviewer,
    }


@router.get("")
async def list_appeals(
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> list[dict]:
    """List all appeals for the dashboard, newest first."""
    result = await db.execute(
        text(
            "SELECT a.id::text, a.return_id::text, a.reason, a.status, "
            "a.assigned_to::text, a.original_reviewer::text, a.outcome "
            "FROM appeals a ORDER BY a.created_at DESC"
        )
    )
    return [dict(row) for row in result.mappings().all()]


@router.post("/{appeal_id}/resolve")
async def resolve_appeal(
    appeal_id: str,
    outcome: str,
    current_user: Principal = Depends(get_reviewer),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Approve or deny an appeal.

    The reviewer who decided the original case can never resolve its appeal.
    """
    if outcome not in ("approve", "deny"):
        raise HTTPException(
            status_code=422,
            detail="outcome must be approve or deny"
        )

    # FOR UPDATE locks the row, so two reviewers cannot resolve it at the same time.
    result = await db.execute(
        text(
            "SELECT return_id::text, assigned_to::text, original_reviewer::text, status "
            "FROM appeals WHERE id = :a FOR UPDATE"
        ),
        {"a": appeal_id},
    )
    appeal = result.mappings().one_or_none()

    if appeal is None:
        raise HTTPException(
            status_code=404,
            detail="Appeal not found"
        )
    if appeal["original_reviewer"] == current_user.reviewer_id:
        raise HTTPException(
            status_code=403,
            detail="Conflict of interest: you decided the original case"
        )
    if appeal["assigned_to"] not in (None, current_user.reviewer_id):
        raise HTTPException(
            status_code=403,
            detail="This appeal is assigned to a different reviewer"
        )

    new_status = "approved" if outcome == "approve" else "denied"
    refund_state = "pending" if outcome == "approve" else "none"
    await db.execute(
        text(
            "UPDATE returns SET status = :s, final_decision = :o, decided_by = :rev, "
            "decided_at = now(), refund_state = :rf WHERE id = :r"
        ),
        {
            "s": new_status,
            "o": outcome,
            "rf": refund_state,
            "rev": current_user.reviewer_id,
            "r": appeal["return_id"],
        },
    )
    await db.execute(
        text(
            "UPDATE appeals SET status = 'resolved', outcome = :o, resolved_at = now() "
            "WHERE id = :a"
        ),
        {"o": outcome, "a": appeal_id},
    )
    await audit_append(
        db,
        actor_type="human",
        actor_id=current_user.sub,
        action="appeal_resolve",
        entity_type="appeal",
        entity_id=appeal_id,
        data={"outcome": outcome, "return_id": appeal["return_id"]},
    )
    await db.commit()
    return {"resolved": outcome}
