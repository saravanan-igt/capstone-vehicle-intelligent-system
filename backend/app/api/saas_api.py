"""Global B2B SaaS API routes:
- Public Embeddable Widget endpoints (`/v1/widget/{widget_key}/*`, `<script>` loader, soft pre-qual, lead capture,
  Rival Quote check, Zero-PII Deal Jacket intake, WhatsApp resume)
- Authenticated Broker & Dealership endpoints (`/v1/saas/*`: Multi-Policy Lender Matrix, Approval-Rescue &
  Global Financing Simulator, EV True Cost, Beat My Quote, Deal Jacket, Leads Queue, No-Code Policy Builder,
  and Merchant-of-Record Billing + signed webhooks)."""

import json
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_brief_principal, get_principal, get_session
from app.api.v1 import _read_limited
from app.application import saas
from app.application import services as svc
from app.application import verification
from app.application.errors import AppError, unprocessable
from app.application.security import Principal
from app.domain.applicant import ApplicantInput
from app.domain.global_finance import FinancingStructure
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import Tenant, TenantIntegration
from app.integrations import verify_signature

router = APIRouter(prefix="/v1")

SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
FlexPrincipalDep = Annotated[Principal, Depends(get_brief_principal)]
CidDep = Annotated[str | None, Depends(correlation_id)]
Money = Annotated[Decimal, Field(ge=0, le=Decimal("100000000"), max_digits=14, decimal_places=2)]


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applicant: ApplicantInput
    structure: FinancingStructure = "standard_loan"
    target_vehicle_price: Money | None = None
    balloon_percent: Decimal | None = Field(default=None, ge=0, le=Decimal("0.75"))
    marginal_tax_rate: Decimal = Field(default=Decimal("0.325"), ge=0, le=Decimal("0.60"))
    include_ev_comparison: bool = True
    monthly_distance_km: Decimal = Field(default=Decimal("1200"), ge=100, le=20000)


class RivalQuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    financed_amount: Money = Field(gt=0)
    rival_apr_percent: Decimal = Field(ge=0, le=Decimal("60"))
    tenure_months: int = Field(ge=6, le=120)
    rival_monthly_payment: Money | None = None
    rival_fees: Money = Decimal("0")
    rival_addons: Money = Decimal("0")
    credit_score: int = Field(default=720, ge=300, le=900)


class WidgetLeadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buyer_name: str = Field(min_length=2, max_length=120)
    buyer_email: str | None = Field(default=None, max_length=320)
    buyer_phone: str | None = Field(default=None, max_length=32)
    preferred_channel: Literal["email", "whatsapp"] = "whatsapp"
    consent_agreed: bool
    applicant: ApplicantInput
    structure: FinancingStructure = "standard_loan"
    target_vehicle_price: Money | None = None
    selected_vehicle_id: str | None = Field(default=None, max_length=64)
    deal_jacket: dict[str, Any] | None = None


class LeadStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["NEW", "CONTACTED", "QUALIFIED", "CONVERTED"]


class RateBandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_score: int = Field(ge=300, le=900)
    max_score: int = Field(ge=300, le=900)
    annual_rate: Decimal = Field(gt=0, lt=1)


class NoCodePolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_code: str = Field(pattern=r"^[A-Z0-9\-]{3,40}$")
    version: str = Field(default="1.0", pattern=r"^[0-9A-Za-z.\-]{1,20}$")
    lender_name: str | None = Field(default=None, max_length=160)
    product: str = Field(default="new-car-fixed", pattern=r"^[a-z0-9\-]{3,40}$")
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    jurisdiction: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    effective_from: str = Field(default="2026-01-01", pattern=r"^\d{4}-\d{2}-\d{2}$")
    min_credit_score: int = Field(default=640, ge=300, le=900)
    accepted_bureaus: list[str] = Field(default_factory=lambda: ["EXPERIAN", "EQUIFAX", "TRANSUNION", "CIBIL"], min_length=1)
    min_monthly_income: Money = Decimal("2000")
    salaried_min_months: int = Field(default=3, ge=0, le=120)
    self_employed_min_months: int = Field(default=12, ge=0, le=120)
    max_dti_ratio: Decimal = Field(default=Decimal("0.45"), gt=0, le=1)
    max_active_loans: int = Field(default=4, ge=0, le=20)
    rate_bands: list[RateBandInput] = Field(min_length=1)
    min_tenure_months: int = Field(default=12, ge=1, le=120)
    max_tenure_months: int = Field(default=60, ge=1, le=120)
    min_principal: Money = Decimal("3000")
    max_principal: Money = Decimal("100000")
    max_ltv_ratio: Decimal = Field(default=Decimal("0.90"), gt=0, le=1)
    fee_rate: Decimal = Field(default=Decimal("0.01"), ge=0, le=Decimal("0.1"))
    fee_min: Money = Decimal("99")
    fee_max: Money = Decimal("499")
    principal_step: Decimal = Field(default=Decimal("100"), gt=0)
    publish_immediately: bool = False


class BillingCheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: Literal["starter", "pro", "enterprise"]
    provider: Literal["paddle", "lemonsqueezy"] = "paddle"


class BillingWebhookEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_type: Literal[
        "subscription.activated",
        "subscription.updated",
        "subscription.past_due",
        "subscription.canceled",
    ]
    plan: Literal["starter", "pro", "enterprise"]
    subscription_id: str = Field(min_length=3, max_length=128)
    customer_id: str | None = Field(default=None, max_length=128)
    provider: Literal["paddle", "lemonsqueezy"] = "paddle"


def _today(request: Request):  # type: ignore[no-untyped-def]
    return request.app.state.today()


def _cors(response: Response, origin: str | None) -> None:
    response.headers["Access-Control-Allow-Origin"] = origin or "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Filename"
    response.headers["Cross-Origin-Resource-Policy"] = "cross-origin"


# -------------------- Public Embeddable Widget Endpoints --------------------

@router.get("/widget/{widget_key}/config", tags=["embeddable widget"])
def get_widget_config(widget_key: str, request: Request, response: Response, session: SessionDep) -> dict[str, Any]:
    origin = request.headers.get("origin")
    tenant, ts = saas.resolve_widget_tenant(session, widget_key)
    saas.check_widget_origin(ts, origin)
    _cors(response, origin)
    return saas.widget_config_view(session, tenant, ts, request.app.state.settings.api_public_url)


@router.get("/widget/{widget_key}/embed.js", tags=["embeddable widget"])
def get_widget_embed_js(widget_key: str, request: Request, session: SessionDep) -> Response:
    tenant, ts = saas.resolve_widget_tenant(session, widget_key)
    script = saas.embed_script_js(
        request.app.state.settings.api_public_url,
        widget_key,
        ts.primary_color or "#2b3ab0",
        ts.brand_name or tenant.name,
    )
    return Response(
        content=script,
        media_type="application/javascript; charset=utf-8",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@router.post("/widget/{widget_key}/simulate", tags=["embeddable widget"])
def widget_simulate(
    widget_key: str,
    body: SimulationRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> dict[str, Any]:
    origin = request.headers.get("origin")
    tenant, ts = saas.resolve_widget_tenant(session, widget_key)
    saas.check_widget_origin(ts, origin)
    _cors(response, origin)
    model = request.app.state.models.resolve(session, tenant.id)
    prob = model.score(body.applicant).probability if (model and not body.applicant.income_amount is None and body.applicant.credit_score and body.applicant.employment_months is not None and body.applicant.requested_principal and body.applicant.requested_tenure_months and body.applicant.existing_monthly_obligations is not None and body.applicant.active_loans is not None and body.applicant.down_payment_available is not None and body.applicant.employment_category) else None
    return saas.simulate_financing_and_rescue(
        session,
        tenant.id,
        body.applicant,
        structure=body.structure,
        target_vehicle_price=body.target_vehicle_price,
        balloon_percent=body.balloon_percent,
        marginal_tax_rate=body.marginal_tax_rate,
        include_ev_comparison=body.include_ev_comparison,
        monthly_distance_km=body.monthly_distance_km,
        as_of=_today(request),
        model_prob=prob,
    )


@router.post("/widget/{widget_key}/beat-my-quote", tags=["embeddable widget"])
def widget_beat_quote(
    widget_key: str,
    body: RivalQuoteRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> dict[str, Any]:
    origin = request.headers.get("origin")
    tenant, ts = saas.resolve_widget_tenant(session, widget_key)
    saas.check_widget_origin(ts, origin)
    _cors(response, origin)
    return saas.analyze_rival_quote(
        session,
        tenant.id,
        financed_amount=body.financed_amount,
        rival_apr_percent=body.rival_apr_percent,
        tenure_months=body.tenure_months,
        rival_monthly_payment=body.rival_monthly_payment,
        rival_fees=body.rival_fees,
        rival_addons=body.rival_addons,
        credit_score=body.credit_score,
        as_of=_today(request),
    )


@router.post("/widget/{widget_key}/deal-jacket", tags=["embeddable widget"])
async def widget_deal_jacket(
    widget_key: str,
    request: Request,
    response: Response,
    session: SessionDep,
) -> dict[str, Any]:
    origin = request.headers.get("origin")
    _, ts = saas.resolve_widget_tenant(session, widget_key)
    saas.check_widget_origin(ts, origin)
    _cors(response, origin)
    data = await _read_limited(request, request.app.state.settings.max_upload_bytes)
    mime = request.headers.get("content-type", "application/pdf")
    return await run_in_threadpool(saas.build_zero_pii_deal_jacket, request.app.state.document_ai, data, mime)


@router.post("/widget/{widget_key}/leads", status_code=201, tags=["embeddable widget"])
def widget_create_lead(
    widget_key: str,
    body: WidgetLeadRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    origin = request.headers.get("origin")
    tenant, ts = saas.resolve_widget_tenant(session, widget_key)
    saas.check_widget_origin(ts, origin)
    _cors(response, origin)
    view = saas.capture_widget_lead(
        session,
        request.app.state.settings,
        tenant,
        ts,
        buyer_name=body.buyer_name,
        buyer_email=body.buyer_email,
        buyer_phone=body.buyer_phone,
        preferred_channel=body.preferred_channel,
        consent_agreed=body.consent_agreed,
        applicant=body.applicant,
        structure=body.structure,
        target_vehicle_price=body.target_vehicle_price,
        selected_vehicle_id=body.selected_vehicle_id,
        deal_jacket=body.deal_jacket,
        as_of=_today(request),
        model_prob=0.92,
        cid=cid,
    )
    session.commit()
    return view


@router.get("/widget/whatsapp/{whatsapp_token}", tags=["embeddable widget"])
def resume_whatsapp(whatsapp_token: str, response: Response, session: SessionDep) -> dict[str, Any]:
    _cors(response, "*")
    return saas.resume_whatsapp_session(session, whatsapp_token)


# -------------------- Authenticated Broker / Dealership SaaS Endpoints --------------------

@router.post("/saas/simulate", tags=["saas intelligence"])
def saas_simulate(
    body: SimulationRequest,
    request: Request,
    p: FlexPrincipalDep,
    session: SessionDep,
) -> dict[str, Any]:
    model = request.app.state.models.resolve(session, p.tenant_id)
    prob = None
    if model is not None:
        try:
            prob = model.score(body.applicant).probability
        except Exception:
            prob = None
    return saas.simulate_financing_and_rescue(
        session,
        p.tenant_id,
        body.applicant,
        structure=body.structure,
        target_vehicle_price=body.target_vehicle_price,
        balloon_percent=body.balloon_percent,
        marginal_tax_rate=body.marginal_tax_rate,
        include_ev_comparison=body.include_ev_comparison,
        monthly_distance_km=body.monthly_distance_km,
        as_of=_today(request),
        model_prob=prob,
    )


@router.post("/saas/lender-matrix", tags=["saas intelligence"])
def saas_lender_matrix(
    body: ApplicantInput,
    request: Request,
    p: FlexPrincipalDep,
    session: SessionDep,
) -> dict[str, Any]:
    model = request.app.state.models.resolve(session, p.tenant_id)
    prob = None
    if model is not None:
        try:
            prob = model.score(body).probability
        except Exception:
            prob = None
    return saas.evaluate_lender_matrix(session, p.tenant_id, body, _today(request), prob)


@router.post("/saas/beat-my-quote", tags=["saas intelligence"])
def saas_beat_quote(
    body: RivalQuoteRequest,
    request: Request,
    p: FlexPrincipalDep,
    session: SessionDep,
) -> dict[str, Any]:
    return saas.analyze_rival_quote(
        session,
        p.tenant_id,
        financed_amount=body.financed_amount,
        rival_apr_percent=body.rival_apr_percent,
        tenure_months=body.tenure_months,
        rival_monthly_payment=body.rival_monthly_payment,
        rival_fees=body.rival_fees,
        rival_addons=body.rival_addons,
        credit_score=body.credit_score,
        as_of=_today(request),
    )


@router.post("/saas/beat-my-quote/upload", tags=["saas intelligence"])
async def saas_beat_quote_upload(
    request: Request,
    p: FlexPrincipalDep,
    session: SessionDep,
    cid: CidDep,
    credit_score: Annotated[int, Query(ge=300, le=900)] = 720,
) -> dict[str, Any]:
    state = request.app.state
    data = await _read_limited(request, state.settings.max_upload_bytes)
    await run_in_threadpool(verification.ensure_clean, session, state.settings, p, data, "rival-quote", cid)
    parsed = await run_in_threadpool(
        saas.parse_rival_quote_document,
        state.document_ai,
        data,
        request.headers.get("content-type", "application/pdf"),
    )
    q = parsed["quote"]
    if q.get("financed_amount") and q.get("apr_percent") and q.get("tenure_months"):
        comparison = saas.analyze_rival_quote(
            session,
            p.tenant_id,
            financed_amount=Decimal(str(q["financed_amount"])),
            rival_apr_percent=Decimal(str(q["apr_percent"])),
            tenure_months=int(q["tenure_months"]),
            rival_monthly_payment=Decimal(str(q["monthly_payment"])) if q.get("monthly_payment") else None,
            rival_fees=Decimal(str(q.get("upfront_fees") or "0")),
            rival_addons=Decimal(str(q.get("addons_total") or "0")),
            credit_score=credit_score,
            as_of=_today(request),
            extracted_meta=q,
        )
        return {"parsed": parsed, "comparison": comparison}
    return {"parsed": parsed, "comparison": None}


@router.post("/saas/deal-jacket", tags=["saas intelligence"])
async def saas_deal_jacket(
    request: Request,
    p: FlexPrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    state = request.app.state
    data = await _read_limited(request, state.settings.max_upload_bytes)
    await run_in_threadpool(verification.ensure_clean, session, state.settings, p, data, "deal-jacket", cid)
    jacket = await run_in_threadpool(
        saas.build_zero_pii_deal_jacket,
        state.document_ai,
        data,
        request.headers.get("content-type", "application/pdf"),
    )
    svc.audit(
        session,
        p,
        "saas.deal_jacket_built",
        "deal_jacket",
        jacket["digest_sha256"][:16],
        {"pii_redacted": jacket["pii_redacted_types"], "raw_retained": False},
        cid,
    )
    session.commit()
    return jacket


@router.get("/saas/leads", tags=["saas leads"])
def get_leads(
    p: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[dict[str, Any]]:
    return saas.list_leads(session, p, limit)


@router.patch("/saas/leads/{lead_id}", tags=["saas leads"])
def patch_lead(
    lead_id: str,
    body: LeadStatusUpdate,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = saas.update_lead_status(session, p, lead_id, body.status, cid)
    session.commit()
    return view


@router.post("/saas/policies/nocode", status_code=201, tags=["policies"])
def create_nocode_policy(
    body: NoCodePolicyRequest,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    p.require("policy:write")
    tenant = session.get(Tenant, p.tenant_id)
    assert tenant is not None
    doc = saas.build_nocode_policy_document(
        body.model_dump(),
        lender_name=tenant.name,
        currency=tenant.currency,
        jurisdiction=tenant.jurisdiction,
    )
    row = svc.create_policy_draft(session, p, doc, cid)
    if body.publish_immediately and p.has("policy:publish"):
        row = svc.publish_policy(session, p, row.id, cid)
    session.commit()
    return svc.policy_view(row, include_document=True)


@router.get("/saas/billing/plans", tags=["saas billing"])
def list_billing_plans(p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    from app.infrastructure.models import TenantSettings

    ts = session.get(TenantSettings, p.tenant_id)
    return {
        "current_plan": ts.subscription_plan if ts else "starter",
        "subscription_status": ts.subscription_status if ts else "TRIALING",
        "billing_provider": ts.billing_provider if ts else None,
        "plans": saas.PLANS,
    }


@router.post("/saas/billing/checkout", tags=["saas billing"])
def start_billing_checkout(
    body: BillingCheckoutRequest,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = saas.create_billing_checkout(session, request.app.state.settings, p, body.plan, body.provider, cid)
    session.commit()
    return view


@router.post("/saas/webhooks/{tenant_id}/billing", tags=["webhooks"])
async def billing_webhook(
    tenant_id: str,
    request: Request,
    session: SessionDep,
    cid: CidDep,
    x_vla_timestamp: Annotated[str | None, Header()] = None,
    x_vla_signature: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """HMAC-SHA256 verified Merchant-of-Record subscription webhook (Paddle / Lemon Squeezy)."""
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender":
        raise AppError(404, "NOT_FOUND", "Unknown tenant")
    body = await request.body()
    if len(body) > 64 * 1024:
        raise AppError(413, "PAYLOAD_TOO_LARGE", "Webhook payload too large")
    bind_tenant(session, tenant_id)
    integ = session.scalar(
        select(TenantIntegration).where(
            TenantIntegration.tenant_id == tenant_id,
            TenantIntegration.kind == "billing_mor",
        )
    )
    if (
        integ is None
        or not integ.secret
        or not x_vla_timestamp
        or not x_vla_signature
        or not verify_signature(integ.secret, body, x_vla_timestamp, x_vla_signature)
    ):
        raise AppError(401, "INVALID_SIGNATURE", "Billing webhook signature verification failed")
    try:
        ev = BillingWebhookEvent.model_validate(json.loads(body))
    except (ValueError, ValidationError) as exc:
        raise unprocessable("INVALID_EVENT", "Webhook payload is not a valid billing event") from exc
    out = saas.apply_billing_webhook(
        session,
        tenant_id,
        ev.event_type,
        ev.plan,
        ev.subscription_id,
        ev.customer_id,
        ev.provider,
        cid,
    )
    session.commit()
    return out
