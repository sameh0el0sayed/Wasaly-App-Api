"""Refunds through PCC/PPay (C-20261223-03): refunded total and time on payments, premium and VIP customer payments.

Revision ID: 0062
Revises: 0061
"""
import sqlalchemy as sa

from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

TABLES = ("payments", "driver_premium_payments", "vip_customer_payments")


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column("refunded_total", sa.Numeric(12, 3), nullable=True))
        op.add_column(t, sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for t in TABLES:
        op.drop_column(t, "refunded_at")
        op.drop_column(t, "refunded_total")
