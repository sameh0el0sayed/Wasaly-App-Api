"""Wasaly VIP: vehicle applications with AI + fraud checks, VIP fee on orders, VIP quality reports. Additive only.

Revision ID: 0045
Revises: 0044
"""
import sqlalchemy as sa

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vip_applications",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("driver_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("vehicle_id", sa.Integer, sa.ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("declared", sa.JSON),
        sa.Column("photos", sa.JSON),
        sa.Column("captured_in_app", sa.Boolean, default=False),
        sa.Column("status", sa.String(12), index=True),
        sa.Column("reason_codes", sa.JSON, nullable=True),
        sa.Column("fraud", sa.Boolean, default=False),
        sa.Column("ai_result", sa.JSON, nullable=True),
        sa.Column("is_luxury", sa.Boolean, nullable=True),
        sa.Column("decided_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), index=True),
    )
    op.create_table(
        "vip_photo_hashes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("application_id", sa.Integer, sa.ForeignKey("vip_applications.id", ondelete="CASCADE"), index=True),
        sa.Column("driver_id", sa.Integer, index=True),
        sa.Column("kind", sa.String(20)),
        sa.Column("sha256", sa.String(64), index=True),
        sa.Column("dhash", sa.String(16), index=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "vip_reports",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("driver_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("orders.id", ondelete="CASCADE"), unique=True),
        sa.Column("customer_id", sa.Integer, nullable=True),
        sa.Column("tags", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), index=True),
    )
    for c in (sa.Column("vip_status", sa.String(12), nullable=True), sa.Column("vip_reason", sa.String(60), nullable=True),
              sa.Column("vip_luxury", sa.Boolean, nullable=True), sa.Column("vip_blocked_until", sa.DateTime(timezone=True), nullable=True)):
        op.add_column("driver_profiles", c)
    op.add_column("orders", sa.Column("vip_fee", sa.Numeric(12, 3), nullable=True))
    op.add_column("orders", sa.Column("vip_driver_share", sa.Numeric(12, 3), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "vip_driver_share")
    op.drop_column("orders", "vip_fee")
    for c in ("vip_blocked_until", "vip_luxury", "vip_reason", "vip_status"):
        op.drop_column("driver_profiles", c)
    for t in ("vip_reports", "vip_photo_hashes", "vip_applications"):
        op.drop_table(t)
