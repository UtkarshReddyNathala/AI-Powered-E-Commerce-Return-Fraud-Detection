"""The shapes of the data the API receives and returns (Pydantic models)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from pydantic import BaseModel, Field


class ProductOut(BaseModel):
    """A product as the API returns it."""

    id: str
    sku: str
    name: str
    description: str
    category: str
    price: Decimal
    image_url: str
    stock: int


class CartLine(BaseModel):
    """One product and quantity in the cart."""

    product_id: str
    qty: int = Field(ge=1, le=20)


class CheckoutIn(BaseModel):
    """What the shop sends to place an order."""

    lines: list[CartLine] = Field(min_length=1)
    shipping_address: dict
    card_number: str  # fake card, Luhn-checked, never stored
    card_exp: str
    card_cvc: str


class OrderItemOut(BaseModel):
    """One order line as the API returns it."""

    id: str
    product_id: str
    name: str
    unit_price: Decimal
    qty: int


class OrderOut(BaseModel):
    """An order as the API returns it."""

    id: str
    status: str
    total: Decimal
    payment_last4: str
    placed_at: dt.datetime
    items: list[OrderItemOut]


class ReturnCreateOut(BaseModel):
    """The answer after a return is submitted."""

    id: str
    status: str
    amount: Decimal


class ReturnOut(BaseModel):
    """A return as the API returns it."""

    id: str
    order_id: str
    order_item_id: str
    reason_code: str
    reason_text: str
    status: str
    refund_state: str
    amount: Decimal
    decision: str | None
    decision_reason: str | None
    final_decision: str | None
    created_at: dt.datetime
    photo_urls: list[str] = []
