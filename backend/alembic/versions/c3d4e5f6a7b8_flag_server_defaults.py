"""Migration: gives the governance settings (feature_flags) safe default values,
so an admin can add a new category row with only the fields they care about.
"""

from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Give the governance settings safe default values."""
    op.execute(
        "ALTER TABLE feature_flags ALTER COLUMN automation_level SET DEFAULT 'shadow'"
    )
    op.execute("ALTER TABLE feature_flags ALTER COLUMN kill_switch SET DEFAULT false")
    op.execute("ALTER TABLE feature_flags ALTER COLUMN qa_sample_pct SET DEFAULT 10")
    op.execute("ALTER TABLE feature_flags ALTER COLUMN tau_risk SET DEFAULT 0.30")
    op.execute("ALTER TABLE feature_flags ALTER COLUMN tau_conf SET DEFAULT 0.80")


def downgrade() -> None:
    """Remove the governance default values."""
    for col in (
        "automation_level",
        "kill_switch",
        "qa_sample_pct",
        "tau_risk",
        "tau_conf",
    ):
        op.execute(f"ALTER TABLE feature_flags ALTER COLUMN {col} DROP DEFAULT")
