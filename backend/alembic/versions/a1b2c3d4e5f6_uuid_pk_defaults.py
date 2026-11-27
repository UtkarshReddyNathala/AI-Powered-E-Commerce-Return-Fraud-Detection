"""Migration: lets Postgres create the UUID id of new rows by itself,
so plain SQL inserts do not need to pass an id.
"""

from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "73c8d6d4999e"
branch_labels = None
depends_on = None

_TABLES = [
    "users",
    "reviewers",
    "products",
    "orders",
    "order_items",
    "returns",
    "return_photos",
    "policy_docs",
    "agent_runs",
    "feature_flags",
    "appeals",
    "info_requests",
    "fingerprints",
    "model_registry",
    "dead_letter",
    "outbox",
]


def upgrade() -> None:
    """Let the database create the id for new rows by itself."""
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ALTER COLUMN id SET DEFAULT gen_random_uuid()")


def downgrade() -> None:
    """Remove the automatic id defaults again."""
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ALTER COLUMN id DROP DEFAULT")
