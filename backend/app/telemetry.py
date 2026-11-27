"""Request monitoring: a correlation id for every request,
and Prometheus metrics served at /metrics.
"""

from __future__ import annotations

import uuid

from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator


def setup(app: FastAPI) -> None:
    """Add correlation ids and Prometheus metrics to the app."""
    app.add_middleware(
        CorrelationIdMiddleware,
        header_name="X-Correlation-ID",
        generator=lambda: uuid.uuid4().hex,
    )
    Instrumentator(
        should_group_status_codes=False,
        excluded_handlers=["/metrics", "/health"],
    ).instrument(app).expose(app, include_in_schema=False)
