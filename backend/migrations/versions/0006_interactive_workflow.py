"""interactive customer-lender workflow, KYC documents, and runtime grants

Revision ID: 0006_interactive_workflow
Revises: 0005_explanation_sources
Create Date: 2026-11-28
"""
import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_interactive_workflow"
down_revision: str | None = "0005_explanation_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _app_role() -> str:
    role = os.getenv("DB_APP_ROLE", "vla_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError("DB_APP_ROLE must be a simple lowercase identifier")
    return role


def upgrade() -> None:
    with op.batch_alter_table("applications") as batch:
        batch.add_column(sa.Column("selected_vehicle_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("review_status", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("customer_note", sa.Text(), nullable=True))
        batch.add_column(sa.Column("officer_notes", sa.Text(), nullable=True))
        batch.add_column(sa.Column("reviewed_by", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "application_documents",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.String(length=32), nullable=False),
        sa.Column("doc_type", sa.String(length=32), nullable=False),
        sa.Column("filename", sa.String(length=120), nullable=False),
        sa.Column("mime_type", sa.String(length=40), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("uploaded_by", sa.String(length=64), nullable=False),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_application_documents_tenant_app",
        "application_documents",
        ["tenant_id", "application_id", "created_at"],
        unique=False,
    )

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE application_documents ENABLE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY tenant_isolation ON application_documents "
            "USING (tenant_id = current_setting('app.tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
        )
        role = _app_role()
        op.execute(f"""
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                GRANT SELECT, INSERT, UPDATE ON application_documents TO {role};
                GRANT INSERT ON users, memberships TO {role};
                GRANT INSERT, UPDATE ON vehicles, vehicle_prices TO {role};
              END IF;
            END $$;
        """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        role = _app_role()
        op.execute(f"""
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                REVOKE INSERT ON users, memberships FROM {role};
                REVOKE INSERT, UPDATE ON vehicles, vehicle_prices FROM {role};
              END IF;
            END $$;
        """)
        op.execute("DROP POLICY IF EXISTS tenant_isolation ON application_documents")
        op.execute("ALTER TABLE application_documents DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_application_documents_tenant_app", table_name="application_documents")
    op.drop_table("application_documents")
    with op.batch_alter_table("applications") as batch:
        batch.drop_column("reviewed_at")
        batch.drop_column("reviewed_by")
        batch.drop_column("officer_notes")
        batch.drop_column("customer_note")
        batch.drop_column("review_status")
        batch.drop_column("selected_vehicle_id")
