"""Subscription contracts + receipts from PCC (C-20261211-11). Additive only.

Revision ID: 0054
Revises: 0053
"""
import sqlalchemy as sa

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("subscriptions", sa.Column("contract_ref", sa.String(60), nullable=True))
    op.add_column("subscriptions", sa.Column("contract_status", sa.String(12), nullable=True))
    op.add_column("subscriptions", sa.Column("contract_pdf_url", sa.String(500), nullable=True))
    op.add_column("subscriptions", sa.Column("contract_parties", sa.JSON(), nullable=True))
    op.add_column("subscriptions", sa.Column("receipts", sa.JSON(), nullable=True))
    op.add_column("vehicle_documents", sa.Column("document_number", sa.String(60), nullable=True))


def downgrade() -> None:
    op.drop_column("vehicle_documents", "document_number")
    for c in ("receipts", "contract_parties", "contract_pdf_url", "contract_status", "contract_ref"):
        op.drop_column("subscriptions", c)
