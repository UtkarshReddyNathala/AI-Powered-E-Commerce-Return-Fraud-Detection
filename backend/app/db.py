"""Database connection for the API.

This file creates the connection to PostgreSQL and gives every API request
its own database session.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.settings import get_settings

DATABASE_URL = get_settings().database_url

# The engine is what SQLAlchemy uses to talk to PostgreSQL.
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10)

# SessionLocal creates a new database session whenever we need one.
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db():
    """Give one API request its own database session.

    yield db gives the session to the API.
    db.close() closes it after the request is finished.
    """
    db: AsyncSession = SessionLocal()
    try:
        yield db
    finally:
        await db.close()
