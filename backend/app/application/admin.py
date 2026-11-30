"""Lender onboarding and administration.

Platform admins (the vendor's operations staff) provision and suspend lender tenants; they never see lender data.
Each lender's tenant admin then manages branding, statutory disclosures, its own staff SSO, staff users and roles,
and its own third-party integration credentials."""

import json
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.application import services as svc
from app.application.errors import AppError, conflict, forbidden, not_found, unprocessable
from app.application.security import STAFF_ROLES, Principal
from app.config import Settings
from app.domain.policy import PolicyDocument
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import (
    AuditEvent,
    Membership,
    PolicyVersion,
    Tenant,
    TenantIntegration,
    TenantSettings,
    User,
    UserIdentity,
    new_id,
    utcnow,
)
from app.integrations import CONFIG_KEYS, PROVIDERS

TENANT_ID = re.compile(r"^t-[a-z0-9][a-z0-9\-]{1,40}$")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
SETTINGS_FIELDS = ("brand_name", "logo_url", "primary_color", "support_email", "support_phone", "website_url",
                   "grievance_officer_name", "grievance_officer_email", "grievance_officer_phone", "cooling_off_days",
                   "regulatory_entity", "staff_oidc_issuer", "staff_oidc_audience", "staff_oidc_jwks_url",
                   "staff_oidc_token_use", "staff_oidc_required_scope", "custom_domain", "widget_public_key",
                   "widget_allowed_origins", "whatsapp_number", "default_locale", "default_financing_structure",
                   "subscription_plan", "subscription_status", "billing_provider")
POLICY_TEMPLATES = {
    "standard": "NW-AUTO-STD-2026.1.json",
    "prime": "SB-AUTO-PRIME-2026.1.json",
    "uk_pcp": "UK-AUTO-PCP-2026.1.json",
    "uae_murabaha": "UAE-AUTO-MUR-2026.1.json",
    "au_novated": "AU-AUTO-NOV-2026.1.json",
}


def _cross_tenant_audit(session: Session, tenant_id: str, actor: str, action: str, entity_type: str,
                        entity_id: str, details: dict[str, Any], cid: str | None) -> None:
    session.add(AuditEvent(tenant_id=tenant_id, actor_user_id=actor, action=action, entity_type=entity_type,
                           entity_id=entity_id, correlation_id=cid, details_json=json.dumps(details, sort_keys=True)))


def _https_or_none(value: str | None, field: str) -> str | None:
    if value and not value.startswith("https://"):
        raise unprocessable("INVALID_URL", f"{field} must be an https:// URL")
    return value or None


# ---------- platform: tenant provisioning ----------

def tenant_view(session: Session, t: Tenant) -> dict[str, Any]:
    staff = session.scalar(select(func.count(func.distinct(Membership.user_id))).where(
        Membership.tenant_id == t.id, Membership.role.in_(STAFF_ROLES))) or 0
    customers = session.scalar(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == t.id, Membership.role == "applicant")) or 0
    ts = session.get(TenantSettings, t.id)
    return {"id": t.id, "name": t.name, "status": t.status, "currency": t.currency, "jurisdiction": t.jurisdiction,
            "default_product": t.default_product, "created_at": svc._iso(t.created_at), "staff_users": staff,
            "customers": customers, "sso_configured": bool(ts and ts.staff_oidc_issuer)}


def list_tenants(session: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("platform:manage")
    return [tenant_view(session, t) for t in session.scalars(
        select(Tenant).where(Tenant.kind == "lender").order_by(Tenant.created_at))]


def _find_or_create_staff_user(session: Session, email: str, name: str) -> User:
    clean = email.strip().lower()
    if not EMAIL.match(clean):
        raise unprocessable("INVALID_EMAIL", "Enter a valid email address")
    user = session.scalar(select(User).where(func.lower(User.email) == clean))
    if user is not None:
        if session.scalar(select(Membership.id).where(Membership.user_id == user.id,
                                                      Membership.role == "applicant")) is not None:
            raise conflict("CUSTOMER_ACCOUNT", "This email belongs to a borrower account; use a work email")
        return user
    if len(name.strip()) < 2:
        raise unprocessable("NAME_REQUIRED", "Enter the person's full name")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "staff"
    user = User(id=f"u-{slug}-{new_id()[:6]}", email=clean, display_name=name.strip()[:200])
    session.add(user)
    session.flush()
    return user


def provision_tenant(session: Session, p: Principal, data: dict[str, Any], cid: str | None) -> dict[str, Any]:
    p.require("platform:manage")
    tenant_id = data.get("id") or "t-" + re.sub(r"[^a-z0-9]+", "-", data["name"].lower()).strip("-")[:30]
    if not TENANT_ID.match(tenant_id):
        raise unprocessable("INVALID_TENANT_ID", "Tenant id must look like t-lowercase-name")
    if session.get(Tenant, tenant_id) is not None:
        raise conflict("TENANT_EXISTS", f"Tenant {tenant_id} already exists")
    tenant = Tenant(id=tenant_id, name=data["name"].strip(), kind="lender", status="ACTIVE",
                    default_product=data.get("default_product") or "new-car-fixed",
                    currency=data.get("currency") or "INR", jurisdiction=data.get("jurisdiction") or "IN")
    session.add(tenant)
    session.flush()
    session.add(TenantSettings(tenant_id=tenant.id, brand_name=tenant.name, cooling_off_days=3,
                               widget_public_key=f"wk_{new_id()[:20]}",
                               default_locale=data.get("default_locale") or "en-US",
                               default_financing_structure=data.get("default_financing_structure") or "standard_loan",
                               regulatory_entity=data.get("regulatory_entity"), updated_by=p.user_id))
    admin = _find_or_create_staff_user(session, data["admin_email"], data["admin_name"])
    session.add(Membership(user_id=admin.id, tenant_id=tenant.id, role="tenant_admin"))
    if data.get("admin_oidc_issuer") and data.get("admin_oidc_subject"):
        session.add(UserIdentity(issuer=data["admin_oidc_issuer"].rstrip("/"), subject=data["admin_oidc_subject"],
                                 user_id=admin.id))
    session.flush()
    bind_tenant(session, tenant.id)  # rows below belong to the new lender (row-level security on PostgreSQL)
    template = data.get("policy_template")
    policy_id = None
    if template:
        from app.seed.seed import POLICY_DIR

        source = PolicyDocument.model_validate_json((POLICY_DIR / POLICY_TEMPLATES[template]).read_text("utf-8"))
        doc = PolicyDocument.model_validate({**source.model_dump(mode="json"), "lender_name": tenant.name,
                                             "synthetic": False, "version": "1.0",
                                             "policy_code": f"{tenant.id[2:].upper()[:20]}-AUTO"})
        body = svc.canonical_json(doc.model_dump(mode="json"))
        row = PolicyVersion(tenant_id=tenant.id, policy_code=doc.policy_code, version=doc.version,
                            product=doc.product, status="DRAFT", document_json=body, content_sha256=svc.sha256(body),
                            effective_from=doc.effective_from, effective_to=doc.effective_to, created_by=p.user_id)
        session.add(row)
        session.flush()
        policy_id = row.id
    _cross_tenant_audit(session, tenant.id, p.user_id, "tenant.provisioned", "tenant", tenant.id,
                        {"admin_user_id": admin.id, "policy_template": template}, cid)
    bind_tenant(session, p.tenant_id)
    svc.audit(session, p, "platform.tenant_provisioned", "tenant", tenant.id, {"name": tenant.name}, cid)
    return {**tenant_view(session, tenant), "admin_user_id": admin.id, "draft_policy_version_id": policy_id}


def set_tenant_status(session: Session, p: Principal, tenant_id: str, status: str, cid: str | None) -> dict[str, Any]:
    p.require("platform:manage")
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender":
        raise not_found("Tenant")
    tenant.status = status
    svc.audit(session, p, f"platform.tenant_{status.lower()}", "tenant", tenant.id, {}, cid)
    return tenant_view(session, tenant)


# ---------- tenant settings ----------

def settings_view(session: Session, tenant_id: str) -> dict[str, Any]:
    ts = session.get(TenantSettings, tenant_id)
    tenant = session.get(Tenant, tenant_id)
    view = {f: (getattr(ts, f) if ts else None) for f in SETTINGS_FIELDS}
    view["cooling_off_days"] = ts.cooling_off_days if ts else 3
    view["tenant_id"], view["tenant_name"] = tenant_id, tenant.name if tenant else tenant_id
    view["updated_at"] = svc._iso(ts.updated_at) if ts else None
    return view


def get_settings(session: Session, p: Principal) -> dict[str, Any]:
    p.require("tenant:manage")
    return settings_view(session, p.tenant_id)


def update_settings(session: Session, p: Principal, changes: dict[str, Any], cid: str | None,
                    oidc_registry: Any = None) -> dict[str, Any]:
    p.require("tenant:manage")
    unknown = set(changes) - set(SETTINGS_FIELDS)
    if unknown:
        raise unprocessable("UNKNOWN_FIELDS", f"Unknown settings: {', '.join(sorted(unknown))}")
    if changes.get("primary_color") and not HEX_COLOR.match(changes["primary_color"]):
        raise unprocessable("INVALID_COLOR", "primary_color must look like #2b3ab0")
    for f in ("logo_url", "website_url", "staff_oidc_issuer", "staff_oidc_jwks_url"):
        if f in changes:
            changes[f] = _https_or_none(changes[f], f)
    for f in ("support_email", "grievance_officer_email"):
        if changes.get(f) and not EMAIL.match(changes[f]):
            raise unprocessable("INVALID_EMAIL", f"{f} must be an email address")
    if "cooling_off_days" in changes and not 1 <= int(changes["cooling_off_days"]) <= 30:
        raise unprocessable("INVALID_COOLING_OFF", "cooling_off_days must be between 1 and 30")
    issuer = changes.get("staff_oidc_issuer")
    if issuer:
        clash = session.scalar(select(TenantSettings.tenant_id).where(
            TenantSettings.staff_oidc_issuer == issuer.rstrip("/"), TenantSettings.tenant_id != p.tenant_id))
        if clash:
            raise conflict("ISSUER_IN_USE", "This identity provider is already registered by another organisation")
        changes["staff_oidc_issuer"] = issuer.rstrip("/")
        if not (changes.get("staff_oidc_audience") or (session.get(TenantSettings, p.tenant_id) or
                                                        TenantSettings()).staff_oidc_audience):
            raise unprocessable("AUDIENCE_REQUIRED", "staff_oidc_audience (client id) is required with an issuer")
    ts = session.get(TenantSettings, p.tenant_id)
    if ts is None:
        ts = TenantSettings(tenant_id=p.tenant_id, cooling_off_days=3)
        session.add(ts)
    for key, value in changes.items():
        setattr(ts, key, value if value != "" else None)
    ts.updated_by, ts.updated_at = p.user_id, utcnow()
    session.flush()
    if oidc_registry is not None:
        oidc_registry.invalidate()
    svc.audit(session, p, "tenant.settings_updated", "tenant", p.tenant_id, {"fields": sorted(changes)}, cid)
    return settings_view(session, p.tenant_id)


# ---------- staff users ----------

def _staff_view(session: Session, user: User, tenant_id: str) -> dict[str, Any]:
    roles = sorted(session.scalars(select(Membership.role).where(Membership.user_id == user.id,
                                                                Membership.tenant_id == tenant_id)))
    identities = [{"issuer": i.issuer, "subject": i.subject} for i in
                  session.scalars(select(UserIdentity).where(UserIdentity.user_id == user.id))]
    return {"user_id": user.id, "email": user.email, "display_name": user.display_name, "roles": roles,
            "identities": identities}


def list_staff(session: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("tenant:manage")
    ids = sorted(set(session.scalars(select(Membership.user_id).where(Membership.tenant_id == p.tenant_id,
                                                                      Membership.role.in_(STAFF_ROLES)))))
    users = session.scalars(select(User).where(User.id.in_(ids)).order_by(User.display_name)) if ids else []
    return [_staff_view(session, u, p.tenant_id) for u in users]


def _validate_roles(roles: list[str]) -> set[str]:
    wanted = set(roles)
    if not wanted or not wanted <= STAFF_ROLES:
        raise unprocessable("INVALID_ROLES", f"roles must be a non-empty subset of {sorted(STAFF_ROLES)}")
    return wanted


def _admins_left(session: Session, tenant_id: str, excluding_user: str) -> int:
    return session.scalar(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == tenant_id, Membership.role == "tenant_admin",
        Membership.user_id != excluding_user)) or 0


def invite_staff(session: Session, p: Principal, email: str, name: str, roles: list[str],
                 cid: str | None) -> dict[str, Any]:
    p.require("tenant:manage")
    wanted = _validate_roles(roles)
    user = _find_or_create_staff_user(session, email, name)
    existing = set(session.scalars(select(Membership.role).where(Membership.user_id == user.id,
                                                                 Membership.tenant_id == p.tenant_id)))
    for role in wanted - existing:
        session.add(Membership(user_id=user.id, tenant_id=p.tenant_id, role=role))
    session.flush()
    svc.audit(session, p, "tenant.staff_invited", "user", user.id, {"roles": sorted(wanted)}, cid)
    return _staff_view(session, user, p.tenant_id)


def _staff_member(session: Session, p: Principal, user_id: str) -> User:
    user = session.get(User, user_id)
    is_staff = session.scalar(select(Membership.id).where(Membership.user_id == user_id,
                                                          Membership.tenant_id == p.tenant_id,
                                                          Membership.role.in_(STAFF_ROLES)))
    if user is None or is_staff is None:
        raise not_found("Staff user")
    return user


def set_staff_roles(session: Session, p: Principal, user_id: str, roles: list[str], cid: str | None) -> dict[str, Any]:
    p.require("tenant:manage")
    wanted = _validate_roles(roles)
    user = _staff_member(session, p, user_id)
    if "tenant_admin" not in wanted and not _admins_left(session, p.tenant_id, user_id):
        raise conflict("LAST_ADMIN", "At least one tenant administrator must remain")
    for m in list(session.scalars(select(Membership).where(Membership.user_id == user_id,
                                                           Membership.tenant_id == p.tenant_id,
                                                           Membership.role.in_(STAFF_ROLES)))):
        if m.role not in wanted:
            session.delete(m)
    current = set(session.scalars(select(Membership.role).where(Membership.user_id == user_id,
                                                                Membership.tenant_id == p.tenant_id)))
    for role in wanted - current:
        session.add(Membership(user_id=user_id, tenant_id=p.tenant_id, role=role))
    session.flush()
    svc.audit(session, p, "tenant.staff_roles_changed", "user", user_id, {"roles": sorted(wanted)}, cid)
    return _staff_view(session, user, p.tenant_id)


def remove_staff(session: Session, p: Principal, user_id: str, cid: str | None) -> None:
    p.require("tenant:manage")
    if user_id == p.user_id:
        raise conflict("SELF_REMOVAL", "You cannot remove your own access")
    _staff_member(session, p, user_id)
    if not _admins_left(session, p.tenant_id, user_id):
        raise conflict("LAST_ADMIN", "At least one tenant administrator must remain")
    for m in list(session.scalars(select(Membership).where(Membership.user_id == user_id,
                                                           Membership.tenant_id == p.tenant_id,
                                                           Membership.role.in_(STAFF_ROLES)))):
        session.delete(m)
    svc.audit(session, p, "tenant.staff_removed", "user", user_id, {}, cid)


def link_identity(session: Session, p: Principal, user_id: str, subject: str, cid: str | None) -> dict[str, Any]:
    """Links the lender's own IdP subject to a staff user. Only the lender's registered issuer may be linked here
    (platform-IdP links are made by the vendor with `python -m app.ops.identities`)."""
    p.require("tenant:manage")
    user = _staff_member(session, p, user_id)
    ts = session.get(TenantSettings, p.tenant_id)
    if ts is None or not ts.staff_oidc_issuer:
        raise conflict("SSO_NOT_CONFIGURED", "Configure your identity provider in settings first")
    other = session.scalar(select(Membership.tenant_id).where(Membership.user_id == user_id,
                                                              Membership.tenant_id != p.tenant_id))
    if other is not None:
        raise forbidden("This person also works for another organisation; ask the platform operator to link them")
    if session.scalar(select(UserIdentity.id).where(UserIdentity.issuer == ts.staff_oidc_issuer,
                                                    UserIdentity.subject == subject)):
        raise conflict("IDENTITY_IN_USE", "This sign-in is already linked to a user")
    session.add(UserIdentity(issuer=ts.staff_oidc_issuer, subject=subject, user_id=user_id))
    session.flush()
    svc.audit(session, p, "tenant.identity_linked", "user", user_id, {"issuer": ts.staff_oidc_issuer}, cid)
    return _staff_view(session, user, p.tenant_id)


# ---------- integration credentials ----------

def _integration_view(row: TenantIntegration | None, kind: str) -> dict[str, Any]:
    if row is None:
        return {"kind": kind, "configured": False, "providers": list(PROVIDERS[kind])}
    return {"kind": kind, "configured": True, "providers": list(PROVIDERS[kind]), "provider": row.provider,
            "mode": row.mode, "config": json.loads(row.config_json or "{}"), "has_secret": bool(row.secret),
            "enabled": row.enabled, "updated_by": row.updated_by, "updated_at": svc._iso(row.updated_at)}


def list_integrations(session: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("tenant:manage")
    rows = {r.kind: r for r in session.scalars(select(TenantIntegration).where(
        TenantIntegration.tenant_id == p.tenant_id))}
    return [_integration_view(rows.get(kind), kind) for kind in PROVIDERS]


def upsert_integration(session: Session, p: Principal, settings: Settings, kind: str, provider: str, mode: str,
                       config: dict[str, Any], secret: str | None, enabled: bool, cid: str | None) -> dict[str, Any]:
    p.require("tenant:manage")
    if kind not in PROVIDERS:
        raise not_found("Integration kind")
    if provider not in PROVIDERS[kind]:
        raise unprocessable("INVALID_PROVIDER", f"{kind} supports: {', '.join(PROVIDERS[kind])}")
    if mode not in ("sandbox", "live"):
        raise unprocessable("INVALID_MODE", "mode must be sandbox or live")
    if provider == "sandbox" and mode == "live":
        raise unprocessable("INVALID_MODE", "The sandbox provider cannot run in live mode")
    if settings.app_env == "production" and mode == "sandbox":
        raise conflict("SANDBOX_IN_PRODUCTION", "Sandbox providers return simulated data and are disabled in production")
    unknown = set(config) - set(CONFIG_KEYS[provider])
    if unknown:
        raise unprocessable("UNKNOWN_CONFIG", f"Unsupported settings for {provider}: {', '.join(sorted(unknown))}")
    if provider == "http":
        url = str(config.get("url") or "")
        if not url or (mode == "live" and not url.startswith("https://")):
            raise unprocessable("INVALID_URL", "http integrations need a url (https:// in live mode)")
    row = session.scalar(select(TenantIntegration).where(TenantIntegration.tenant_id == p.tenant_id,
                                                         TenantIntegration.kind == kind))
    if row is None:
        row = TenantIntegration(tenant_id=p.tenant_id, kind=kind, updated_by=p.user_id)
        session.add(row)
    row.provider, row.mode, row.config_json, row.enabled = provider, mode, json.dumps(config, sort_keys=True), enabled
    if secret is not None:
        row.secret = secret or None
    row.updated_by, row.updated_at = p.user_id, utcnow()
    session.flush()
    svc.audit(session, p, "tenant.integration_updated", "integration", kind,
              {"provider": provider, "mode": mode, "secret_changed": secret is not None}, cid)
    return _integration_view(row, kind)


def require_active_lender(session: Session, tenant_id: str) -> Tenant:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender":
        raise AppError(403, "NOT_A_LENDER", "This action is only available inside a lender organisation")
    return tenant
