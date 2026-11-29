"""production readiness: lender onboarding, customer auth, consent, verification, contracts, model registry

Revision ID: 0007_production_readiness
Revises: 0006_interactive_workflow
Create Date: 2026-11-29
"""
import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_production_readiness"
down_revision: str | None = "0006_interactive_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("tenant_integrations", "customer_otps", "consents", "data_subject_requests", "verifications",
                 "notifications", "loan_contracts", "model_versions")
SHARED_TABLES = ("tenant_settings", "customer_sessions")


def _app_role() -> str:
    role = os.getenv("DB_APP_ROLE", "vla_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError("DB_APP_ROLE must be a simple lowercase identifier")
    return role


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    # Plain ADD COLUMN (constant default): a batch rebuild of `tenants` would break SQLite's foreign keys.
    op.add_column("tenants", sa.Column("status", sa.String(length=16), nullable=False,
                                       server_default=sa.text("'ACTIVE'")))

    op.create_table(
        "tenant_settings",
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("brand_name", sa.String(length=120), nullable=True),
        sa.Column("logo_url", sa.String(length=500), nullable=True),
        sa.Column("primary_color", sa.String(length=7), nullable=True),
        sa.Column("support_email", sa.String(length=320), nullable=True),
        sa.Column("support_phone", sa.String(length=32), nullable=True),
        sa.Column("website_url", sa.String(length=500), nullable=True),
        sa.Column("grievance_officer_name", sa.String(length=120), nullable=True),
        sa.Column("grievance_officer_email", sa.String(length=320), nullable=True),
        sa.Column("grievance_officer_phone", sa.String(length=32), nullable=True),
        sa.Column("cooling_off_days", sa.Integer(), nullable=False),
        sa.Column("regulatory_entity", sa.String(length=200), nullable=True),
        sa.Column("staff_oidc_issuer", sa.String(length=300), nullable=True),
        sa.Column("staff_oidc_audience", sa.String(length=200), nullable=True),
        sa.Column("staff_oidc_jwks_url", sa.String(length=500), nullable=True),
        sa.Column("staff_oidc_token_use", sa.String(length=20), nullable=True),
        sa.Column("staff_oidc_required_scope", sa.String(length=100), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id"),
        sa.UniqueConstraint("staff_oidc_issuer"),
    )
    op.create_table(
        "tenant_integrations",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "kind"),
    )
    op.create_table(
        "customer_otps",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("email_sha256", sa.String(length=64), nullable=False),
        sa.Column("code_sha256", sa.String(length=64), nullable=False),
        sa.Column("salt", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        _ts("expires_at"),
        _ts("consumed_at", True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_customer_otps_lookup", "customer_otps", ["tenant_id", "email_sha256", "created_at"])
    op.create_table(
        "customer_sessions",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        _ts("created_at"),
        _ts("expires_at"),
        _ts("revoked_at", True),
        _ts("last_seen_at", True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index("ix_customer_sessions_user_id", "customer_sessions", ["user_id"])
    op.create_table(
        "consents",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.String(length=32), nullable=True),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("text_version", sa.String(length=16), nullable=False),
        sa.Column("text_sha256", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        _ts("created_at"),
        _ts("withdrawn_at", True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_consents_tenant_user", "consents", ["tenant_id", "user_id", "purpose", "created_at"])
    op.create_table(
        "data_subject_requests",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_by", sa.String(length=64), nullable=True),
        _ts("created_at"),
        _ts("resolved_at", True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dsr_tenant_status", "data_subject_requests", ["tenant_id", "status", "created_at"])
    op.create_table(
        "verifications",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reference", sa.String(length=128), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("consent_id", sa.String(length=32), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_verifications_tenant_app", "verifications",
                    ["tenant_id", "application_id", "kind", "created_at"])
    op.create_table(
        "notifications",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("template", sa.String(length=48), nullable=False),
        sa.Column("recipient", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notifications_tenant_created", "notifications", ["tenant_id", "created_at"])
    op.create_table(
        "loan_contracts",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.String(length=32), nullable=False),
        sa.Column("decision_id", sa.String(length=32), nullable=False),
        sa.Column("kfs_json", sa.Text(), nullable=False),
        sa.Column("agreement_sha256", sa.String(length=64), nullable=False),
        sa.Column("agreement_key", sa.String(length=200), nullable=False),
        sa.Column("esign_status", sa.String(length=16), nullable=False),
        sa.Column("esign_provider", sa.String(length=32), nullable=True),
        sa.Column("esign_ref", sa.String(length=128), nullable=True),
        sa.Column("esign_url", sa.String(length=500), nullable=True),
        _ts("signed_at", True),
        sa.Column("mandate_status", sa.String(length=16), nullable=False),
        sa.Column("mandate_provider", sa.String(length=32), nullable=True),
        sa.Column("mandate_ref", sa.String(length=128), nullable=True),
        sa.Column("mandate_url", sa.String(length=500), nullable=True),
        _ts("mandate_at", True),
        sa.Column("disbursement_status", sa.String(length=16), nullable=False),
        sa.Column("disbursement_ref", sa.String(length=128), nullable=True),
        _ts("disbursed_at", True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "application_id"),
    )
    op.create_table(
        "model_versions",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("dataset_key", sa.String(length=200), nullable=False),
        sa.Column("artifact_key", sa.String(length=200), nullable=True),
        sa.Column("artifact_sha256", sa.String(length=64), nullable=True),
        sa.Column("card_json", sa.Text(), nullable=True),
        sa.Column("report_json", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        _ts("created_at"),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        _ts("reviewed_at", True),
        sa.Column("review_note", sa.Text(), nullable=True),
        _ts("activated_at", True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "version"),
    )
    op.create_index("ix_model_versions_tenant_status", "model_versions", ["tenant_id", "status"])

    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} "
                   "USING (tenant_id = current_setting('app.tenant_id', true)) "
                   "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))")
    role = _app_role()
    op.execute(f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
            GRANT SELECT, INSERT, UPDATE ON {", ".join(TENANT_TABLES + SHARED_TABLES)} TO {role};
            -- Platform provisioning and staff management by authorised API users.
            GRANT INSERT, UPDATE ON tenants TO {role};
            GRANT DELETE ON memberships TO {role};
            GRANT INSERT ON user_identities TO {role};
            -- Data-subject requests, verifications and consents are append-only apart from status fields;
            -- erasure and retention purges run as the owner role (python -m app.ops.retention).
          END IF;
        END $$;
    """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.drop_index("ix_model_versions_tenant_status", table_name="model_versions")
    op.drop_table("model_versions")
    op.drop_table("loan_contracts")
    op.drop_index("ix_notifications_tenant_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_verifications_tenant_app", table_name="verifications")
    op.drop_table("verifications")
    op.drop_index("ix_dsr_tenant_status", table_name="data_subject_requests")
    op.drop_table("data_subject_requests")
    op.drop_index("ix_consents_tenant_user", table_name="consents")
    op.drop_table("consents")
    op.drop_index("ix_customer_sessions_user_id", table_name="customer_sessions")
    op.drop_table("customer_sessions")
    op.drop_index("ix_customer_otps_lookup", table_name="customer_otps")
    op.drop_table("customer_otps")
    op.drop_table("tenant_integrations")
    op.drop_table("tenant_settings")
    with op.batch_alter_table("tenants") as batch:
        batch.drop_column("status")
