"""Admin stress test: is_test flags and stress_test_runs (additive)

Revision ID: 0041
Revises: 0040
"""
import sqlalchemy as sa

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for t in ("users", "orders"):
        op.add_column(t, sa.Column("is_test", sa.Boolean, nullable=False, server_default=sa.false()))
        op.create_index(f"ix_{t}_is_test", t, ["is_test"])
    op.create_table(
        "stress_test_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, index=True),
        sa.Column("started_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("abort_reason", sa.String(200), nullable=True),
        sa.Column("result", sa.JSON, nullable=True),
    )


def downgrade() -> None:
    op.drop_table("stress_test_runs")
    for t in ("orders", "users"):
        op.drop_index(f"ix_{t}_is_test", t)
        op.drop_column(t, "is_test")
