"""Platform provisioning (vendor operations) and lender administration endpoints."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_principal, get_session
from app.application import admin
from app.application.security import Principal

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
CidDep = Annotated[str | None, Depends(correlation_id)]


class ProvisionTenant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    id: str | None = Field(default=None, max_length=44)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    jurisdiction: str = Field(default="IN", pattern=r"^[A-Z]{2}$")
    default_product: str = Field(default="new-car-fixed", pattern=r"^[a-z0-9\-]{3,40}$")
    regulatory_entity: str | None = Field(default=None, max_length=200)
    admin_email: str = Field(min_length=5, max_length=320)
    admin_name: str = Field(min_length=2, max_length=200)
    admin_oidc_issuer: str | None = Field(default=None, max_length=300)
    admin_oidc_subject: str | None = Field(default=None, max_length=255)
    policy_template: Literal["standard", "prime", "uk_pcp", "uae_murabaha", "au_novated"] | None = None
    default_locale: str | None = Field(default=None, max_length=16)
    default_financing_structure: str | None = Field(default=None, max_length=32)


class TenantStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ACTIVE", "SUSPENDED"]


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brand_name: str | None = Field(default=None, max_length=120)
    logo_url: str | None = Field(default=None, max_length=500)
    primary_color: str | None = Field(default=None, max_length=7)
    support_email: str | None = Field(default=None, max_length=320)
    support_phone: str | None = Field(default=None, max_length=32)
    website_url: str | None = Field(default=None, max_length=500)
    grievance_officer_name: str | None = Field(default=None, max_length=120)
    grievance_officer_email: str | None = Field(default=None, max_length=320)
    grievance_officer_phone: str | None = Field(default=None, max_length=32)
    cooling_off_days: int | None = Field(default=None, ge=1, le=30)
    regulatory_entity: str | None = Field(default=None, max_length=200)
    staff_oidc_issuer: str | None = Field(default=None, max_length=300)
    staff_oidc_audience: str | None = Field(default=None, max_length=200)
    staff_oidc_jwks_url: str | None = Field(default=None, max_length=500)
    staff_oidc_token_use: str | None = Field(default=None, max_length=20)
    staff_oidc_required_scope: str | None = Field(default=None, max_length=100)
    custom_domain: str | None = Field(default=None, max_length=255)
    widget_public_key: str | None = Field(default=None, max_length=64)
    widget_allowed_origins: str | None = Field(default=None, max_length=2000)
    whatsapp_number: str | None = Field(default=None, max_length=32)
    default_locale: str | None = Field(default=None, max_length=16)
    default_financing_structure: Literal[
        "standard_loan", "uk_hp", "uk_pcp", "uae_murabaha", "au_chattel", "au_novated"
    ] | None = None
    subscription_plan: Literal["starter", "pro", "enterprise"] | None = None


class StaffInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=320)
    display_name: str = Field(min_length=2, max_length=200)
    roles: list[str] = Field(min_length=1, max_length=6)


class StaffRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[str] = Field(min_length=1, max_length=6)


class IdentityLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=255)


class IntegrationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(max_length=32)
    mode: Literal["sandbox", "live"] = "sandbox"
    config: dict[str, str | int | bool] = Field(default_factory=dict)
    secret: str | None = Field(default=None, max_length=4000, description="Omit to keep the stored secret")
    enabled: bool = True


@router.get("/platform/tenants", tags=["platform"])
def list_tenants(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return admin.list_tenants(session, p)


@router.post("/platform/tenants", status_code=201, tags=["platform"])
def provision_tenant(body: ProvisionTenant, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = admin.provision_tenant(session, p, body.model_dump(), cid)
    session.commit()
    return view


@router.post("/platform/tenants/{tenant_id}/status", tags=["platform"])
def set_tenant_status(tenant_id: str, body: TenantStatus, p: PrincipalDep, session: SessionDep,
                      cid: CidDep) -> dict[str, Any]:
    view = admin.set_tenant_status(session, p, tenant_id, body.status, cid)
    session.commit()
    return view


@router.get("/tenant/settings", tags=["tenant admin"])
def get_settings(p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return admin.get_settings(session, p)


@router.patch("/tenant/settings", tags=["tenant admin"])
def update_settings(body: SettingsUpdate, request: Request, p: PrincipalDep, session: SessionDep,
                    cid: CidDep) -> dict[str, Any]:
    view = admin.update_settings(session, p, body.model_dump(exclude_unset=True), cid,
                                 getattr(request.app.state, "oidc_registry", None))
    session.commit()
    return view


@router.get("/tenant/users", tags=["tenant admin"])
def list_staff(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return admin.list_staff(session, p)


@router.post("/tenant/users", status_code=201, tags=["tenant admin"])
def invite_staff(body: StaffInvite, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = admin.invite_staff(session, p, body.email, body.display_name, body.roles, cid)
    session.commit()
    return view


@router.put("/tenant/users/{user_id}/roles", tags=["tenant admin"])
def set_staff_roles(user_id: str, body: StaffRoles, p: PrincipalDep, session: SessionDep,
                    cid: CidDep) -> dict[str, Any]:
    view = admin.set_staff_roles(session, p, user_id, body.roles, cid)
    session.commit()
    return view


@router.delete("/tenant/users/{user_id}", status_code=204, tags=["tenant admin"])
def remove_staff(user_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep) -> Response:
    admin.remove_staff(session, p, user_id, cid)
    session.commit()
    return Response(status_code=204)


@router.post("/tenant/users/{user_id}/identities", tags=["tenant admin"])
def link_identity(user_id: str, body: IdentityLink, p: PrincipalDep, session: SessionDep,
                  cid: CidDep) -> dict[str, Any]:
    view = admin.link_identity(session, p, user_id, body.subject, cid)
    session.commit()
    return view


@router.get("/tenant/integrations", tags=["tenant admin"])
def list_integrations(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return admin.list_integrations(session, p)


@router.put("/tenant/integrations/{kind}", tags=["tenant admin"])
def upsert_integration(kind: str, body: IntegrationUpdate, request: Request, p: PrincipalDep, session: SessionDep,
                       cid: CidDep) -> dict[str, Any]:
    view = admin.upsert_integration(session, p, request.app.state.settings, kind, body.provider, body.mode,
                                    dict(body.config), body.secret, body.enabled, cid)
    session.commit()
    return view
