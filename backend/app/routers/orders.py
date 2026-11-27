"""Order APIs: place an order (with a mock card payment), list your orders,
and open one order.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db import get_db
from app.models import Order, OrderItem, Product
from app.ratelimit import limiter
from app.schemas import CheckoutIn, OrderItemOut, OrderOut
from app.security import Principal, get_current_user
from app.services import mail
from app.services.payment import charge

router = APIRouter(
    prefix="/orders",
    tags=["orders"]
)


def to_order_out(order: Order) -> OrderOut:
    """Turn an Order row (with its items) into the shape the API returns."""
    return OrderOut(
        id=str(order.id),
        status=order.status,
        total=order.total,
        payment_last4=order.payment_last4,
        placed_at=order.placed_at,
        items=[
            OrderItemOut(
                id=str(item.id),
                product_id=str(item.product_id),
                name=item.name_snapshot,
                unit_price=item.unit_price,
                qty=item.qty,
            )
            for item in order.items
        ],
    )


@router.post("", response_model=OrderOut, status_code=201)
@limiter.limit("60/minute")
async def checkout(
    request: Request,
    data: CheckoutIn,
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Place an order.

    1. Check that every product exists and has enough stock.
    2. Take the (mock) card payment.
    3. Save the order and its items, and reduce the stock.
    4. Send a confirmation email.
    """
    product_ids = [line.product_id for line in data.lines]
    found = (
        await db.scalars(select(Product).where(Product.id.in_(product_ids)))
    ).all()
    products = {str(product.id): product for product in found}

    if len(products) != len(set(product_ids)):
        raise HTTPException(
            status_code=400,
            detail="One or more products not found"
        )

    items = []
    total = Decimal("0")
    for line in data.lines:
        product = products[line.product_id]
        if product.stock < line.qty:
            raise HTTPException(
                status_code=409,
                detail=f"Not enough stock for {product.name}"
            )
        total += product.price * line.qty
        items.append((product, line.qty))

    last4 = charge(data.card_number, data.card_exp, data.card_cvc)

    new_order = Order(
        user_id=current_user.user_id,
        status="placed",
        total=total,
        shipping_address=data.shipping_address,
        payment_last4=last4,
    )
    db.add(new_order)
    await db.flush()  # gives new_order its id before we add the items

    for product, qty in items:
        db.add(
            OrderItem(
                order_id=new_order.id,
                product_id=product.id,
                name_snapshot=product.name,
                unit_price=product.price,
                qty=qty,
            )
        )
        product.stock -= qty
    await db.commit()

    # Load the saved order again, together with its items.
    order = await db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == new_order.id)
    )
    mail.send(
        current_user.email,
        "Your ReturnGuard order is confirmed",
        f"Order {order.id} placed. Total ${order.total}.",
    )
    return to_order_out(order)


@router.get("", response_model=list[OrderOut])
async def my_orders(
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List the logged-in customer's orders, newest first."""
    orders = (
        await db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == current_user.user_id)
            .order_by(Order.placed_at.desc())
        )
    ).all()
    return [to_order_out(order) for order in orders]


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: str,
    current_user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Show one order. A customer can only open their own orders."""
    order = await db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )
    if order is None or str(order.user_id) != current_user.user_id:
        raise HTTPException(
            status_code=404,
            detail="Order not found"
        )
    return to_order_out(order)
