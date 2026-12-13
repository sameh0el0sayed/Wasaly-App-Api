"""Public profile page /u/{pid} (C-20261213-02). Additive only.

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
    op.add_column("users", sa.Column("public_profile", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("users", sa.Column("public_fields", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "public_fields")
    op.drop_column("users", "public_profile")
