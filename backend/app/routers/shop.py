"""Shop APIs: list products, list categories and open one product."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Product
from app.schemas import ProductOut
from app.services import storage

router = APIRouter(
    prefix="/products",
    tags=["shop"]
)

# The ways a customer can sort the product list.
SORT_OPTIONS = {
    "price_asc": Product.price.asc(),
    "price_desc": Product.price.desc(),
    "name": Product.name.asc(),
    "newest": Product.created_at.desc(),
}


def to_product_out(product: Product) -> ProductOut:
    """Turn a Product row into the shape the API returns."""
    return ProductOut(
        id=str(product.id),
        sku=product.sku,
        name=product.name,
        description=product.description,
        category=product.category,
        price=product.price,
        stock=product.stock,
        image_url=storage.presigned_get(product.image_key),
    )


@router.get("", response_model=list[ProductOut])
async def list_products(
    db: AsyncSession = Depends(get_db),
    category: str | None = None,
    q: str | None = None,
    sort: str = Query("newest")
):
    """List products. The customer can filter by category, search by name and sort.

    Example: /products?category=electronics&q=lamp&sort=price_asc
    """
    query = select(Product)
    if category:
        query = query.where(Product.category == category)
    if q:
        query = query.where(Product.name.ilike(f"%{q}%"))
    query = query.order_by(SORT_OPTIONS.get(sort, Product.created_at.desc()))

    products = (await db.scalars(query)).all()
    return [to_product_out(product) for product in products]


@router.get("/categories", response_model=list[str])
async def list_categories(db: AsyncSession = Depends(get_db)):
    """List all product categories, sorted by name."""
    categories = (await db.scalars(select(Product.category).distinct())).all()
    return sorted(categories)


@router.get("/{product_id}", response_model=ProductOut)
async def get_product(product_id: str, db: AsyncSession = Depends(get_db)):
    """Show one product."""
    product = await db.get(Product, product_id)
    if product is None:
        raise HTTPException(
            status_code=404,
            detail="Product not found"
        )
    return to_product_out(product)
