"""One active device per driver (additive)

Revision ID: 0042
Revises: 0041
"""
import sqlalchemy as sa

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("active_device_id", sa.String(64), nullable=True))
    op.add_column("users", sa.Column("active_device_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("active_device_info", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("users", "active_device_info")
    op.drop_column("users", "active_device_at")
    op.drop_column("users", "active_device_id")
