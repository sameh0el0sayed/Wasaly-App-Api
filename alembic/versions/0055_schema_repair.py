"""Schema repair (C-20261214-11): two migrations shared revision id 0053, so one of them
(users.public_profile/public_fields or merchants.vat_*) never ran. Idempotent: adds only what is missing.

Revision ID: 0055
Revises: 0054
"""
import sqlalchemy as sa

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

COLS = {
    "users": [
        sa.Column("public_profile", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("public_fields", sa.JSON(), nullable=True),
    ],
    "merchants": [
        sa.Column("vat_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("vat_rate", sa.Numeric(5, 2), nullable=True),
        sa.Column("vat_number", sa.String(40), nullable=True),
    ],
}


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for table, cols in COLS.items():
        have = {c["name"] for c in insp.get_columns(table)}
        for col in cols:
            if col.name not in have:
                op.add_column(table, col)


def downgrade() -> None:  # expand-only repair; nothing to undo safely
    pass
