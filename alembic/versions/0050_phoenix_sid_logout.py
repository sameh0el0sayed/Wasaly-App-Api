"""Phoenix ID back-channel logout per session (C-20261209-38). Additive only.

Revision ID: 0050
Revises: 0049
"""
import sqlalchemy as sa

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("refresh_tokens", sa.Column("phoenix_sid", sa.String(128), nullable=True))
    op.create_index("ix_refresh_tokens_phoenix_sid", "refresh_tokens", ["phoenix_sid"])
    op.add_column("users", sa.Column("phoenix_logouts", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "phoenix_logouts")
    op.drop_index("ix_refresh_tokens_phoenix_sid", "refresh_tokens")
    op.drop_column("refresh_tokens", "phoenix_sid")
