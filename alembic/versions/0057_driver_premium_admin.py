"""Driver premium plan managed from PCC (C-20261214-18): current plan + suspension. Additive and idempotent.

Revision ID: 0057
Revises: 0056
"""
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS premium_plan VARCHAR(20)")
    op.execute("ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS premium_suspended_at TIMESTAMP WITH TIME ZONE")
    op.execute("ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS premium_suspend_reason VARCHAR(300)")
    op.execute("ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS premium_remaining_seconds INTEGER")


def downgrade() -> None:
    for c in ("premium_remaining_seconds", "premium_suspend_reason", "premium_suspended_at", "premium_plan"):
        op.execute(f"ALTER TABLE driver_profiles DROP COLUMN IF EXISTS {c}")
