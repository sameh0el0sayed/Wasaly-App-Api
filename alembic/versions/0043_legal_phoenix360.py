"""Legal compliance (C-20261202-01) + Phoenix 360 tenants/entitlements (C-20261203-0x). Additive only.

Revision ID: 0043
Revises: 0042
"""
import sqlalchemy as sa

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "legal_acceptances",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("document", sa.String(30)),
        sa.Column("version", sa.String(20)),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(300), nullable=True),
    )
    op.create_index("ix_legal_acc_user_doc", "legal_acceptances", ["user_id", "document"])
    op.create_table(
        "consents",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("channel", sa.String(12)),
        sa.Column("granted", sa.Boolean, default=False),
        sa.Column("source", sa.String(30), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", "channel", name="uq_consent_user_channel"),
    )
    op.create_table(
        "data_exports",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column("token_hash", sa.String(64), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("downloaded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "tenant_entitlements",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_ref", sa.String(64), index=True),
        sa.Column("item_key", sa.String(120)),
        sa.Column("kind", sa.String(12)),
        sa.Column("spec", sa.JSON, nullable=True),
        sa.Column("source", sa.String(30), nullable=True),
        sa.Column("invoice", sa.String(60), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_ref", "item_key", name="uq_tenant_item"),
    )
    op.add_column("users", sa.Column("age_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("adult_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("theme_key", sa.String(120), nullable=True))
    op.add_column("users", sa.Column("qr_key", sa.String(120), nullable=True))
    op.add_column("merchants", sa.Column("pid_user_id", sa.String(64), nullable=True, index=True))
    op.add_column("merchants", sa.Column("account_type", sa.String(12), nullable=True))
    op.add_column("merchants", sa.Column("onboarding", sa.JSON, nullable=True))
    op.add_column("merchants", sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("merchant_leads", sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("merchant_leads", sa.Column("marketing_opt_in", sa.Boolean, nullable=True))


def downgrade() -> None:
    for t, c in (("merchant_leads", "marketing_opt_in"), ("merchant_leads", "terms_accepted_at"), ("merchants", "trial_ends_at"),
                 ("merchants", "onboarding"), ("merchants", "account_type"), ("merchants", "pid_user_id"), ("users", "qr_key"),
                 ("users", "theme_key"), ("users", "adult_confirmed_at"), ("users", "age_confirmed_at")):
        op.drop_column(t, c)
    for t in ("tenant_entitlements", "data_exports", "consents", "legal_acceptances"):
        op.drop_table(t)
