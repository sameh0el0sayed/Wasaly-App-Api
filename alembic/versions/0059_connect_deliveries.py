"""Phoenix Connect deliveries (C-20261216-05): connect_order_id + per-delivery callback secret.

Revision ID: 0059
Revises: 0058
"""
import sqlalchemy as sa

from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("merchant_deliveries", sa.Column("connect_order_id", sa.String(64), nullable=True))
    op.add_column("merchant_deliveries", sa.Column("hook_secret_encrypted", sa.Text(), nullable=True))
    op.create_index("ix_merchant_deliveries_connect_order_id", "merchant_deliveries", ["connect_order_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_merchant_deliveries_connect_order_id", "merchant_deliveries")
    op.drop_column("merchant_deliveries", "hook_secret_encrypted")
    op.drop_column("merchant_deliveries", "connect_order_id")
