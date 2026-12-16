"""Express / fastest-driver option on orders (owner 2026-12-15). Additive only.

Revision ID: 0058
Revises: 0057
"""
import sqlalchemy as sa

from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("express", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orders", sa.Column("express_fee", sa.Numeric(12, 3), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "express_fee")
    op.drop_column("orders", "express")
