import hmac
from collections.abc import Iterator

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.customer_auth import SESSION_HEADER, customer_principal
from app.application.errors import AppError, forbidden
from app.application.security import Principal
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import Membership, Tenant, User, UserIdentity
from app.infrastructure.oidc import TokenInvalid

_dev_user_header = APIKeyHeader(name="X-Dev-User", auto_error=False, description="Demo user id in AUTH_MODE=dev (e.g. u-alice)")
_dev_secret_header = APIKeyHeader(name="X-Dev-Secret", auto_error=False, description="Shared secret in AUTH_MODE=dev")
_tenant_header = APIKeyHeader(name="X-Tenant-Id", auto_error=False, description="Optional tenant id override")
_customer_header = APIKeyHeader(name=SESSION_HEADER, auto_error=False,
                                description="Customer session token from POST /v1/customer-auth/verify")
_bearer_scheme = HTTPBearer(auto_error=False, description="OIDC Bearer token in AUTH_MODE=oidc")


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.rollback()  # no-op after an explicit commit; discards partial work on errors
        session.close()


def correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)


def require_dev_bff(
    request: Request,
    _s: str | None = Depends(_dev_secret_header),
) -> None:
    settings = request.app.state.settings
    if settings.auth_mode != "dev" or not settings.is_development:
        raise AppError(404, "NOT_FOUND", "The demo customer directory is only available in local development")
    secret = request.headers.get("X-Dev-Secret", "")
    if not hmac.compare_digest(secret.encode(), request.app.state.settings.dev_shared_secret.encode()):
        raise AppError(401, "UNAUTHENTICATED", "Missing or invalid BFF credentials")


def _dev_user(request: Request, session: Session) -> User:
    secret = request.headers.get("X-Dev-Secret", "")
    if not hmac.compare_digest(secret.encode(), request.app.state.settings.dev_shared_secret.encode()):
        raise AppError(401, "UNAUTHENTICATED", "Missing or invalid BFF credentials")
    user_id = request.headers.get("X-Dev-User", "")
    user = session.get(User, user_id) if user_id else None
    if user is None:
        raise AppError(401, "UNAUTHENTICATED", "Unknown user")
    return user


def _oidc_user(request: Request, session: Session) -> tuple[User, str | None]:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise AppError(401, "UNAUTHENTICATED", "Bearer token required")
    try:
        verified = request.app.state.oidc_registry.verify(header[7:].strip(), session)
    except TokenInvalid as exc:
        raise AppError(401, "INVALID_TOKEN", "Access token is invalid or expired") from exc
    identity = session.scalar(select(UserIdentity).where(UserIdentity.issuer == verified.issuer,
                                                         UserIdentity.subject == verified.claims["sub"]))
    user = session.get(User, identity.user_id) if identity else None
    if user is None:
        raise forbidden("This sign-in is not linked to a user account; ask an administrator")
    return user, verified.tenant_id


def _resolve_principal(request: Request, session: Session, user: User,
                       confined_to: str | None = None) -> Principal:
    memberships = list(session.scalars(select(Membership).where(Membership.user_id == user.id)))
    if confined_to is not None:  # a lender's own IdP can only ever grant access to that lender
        memberships = [m for m in memberships if m.tenant_id == confined_to]
    tenants = tuple(sorted({m.tenant_id for m in memberships}))
    if not tenants:
        raise forbidden("User has no tenant membership")
    requested = request.headers.get("X-Tenant-Id")
    if requested and requested not in tenants:
        raise forbidden("Not a member of the requested tenant")
    tenant_id = requested or tenants[0]
    tenant = session.get(Tenant, tenant_id)
    if tenant is not None and tenant.status != "ACTIVE":
        raise AppError(403, "TENANT_SUSPENDED", "This organisation's access is suspended; contact your provider")
    bind_tenant(session, tenant_id)
    roles = frozenset(m.role for m in memberships if m.tenant_id == tenant_id)
    return Principal(user_id=user.id, email=user.email, display_name=user.display_name, tenant_id=tenant_id,
                     roles=roles, available_tenants=tenants)


def _customer(request: Request, session: Session) -> Principal | None:
    token = request.headers.get(SESSION_HEADER)
    if not token:
        return None
    principal = customer_principal(session, token)
    if principal is None:
        raise AppError(401, "SESSION_EXPIRED", "Your session has expired; sign in again")
    return principal


def get_principal(
    request: Request,
    session: Session = Depends(get_session),
    _u: str | None = Depends(_dev_user_header),
    _s: str | None = Depends(_dev_secret_header),
    _t: str | None = Depends(_tenant_header),
    _b: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    _c: str | None = Depends(_customer_header),
) -> Principal:
    customer = _customer(request, session)
    if customer is not None:
        return customer
    mode = request.app.state.settings.auth_mode
    confined: str | None = None
    if mode == "dev" and not request.app.state.settings.is_production:
        user = _dev_user(request, session)
    elif mode == "oidc" and getattr(request.app.state, "oidc_registry", None) is not None:
        user, confined = _oidc_user(request, session)
    else:
        raise AppError(401, "UNAUTHENTICATED", "Authentication is not configured")
    return _resolve_principal(request, session, user, confined)


def get_brief_principal(
    request: Request,
    session: Session = Depends(get_session),
    _u: str | None = Depends(_dev_user_header),
    _s: str | None = Depends(_dev_secret_header),
    _t: str | None = Depends(_tenant_header),
    _b: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    _c: str | None = Depends(_customer_header),
) -> Principal:
    """For the capstone brief endpoints: in demo/development mode only, defaults to demo applicant `u-alice`
    when no credentials are sent. Strictly disabled in production."""
    settings = request.app.state.settings
    anonymous = not any(request.headers.get(h) for h in ("X-Dev-User", "X-Dev-Secret", SESSION_HEADER,
                                                          "Authorization"))
    if not settings.is_production and settings.auth_mode == "dev" and settings.is_demo and anonymous:
        user = session.get(User, "u-alice")
        if user is None:
            raise AppError(401, "UNAUTHENTICATED", "Default demo user not found")
        return _resolve_principal(request, session, user)
    return get_principal(request, session)
