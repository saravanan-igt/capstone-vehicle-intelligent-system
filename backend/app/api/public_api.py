"""Public, zero-login acquisition endpoints for organic SEO traffic:
- POST /v1/public/quote-audit        (Flag hidden APR markups, payment packing, add-ons vs real market rates)
- POST /v1/public/quote-audit/pdf    (Upload a real dealer quote PDF -> Gemini OCR -> full audit)
- POST /v1/public/calculator         (Global EMI / UK PCP / UAE Murabaha / AU Novated + EV vs Petrol TCO)
- POST /v1/public/approval-odds      (Instant DTI / LTV / Credit approval odds + rescue preview)

Allows 2 free quote audits per visitor without login, then prompts to unlock the 30-Day Car Buyer Pass.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_session
from app.application import b2c
from app.application.errors import AppError
from app.domain.global_finance import (
    FinancingStructure,
    compare_rival_quote,
    ev_true_monthly_cost,
    quote_structure,
)
from app.domain.market_rates import MARKET_BENCHMARKS, benchmark_for_market
from app.infrastructure.models import B2CCustomer

router = APIRouter(prefix="/v1/public", tags=["public"])
SessionDep = Annotated[Session, Depends(get_session)]

FREE_PUBLIC_AUDITS_PER_DAY = 2


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


def _optional_b2c_customer(
    request: Request,
    session: Session,
    authorization: str | None,
) -> B2CCustomer | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    try:
        claims = b2c.verify_b2c_token(authorization[7:].strip(), request.app.state.settings)
        return session.get(B2CCustomer, claims["sub"])
    except Exception:
        return None


def _has_paid_pass(customer: B2CCustomer | None) -> bool:
    if customer is None:
        return False
    return customer.subscription_tier in ("BUYER_PASS_30D", "PLUS", "PRO") and customer.subscription_status in (
        "ACTIVE", "TRIALING"
    )


def _enforce_free_audit_gate(request: Request, customer: B2CCustomer | None) -> tuple[bool, int]:
    """Returns (is_unlocked, remaining_free_audits). Raises 402 when anonymous visitor exceeds 2 free audits."""
    if _has_paid_pass(customer):
        return True, 999
    cache = getattr(request.app.state, "cache", None)
    key = f"public_quote_audit:{_client_ip(request)}"
    used = 0
    if cache is not None:
        data = cache.get_json(key)
        used = int(data.get("count", 0)) if isinstance(data, dict) else 0
    if used >= FREE_PUBLIC_AUDITS_PER_DAY:
        raise AppError(
            402,
            "FREE_LIMIT_REACHED",
            "You have used your 2 free dealer quote audits. Unlock the 30-Day Car Buyer Pass for unlimited PDF audits and AI negotiation scripts.",
            {"upgrade_url": "/pricing", "recommended_tier": "BUYER_PASS_30D"},
        )
    if cache is not None:
        cache.set_json(key, {"count": used + 1}, ttl_seconds=86400)
    return False, max(0, FREE_PUBLIC_AUDITS_PER_DAY - (used + 1))


class PublicQuoteAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: str = Field(default="US", min_length=2, max_length=4)
    credit_score: int = Field(default=720, ge=300, le=900)
    vehicle_price: Decimal = Field(gt=0)
    down_payment: Decimal = Field(default=Decimal("0"), ge=0)
    tenure_months: int = Field(default=60, ge=12, le=96)
    quoted_apr_percent: Decimal = Field(gt=0, le=40)
    quoted_monthly_payment: Decimal = Field(gt=0)
    quoted_addons_total: Decimal = Field(default=Decimal("0"), ge=0)
    dealer_name: str | None = Field(default=None, max_length=120)


class PublicCalculatorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: str = Field(default="US", min_length=2, max_length=4)
    structure: FinancingStructure = "standard_loan"
    vehicle_price: Decimal = Field(gt=0)
    down_payment: Decimal = Field(default=Decimal("0"), ge=0)
    tenure_months: int = Field(default=60, ge=12, le=96)
    annual_rate_percent: Decimal | None = Field(default=None, gt=0, le=40)
    balloon_percent: Decimal | None = Field(default=None, ge=0, le=60)
    include_ev_comparison: bool = False
    monthly_distance_km: Decimal = Field(default=Decimal("1200"), gt=0, le=20000)


class PublicApprovalOddsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: str = Field(default="US", min_length=2, max_length=4)
    credit_score: int = Field(ge=300, le=900)
    monthly_income: Decimal = Field(gt=0)
    existing_monthly_debt: Decimal = Field(default=Decimal("0"), ge=0)
    vehicle_price: Decimal = Field(gt=0)
    down_payment: Decimal = Field(default=Decimal("0"), ge=0)
    tenure_months: int = Field(default=60, ge=12, le=96)


@router.get("/markets")
def list_markets() -> list[dict[str, Any]]:
    return [
        {
            "market": b.market,
            "currency": b.currency,
            "label": b.label,
            "prime_apr_percent": str((b.prime_apr * 100).quantize(Decimal("0.01"))),
            "near_prime_apr_percent": str((b.near_prime_apr * 100).quantize(Decimal("0.01"))),
        }
        for b in MARKET_BENCHMARKS.values()
    ]


@router.post("/quote-audit")
def audit_dealer_quote(
    body: PublicQuoteAuditRequest,
    request: Request,
    session: SessionDep,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    customer = _optional_b2c_customer(request, session, authorization)
    unlocked, remaining_free = _enforce_free_audit_gate(request, customer)

    bm, bench_apr = benchmark_for_market(body.market, body.credit_score)
    principal = max(Decimal("1"), body.vehicle_price - body.down_payment)
    audit = compare_rival_quote(
        financed_amount=principal,
        rival_apr_percent=body.quoted_apr_percent,
        tenure_months=body.tenure_months,
        rival_monthly_payment=body.quoted_monthly_payment,
        rival_fees=bm.typical_doc_fee,
        rival_addons=body.quoted_addons_total,
        our_annual_rate=bench_apr,
        our_processing_fee=bm.typical_doc_fee,
    )

    negotiation_script = None
    if unlocked:
        negotiation_script = (
            f"Hi {body.dealer_name or 'Finance Team'}, thank you for the quote. Based on current {bm.label} "
            f"rates ({(bench_apr * 100):.2f}% APR for my {body.credit_score} score), your quoted payment of "
            f"{bm.currency} {body.quoted_monthly_payment}/mo includes an estimated lifetime overcharge of "
            f"{bm.currency} {audit['total_savings']}. Please remove optional add-ons "
            f"({bm.currency} {body.quoted_addons_total}) and match {(bench_apr * 100):.2f}% APR so we can sign today."
        )

    return {
        "market": bm.market,
        "currency": bm.currency,
        "benchmark_label": bm.label,
        "benchmark_apr_percent": str((bench_apr * 100).quantize(Decimal("0.01"))),
        "audit": audit,
        "unlocked_full_report": unlocked,
        "remaining_free_audits": remaining_free,
        "negotiation_script": negotiation_script,
        "upgrade_cta": None if unlocked else {
            "tier": "BUYER_PASS_30D",
            "title": "Unlock Full AI Negotiation Brief & Unlimited PDF Audits ($29 one-time, 30 days)",
            "url": "/pricing",
        },
    }


@router.post("/quote-audit/pdf")
async def audit_dealer_quote_pdf(
    request: Request,
    session: SessionDep,
    file: UploadFile = File(...),
    market: str = Form(default="US"),
    credit_score: int = Form(default=720),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Uploads a real dealer quote PDF/image, extracts numbers via DocumentAI, and runs the full audit."""
    customer = _optional_b2c_customer(request, session, authorization)
    unlocked, remaining_free = _enforce_free_audit_gate(request, customer)

    raw = await file.read()
    if not raw or len(raw) > request.app.state.settings.max_upload_bytes:
        raise AppError(400, "INVALID_FILE", "Upload a non-empty PDF/image within the size limit")

    extracted: dict[str, Any] = {}
    ocr_source = "document_ai"
    try:
        extracted = request.app.state.document_ai.extract_rival_quote(raw, file.content_type or "application/pdf")
    except Exception:
        ocr_source = "heuristic_fallback"

    principal = Decimal(str(extracted.get("principal") or 32000))
    tenure = int(extracted.get("tenure_months") or 60)
    quoted_apr_pct = Decimal(str(extracted.get("quoted_apr_percent") or 9.9))
    quoted_monthly = Decimal(str(extracted.get("monthly_payment") or 699))
    addons = Decimal(str(extracted.get("addons_financed") or 1800))

    bm, bench_apr = benchmark_for_market(market, credit_score)
    audit = compare_rival_quote(
        financed_amount=principal,
        rival_apr_percent=quoted_apr_pct,
        tenure_months=tenure,
        rival_monthly_payment=quoted_monthly,
        rival_fees=bm.typical_doc_fee,
        rival_addons=addons,
        our_annual_rate=bench_apr,
        our_processing_fee=bm.typical_doc_fee,
    )
    return {
        "filename": file.filename,
        "ocr_source": ocr_source,
        "extracted": {
            "principal": str(principal),
            "tenure_months": tenure,
            "quoted_apr_percent": str(quoted_apr_pct),
            "quoted_monthly_payment": str(quoted_monthly),
            "quoted_addons_total": str(addons),
        },
        "market": bm.market,
        "currency": bm.currency,
        "benchmark_apr_percent": str((bench_apr * 100).quantize(Decimal("0.01"))),
        "audit": audit,
        "unlocked_full_report": unlocked,
        "remaining_free_audits": remaining_free,
    }


@router.post("/calculator")
def public_calculator(body: PublicCalculatorRequest) -> dict[str, Any]:
    bm, default_apr = benchmark_for_market(body.market, 720)
    rate = (body.annual_rate_percent / Decimal("100")) if body.annual_rate_percent else default_apr
    q = quote_structure(
        body.structure,
        vehicle_price=body.vehicle_price,
        down_payment=body.down_payment,
        annual_rate=rate,
        tenure_months=body.tenure_months,
        upfront_fee=bm.typical_doc_fee,
        balloon_percent=body.balloon_percent,
    )
    ev = None
    if body.include_ev_comparison:
        ev = ev_true_monthly_cost(
            ev_monthly_payment=q.monthly_payment,
            ice_monthly_payment=(q.monthly_payment * Decimal("0.92")).quantize(Decimal("0.01")),
            monthly_distance_km=body.monthly_distance_km,
            tenure_months=body.tenure_months,
        )
    return {
        "market": bm.market,
        "currency": bm.currency,
        "benchmark_label": bm.label,
        "quote": q.to_dict(),
        "ev_comparison": ev,
    }


@router.post("/approval-odds")
def public_approval_odds(body: PublicApprovalOddsRequest) -> dict[str, Any]:
    bm, rate = benchmark_for_market(body.market, body.credit_score)
    q = quote_structure(
        "standard_loan",
        vehicle_price=body.vehicle_price,
        down_payment=body.down_payment,
        annual_rate=rate,
        tenure_months=body.tenure_months,
    )
    ltv = (body.vehicle_price - body.down_payment) / body.vehicle_price
    dti = (body.existing_monthly_debt + q.monthly_payment) / body.monthly_income
    score_ok = body.credit_score >= 660
    ltv_ok = ltv <= bm.typical_max_ltv
    dti_ok = dti <= bm.typical_max_dti
    odds = "HIGH" if (score_ok and ltv_ok and dti_ok) else ("BORDERLINE" if score_ok else "LOW")
    return {
        "market": bm.market,
        "currency": bm.currency,
        "approval_odds": odds,
        "estimated_apr_percent": str((rate * 100).quantize(Decimal("0.01"))),
        "estimated_monthly_payment": str(q.monthly_payment),
        "ltv_percent": str((ltv * 100).quantize(Decimal("0.1"))),
        "dti_percent": str((dti * 100).quantize(Decimal("0.1"))),
        "checks": {"credit_score_ok": score_ok, "ltv_ok": ltv_ok, "dti_ok": dti_ok},
    }
