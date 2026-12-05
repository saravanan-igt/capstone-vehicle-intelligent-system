"""global saas platform: embeddable widget, white-label domain, billing, whatsapp, and widget leads

Revision ID: 0008_global_saas_platform
Revises: 0007_production_readiness
Create Date: 2026-11-29
"""
import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_global_saas_platform"
down_revision: str | None = "0007_production_readiness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _app_role() -> str:
    role = os.getenv("DB_APP_ROLE", "vla_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError("DB_APP_ROLE must be a simple lowercase identifier")
    return role


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.add_column("tenant_settings", sa.Column("custom_domain", sa.String(length=255), nullable=True))
    op.add_column("tenant_settings", sa.Column("widget_public_key", sa.String(length=64), nullable=True))
    op.add_column("tenant_settings", sa.Column("widget_allowed_origins", sa.Text(), nullable=True))
    op.add_column("tenant_settings", sa.Column("whatsapp_number", sa.String(length=32), nullable=True))
    op.add_column("tenant_settings", sa.Column("default_locale", sa.String(length=16), nullable=False,
                                               server_default=sa.text("'en-IN'")))
    op.add_column("tenant_settings", sa.Column("default_financing_structure", sa.String(length=32), nullable=False,
                                               server_default=sa.text("'standard_loan'")))
    op.add_column("tenant_settings", sa.Column("subscription_plan", sa.String(length=24), nullable=False,
                                               server_default=sa.text("'starter'")))
    op.add_column("tenant_settings", sa.Column("subscription_status", sa.String(length=24), nullable=False,
                                               server_default=sa.text("'TRIALING'")))
    op.add_column("tenant_settings", sa.Column("billing_provider", sa.String(length=32), nullable=True))
    op.add_column("tenant_settings", sa.Column("billing_customer_id", sa.String(length=128), nullable=True))
    op.add_column("tenant_settings", sa.Column("billing_subscription_id", sa.String(length=128), nullable=True))
    with op.batch_alter_table("tenant_settings") as batch:
        batch.create_unique_constraint("uq_tenant_settings_widget_key", ["widget_public_key"])

    op.create_table(
        "widget_leads",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("buyer_name", sa.Text(), nullable=False),
        sa.Column("buyer_email", sa.Text(), nullable=True),
        sa.Column("buyer_phone", sa.Text(), nullable=True),
        sa.Column("preferred_channel", sa.String(length=16), nullable=False),
        sa.Column("consent_version", sa.String(length=16), nullable=False),
        sa.Column("consent_sha256", sa.String(length=64), nullable=False),
        sa.Column("financing_structure", sa.String(length=32), nullable=False),
        sa.Column("prequal_outcome", sa.String(length=24), nullable=False),
        sa.Column("eligible_principal", sa.String(length=24), nullable=True),
        sa.Column("monthly_payment", sa.String(length=24), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("selected_vehicle_id", sa.String(length=64), nullable=True),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("deal_jacket_json", sa.Text(), nullable=True),
        sa.Column("whatsapp_token", sa.String(length=64), nullable=True),
        sa.Column("crm_sync_status", sa.String(length=20), nullable=False),
        sa.Column("crm_sync_reference", sa.String(length=128), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("whatsapp_token"),
    )
    op.create_index("ix_widget_leads_tenant_created", "widget_leads", ["tenant_id", "created_at"])

    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE widget_leads ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON widget_leads "
        "USING (tenant_id = current_setting('app.tenant_id', true)) "
        "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
    )
    role = _app_role()
    op.execute(f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
            GRANT SELECT, INSERT, UPDATE ON widget_leads TO {role};
          END IF;
        END $$;
    """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS tenant_isolation ON widget_leads")
    op.drop_index("ix_widget_leads_tenant_created", table_name="widget_leads")
    op.drop_table("widget_leads")
    with op.batch_alter_table("tenant_settings") as batch:
        batch.drop_constraint("uq_tenant_settings_widget_key", type_="unique")
        for col in (
            "billing_subscription_id",
            "billing_customer_id",
            "billing_provider",
            "subscription_status",
            "subscription_plan",
            "default_financing_structure",
            "default_locale",
            "whatsapp_number",
            "widget_allowed_origins",
            "widget_public_key",
            "custom_domain",
        ):
            batch.drop_column(col)
