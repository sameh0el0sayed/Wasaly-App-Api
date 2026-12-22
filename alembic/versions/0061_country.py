"""Country per user and per business (C-20261218-02, Egypt prepared but off).

Revision ID: 0061
Revises: 0060
"""
import sqlalchemy as sa

from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("country", sa.String(2), nullable=False, server_default="BH"))
    op.add_column("merchants", sa.Column("country", sa.String(2), nullable=False, server_default="BH"))


def downgrade() -> None:
    op.drop_column("merchants", "country")
    op.drop_column("users", "country")
