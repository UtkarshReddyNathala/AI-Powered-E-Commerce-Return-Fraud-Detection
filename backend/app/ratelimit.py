"""Rate limiting with slowapi, counted per caller IP address.
One global limit for every request, plus stricter limits on some routes.
"""

from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["1200/minute"],
)
