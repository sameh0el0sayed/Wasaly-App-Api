"""Sanad -> Wasaly account import: link table (external id, kind, user). Additive only.

Revision ID: 0046
Revises: 0045
"""
import sqlalchemy as sa

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sanad_links",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(10)),
        sa.Column("external_id", sa.String(80)),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("data", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("kind", "external_id", name="uq_sanad_kind_ext"),
    )


def downgrade() -> None:
    op.drop_table("sanad_links")
