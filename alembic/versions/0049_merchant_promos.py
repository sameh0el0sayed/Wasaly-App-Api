"""Merchant promo sheets (C-20261209-18). Additive only.

Revision ID: 0049
Revises: 0048
"""
import sqlalchemy as sa

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "merchant_promos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("merchant_id", sa.String(36), sa.ForeignKey("merchants.id"), nullable=False, index=True),
        sa.Column("kind", sa.String(10), nullable=False, server_default="discount"),
        sa.Column("title_en", sa.String(120), nullable=False),
        sa.Column("title_ar", sa.String(120)),
        sa.Column("headline_en", sa.String(120), nullable=False),
        sa.Column("headline_ar", sa.String(120)),
        sa.Column("summary_en", sa.String(160), nullable=False),
        sa.Column("summary_ar", sa.String(160)),
        sa.Column("facts", sa.JSON()),
        sa.Column("cta_en", sa.String(60)),
        sa.Column("cta_ar", sa.String(60)),
        sa.Column("cta_link", sa.String(500)),
        sa.Column("image_url", sa.String(500)),
        sa.Column("color", sa.String(9)),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("merchant_promos")
