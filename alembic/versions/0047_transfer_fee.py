"""Phoenix Pay transfer fee paid by the customer (C-20261206-04). Additive only.

Revision ID: 0047
Revises: 0046
"""
import sqlalchemy as sa

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for t in ("payments", "driver_premium_payments"):
        op.add_column(t, sa.Column("transfer_fee", sa.Numeric(12, 3), nullable=True))
        op.add_column(t, sa.Column("charged_total", sa.Numeric(12, 3), nullable=True))


def downgrade() -> None:
    for t in ("payments", "driver_premium_payments"):
        op.drop_column(t, "charged_total")
        op.drop_column(t, "transfer_fee")
