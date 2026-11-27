"""Login check for every API request.

The user logs in with Keycloak and gets a JWT token.
The frontend sends that token with every request.
Here we check the token, find the user in PostgreSQL, and check their role.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.logging import log
from app.models import Reviewer, User
from app.settings import get_settings

APP_ROLES = ("customer", "reviewer", "admin")

# oauth2_scheme reads the token from the "Authorization: Bearer <token>" header.
# The token itself comes from Keycloak, so tokenUrl points to Keycloak.
oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{get_settings().keycloak_issuer}/protocol/openid-connect/token"
)

_jwks_client: jwt.PyJWKClient | None = None
_jwks_time = 0.0


def get_keycloak_keys() -> jwt.PyJWKClient:
    """Get Keycloak's public keys. We download them again once every hour."""
    global _jwks_client, _jwks_time
    if _jwks_client is None or time.time() - _jwks_time > 3600:
        _jwks_client = jwt.PyJWKClient(get_settings().keycloak_jwks_url)
        _jwks_time = time.time()
    return _jwks_client


@dataclass
class Principal:
    """The logged-in user: who they are and which roles they have."""

    sub: str
    email: str
    name: str
    roles: list[str] = field(default_factory=list)
    user_id: str = ""
    reviewer_id: str | None = None

    def has(self, role: str) -> bool:
        """Check whether the user has this role."""
        return role in self.roles


def decode_token(token: str) -> dict:
    """Check the token's signature, issuer and expiry, and read what is inside it."""
    settings = get_settings()
    try:
        key = get_keycloak_keys().get_signing_key_from_jwt(token).key
        payload = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=settings.keycloak_issuer,
            # Keycloak tokens have the audience "account", so we check roles instead.
            options={"verify_aud": False},
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )
    return payload


def pick_main_role(app_roles: list[str]) -> str:
    """Pick the highest role. It is saved in the users table."""
    if "admin" in app_roles:
        return "admin"
    if "reviewer" in app_roles:
        return "reviewer"
    return "customer"


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> Principal:
    """Find out who is calling the API.

    1. Check the JWT token.
    2. Read the user's id, email, name and roles from it.
    3. Find the user in PostgreSQL. If this is their first visit, create the user.
    4. Return the logged-in user.
    """
    payload = decode_token(token)

    # Who is calling: the Keycloak user id, email and name.
    sub = payload["sub"]
    username = payload.get("preferred_username")
    email = payload.get("email") or username or f"{sub}@no-email"
    name = payload.get("name") or username or email

    # Keep only this application's roles.
    all_roles = payload.get("realm_access", {}).get("roles", [])
    app_roles = [role for role in all_roles if role in APP_ROLES]
    role = pick_main_role(app_roles)

    user = await db.scalar(
        select(User).where(User.keycloak_sub == sub)
    )

    if user is None:
        # First visit: create the user (and a reviewer row for staff).
        user = User(keycloak_sub=sub, email=email, name=name, role=role)
        db.add(user)
        await db.flush()
        if role in ("reviewer", "admin"):
            db.add(Reviewer(user_id=user.id, display_name=name))
        await db.commit()
        log.info("user.created", sub=sub, role=role)
    elif user.role != role or user.email != email:
        # The user's role or email changed in Keycloak, so update our copy.
        user.role = role
        user.email = email
        user.name = name
        await db.commit()

    reviewer = await db.scalar(
        select(Reviewer).where(Reviewer.user_id == user.id)
    )

    return Principal(
        sub=sub,
        email=email,
        name=name,
        roles=app_roles,
        user_id=str(user.id),
        reviewer_id=str(reviewer.id) if reviewer else None,
    )


def require_role(*allowed_roles: str):
    """Create a check that only lets users with one of these roles in.

    Example:
        get_admin = require_role("admin")

        @router.put("/governance")
        async def set_governance(current_user: Principal = Depends(get_admin)):
            ...
    """

    async def check_role(
        current_user: Principal = Depends(get_current_user)
    ) -> Principal:
        if not any(current_user.has(role) for role in allowed_roles):
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to do this"
            )
        return current_user

    return check_role
