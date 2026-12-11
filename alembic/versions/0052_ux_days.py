"""Daily user-experience sample (C-20261211-29). Additive only.

Revision ID: 0052
Revises: 0051
"""
import sqlalchemy as sa

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("ux_consent", sa.Boolean(), nullable=True))
    op.create_table(
        "ux_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("day", sa.String(10), nullable=False, index=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("sent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "day", name="uq_ux_user_day"),
    )


def downgrade() -> None:
    op.drop_table("ux_days")
    op.drop_column("users", "ux_consent")
