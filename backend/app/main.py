"""The main FastAPI application.

This file creates the app, adds middleware (rate limiting, metrics, CORS,
security headers) and connects every router.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy.exc import DataError

from app import telemetry
from app.logging import configure, log
from app.ratelimit import limiter
from app.routers import (
    analytics,
    appeals,
    dashboard,
    health,
    orders,
    returns,
    shop,
    ws,
)

configure()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the API starts, and once when it stops."""
    log.info("backend.start")
    yield
    log.info("backend.stop")


app = FastAPI(title="ReturnGuard API", version="0.1.0", lifespan=lifespan)

# Rate limiting: one limit for every request, plus stricter limits
# on some APIs using @limiter.limit(...).
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)


@app.exception_handler(DataError)
async def bad_id_handler(request: Request, exc: DataError):
    """Return 404 when an id in the URL is not a valid id.

    Every {id} in our URLs is passed to PostgreSQL as a UUID.
    If someone sends a wrong id (a typo or a bad link), PostgreSQL raises a DataError.
    We return "not found" instead of a 500 error with SQL details.
    """
    log.warning("request.malformed_id", path=request.url.path)
    return JSONResponse(
        status_code=404,
        content={"detail": "not found"}
    )


# A request id for every request, and Prometheus metrics at /metrics.
telemetry.setup(app)

# CORS: allow the frontend (running at localhost:3000) to call this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add basic browser security headers to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


# Connect all routers to the main application.
app.include_router(health.router)
app.include_router(shop.router)
app.include_router(orders.router)
app.include_router(returns.router)
app.include_router(ws.router)
app.include_router(dashboard.router)
app.include_router(analytics.router)
app.include_router(appeals.router)
