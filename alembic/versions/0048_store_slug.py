"""Store slugs for public links and QR codes (C-20261208-13). Additive only.

Revision ID: 0048
Revises: 0047
"""
import sqlalchemy as sa

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("merchants", sa.Column("slug", sa.String(80), nullable=True))
    op.add_column("merchants", sa.Column("slug_aliases", sa.JSON(), nullable=True))
    op.create_index("ix_merchants_slug", "merchants", ["slug"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_merchants_slug", table_name="merchants")
    op.drop_column("merchants", "slug_aliases")
    op.drop_column("merchants", "slug")
