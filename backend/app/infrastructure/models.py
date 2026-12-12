"""SQLAlchemy persistence models. Money is stored as decimal strings (SQLite has no exact NUMERIC);
the PostgreSQL migration path maps these to NUMERIC(14,2) - see docs/ARCHITECTURE.md."""

from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.infrastructure.crypto import EncryptedText


def new_id() -> str:
    return uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="lender")  # lender | platform
    default_product: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3))
    jurisdiction: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TenantSettings(Base):
    """Lender-managed configuration: branding, statutory disclosures and the lender's own staff SSO.
    Shared (not row-level secured) because branding and SSO issuers are needed before a user is authenticated."""

    __tablename__ = "tenant_settings"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    brand_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    primary_color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    support_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    support_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    grievance_officer_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    grievance_officer_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    grievance_officer_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cooling_off_days: Mapped[int] = mapped_column(Integer, default=3)
    regulatory_entity: Mapped[str | None] = mapped_column(String(200), nullable=True)
    staff_oidc_issuer: Mapped[str | None] = mapped_column(String(300), nullable=True, unique=True)
    staff_oidc_audience: Mapped[str | None] = mapped_column(String(200), nullable=True)
    staff_oidc_jwks_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    staff_oidc_token_use: Mapped[str | None] = mapped_column(String(20), nullable=True)
    staff_oidc_required_scope: Mapped[str | None] = mapped_column(String(100), nullable=True)
    custom_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    widget_public_key: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    widget_allowed_origins: Mapped[str | None] = mapped_column(Text, nullable=True)
    whatsapp_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    default_locale: Mapped[str] = mapped_column(String(16), default="en-IN", server_default=text("'en-IN'"))
    default_financing_structure: Mapped[str] = mapped_column(
        String(32), default="standard_loan", server_default=text("'standard_loan'")
    )
    subscription_plan: Mapped[str] = mapped_column(String(24), default="starter", server_default=text("'starter'"))
    subscription_status: Mapped[str] = mapped_column(String(24), default="TRIALING", server_default=text("'TRIALING'"))
    billing_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    billing_customer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    billing_subscription_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TenantIntegration(Base):
    """A lender's own credentials for a third-party provider. Secrets are encrypted and never returned by the API."""

    __tablename__ = "tenant_integrations"
    __table_args__ = (UniqueConstraint("tenant_id", "kind"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    kind: Mapped[str] = mapped_column(String(32))  # bureau | kyc | income | esign | enach | email | sms | malware_scan
    provider: Mapped[str] = mapped_column(String(32))  # sandbox | http | smtp | clamav
    mode: Mapped[str] = mapped_column(String(16), default="sandbox")  # sandbox | live
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    secret: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "tenant_id", "role"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32))


class UserIdentity(Base):
    """Links an external IdP subject (issuer + sub) to a local user; authorization still comes from memberships."""

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    issuer: Mapped[str] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxEvent(Base):
    """Transactional outbox: written in the same transaction as the business change, relayed to BullMQ."""

    __tablename__ = "outbox_events"
    __table_args__ = (Index("ix_outbox_unpublished", "published_at", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    topic: Mapped[str] = mapped_column(String(64))
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class PolicyVersion(Base):
    __tablename__ = "policy_versions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "policy_code", "version"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_policy_versions_tenant_status", "tenant_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    policy_code: Mapped[str] = mapped_column(String(40))
    version: Mapped[str] = mapped_column(String(20))
    product: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))  # DRAFT | PUBLISHED | RETIRED
    document_json: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index("ix_applications_tenant_created", "tenant_id", "created_at", "id"),
        Index("ix_applications_tenant_applicant", "tenant_id", "applicant_user_id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    applicant_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    # Workflow: DRAFT | INCOMPLETE | PROCESSING | NEEDS_REVIEW | COMPLETED | FAILED
    status: Mapped[str] = mapped_column(String(16), default="DRAFT")
    input_json: Mapped[str] = mapped_column(EncryptedText)
    selected_vehicle_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Officer review workflow: SUBMITTED | MANUAL_REVIEW_REQUESTED | DOCS_REQUESTED | OFFICER_APPROVED | OFFICER_REJECTED
    review_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    customer_note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    officer_notes: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApplicationDocument(Base):
    __tablename__ = "application_documents"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        Index("ix_application_documents_tenant_app", "tenant_id", "application_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str] = mapped_column(String(32))
    doc_type: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(120))
    mime_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    reviewer_note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        ForeignKeyConstraint(["tenant_id", "policy_version_id"], ["policy_versions.tenant_id", "policy_versions.id"]),
        UniqueConstraint("tenant_id", "idempotency_key"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_decisions_tenant_application", "tenant_id", "application_id", "evaluated_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str] = mapped_column(String(32))
    policy_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    eligible_principal: Mapped[str | None] = mapped_column(String(24), nullable=True)
    snapshot_json: Mapped[str] = mapped_column(EncryptedText)
    result_sha256: Mapped[str] = mapped_column(String(64))
    engine_version: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    evaluated_by: Mapped[str] = mapped_column(String(64))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Explanation(Base):
    __tablename__ = "explanations"
    __table_args__ = (ForeignKeyConstraint(["tenant_id", "decision_id"], ["decisions.tenant_id", "decisions.id"]),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    decision_id: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(16))  # gemini | template
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_json: Mapped[str] = mapped_column(Text)
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sources_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # retrieved policy chunks
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Vehicle(Base):
    """Shared catalogue (not tenant-owned). Tenant-specific offers are a later extension."""

    __tablename__ = "vehicles"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    make: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(80))
    variant: Mapped[str] = mapped_column(String(80))
    body_type: Mapped[str] = mapped_column(String(20), index=True)
    fuel_type: Mapped[str] = mapped_column(String(20), index=True)
    category: Mapped[str] = mapped_column(String(20))
    transmission: Mapped[str] = mapped_column(String(20))
    seating: Mapped[int] = mapped_column(Integer)
    specs_json: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(200))
    source_ref: Mapped[str] = mapped_column(String(200))


class VehiclePrice(Base):
    __tablename__ = "vehicle_prices"
    __table_args__ = (UniqueConstraint("vehicle_id", "region", "price_date"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    vehicle_id: Mapped[str] = mapped_column(ForeignKey("vehicles.id", ondelete="CASCADE"), index=True)
    region: Mapped[str] = mapped_column(String(8))
    currency: Mapped[str] = mapped_column(String(3))
    ex_showroom: Mapped[str] = mapped_column(String(24))
    registration: Mapped[str | None] = mapped_column(String(24), nullable=True)
    insurance: Mapped[str | None] = mapped_column(String(24), nullable=True)
    other_charges: Mapped[str | None] = mapped_column(String(24), nullable=True)
    price_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(200))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_tenant_created", "tenant_id", "created_at", "id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    actor_user_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PolicySourceDocument(Base):
    __tablename__ = "policy_source_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sha256"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_policy_source_documents_tenant_created", "tenant_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    filename: Mapped[str] = mapped_column(String(120))
    mime_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(160))
    # UPLOADED | PROCESSING | TEXT_FAILED | TEXT_EXTRACTED | EXTRACTION_FAILED | DRAFT_EXTRACTED | DRAFT_CREATED
    status: Mapped[str] = mapped_column(String(24))
    text_version: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ocr_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_problems_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Outbox/job id the document is waiting for; a delivery with any other id is a duplicate and is skipped.
    pending_job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PolicyDocumentPage(Base):
    __tablename__ = "policy_document_pages"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"],
                             ["policy_source_documents.tenant_id", "policy_source_documents.id"]),
        UniqueConstraint("document_id", "text_version", "page"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[str] = mapped_column(String(32))
    text_version: Mapped[int] = mapped_column(Integer)
    page: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class PolicyChunk(Base):
    __tablename__ = "policy_chunks"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"],
                             ["policy_source_documents.tenant_id", "policy_source_documents.id"]),
        UniqueConstraint("document_id", "text_version", "page", "seq"),
        Index("ix_policy_chunks_tenant_document", "tenant_id", "document_id", "text_version"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[str] = mapped_column(String(32))
    text_version: Mapped[int] = mapped_column(Integer)
    page: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(32), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))


class CustomerOtp(Base):
    """One-time passcode challenge. Only salted hashes of the email and code are stored."""

    __tablename__ = "customer_otps"
    __table_args__ = (Index("ix_customer_otps_lookup", "tenant_id", "email_sha256", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    email_sha256: Mapped[str] = mapped_column(String(64))
    code_sha256: Mapped[str] = mapped_column(String(64))
    salt: Mapped[str] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CustomerSession(Base):
    """Opaque customer session; only the SHA-256 of the bearer token is stored. Looked up before a tenant is known,
    so it is a shared table (not row-level secured); the token itself is the credential."""

    __tablename__ = "customer_sessions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Consent(Base):
    """Consent ledger (DPDP Act / RBI digital lending): what the customer agreed to, which text version, and when."""

    __tablename__ = "consents"
    __table_args__ = (Index("ix_consents_tenant_user", "tenant_id", "user_id", "purpose", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    purpose: Mapped[str] = mapped_column(String(32))
    text_version: Mapped[str] = mapped_column(String(16))
    text_sha256: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataSubjectRequest(Base):
    __tablename__ = "data_subject_requests"
    __table_args__ = (Index("ix_dsr_tenant_status", "tenant_id", "status", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # ERASURE | ACCESS
    # RECEIVED | APPROVED | COMPLETED | RETAINED_LEGAL_OBLIGATION | REJECTED
    status: Mapped[str] = mapped_column(String(32), default="RECEIVED")
    reason: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Verification(Base):
    """Result of an external check (credit bureau, KYC, income). Raw provider payloads are encrypted."""

    __tablename__ = "verifications"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        Index("ix_verifications_tenant_app", "tenant_id", "application_id", "kind", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))  # BUREAU | KYC | INCOME
    provider: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))  # VERIFIED | MISMATCH | FAILED
    reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_json: Mapped[str] = mapped_column(EncryptedText)
    consent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_tenant_created", "tenant_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(16))
    template: Mapped[str] = mapped_column(String(48))
    recipient: Mapped[str] = mapped_column(EncryptedText)
    status: Mapped[str] = mapped_column(String(16))  # SENT | FAILED | SKIPPED
    provider: Mapped[str] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoanContract(Base):
    """Post-sanction lifecycle: KFS, loan agreement, e-sign, e-NACH mandate and disbursement status."""

    __tablename__ = "loan_contracts"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "application_id"], ["applications.tenant_id", "applications.id"]),
        UniqueConstraint("tenant_id", "application_id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str] = mapped_column(String(32))
    decision_id: Mapped[str] = mapped_column(String(32))
    kfs_json: Mapped[str] = mapped_column(EncryptedText)
    agreement_sha256: Mapped[str] = mapped_column(String(64))
    agreement_key: Mapped[str] = mapped_column(String(200))
    # NOT_STARTED | PENDING | SIGNED | FAILED
    esign_status: Mapped[str] = mapped_column(String(16), default="NOT_STARTED")
    esign_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    esign_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    esign_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # NOT_STARTED | PENDING | ACTIVE | FAILED
    mandate_status: Mapped[str] = mapped_column(String(16), default="NOT_STARTED")
    mandate_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mandate_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mandate_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mandate_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # NOT_READY | READY | DISBURSED | CANCELLED
    disbursement_status: Mapped[str] = mapped_column(String(16), default="NOT_READY")
    disbursement_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disbursed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelVersion(Base):
    """A lender's own credit-risk model. Maker-checker: the trainer cannot approve; only one ACTIVE per tenant."""

    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "version"),
        Index("ix_model_versions_tenant_status", "tenant_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(32))
    # TRAINING | FAILED | PENDING_APPROVAL | APPROVED | REJECTED | ACTIVE | RETIRED
    status: Mapped[str] = mapped_column(String(20))
    dataset_sha256: Mapped[str] = mapped_column(String(64))
    dataset_key: Mapped[str] = mapped_column(String(200))
    artifact_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    card_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WidgetLead(Base):
    """Pre-qualified buyer lead captured from the embeddable dealer/broker widget, with Zero-PII Deal Jacket,
    WhatsApp continuation token, and CRM webhook delivery tracking."""

    __tablename__ = "widget_leads"
    __table_args__ = (
        Index("ix_widget_leads_tenant_created", "tenant_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    source: Mapped[str] = mapped_column(String(32), default="widget")  # widget | whatsapp | quote_check
    status: Mapped[str] = mapped_column(String(24), default="NEW")  # NEW | CONTACTED | QUALIFIED | CONVERTED
    buyer_name: Mapped[str] = mapped_column(EncryptedText)
    buyer_email: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    buyer_phone: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    preferred_channel: Mapped[str] = mapped_column(String(16), default="email")  # email | whatsapp
    consent_version: Mapped[str] = mapped_column(String(16))
    consent_sha256: Mapped[str] = mapped_column(String(64))
    financing_structure: Mapped[str] = mapped_column(String(32), default="standard_loan")
    prequal_outcome: Mapped[str] = mapped_column(String(24))
    eligible_principal: Mapped[str | None] = mapped_column(String(24), nullable=True)
    monthly_payment: Mapped[str | None] = mapped_column(String(24), nullable=True)
    currency: Mapped[str] = mapped_column(String(3))
    selected_vehicle_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary_json: Mapped[str] = mapped_column(EncryptedText)
    deal_jacket_json: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    whatsapp_token: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    crm_sync_status: Mapped[str] = mapped_column(String(20), default="NOT_CONFIGURED")
    crm_sync_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class B2CCustomer(Base):
    """Direct B2C registered consumer account with subscription tier and AI usage metering."""
    __tablename__ = "b2c_customers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True, default="t-demo")
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    country_code: Mapped[str] = mapped_column(String(8), nullable=False, default="US")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    subscription_tier: Mapped[str] = mapped_column(String(16), nullable=False, default="FREE")
    subscription_status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    billing_provider: Mapped[str | None] = mapped_column(String(24), nullable=True)
    billing_customer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    billing_subscription_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    monthly_ai_runs_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    monthly_ai_runs_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class B2CSubscriptionEvent(Base):
    """Idempotent billing webhook ledger for B2C subscriptions (Stripe / Paddle / Lemon Squeezy)."""
    __tablename__ = "b2c_subscription_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("b2c_customers.id"), index=True)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    tier: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VectorEmbedding(Base):
    """Tenant-scoped vector embeddings table for PostgreSQL pgvector / relational vector search."""
    __tablename__ = "vector_embeddings"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_json: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
