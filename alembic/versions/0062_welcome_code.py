"""Welcome code DARB100: first trip free (100%, capped), once per phone and per device.

Revision ID: 0062
Revises: 0061
"""
import sqlalchemy as sa

from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("promo_codes", sa.Column("first_trip_only", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("promo_codes", sa.Column("max_discount", sa.Numeric(12, 3), nullable=True))
    op.add_column("orders", sa.Column("promo_max", sa.Numeric(12, 3), nullable=True))
    op.execute(
        "INSERT INTO promo_codes (code, percent, is_active, first_trip_only, max_discount, created_at) "
        "SELECT 'DARB100', 100, true, true, 3.000, now() "
        "WHERE NOT EXISTS (SELECT 1 FROM promo_codes WHERE code = 'DARB100')"
    )


def downgrade() -> None:
    op.drop_column("orders", "promo_max")
    op.drop_column("promo_codes", "max_discount")
    op.drop_column("promo_codes", "first_trip_only")
