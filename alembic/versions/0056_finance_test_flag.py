"""finance_test flag on every financial table (C-20261214-03). Additive; amounts never change, rows never deleted.

Separate from orders.is_test on purpose: the stress-test cleanup deletes is_test rows, real test-period data must stay.
Rows created before finance.count_from (first value 2026-12-13T22:00:28Z) are marked; later values are applied
by app/services/finance_test.py when PCC pushes finance.count_from.

Revision ID: 0056
Revises: 0055
"""
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

TABLES = ("orders", "payments", "driver_payouts", "subscriptions", "wallet_entries", "partner_payouts",
          "driver_premium_payments", "vip_customer_payments")
COUNT_FROM = "2026-12-13 22:00:28+00"


def upgrade() -> None:
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS finance_test BOOLEAN NOT NULL DEFAULT false")
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{t}_finance_test ON {t} (finance_test)")
        op.execute(f"UPDATE {t} SET finance_test = true WHERE created_at < '{COUNT_FROM}' AND finance_test = false")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{t}_finance_test")
        op.execute(f"ALTER TABLE {t} DROP COLUMN IF EXISTS finance_test")
