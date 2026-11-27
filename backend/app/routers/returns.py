"""Return APIs for customers: submit a return with a photo, see your returns,
and answer a reviewer's question.
"""

from __future__ import annotations

import hashlib
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db import get_db
from app.models import OrderItem, Outbox, Return, ReturnPhoto
from app.ratelimit import limiter
from app.schemas import ReturnCreateOut, ReturnOut
from app.security import Principal, get_current_user
from app.services import mail, storage
from app.services.images import clean_image
from app.services.queue import enqueue_review

router = APIRouter(
    prefix="/returns",
    tags=["returns"]
)

# The reasons a customer can choose when returning an item.
REASON_CODES = {
    "damaged",
    "not_as_described",
    "wrong_item",
    "no_longer_needed",
    "defective",
    "arrived_late",
    "quality",
}


async def get_photo_urls(db: AsyncSession, return_id) -> list[str]:
    """Make short-lived download links for a return's photos."""
    keys = (
        await db.scalars(
            select(ReturnPhoto.object_key).where(ReturnPhoto.return_id == return_id)
        )
    ).all()
    return [storage.presigned_get(key) for key in keys]


def to_return_out(item: Return, photo_urls: list[str]) -> ReturnOut:
    """Turn a Return row into the shape the API returns."""
    return ReturnOut(
        id=str(item.id),
        order_id=str(item.order_id),
        order_item_id=str(item.order_item_id),
        reason_code=item.reason_code,
        reason_text=item.reason_text,
        status=item.status,
        refund_state=item.refund_state,
        amount=item.amount,
        decision=item.decision,
        decision_reason=item.decision_reason,
        final_decision=item.final_decision,
        created_at=item.created_at,
        photo_urls=photo_urls,
    )


@router.post("", response_model=ReturnCreateOut, status_code=201)
@limiter.limit("60/minute")
async def submit_return(
    request: Request,
    order_item_id: str = Form(...),
    reason_code: str = Form(...),
    reason_text: str = Form(""),
    photo: UploadFile = File(...),
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Submit a new return with a photo.

    1. Check the reason and that the item belongs to this customer.
    2. Check there is no other open return for the same item.
    3. Clean the photo and save it in MinIO.
    4. Save the return, the photo and an outbox row in one database transaction.
    5. Queue the return for the AI review and email the customer.
    """
    if reason_code not in REASON_CODES:
        raise HTTPException(
            status_code=422,
            detail=f"reason_code must be one of {sorted(REASON_CODES)}"
        )

    item = await db.scalar(
        select(OrderItem)
        .options(selectinload(OrderItem.order))
        .where(OrderItem.id == order_item_id)
    )
    if item is None or str(item.order.user_id) != current_user.user_id:
        raise HTTPException(
            status_code=404,
            detail="Order item not found"
        )

    open_return = await db.scalar(
        select(Return).where(
            Return.order_item_id == order_item_id,
            Return.status.notin_(("denied",)),
        )
    )
    if open_return is not None:
        raise HTTPException(
            status_code=409,
            detail="A return for this item is already in progress"
        )

    # Clean the photo (remove hidden data, re-save as JPEG) and save it in MinIO.
    # We save the photo first, before the database transaction.
    raw_photo = await photo.read()
    clean_photo, content_type = clean_image(raw_photo)
    photo_hash = hashlib.sha256(clean_photo).hexdigest()

    return_id = uuid.uuid4()
    photo_key = f"returns/{return_id}/{uuid.uuid4().hex}.jpg"
    storage.put_bytes(photo_key, clean_photo, content_type)

    amount = item.unit_price * item.qty
    new_return = Return(
        id=return_id,
        order_id=item.order_id,
        order_item_id=item.id,
        user_id=current_user.user_id,
        reason_code=reason_code,
        reason_text=reason_text[:2000],
        status="pending",
        refund_state="none",
        amount=amount,
    )
    db.add(new_return)
    db.add(
        ReturnPhoto(
            return_id=return_id,
            object_key=photo_key,
            content_type=content_type,
            bytes=len(clean_photo),
            sha256=photo_hash,
        )
    )
    # The outbox row makes sure the review is never lost, even if the queue is down.
    db.add(Outbox(topic="return.submitted", payload={"return_id": str(return_id)}))
    await db.commit()

    # This only starts the review quickly. The outbox row is the real guarantee.
    await enqueue_review(str(return_id))

    mail.send(
        current_user.email,
        "We received your return request",
        f"Return {return_id} for order {item.order_id} is under review.",
    )
    return ReturnCreateOut(id=str(return_id), status="pending", amount=amount)


@router.get("", response_model=list[ReturnOut])
async def my_returns(
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List the logged-in customer's returns, newest first."""
    returns = (
        await db.scalars(
            select(Return)
            .where(Return.user_id == current_user.user_id)
            .order_by(Return.created_at.desc())
        )
    ).all()
    return [to_return_out(item, await get_photo_urls(db, item.id)) for item in returns]


@router.get("/{return_id}", response_model=ReturnOut)
async def get_return(
    return_id: str,
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Show one return. A customer can only open their own returns."""
    item = await db.get(Return, return_id)
    if item is None or str(item.user_id) != current_user.user_id:
        raise HTTPException(
            status_code=404,
            detail="Return not found"
        )
    return to_return_out(item, await get_photo_urls(db, item.id))


@router.get("/{return_id}/info-request")
async def open_info_request(
    return_id: str,
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Show the reviewer's open question for this return, if there is one."""
    result = await db.execute(
        text(
            "SELECT i.id::text, i.question FROM info_requests i "
            "JOIN returns r ON r.id = i.return_id "
            "WHERE i.return_id = :r AND i.answered_at IS NULL AND r.user_id = :u "
            "ORDER BY i.created_at DESC LIMIT 1"
        ),
        {"r": return_id, "u": current_user.user_id},
    )
    question = result.mappings().one_or_none()
    if question is None:
        return {}
    return dict(question)


@router.post("/{return_id}/info-request")
async def answer_info_request(
    return_id: str,
    answer: str = Form(...),
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Save the customer's answer and send the return back for a new review."""
    result = await db.execute(
        text(
            "UPDATE info_requests SET answer = :a, answered_at = now() "
            "WHERE return_id = :r AND answered_at IS NULL "
            "AND return_id IN (SELECT id FROM returns WHERE user_id = :u) "
            "RETURNING id"
        ),
        {"a": answer[:2000], "r": return_id, "u": current_user.user_id},
    )
    if result.first() is None:
        raise HTTPException(
            status_code=404,
            detail="No open info request"
        )

    await db.execute(
        text("UPDATE returns SET status = 'pending', review_attempts = 0 WHERE id = :r"),
        {"r": return_id},
    )
    await db.commit()

    await enqueue_review(return_id)
    return {"answered": True, "status": "re-queued"}
