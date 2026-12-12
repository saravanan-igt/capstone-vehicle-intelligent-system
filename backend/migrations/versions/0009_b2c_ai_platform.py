"""b2c ai platform: b2c_customers, b2c_subscription_events, and vector_embeddings (pgvector)

Revision ID: 0009_b2c_ai_platform
Revises: 0008_global_saas_platform
Create Date: 2026-12-05
"""
import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_b2c_ai_platform"
down_revision: str | None = "0008_global_saas_platform"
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
    op.create_table(
        "b2c_customers",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("country_code", sa.String(length=8), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("subscription_tier", sa.String(length=16), nullable=False),
        sa.Column("subscription_status", sa.String(length=24), nullable=False),
        sa.Column("billing_provider", sa.String(length=24), nullable=True),
        sa.Column("billing_customer_id", sa.String(length=128), nullable=True),
        sa.Column("billing_subscription_id", sa.String(length=128), nullable=True),
        sa.Column("monthly_ai_runs_used", sa.Integer(), nullable=False),
        sa.Column("monthly_ai_runs_limit", sa.Integer(), nullable=False),
        _ts("current_period_end", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_b2c_customers_tenant_id", "b2c_customers", ["tenant_id"])
    op.create_index("ix_b2c_customers_email", "b2c_customers", ["email"], unique=True)

    op.create_table(
        "b2c_subscription_events",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("customer_id", sa.String(length=32), sa.ForeignKey("b2c_customers.id"), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("tier", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_b2c_subscription_events_customer_id", "b2c_subscription_events", ["customer_id"])

    op.create_table(
        "vector_embeddings",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding_json", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_vector_embeddings_tenant_id", "vector_embeddings", ["tenant_id"])
    op.create_index("ix_vector_embeddings_kind", "vector_embeddings", ["kind"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        role = _app_role()
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON b2c_customers, b2c_subscription_events, vector_embeddings TO {role}")
        op.execute("ALTER TABLE vector_embeddings ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE vector_embeddings FORCE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY tenant_isolation_vector_embeddings ON vector_embeddings "
            "USING (tenant_id = current_setting('app.tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
        )


def downgrade() -> None:
    op.drop_table("vector_embeddings")
    op.drop_table("b2c_subscription_events")
    op.drop_table("b2c_customers")
