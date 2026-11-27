"""API settings. Secrets come from Vault; nothing secret has a default value here."""

from __future__ import annotations

from functools import lru_cache

from pydantic import BaseModel

from app import vault


class Settings(BaseModel):
    """Every setting the API needs."""

    database_url: str  # async (psycopg) DSN
    database_url_sync: str  # sync DSN for Alembic migrations
    redis_url: str

    qdrant_url: str

    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    minio_bucket: str

    bifrost_url: str

    keycloak_issuer: str
    keycloak_jwks_url: str

    mcp_gateway_url: str
    opa_url: str


@lru_cache
def get_settings() -> Settings:
    """Load the settings from Vault once and reuse them."""
    import os

    db = vault.read("db")
    redis_ = vault.read("redis")
    qdrant = vault.read("qdrant")
    minio = vault.read("minio")
    llm = vault.read("llm")
    kc = vault.read("keycloak")
    mcp = vault.read("mcp")

    return Settings(
        database_url=db["url_async"],
        database_url_sync=db["url_sync"],
        redis_url=redis_["url"],
        qdrant_url=qdrant["url"],
        minio_endpoint=minio["endpoint"],
        minio_access_key=minio["access_key"],
        minio_secret_key=minio["secret_key"],
        minio_bucket=minio["bucket"],
        bifrost_url=llm["bifrost_url"],
        keycloak_issuer=kc["issuer"],
        keycloak_jwks_url=kc["jwks_url"],
        mcp_gateway_url=mcp["gateway_url"],
        opa_url=os.getenv("RG_OPA_URL", "http://opa:8181"),
    )
