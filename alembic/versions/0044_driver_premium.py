"""Premium driver subscription paid through PCC payment links (C-20261204-01). Additive only.

Revision ID: 0044
Revises: 0043
"""
import sqlalchemy as sa

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "driver_premium_payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("driver_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("plan_key", sa.String(20)),
        sa.Column("months", sa.Integer),
        sa.Column("amount", sa.Numeric(10, 3)),
        sa.Column("vat", sa.Numeric(10, 3)),
        sa.Column("total", sa.Numeric(10, 3)),
        sa.Column("currency", sa.String(3)),
        sa.Column("link_id", sa.String(64), nullable=True, index=True),
        sa.Column("payment_link", sa.String(300), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(12), index=True),
        sa.Column("channel", sa.String(12), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("method", sa.String(20), nullable=True),
        sa.Column("receipt_no", sa.String(60), nullable=True),
        sa.Column("receipt_url", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.add_column("driver_profiles", sa.Column("tier_pending", sa.String(30), nullable=True))
    op.add_column("driver_profiles", sa.Column("premium_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("driver_profiles", sa.Column("premium_notified_days", sa.Integer, nullable=True))


def downgrade() -> None:
    for c in ("premium_notified_days", "premium_until", "tier_pending"):
        op.drop_column("driver_profiles", c)
    op.drop_table("driver_premium_payments")
