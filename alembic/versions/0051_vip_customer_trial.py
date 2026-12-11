"""Wasaly VIP enabled + VIP customer subscription (C-20261211-11). Additive only.

Revision ID: 0051
Revises: 0050
"""
import json

import sqlalchemy as sa

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("vip_until", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "vip_customer_payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plan_key", sa.String(24), nullable=False),
        sa.Column("months", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(10, 3), nullable=False),
        sa.Column("total", sa.Numeric(10, 3), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BHD"),
        sa.Column("link_id", sa.String(64), index=True),
        sa.Column("payment_link", sa.String(300)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(12), nullable=False, index=True),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("receipt_no", sa.String(60)),
        sa.Column("receipt_url", sa.String(300)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Owner order 2026-12-11: enable the VIP class now (stays editable from PCC).
    conn = op.get_bind()
    row = conn.execute(sa.text("SELECT value FROM app_settings WHERE key = 'vehicle_classes'")).fetchone()
    if row and row[0]:
        try:
            items = json.loads(row[0])
            for c in items:
                if isinstance(c, dict) and c.get("code") == "VIP":
                    c["enabled"] = True
            conn.execute(sa.text("UPDATE app_settings SET value = :v WHERE key = 'vehicle_classes'"), {"v": json.dumps(items, ensure_ascii=False)})
        except ValueError:
            pass


def downgrade() -> None:
    op.drop_table("vip_customer_payments")
    op.drop_column("users", "vip_until")
