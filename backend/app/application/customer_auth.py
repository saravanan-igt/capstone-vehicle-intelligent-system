"""Customer sign-in for the lender's borrowers: email one-time passcode -> opaque server-side session.

Staff never sign in this way (they use the lender's SSO). OTP codes and session tokens are stored only as hashes;
responses never reveal whether an email already has an account."""

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.application.errors import AppError, conflict, unprocessable
from app.application.security import STAFF_ROLES, Principal
from app.config import Settings
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import (
    AuditEvent,
    CustomerOtp,
    CustomerSession,
    Membership,
    Tenant,
    User,
    new_id,
    utcnow,
)
from app.integrations.notify import notify

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
SESSION_HEADER = "X-Customer-Session"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalise_email(email: str) -> str:
    clean = email.strip().lower()
    if not EMAIL.match(clean) or len(clean) > 320:
        raise unprocessable("INVALID_EMAIL", "Enter a valid email address")
    return clean


def _lender(session: Session, tenant_id: str) -> Tenant:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender" or tenant.status != "ACTIVE":
        raise unprocessable("UNKNOWN_LENDER", "This lender is not available")
    return tenant


def _audit(session: Session, tenant_id: str, actor: str, action: str, entity_id: str, cid: str | None,
           details: dict[str, Any] | None = None) -> None:
    import json

    session.add(AuditEvent(tenant_id=tenant_id, actor_user_id=actor, action=action, entity_type="customer",
                           entity_id=entity_id, correlation_id=cid,
                           details_json=json.dumps(details or {}, sort_keys=True)))


def request_otp(session: Session, settings: Settings, tenant_id: str, email: str, cid: str | None) -> dict[str, Any]:
    tenant = _lender(session, tenant_id)
    bind_tenant(session, tenant.id)
    clean = normalise_email(email)
    email_hash = _sha(f"{tenant.id}:{clean}")
    since = utcnow() - timedelta(hours=1)
    recent = session.scalar(select(func.count()).select_from(CustomerOtp).where(
        CustomerOtp.tenant_id == tenant.id, CustomerOtp.email_sha256 == email_hash,
        CustomerOtp.created_at >= since)) or 0
    if recent >= settings.otp_requests_per_hour:
        raise AppError(429, "OTP_RATE_LIMITED", "Too many codes requested; try again later")
    code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(16)
    otp = CustomerOtp(tenant_id=tenant.id, email_sha256=email_hash, code_sha256=_sha(salt + code), salt=salt,
                      attempts=0, expires_at=utcnow() + timedelta(seconds=settings.otp_ttl_seconds))
    session.add(otp)
    session.flush()
    notify(session, settings, tenant.id, f"otp:{otp.id}", "otp", clean,
           {"code": code, "minutes": max(1, settings.otp_ttl_seconds // 60)}, raise_on_failure=True)
    _audit(session, tenant.id, "anonymous", "customer.otp_requested", otp.id, cid)
    result: dict[str, Any] = {"challenge_id": otp.id, "expires_in_seconds": settings.otp_ttl_seconds}
    if settings.is_development:
        result["dev_code"] = code  # local demos only; never returned outside APP_ENV=development
    return result


def verify_otp(session: Session, settings: Settings, tenant_id: str, challenge_id: str, email: str, code: str,
               display_name: str | None, cid: str | None) -> dict[str, Any]:
    tenant = _lender(session, tenant_id)
    bind_tenant(session, tenant.id)
    clean = normalise_email(email)
    otp = session.scalar(select(CustomerOtp).where(CustomerOtp.tenant_id == tenant.id,
                                                   CustomerOtp.id == challenge_id,
                                                   CustomerOtp.email_sha256 == _sha(f"{tenant.id}:{clean}")))
    invalid = AppError(401, "OTP_INVALID", "The code is invalid or has expired; request a new one")
    if otp is None or otp.consumed_at is not None or _aware(otp.expires_at) < utcnow():
        raise invalid
    if otp.attempts >= settings.otp_max_attempts:
        raise AppError(429, "OTP_LOCKED", "Too many incorrect attempts; request a new code")
    if not hmac.compare_digest(otp.code_sha256, _sha(otp.salt + code.strip())):
        otp.attempts += 1
        session.commit()  # count the failed attempt even though the request fails
        raise invalid

    user = session.scalar(select(User).where(func.lower(User.email) == clean))
    if user is not None:
        staff = session.scalar(select(Membership.id).where(Membership.user_id == user.id,
                                                           Membership.role.in_(STAFF_ROLES | {"platform_admin"})))
        if staff is not None:
            raise conflict("STAFF_ACCOUNT", "Staff accounts must sign in with the lender's single sign-on")
    else:
        name = (display_name or "").strip()
        if len(name) < 2:
            raise unprocessable("NAME_REQUIRED", "Enter your full name to create your account")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "customer"
        user = User(id=f"u-{slug}-{new_id()[:8]}", email=clean, display_name=name[:200])
        session.add(user)
        session.flush()
    if session.scalar(select(Membership.id).where(Membership.user_id == user.id, Membership.tenant_id == tenant.id,
                                                  Membership.role == "applicant")) is None:
        session.add(Membership(user_id=user.id, tenant_id=tenant.id, role="applicant"))
        _audit(session, tenant.id, user.id, "customer.registered", user.id, cid)
    otp.consumed_at = utcnow()
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(minutes=settings.customer_session_ttl_minutes)
    session.add(CustomerSession(tenant_id=tenant.id, user_id=user.id, token_sha256=_sha(token), expires_at=expires))
    _audit(session, tenant.id, user.id, "customer.signed_in", user.id, cid)
    session.flush()
    return {"session_token": token, "expires_at": expires.isoformat(),
            "user": {"user_id": user.id, "display_name": user.display_name, "email": user.email},
            "tenant": {"id": tenant.id, "name": tenant.name}}


def resolve_session(session: Session, token: str) -> tuple[CustomerSession, User] | None:
    if not token or len(token) > 200:
        return None
    row = session.scalar(select(CustomerSession).where(CustomerSession.token_sha256 == _sha(token)))
    now = utcnow()
    if row is None or row.revoked_at is not None or _aware(row.expires_at) < now:
        return None
    user = session.get(User, row.user_id)
    if user is None:
        return None
    if row.last_seen_at is None or now - _aware(row.last_seen_at) > timedelta(minutes=1):
        row.last_seen_at = now
        session.commit()
    return row, user


def customer_principal(session: Session, token: str) -> Principal | None:
    resolved = resolve_session(session, token)
    if resolved is None:
        return None
    row, user = resolved
    tenant = session.get(Tenant, row.tenant_id)
    if tenant is None or tenant.status != "ACTIVE":
        return None
    bind_tenant(session, row.tenant_id)
    member = session.scalar(select(Membership.id).where(Membership.user_id == user.id,
                                                        Membership.tenant_id == row.tenant_id,
                                                        Membership.role == "applicant"))
    if member is None:
        return None
    return Principal(user_id=user.id, email=user.email, display_name=user.display_name, tenant_id=row.tenant_id,
                     roles=frozenset({"applicant"}), available_tenants=(row.tenant_id,),
                     auth_method="customer_session")


def logout(session: Session, token: str, cid: str | None) -> None:
    resolved = resolve_session(session, token)
    if resolved is None:
        return
    row, user = resolved
    row.revoked_at = utcnow()
    bind_tenant(session, row.tenant_id)
    _audit(session, row.tenant_id, user.id, "customer.signed_out", user.id, cid)


def revoke_all_sessions(session: Session, user_id: str) -> int:
    rows = list(session.scalars(select(CustomerSession).where(CustomerSession.user_id == user_id,
                                                              CustomerSession.revoked_at.is_(None))))
    for row in rows:
        row.revoked_at = utcnow()
    return len(rows)
