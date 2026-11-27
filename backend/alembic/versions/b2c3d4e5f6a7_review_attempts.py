"""Migration: adds `returns.review_attempts`, which counts how many times a return
was reviewed (after 3 crashes it goes to the dead-letter table).
"""

from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the column that counts how many times a return was reviewed."""
    op.add_column(
        "returns",
        sa.Column("review_attempts", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    """Remove the review-attempts column."""
    op.drop_column("returns", "review_attempts")
