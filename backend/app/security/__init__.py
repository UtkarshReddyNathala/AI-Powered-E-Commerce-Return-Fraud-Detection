"""Login helpers used by the routers: get the logged-in user and check their role."""

from app.security.auth import Principal, get_current_user, require_role

__all__ = ["Principal", "get_current_user", "require_role"]
