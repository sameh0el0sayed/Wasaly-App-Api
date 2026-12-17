"""What's new announcements seen per user (C-20261217-01).

Revision ID: 0060
Revises: 0059
"""
import sqlalchemy as sa

from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "announcement_seen",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("announcement_id", sa.String(64), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "announcement_id", name="uq_announcement_seen"),
    )
    op.create_index("ix_announcement_seen_user_id", "announcement_seen", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_announcement_seen_user_id", "announcement_seen")
    op.drop_table("announcement_seen")
