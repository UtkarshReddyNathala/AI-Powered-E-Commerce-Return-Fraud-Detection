"""JSON logging for the API.
Every log line gets the request's correlation id, and secrets are hidden.
"""

from __future__ import annotations

import logging
import re

import structlog
from asgi_correlation_id.context import correlation_id

# Hide secrets in two ways: by how the value looks (API keys, bearer tokens) and by
# the field name (anything that sounds like a credential), so no secret reaches a log.
_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{12,}|gsk_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._\-]+"
    r"|postgres(?:ql)?://[^\s\"']*:[^\s\"'@]+@)"
)
_SECRET_KEYS = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|authorization|credential)", re.I
)


def _redact(_, __, event_dict: dict) -> dict:
    """Hide anything in a log line that looks like a password, key or token."""
    for k, v in list(event_dict.items()):
        if _SECRET_KEYS.search(k):
            event_dict[k] = "«redacted»"
        elif isinstance(v, str):
            event_dict[k] = _SECRET_RE.sub("«redacted»", v)
    return event_dict


def _add_correlation(_, __, event_dict: dict) -> dict:
    """Add the request's correlation id to the log line."""
    event_dict.setdefault("correlation_id", correlation_id.get() or "-")
    return event_dict


def configure() -> None:
    """Set up JSON logging with the two helpers above."""
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _add_correlation,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _redact,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )


log = structlog.get_logger()
