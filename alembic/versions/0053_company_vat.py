"""Company's own VAT settings on merchants (C-20261211-45). Additive only.

Revision ID: 0053
Revises: 0052
"""
import sqlalchemy as sa

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("merchants", sa.Column("vat_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("merchants", sa.Column("vat_rate", sa.Numeric(5, 2), nullable=True))
    op.add_column("merchants", sa.Column("vat_number", sa.String(40), nullable=True))


def downgrade() -> None:
    op.drop_column("merchants", "vat_number")
    op.drop_column("merchants", "vat_rate")
    op.drop_column("merchants", "vat_enabled")
