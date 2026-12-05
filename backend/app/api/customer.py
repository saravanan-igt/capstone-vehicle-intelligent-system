"""Customer-facing and compliance endpoints: OTP sign-in, lender branding, consent ledger, Key Fact Statement,
data-subject rights (access export, erasure requests) and the lender's privacy queue."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_principal, get_session
from app.application import compliance
from app.application import customer_auth as auth
from app.application.errors import AppError, not_found
from app.application.security import Principal
from app.infrastructure.models import Tenant, TenantSettings
from app.infrastructure.observability import RATE_LIMITED

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
CidDep = Annotated[str | None, Depends(correlation_id)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def auth_rate_limit(request: Request) -> None:
    state = request.app.state
    allowed, retry = state.rate_limiter.hit("auth", client_ip(request), state.settings.auth_rate_limit_per_minute)
    if not allowed:
        RATE_LIMITED.labels("auth").inc()
        raise AppError(429, "RATE_LIMITED", f"Too many attempts; retry in {retry} seconds", {"retry_after": retry})


AuthLimit = Annotated[None, Depends(auth_rate_limit)]


class OtpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=2, max_length=64)
    email: str = Field(min_length=5, max_length=320)


class OtpVerify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=2, max_length=64)
    challenge_id: str = Field(min_length=8, max_length=32)
    email: str = Field(min_length=5, max_length=320)
    code: str = Field(pattern=r"^\s*[0-9]{6}\s*$")
    display_name: str | None = Field(default=None, max_length=120)


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: str = Field(min_length=3, max_length=32)
    text_version: str = Field(min_length=1, max_length=16)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    application_id: str | None = Field(default=None, max_length=32)
    channel: str = Field(default="web", max_length=32)


class DataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["ERASURE", "ACCESS"]
    reason: str | None = Field(default=None, max_length=2000)


class DataRequestResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["APPROVED", "REJECTED", "RETAINED_LEGAL_OBLIGATION"]
    note: str | None = Field(default=None, max_length=2000)


def branding_view(tenant: Tenant, ts: TenantSettings | None) -> dict[str, Any]:
    return {"tenant_id": tenant.id, "name": tenant.name,
            "brand_name": (ts.brand_name if ts and ts.brand_name else tenant.name),
            "logo_url": ts.logo_url if ts else None, "primary_color": ts.primary_color if ts else None,
            "support_email": ts.support_email if ts else None, "support_phone": ts.support_phone if ts else None,
            "website_url": ts.website_url if ts else None,
            "grievance_officer": {"name": ts.grievance_officer_name if ts else None,
                                  "email": ts.grievance_officer_email if ts else None,
                                  "phone": ts.grievance_officer_phone if ts else None},
            "regulatory_entity": ts.regulatory_entity if ts else None}


@router.get("/lenders", tags=["customer"])
def list_lenders(session: SessionDep) -> list[dict[str, Any]]:
    tenants = session.scalars(select(Tenant).where(Tenant.kind == "lender", Tenant.status == "ACTIVE")
                              .order_by(Tenant.name))
    return [branding_view(t, session.get(TenantSettings, t.id)) for t in tenants]


@router.get("/lenders/{tenant_id}/branding", tags=["customer"])
def lender_branding(tenant_id: str, session: SessionDep) -> dict[str, Any]:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender" or tenant.status != "ACTIVE":
        raise not_found("Lender")
    return branding_view(tenant, session.get(TenantSettings, tenant.id))


@router.post("/customer-auth/otp", tags=["customer"])
def request_otp(body: OtpRequest, request: Request, _rl: AuthLimit, session: SessionDep,
                cid: CidDep) -> dict[str, Any]:
    result = auth.request_otp(session, request.app.state.settings, body.tenant_id, body.email, cid)
    session.commit()
    return result


@router.post("/customer-auth/verify", tags=["customer"])
def verify_otp(body: OtpVerify, request: Request, _rl: AuthLimit, session: SessionDep,
               cid: CidDep) -> dict[str, Any]:
    result = auth.verify_otp(session, request.app.state.settings, body.tenant_id, body.challenge_id, body.email,
                             body.code, body.display_name, cid)
    session.commit()
    return result


@router.post("/customer-auth/logout", status_code=204, tags=["customer"])
def logout(session: SessionDep, cid: CidDep,
           x_customer_session: Annotated[str | None, Header(alias=auth.SESSION_HEADER)] = None) -> None:
    if x_customer_session:
        auth.logout(session, x_customer_session, cid)
        session.commit()


@router.get("/consent-texts", tags=["consent"])
def consent_texts() -> list[dict[str, Any]]:
    return compliance.consent_texts_view()


@router.post("/consents", status_code=201, tags=["consent"])
def grant_consent(body: ConsentRequest, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = compliance.grant_consent(session, p, body.purpose, body.text_version, body.text_sha256,
                                    body.application_id, body.channel, cid)
    session.commit()
    return view


@router.get("/consents", tags=["consent"])
def list_consents(p: PrincipalDep, session: SessionDep, user_id: str | None = None) -> list[dict[str, Any]]:
    return compliance.list_consents(session, p, user_id)


@router.post("/consents/{consent_id}/withdraw", tags=["consent"])
def withdraw_consent(consent_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = compliance.withdraw_consent(session, p, consent_id, cid)
    session.commit()
    return view


@router.get("/decisions/{decision_id}/kfs", tags=["disclosures"], response_model=None)
def key_fact_statement(decision_id: str, p: PrincipalDep, session: SessionDep,
                       format: Literal["json", "html"] = "json") -> dict[str, Any] | HTMLResponse:
    kfs = compliance.kfs_for_decision(session, p, decision_id)
    if format == "html":
        return HTMLResponse(compliance.kfs_html(kfs), headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
    return kfs


@router.get("/me/export", tags=["privacy"])
def export_my_data(p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    data = compliance.export_my_data(session, p)
    session.commit()
    return data


@router.post("/me/data-requests", status_code=201, tags=["privacy"])
def create_data_request(body: DataRequest, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = compliance.create_data_request(session, p, body.kind, body.reason, cid)
    session.commit()
    return view


@router.get("/me/data-requests", tags=["privacy"])
def my_data_requests(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return compliance.list_my_data_requests(session, p)


@router.get("/data-requests", tags=["privacy"])
def data_requests(p: PrincipalDep, session: SessionDep, status: str | None = None) -> list[dict[str, Any]]:
    return compliance.list_data_requests(session, p, status)


@router.post("/data-requests/{request_id}/resolve", tags=["privacy"])
def resolve_data_request(request_id: str, body: DataRequestResolution, p: PrincipalDep, session: SessionDep,
                         cid: CidDep) -> dict[str, Any]:
    view = compliance.resolve_data_request(session, p, request_id, body.status, body.note, cid)
    session.commit()
    return view
