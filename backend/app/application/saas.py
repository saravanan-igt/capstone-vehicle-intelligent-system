"""Global B2B SaaS application services:
1. Embeddable Dealer/Broker Pre-Qualification Widget (widget config, soft pre-qual, lead capture)
2. Multi-Policy Lender Matrix Engine (evaluates a buyer across every published lender policy)
3. Approval-Rescue & What-If Simulator + Global Financing Modes + EV True Monthly Cost
4. 'Beat My Quote' Rival Quote Analyzer (AI parsing + deterministic math)
5. Zero-PII 'Deal Jacket' Builder (pay-stub/bank-statement intake, automatic PII redaction, no raw storage)
6. WhatsApp-First Continuation & CRM Webhook Lead Handoff (HubSpot / Salesforce / Zapier / DealerSocket)
7. Merchant-of-Record SaaS Billing (Paddle / Lemon Squeezy checkout & signed subscription webhooks)
8. No-Code Policy Builder (visual rate-sheet & matrix generator into validated PolicyDocument)"""

import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.application import services as svc
from app.application.errors import AppError, conflict, not_found, unprocessable
from app.application.security import Principal
from app.config import Settings
from app.domain import consent as consent_texts
from app.domain import eligibility
from app.domain.affordability import PriceQuote
from app.domain.applicant import ApplicantInput
from app.domain.explanation import REASON_TEXT
from app.domain.global_finance import (
    LOCALE_DEFAULTS,
    FinancingStructure,
    approval_rescue_plan,
    compare_rival_quote,
    ev_true_monthly_cost,
    quote_structure,
)
from app.domain.pii import scrub_payload
from app.domain.policy import PolicyDocument
from app.infrastructure.db import bind_tenant
from app.infrastructure.document_ai import DocumentAI, DocumentAIUnavailable
from app.infrastructure.models import (
    PolicyVersion,
    Tenant,
    TenantSettings,
    Vehicle,
    WidgetLead,
    new_id,
    utcnow,
)
from app.integrations import (
    IntegrationFailed,
    IntegrationNotConfigured,
    http_post_json,
    resolve_integration,
)

PLANS: dict[str, dict[str, Any]] = {
    "starter": {
        "name": "Broker Starter",
        "monthly_usd": 79,
        "monthly_lead_limit": 250,
        "pro_features": False,
        "features": [
            "Embeddable AI Pre-Qualification Widget",
            "Deterministic Global Financing Modes & Approval-Rescue Simulator",
            "Up to 250 pre-qualified leads / month",
            "Webhook / Zapier CRM Lead Handoff",
        ],
    },
    "pro": {
        "name": "Dealership & Broker Pro",
        "monthly_usd": 199,
        "monthly_lead_limit": 2500,
        "pro_features": True,
        "features": [
            "Everything in Starter",
            "'Drop-a-PDF' & No-Code Multi-Lender Matrix Engine",
            "WhatsApp-First Deal Continuation",
            "'Beat My Quote' Rival Offer Analyzer & Zero-PII Deal Jacket Builder",
            "Custom Branding & White-Label Domain",
        ],
    },
    "enterprise": {
        "name": "Fleet & Multi-Rooftop Group",
        "monthly_usd": 499,
        "monthly_lead_limit": None,
        "pro_features": True,
        "features": [
            "Unlimited rooftops, custom OIDC staff SSO, dedicated KMS & lender-trained ML risk models",
            "Priority SLA & custom automotive CRM adapters (VinSolutions / DealerSocket)",
        ],
    },
}


def enforce_lead_quota(session: Session, ts: TenantSettings) -> None:
    """Enforces monthly widget lead quota per subscription tier."""
    plan = PLANS.get(ts.subscription_plan or "starter", PLANS["starter"])
    limit = plan.get("monthly_lead_limit")
    if limit is None:
        return
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used = (
        session.scalar(
            select(func.count())
            .select_from(WidgetLead)
            .where(WidgetLead.tenant_id == ts.tenant_id, WidgetLead.created_at >= month_start)
        )
        or 0
    )
    if used >= limit:
        raise AppError(
            402,
            "PLAN_LIMIT_EXCEEDED",
            f"Monthly lead limit ({limit}) reached for the {plan['name']} plan. Upgrade to Pro for higher volume.",
        )


def enforce_pro_feature(ts: TenantSettings, feature_name: str) -> None:
    """Gates Pro/Enterprise capabilities when a tenant is on a paid non-trial Starter plan."""
    if ts.subscription_status == "TRIALING":
        return
    plan = PLANS.get(ts.subscription_plan or "starter", PLANS["starter"])
    if not plan.get("pro_features"):
        raise AppError(
            402,
            "PLAN_UPGRADE_REQUIRED",
            f"{feature_name} requires the Dealership & Broker Pro or Enterprise plan.",
        )


def verify_paddle_signature(secret: str, body: bytes, header_val: str, tolerance_s: int = 300) -> bool:
    """Verifies Paddle Billing native `Paddle-Signature: ts=<unix>;h1=<hex>` HMAC-SHA256 header."""
    parts: dict[str, str] = {}
    for seg in header_val.split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts[k.strip()] = v.strip()
    ts_str, h1 = parts.get("ts"), parts.get("h1")
    if not ts_str or not h1:
        return False
    try:
        ts = int(ts_str)
    except ValueError:
        return False
    if abs(time.time() - ts) > tolerance_s:
        return False
    expected = hmac.new(secret.encode(), f"{ts_str}:".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, h1)


def verify_lemonsqueezy_signature(secret: str, body: bytes, signature: str) -> bool:
    """Verifies Lemon Squeezy native `X-Signature` hex HMAC-SHA256 digest of the raw body."""
    if not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def resolve_widget_tenant(session: Session, widget_key: str) -> tuple[Tenant, TenantSettings]:
    ts = session.scalar(select(TenantSettings).where(TenantSettings.widget_public_key == widget_key))
    if ts is None:
        raise not_found("Widget configuration")
    tenant = session.get(Tenant, ts.tenant_id)
    if tenant is None or tenant.kind != "lender" or tenant.status != "ACTIVE":
        raise not_found("Widget configuration")
    if ts.subscription_status == "CANCELED":
        raise AppError(402, "SUBSCRIPTION_INACTIVE", "This dealer widget subscription is currently inactive")
    return tenant, ts


def check_widget_origin(ts: TenantSettings, origin: str | None) -> None:
    if not ts.widget_allowed_origins or not ts.widget_allowed_origins.strip():
        return
    allowed = {o.strip().rstrip("/") for o in ts.widget_allowed_origins.split(",") if o.strip()}
    if allowed and origin and origin.rstrip("/") not in allowed:
        raise AppError(403, "ORIGIN_NOT_ALLOWED", "This domain is not authorised to embed this widget")


def widget_config_view(session: Session, tenant: Tenant, ts: TenantSettings, api_public_url: str) -> dict[str, Any]:
    consent = consent_texts.current("soft_prequal")
    locale_meta = LOCALE_DEFAULTS.get(tenant.jurisdiction, LOCALE_DEFAULTS["US"])
    bind_tenant(session, tenant.id)
    policies = svc._published_policies(session, tenant.id)
    return {
        "widget_key": ts.widget_public_key,
        "tenant_id": tenant.id,
        "brand_name": ts.brand_name or tenant.name,
        "logo_url": ts.logo_url,
        "primary_color": ts.primary_color or "#2b3ab0",
        "custom_domain": ts.custom_domain,
        "whatsapp_available": bool(ts.whatsapp_number),
        "currency": tenant.currency,
        "jurisdiction": tenant.jurisdiction,
        "locale": ts.default_locale or locale_meta["locale"],
        "default_structure": ts.default_financing_structure or "standard_loan",
        "terminology": locale_meta,
        "published_lenders_count": len(policies),
        "disclaimer": (
            "Soft pre-qualification only: self-reported estimates, zero impact on your credit score, and not a "
            "binding offer of credit. Do not enter SSN, Aadhaar, or bank passwords."
        ),
        "consent": (
            {
                "purpose": consent.purpose,
                "version": consent.version,
                "title": consent.title,
                "text": consent.text,
                "sha256": consent.sha256,
            }
            if consent
            else None
        ),
        "embed_snippet": (
            f'<script src="{api_public_url.rstrip("/")}/v1/widget/{ts.widget_public_key}/embed.js" async></script>'
        ),
    }


def _vehicle_quotes_for_region(session: Session, region: str, currency: str) -> list[tuple[dict[str, Any], PriceQuote]]:
    vehicles = list(session.scalars(select(Vehicle).order_by(Vehicle.id)))
    prices = svc._latest_prices(session, [v.id for v in vehicles])
    out: list[tuple[dict[str, Any], PriceQuote]] = []
    for v in vehicles:
        candidates = prices.get(v.id, [])
        regional = next((pr for pr in candidates if pr.region == region), None)
        if regional is None:
            regional = next((pr for pr in candidates if pr.currency == currency), None)
        if regional is None:
            continue
        meta = {
            "id": v.id,
            "make": v.make,
            "model": v.model,
            "variant": v.variant,
            "body_type": v.body_type,
            "fuel_type": v.fuel_type,
        }
        out.append((meta, svc._quote(regional, v.category)))
    return out


def evaluate_lender_matrix(
    session: Session,
    tenant_id: str,
    applicant: ApplicantInput,
    as_of: date,
    model_prob: float | None = None,
) -> dict[str, Any]:
    """Evaluates a buyer profile across ALL published lender policies in the workspace (Broker Lender Matrix)
    plus cross-market reference policies when the broker manages multiple rate sheets."""
    bind_tenant(session, tenant_id)
    published = svc._published_policies(session, tenant_id)
    matches: list[dict[str, Any]] = []
    for row, doc in published:
        if not doc.is_effective_on(as_of):
            continue
        # Adapt applicant currency/jurisdiction to the policy's currency when comparing policies inside the same tenant
        scoped_applicant = applicant.model_copy(update={"currency": doc.currency, "jurisdiction": doc.jurisdiction})
        prob = model_prob if doc.rules.credit_risk is not None else None
        ev = eligibility.evaluate(scoped_applicant, doc, prob)
        failed_reasons = [
            {
                "rule_id": rr.rule_id,
                "clause_id": rr.clause_id,
                "reason": REASON_TEXT.get(rr.reason_code or "", rr.reason_code or rr.rule_id),
                "observed": rr.observed,
                "required": rr.threshold,
            }
            for rr in ev.rule_results
            if not rr.passed
        ]
        matches.append({
            "policy_version_id": row.id,
            "policy_code": doc.policy_code,
            "version": doc.version,
            "lender_name": doc.lender_name,
            "product": doc.product,
            "currency": doc.currency,
            "outcome": ev.outcome or ev.status,
            "eligible_principal": str(ev.eligible_principal) if ev.eligible_principal is not None else None,
            "annual_rate": str(ev.annual_rate) if ev.annual_rate is not None else None,
            "apr_percent": (
                str((ev.annual_rate * Decimal(100)).quantize(Decimal("0.01")))
                if ev.annual_rate is not None
                else None
            ),
            "monthly_payment": str(ev.emi) if ev.emi is not None else None,
            "processing_fee": str(ev.processing_fee) if ev.processing_fee is not None else None,
            "failed_rules": failed_reasons,
            "citations": ev.citations,
        })
    matches.sort(
        key=lambda m: (
            0 if m["outcome"] == "APPROVED" else 1,
            Decimal(m["annual_rate"]) if m["annual_rate"] is not None else Decimal("99"),
        )
    )
    approved_count = sum(1 for m in matches if m["outcome"] == "APPROVED")
    return {
        "evaluated_policies": len(matches),
        "qualified_count": approved_count,
        "best_match": matches[0] if approved_count > 0 else None,
        "matches": matches,
    }


def simulate_financing_and_rescue(
    session: Session,
    tenant_id: str,
    applicant: ApplicantInput,
    *,
    structure: FinancingStructure,
    target_vehicle_price: Decimal | None,
    balloon_percent: Decimal | None,
    marginal_tax_rate: Decimal,
    include_ev_comparison: bool,
    monthly_distance_km: Decimal,
    as_of: date,
    model_prob: float | None = None,
) -> dict[str, Any]:
    bind_tenant(session, tenant_id)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise not_found("Tenant")
    candidates = svc._published_policies(session, tenant_id)
    policy, issue = eligibility.select_policy([doc for _, doc in candidates], tenant.default_product, as_of)
    if policy is None and candidates:
        policy = candidates[0][1]
    if policy is None:
        raise AppError(409, issue or "NO_APPLICABLE_POLICY", "No published policy is configured for this organisation")

    norm_applicant = applicant.model_copy(
        update={
            "currency": applicant.currency or policy.currency,
            "jurisdiction": applicant.jurisdiction or policy.jurisdiction,
            "region": applicant.region or f"{policy.jurisdiction}-STD",
        }
    )
    score = norm_applicant.credit_score or policy.rules.credit_score.min_score
    band = (
        policy.rules.interest_rate.band_for(score)
        or sorted(policy.rules.interest_rate.bands, key=lambda b: b.min_score)[0]
    )
    rate = band.annual_rate
    down = norm_applicant.down_payment_available or Decimal("0")
    req = norm_applicant.requested_principal or policy.rules.principal.min_amount
    v_price = target_vehicle_price if target_vehicle_price is not None else (req + down)
    tenure = norm_applicant.requested_tenure_months or min(48, policy.rules.tenure.max_months)
    fee = eligibility.processing_fee(max(Decimal("1"), v_price - down), policy.rules.processing_fee)

    selected_quote = quote_structure(
        structure,
        vehicle_price=v_price,
        down_payment=down,
        annual_rate=rate,
        tenure_months=tenure,
        upfront_fee=fee,
        balloon_percent=balloon_percent,
        marginal_tax_rate=marginal_tax_rate,
    )
    # Side-by-side comparison across structures relevant to global buyers
    comparison_structures: tuple[FinancingStructure, ...] = (
        "standard_loan",
        "uk_hp",
        "uk_pcp",
        "uae_murabaha",
        "au_chattel",
        "au_novated",
    )
    comparisons = [
        quote_structure(
            st_kind,
            vehicle_price=v_price,
            down_payment=down,
            annual_rate=rate,
            tenure_months=tenure,
            upfront_fee=fee,
            balloon_percent=balloon_percent,
            marginal_tax_rate=marginal_tax_rate,
        ).to_dict()
        for st_kind in comparison_structures
    ]

    v_quotes = _vehicle_quotes_for_region(session, norm_applicant.region or "IN-MH", policy.currency)
    rescue = approval_rescue_plan(
        norm_applicant,
        policy,
        target_vehicle_price=v_price,
        vehicles=v_quotes,
        as_of=as_of,
        model_probability=model_prob if policy.rules.credit_risk else None,
    )
    matrix = evaluate_lender_matrix(session, tenant_id, norm_applicant, as_of, model_prob)

    ev_comp = None
    if include_ev_comparison:
        ice_price = round_half_up_price(v_price * Decimal("0.82"))
        ice_quote = quote_structure(
            structure,
            vehicle_price=ice_price,
            down_payment=down,
            annual_rate=rate,
            tenure_months=tenure,
            upfront_fee=fee,
        )
        # Scale fuel/electricity prices sensibly for high-unit currencies like INR vs USD/GBP/AUD/AED
        unit_scale = Decimal("60") if policy.currency == "INR" else (Decimal("2.5") if policy.currency == "AED" else Decimal("1"))
        ev_comp = ev_true_monthly_cost(
            ev_monthly_payment=selected_quote.effective_monthly_out_of_pocket,
            ice_monthly_payment=ice_quote.effective_monthly_out_of_pocket,
            monthly_distance_km=monthly_distance_km,
            fuel_price_per_litre=Decimal("1.65") * unit_scale,
            electricity_per_kwh=Decimal("0.18") * unit_scale,
            ice_monthly_maintenance=Decimal("70") * unit_scale,
            ev_monthly_maintenance=Decimal("28") * unit_scale,
            tenure_months=tenure,
        )

    return {
        "currency": policy.currency,
        "jurisdiction": policy.jurisdiction,
        "selected_structure": selected_quote.to_dict(),
        "structure_comparison": comparisons,
        "approval_rescue": rescue,
        "lender_matrix": matrix,
        "ev_true_cost": ev_comp,
        "indicative_disclaimer": (
            "All figures are deterministic estimates based on published lender rules and self-declared inputs; "
            "not a binding credit offer."
        ),
    }


def round_half_up_price(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"))


def analyze_rival_quote(
    session: Session,
    tenant_id: str,
    *,
    financed_amount: Decimal,
    rival_apr_percent: Decimal,
    tenure_months: int,
    rival_monthly_payment: Decimal | None,
    rival_fees: Decimal,
    rival_addons: Decimal,
    credit_score: int,
    as_of: date,
    extracted_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bind_tenant(session, tenant_id)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise not_found("Tenant")
    candidates = svc._published_policies(session, tenant_id)
    policy, _ = eligibility.select_policy([doc for _, doc in candidates], tenant.default_product, as_of)
    if policy is None and candidates:
        policy = candidates[0][1]
    if policy is None:
        raise AppError(409, "NO_APPLICABLE_POLICY", "No published policy available for quote comparison")
    band = (
        policy.rules.interest_rate.band_for(credit_score)
        or sorted(policy.rules.interest_rate.bands, key=lambda b: b.min_score)[0]
    )
    our_fee = eligibility.processing_fee(financed_amount, policy.rules.processing_fee)
    comparison = compare_rival_quote(
        financed_amount=financed_amount,
        rival_apr_percent=rival_apr_percent,
        tenure_months=tenure_months,
        rival_monthly_payment=rival_monthly_payment,
        rival_fees=rival_fees,
        rival_addons=rival_addons,
        our_annual_rate=band.annual_rate,
        our_processing_fee=our_fee,
    )
    clean_meta, pii_tags = scrub_payload(extracted_meta or {})
    return {
        "currency": policy.currency,
        "policy_code": policy.policy_code,
        "lender_name": policy.lender_name,
        **comparison,
        "extracted_quote": clean_meta,
        "pii_redacted": pii_tags,
    }


def parse_rival_quote_document(
    document_ai: DocumentAI,
    data: bytes,
    mime_type: str,
) -> dict[str, Any]:
    """Parses a photo/PDF of a rival financing quote, or extracts deterministically from plain-text/PDF text bytes
    when AI is disabled in local/offline mode."""
    try:
        raw = document_ai.extract_rival_quote(data, mime_type)
        clean, tags = scrub_payload(raw)
        return {"source": "ai", "quote": clean, "pii_redacted": tags}
    except DocumentAIUnavailable:
        text = data.decode("utf-8", errors="ignore")
        apr_m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%\s*(?:APR|p\.a\.|rate)?", text, re.IGNORECASE)
        term_m = re.search(r"(\d{2,3})\s*(?:months|mo\b)", text, re.IGNORECASE)
        amt_m = re.search(r"(?:amount|principal|financed)[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        fee_m = re.search(r"(?:fee|origination|doc)[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        addon_m = re.search(r"(?:gap|warranty|add-?on)[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        clean_preview, tags = scrub_payload(text[:400])
        return {
            "source": "heuristic_fallback",
            "quote": {
                "financed_amount": amt_m.group(1).replace(",", "") if amt_m else None,
                "apr_percent": apr_m.group(1) if apr_m else None,
                "tenure_months": int(term_m.group(1)) if term_m else None,
                "upfront_fees": fee_m.group(1).replace(",", "") if fee_m else "0",
                "addons_total": addon_m.group(1).replace(",", "") if addon_m else "0",
                "notes": clean_preview,
            },
            "pii_redacted": tags,
        }


def build_zero_pii_deal_jacket(
    document_ai: DocumentAI,
    data: bytes,
    mime_type: str,
    declared_monthly_income: Decimal | None = None,
    declared_obligations: Decimal | None = None,
) -> dict[str, Any]:
    """Extracts income & recurring debt obligations from a pay stub or bank statement, scrubs ALL sensitive PII
    in-memory, and discards the raw file bytes without ever touching disk or S3."""
    try:
        extracted = document_ai.extract_income_statement(data, mime_type)
        source = "ai"
    except DocumentAIUnavailable:
        text = data.decode("utf-8", errors="ignore")
        net_m = re.search(r"(?:net\s*(?:pay|income|salary))[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        gross_m = re.search(r"(?:gross\s*(?:pay|income|salary))[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        debt_m = re.search(r"(?:debt|emi|loan\s*payment|obligation)[:\s$£₹]*([\d,]+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        net_val = net_m.group(1).replace(",", "") if net_m else (str(declared_monthly_income) if declared_monthly_income else "0")
        gross_val = gross_m.group(1).replace(",", "") if gross_m else net_val
        debt_val = debt_m.group(1).replace(",", "") if debt_m else (str(declared_obligations) if declared_obligations else "0")
        _, raw_tags = scrub_payload(text)
        extracted = {
            "document_kind": "pay_stub_or_statement",
            "gross_monthly_income": gross_val,
            "net_monthly_income": net_val,
            "recurring_monthly_debt_obligations": debt_val,
            "months_covered": 3,
            "employer_category": "salaried",
            "summary_notes": "Zero-PII pre-check completed; raw statement discarded in memory.",
            "detected_identifiers": raw_tags,
        }
        source = "deterministic_fallback"

    # Second mandatory deterministic redaction pass over every extracted string
    scrubbed, tags_in_output = scrub_payload(extracted)
    raw_text_check = data.decode("utf-8", errors="ignore")
    _, tags_in_input = scrub_payload(raw_text_check)
    all_redacted = sorted(set(tags_in_output) | set(tags_in_input))

    net_inc = Decimal(str(scrubbed.get("net_monthly_income") or declared_monthly_income or "0"))
    rec_debt = Decimal(str(scrubbed.get("recurring_monthly_debt_obligations") or declared_obligations or "0"))
    dti_ratio = (rec_debt / net_inc * Decimal(100)).quantize(Decimal("0.01")) if net_inc > 0 else Decimal("0.00")

    return {
        "deal_jacket_version": "1.0",
        "zero_pii_storage": True,
        "raw_document_retained": False,
        "extraction_mode": source,
        "pii_redacted_types": all_redacted,
        "verified_summary": {
            "gross_monthly_income": str(Decimal(str(scrubbed.get("gross_monthly_income") or net_inc)).quantize(Decimal("0.01"))),
            "net_monthly_income": str(net_inc.quantize(Decimal("0.01"))),
            "recurring_monthly_obligations": str(rec_debt.quantize(Decimal("0.01"))),
            "pre_loan_dti_percent": str(dti_ratio),
            "months_covered": int(scrubbed.get("months_covered") or 1),
            "employment_category": str(scrubbed.get("employer_category") or "salaried"),
        },
        "digest_sha256": hashlib.sha256(data).hexdigest(),
    }


def _push_lead_to_crm(session: Session, settings: Settings, tenant_id: str, payload: dict[str, Any]) -> tuple[str, str | None]:
    try:
        cfg = resolve_integration(session, settings, tenant_id, "crm_webhook")
    except IntegrationNotConfigured:
        return "NOT_CONFIGURED", None
    if cfg.provider == "sandbox":
        return "SANDBOX_LOGGED", f"crm_sbx_{payload['lead_id'][:10]}"
    try:
        res = http_post_json(cfg, "leads", payload)
        return "PUSHED", str(res.get("id") or res.get("reference") or "ok")[:128]
    except IntegrationFailed:
        return "FAILED", None


def _send_whatsapp_handoff(
    session: Session,
    settings: Settings,
    tenant_id: str,
    phone: str | None,
    message: str,
) -> str:
    if not phone:
        return "NO_PHONE"
    try:
        cfg = resolve_integration(session, settings, tenant_id, "whatsapp")
    except IntegrationNotConfigured:
        return "LINK_ONLY"
    if cfg.provider == "sandbox":
        return "SANDBOX_SENT"
    try:
        http_post_json(cfg, "messages", {"to": phone, "body": message})
        return "SENT"
    except IntegrationFailed:
        return "FAILED"


def capture_widget_lead(
    session: Session,
    settings: Settings,
    tenant: Tenant,
    ts: TenantSettings,
    *,
    buyer_name: str,
    buyer_email: str | None,
    buyer_phone: str | None,
    preferred_channel: str,
    consent_agreed: bool,
    applicant: ApplicantInput,
    structure: FinancingStructure,
    target_vehicle_price: Decimal | None,
    selected_vehicle_id: str | None,
    deal_jacket: dict[str, Any] | None,
    as_of: date,
    model_prob: float | None,
    cid: str | None,
) -> dict[str, Any]:
    if not consent_agreed:
        raise AppError(428, "CONSENT_REQUIRED", "Consent is required before saving or sharing your pre-qualification")
    consent = consent_texts.current("soft_prequal")
    assert consent is not None

    bind_tenant(session, tenant.id)
    enforce_lead_quota(session, ts)
    sim = simulate_financing_and_rescue(
        session,
        tenant.id,
        applicant,
        structure=structure,
        target_vehicle_price=target_vehicle_price,
        balloon_percent=None,
        marginal_tax_rate=Decimal("0.325"),
        include_ev_comparison=False,
        monthly_distance_km=Decimal("1200"),
        as_of=as_of,
        model_prob=model_prob,
    )
    rescue = sim["approval_rescue"]
    quote_dict = sim["selected_structure"]
    # Prefix token with tenant_id so PostgreSQL RLS can bind_tenant() before querying widget_leads
    wa_token = f"{tenant.id}.wa_{secrets.token_urlsafe(14)}"
    clean_jacket, _ = scrub_payload(deal_jacket) if deal_jacket else (None, [])

    lead = WidgetLead(
        id=new_id(),
        tenant_id=tenant.id,
        source="widget",
        status="NEW",
        buyer_name=buyer_name.strip()[:120],
        buyer_email=(buyer_email or "").strip()[:320] or None,
        buyer_phone=(buyer_phone or "").strip()[:32] or None,
        preferred_channel=preferred_channel if preferred_channel in ("email", "whatsapp") else "email",
        consent_version=consent.version,
        consent_sha256=consent.sha256,
        financing_structure=structure,
        prequal_outcome=str(rescue["baseline_outcome"]),
        eligible_principal=rescue.get("baseline_eligible_principal"),
        monthly_payment=quote_dict.get("effective_monthly_out_of_pocket"),
        currency=sim["currency"],
        selected_vehicle_id=selected_vehicle_id,
        summary_json=json.dumps(sim, sort_keys=True),
        deal_jacket_json=json.dumps(clean_jacket, sort_keys=True) if clean_jacket else None,
        whatsapp_token=wa_token,
    )
    session.add(lead)
    session.flush()

    crm_payload = {
        "event": "lead.prequalified",
        "lead_id": lead.id,
        "tenant_id": tenant.id,
        "brand": ts.brand_name or tenant.name,
        "buyer": {"name": lead.buyer_name, "email": lead.buyer_email, "phone": lead.buyer_phone},
        "prequalification": {
            "outcome": lead.prequal_outcome,
            "currency": lead.currency,
            "structure": lead.financing_structure,
            "monthly_payment": lead.monthly_payment,
            "eligible_principal": lead.eligible_principal,
            "qualified_lenders": sim["lender_matrix"]["qualified_count"],
        },
        "selected_vehicle_id": selected_vehicle_id,
        "deal_jacket": clean_jacket,
    }
    crm_status, crm_ref = _push_lead_to_crm(session, settings, tenant.id, crm_payload)
    lead.crm_sync_status, lead.crm_sync_reference = crm_status, crm_ref

    brand = ts.brand_name or tenant.name
    wa_text = (
        f"Hi {lead.buyer_name}, here is your {brand} auto-finance breakdown "
        f"(ref {lead.id[:8]}): {quote_dict['label']} at {lead.currency} {lead.monthly_payment}/mo "
        f"over {quote_dict['tenure_months']} months. Reply with your questions or resume with token {wa_token}."
    )
    wa_Status = _send_whatsapp_handoff(session, settings, tenant.id, lead.buyer_phone, wa_text)
    wa_number = re.sub(r"[^\d]", "", ts.whatsapp_number or "")
    wa_deep_link = (
        f"https://wa.me/{wa_number}?text={quote(wa_text)}"
        if wa_number
        else f"https://wa.me/?text={quote(wa_text)}"
    )

    svc._audit_system(
        session,
        tenant.id,
        "widget",
        "widget.lead_captured",
        "widget_lead",
        lead.id,
        {"outcome": lead.prequal_outcome, "crm_sync": crm_status, "whatsapp": wa_Status},
        cid,
    ) if hasattr(svc, "_audit_system") else None
    return lead_view(lead, whatsapp_url=wa_deep_link, whatsapp_delivery=wa_Status)


def lead_view(row: WidgetLead, whatsapp_url: str | None = None, whatsapp_delivery: str | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "source": row.source,
        "status": row.status,
        "buyer_name": row.buyer_name,
        "buyer_email": row.buyer_email,
        "buyer_phone": row.buyer_phone,
        "preferred_channel": row.preferred_channel,
        "financing_structure": row.financing_structure,
        "prequal_outcome": row.prequal_outcome,
        "eligible_principal": row.eligible_principal,
        "monthly_payment": row.monthly_payment,
        "currency": row.currency,
        "selected_vehicle_id": row.selected_vehicle_id,
        "crm_sync_status": row.crm_sync_status,
        "crm_sync_reference": row.crm_sync_reference,
        "whatsapp_token": row.whatsapp_token,
        "whatsapp_url": whatsapp_url,
        "whatsapp_delivery": whatsapp_delivery,
        "deal_jacket": json.loads(row.deal_jacket_json) if row.deal_jacket_json else None,
        "summary": json.loads(row.summary_json),
        "created_at": svc._iso(row.created_at),
    }


def list_leads(session: Session, p: Principal, limit: int = 50) -> list[dict[str, Any]]:
    p.require("application:read_all")
    rows = session.scalars(
        select(WidgetLead)
        .where(WidgetLead.tenant_id == p.tenant_id)
        .order_by(WidgetLead.created_at.desc())
        .limit(max(1, min(limit, 100)))
    )
    return [lead_view(r) for r in rows]


def update_lead_status(session: Session, p: Principal, lead_id: str, status: str, cid: str | None) -> dict[str, Any]:
    p.require("application:review")
    row = session.scalar(select(WidgetLead).where(WidgetLead.tenant_id == p.tenant_id, WidgetLead.id == lead_id))
    if row is None:
        raise not_found("Lead")
    row.status = status
    row.updated_at = utcnow()
    svc.audit(session, p, "widget.lead_updated", "widget_lead", row.id, {"status": status}, cid)
    return lead_view(row)


def resume_whatsapp_session(session: Session, whatsapp_token: str) -> dict[str, Any]:
    """Allows a buyer or WhatsApp webhook bot to resume a saved breakdown via the continuation token.
    Binds tenant_id from the prefixed token (`<tenant_id>.wa_<secret>`) so PostgreSQL RLS passes cleanly."""
    if ".wa_" in whatsapp_token:
        tenant_id = whatsapp_token.split(".wa_", 1)[0]
        if session.get(Tenant, tenant_id) is None:
            raise not_found("WhatsApp session")
        bind_tenant(session, tenant_id)
    row = session.scalar(select(WidgetLead).where(WidgetLead.whatsapp_token == whatsapp_token))
    if row is None:
        raise not_found("WhatsApp session")
    tenant = session.get(Tenant, row.tenant_id)
    ts = session.get(TenantSettings, row.tenant_id)
    return {
        "brand_name": ts.brand_name if ts and ts.brand_name else (tenant.name if tenant else "Auto Advisor"),
        "lead": lead_view(row),
    }


def self_serve_signup(
    session: Session,
    *,
    company_name: str,
    admin_name: str,
    admin_email: str,
    market: str,
    whatsapp_number: str | None,
    plan: str,
    cid: str | None,
) -> dict[str, Any]:
    """Self-serve dealership / auto-broker 14-day trial onboarding: creates isolated tenant, white-label settings,
    embeddable widget key, starter regional policy (PUBLISHED), and tenant_admin user."""
    from app.application import admin as admin_svc
    from app.infrastructure.models import AuditEvent, Membership
    from app.seed.seed import POLICY_DIR

    markets = {
        "GB": ("GBP", "GB", "en-GB", "uk_pcp", "UK-AUTO-PCP-2026.1.json"),
        "AE": ("AED", "AE", "en-AE", "uae_murabaha", "UAE-AUTO-MUR-2026.1.json"),
        "AU": ("AUD", "AU", "en-AU", "au_novated", "AU-AUTO-NOV-2026.1.json"),
        "US": ("USD", "US", "en-US", "standard_loan", "UK-AUTO-PCP-2026.1.json"),
        "CA": ("CAD", "CA", "en-CA", "standard_loan", "UK-AUTO-PCP-2026.1.json"),
        "IN": ("INR", "IN", "en-IN", "standard_loan", "NW-AUTO-STD-2026.1.json"),
    }
    if market not in markets:
        raise unprocessable("INVALID_MARKET", f"Market must be one of {', '.join(markets)}")
    if plan not in PLANS:
        raise unprocessable("INVALID_PLAN", f"Plan must be one of {', '.join(PLANS)}")

    currency, jurisdiction, locale, structure, tpl_file = markets[market]
    slug = re.sub(r"[^a-z0-9]+", "-", company_name.lower()).strip("-")[:24] or "dealer"
    tenant_id = f"t-{slug}-{new_id()[:6]}"
    widget_key = f"wk_{slug[:12]}_{secrets.token_hex(6)}"

    user = admin_svc._find_or_create_staff_user(session, admin_email, admin_name)
    tenant = Tenant(
        id=tenant_id,
        name=company_name.strip()[:200],
        kind="lender",
        status="ACTIVE",
        default_product="new-car-fixed",
        currency=currency,
        jurisdiction=jurisdiction,
    )
    session.add(tenant)
    session.flush()

    ts = TenantSettings(
        tenant_id=tenant.id,
        brand_name=tenant.name,
        primary_color="#2b3ab0",
        cooling_off_days=3,
        widget_public_key=widget_key,
        whatsapp_number=(whatsapp_number or "").strip()[:32] or None,
        default_locale=locale,
        default_financing_structure=structure,
        subscription_plan=plan,
        subscription_status="TRIALING",
        regulatory_entity=f"{tenant.name} (self-serve trial)",
        updated_by=user.id,
    )
    session.add(ts)
    for role in ("tenant_admin", "loan_officer", "policy_admin"):
        session.add(Membership(user_id=user.id, tenant_id=tenant.id, role=role))
    session.flush()

    bind_tenant(session, tenant.id)
    source = PolicyDocument.model_validate_json((POLICY_DIR / tpl_file).read_text("utf-8"))
    policy_code = f"{slug.upper().replace('-', '')[:12]}-AUTO"
    doc = PolicyDocument.model_validate({
        **source.model_dump(mode="json"),
        "lender_name": tenant.name,
        "currency": currency,
        "jurisdiction": jurisdiction,
        "synthetic": False,
        "version": "1.0",
        "policy_code": policy_code,
    })
    body = svc.canonical_json(doc.model_dump(mode="json"))
    pv = PolicyVersion(
        tenant_id=tenant.id,
        policy_code=doc.policy_code,
        version=doc.version,
        product=doc.product,
        status="PUBLISHED",
        document_json=body,
        content_sha256=svc.sha256(body),
        effective_from=doc.effective_from,
        effective_to=doc.effective_to,
        created_by=user.id,
        published_by=user.id,
        published_at=utcnow(),
    )
    session.add(pv)
    session.add(AuditEvent(
        tenant_id=tenant.id,
        actor_user_id=user.id,
        action="tenant.self_serve_signup",
        entity_type="tenant",
        entity_id=tenant.id,
        correlation_id=cid,
        details_json=json.dumps({"market": market, "plan": plan, "widget_key": widget_key}, sort_keys=True),
    ))
    session.flush()
    return {
        "tenant_id": tenant.id,
        "brand_name": ts.brand_name,
        "admin_user_id": user.id,
        "admin_email": user.email,
        "currency": currency,
        "jurisdiction": jurisdiction,
        "default_structure": structure,
        "subscription_plan": plan,
        "subscription_status": "TRIALING",
        "widget_public_key": widget_key,
        "policy_version_id": pv.id,
        "embed_url": f"/embed/{widget_key}",
    }


def build_nocode_policy_document(data: dict[str, Any], lender_name: str, currency: str, jurisdiction: str) -> PolicyDocument:
    """Builds a fully clause-grounded `PolicyDocument` from the No-Code Visual Rate Sheet & Rules Editor."""
    code = str(data["policy_code"]).upper().strip()
    version = str(data["version"]).strip()
    product = data.get("product")
    if not product or product == "new-car-fixed":
        product = code.lower()
    clauses = [
        {"id": f"{code}-1", "section": "1", "page": 1, "title": "Credit score",
         "text": f"Minimum credit score {data['min_credit_score']} from {', '.join(data['accepted_bureaus'])}."},
        {"id": f"{code}-2", "section": "2", "page": 1, "title": "Minimum income",
         "text": f"Minimum qualifying monthly income {currency} {data['min_monthly_income']}."},
        {"id": f"{code}-3", "section": "3", "page": 1, "title": "Employment",
         "text": f"Salaried min {data['salaried_min_months']} months; self-employed min {data['self_employed_min_months']} months."},
        {"id": f"{code}-4", "section": "4", "page": 1, "title": "Debt-to-income & active loans",
         "text": f"Maximum DTI/DSR ratio {data['max_dti_ratio']} and maximum {data['max_active_loans']} active loans."},
        {"id": f"{code}-5", "section": "5", "page": 1, "title": "Rate tiers",
         "text": "; ".join(f"{b['min_score']}-{b['max_score']} at {b['annual_rate']}" for b in data["rate_bands"]) + "."},
        {"id": f"{code}-6", "section": "6", "page": 1, "title": "Term, principal & LTV",
         "text": (f"Tenure {data['min_tenure_months']}-{data['max_tenure_months']} months; principal {currency} "
                  f"{data['min_principal']}-{data['max_principal']}; max LTV {data['max_ltv_ratio']} of on-road price.")},
        {"id": f"{code}-7", "section": "7", "page": 1, "title": "Fees, vehicles & rounding",
         "text": (f"Upfront fee rate {data['fee_rate']} (min {data['fee_min']}, max {data['fee_max']}). "
                  f"Excluded categories: {', '.join(data.get('excluded_categories', ['commercial'])) or 'none'}." )},
    ]
    doc_dict = {
        "schema_version": "1",
        "policy_code": code,
        "version": version,
        "lender_name": data.get("lender_name") or lender_name,
        "product": product,
        "currency": data.get("currency") or currency,
        "jurisdiction": data.get("jurisdiction") or jurisdiction,
        "effective_from": data["effective_from"],
        "effective_to": data.get("effective_to"),
        "source_document": f"nocode://{code}/{version}",
        "synthetic": False,
        "clauses": clauses,
        "rules": {
            "credit_score": {"clause": f"{code}-1", "min_score": data["min_credit_score"],
                             "accepted_providers": data["accepted_bureaus"]},
            "income": {"clause": f"{code}-2", "min_monthly_income": str(data["min_monthly_income"])},
            "employment": {
                "clause": f"{code}-3",
                "allowed_categories": ["salaried", "self_employed"],
                "min_months": {
                    "salaried": int(data["salaried_min_months"]),
                    "self_employed": int(data["self_employed_min_months"]),
                },
            },
            "debt_service": {"clause": f"{code}-4", "max_ratio": str(data["max_dti_ratio"])},
            "interest_rate": {
                "clause": f"{code}-5",
                "basis": "nominal_annual_monthly_compounding",
                "bands": [
                    {"min_score": int(b["min_score"]), "max_score": int(b["max_score"]), "annual_rate": str(b["annual_rate"])}
                    for b in data["rate_bands"]
                ],
            },
            "tenure": {"clause": f"{code}-6", "min_months": int(data["min_tenure_months"]),
                       "max_months": int(data["max_tenure_months"])},
            "principal": {"clause": f"{code}-6", "min_amount": str(data["min_principal"]),
                          "max_amount": str(data["max_principal"])},
            "ltv": {"clause": f"{code}-6", "max_ratio": str(data["max_ltv_ratio"]), "basis": "on_road_price"},
            "processing_fee": {
                "clause": f"{code}-7",
                "rate": str(data["fee_rate"]),
                "min_amount": str(data["fee_min"]),
                "max_amount": str(data["fee_max"]),
                "financed": False,
            },
            "vehicle": {
                "clause": f"{code}-7",
                "excluded_categories": data.get("excluded_categories", ["commercial"]),
                "max_price_age_days": int(data.get("max_price_age_days", 120)),
            },
            "rounding": {
                "clause": f"{code}-7",
                "emi_step": "0.01",
                "principal_step": str(data.get("principal_step", "100")),
            },
            "active_loans": {"clause": f"{code}-4", "max_active_loans": int(data["max_active_loans"])},
            "credit_risk": None,
        },
    }
    return PolicyDocument.model_validate(doc_dict)


def create_billing_checkout(
    session: Session,
    settings: Settings,
    p: Principal,
    plan: str,
    provider: str,
    cid: str | None,
) -> dict[str, Any]:
    """Creates a Merchant-of-Record (Paddle / Lemon Squeezy) subscription checkout session."""
    p.require("tenant:manage")
    if plan not in PLANS:
        raise unprocessable("INVALID_PLAN", f"Plan must be one of {', '.join(PLANS)}")
    if provider not in ("paddle", "lemonsqueezy"):
        raise unprocessable("INVALID_BILLING_PROVIDER", "Provider must be paddle or lemonsqueezy")
    ts = session.get(TenantSettings, p.tenant_id)
    if ts is None:
        ts = TenantSettings(tenant_id=p.tenant_id, cooling_off_days=3)
        session.add(ts)
    ts.billing_provider = provider
    session.flush()

    checkout_url = f"https://sandbox-checkout.{provider}.com/pay/{plan}?tenant={p.tenant_id}"
    mode = "sandbox"
    try:
        cfg = resolve_integration(session, settings, p.tenant_id, "billing_mor")
        mode = cfg.mode
        if cfg.provider == "http" and cfg.config.get("checkout_url"):
            checkout_url = f"{str(cfg.config['checkout_url']).rstrip('/')}?plan={plan}&tenant={p.tenant_id}"
    except IntegrationNotConfigured:
        pass
    svc.audit(session, p, "billing.checkout_created", "tenant", p.tenant_id, {"plan": plan, "provider": provider}, cid)
    return {
        "tenant_id": p.tenant_id,
        "plan": plan,
        "plan_details": PLANS[plan],
        "provider": provider,
        "mode": mode,
        "merchant_of_record_tax_handled": True,
        "checkout_url": checkout_url,
    }


def apply_billing_webhook(
    session: Session,
    tenant_id: str,
    event_type: str,
    plan: str,
    subscription_id: str,
    customer_id: str | None,
    provider: str,
    cid: str | None,
) -> dict[str, Any]:
    if plan not in PLANS:
        raise unprocessable("INVALID_PLAN", f"Unknown plan {plan}")
    ts = session.get(TenantSettings, tenant_id)
    if ts is None:
        ts = TenantSettings(tenant_id=tenant_id, cooling_off_days=3)
        session.add(ts)
    status_map = {
        "subscription.activated": "ACTIVE",
        "subscription.updated": "ACTIVE",
        "subscription.past_due": "PAST_DUE",
        "subscription.canceled": "CANCELED",
    }
    if event_type not in status_map:
        raise unprocessable("INVALID_BILLING_EVENT", f"Unsupported billing event {event_type}")
    ts.subscription_plan = plan
    ts.subscription_status = status_map[event_type]
    ts.billing_provider = provider
    ts.billing_subscription_id = subscription_id[:128]
    if customer_id:
        ts.billing_customer_id = customer_id[:128]
    ts.updated_at = utcnow()
    session.flush()
    return {
        "tenant_id": tenant_id,
        "subscription_plan": ts.subscription_plan,
        "subscription_status": ts.subscription_status,
        "billing_provider": ts.billing_provider,
        "billing_subscription_id": ts.billing_subscription_id,
    }


def embed_script_js(api_public_url: str, widget_key: str, primary_color: str, brand_name: str) -> str:
    """5-minute lightweight JS widget (<script>) that mounts a floating button + responsive iframe modal on any dealer site."""
    safe_brand = json.dumps(brand_name)
    safe_color = json.dumps(primary_color or "#2b3ab0")
    safe_base = json.dumps(api_public_url.rstrip("/"))
    safe_key = json.dumps(widget_key)
    return f"""(function(){{
  if(window.__vlaWidgetLoaded)return;window.__vlaWidgetLoaded=true;
  var scriptEl=document.currentScript;
  var scriptOrigin=scriptEl&&scriptEl.src?new URL(scriptEl.src,window.location.href).origin:{safe_base};
  var uiOrigin=(scriptEl&&scriptEl.getAttribute("data-ui-origin"))||scriptOrigin;
  var apiBase=(scriptEl&&scriptEl.getAttribute("data-api-base"))||(uiOrigin.replace(/\\/$/,"")+"/api/widget");
  var key={safe_key},brand={safe_brand},color={safe_color};
  var btn=document.createElement("button");
  btn.type="button";
  btn.textContent="Check Finance & Monthly Payment • "+brand;
  btn.style.cssText="position:fixed;right:20px;bottom:20px;z-index:999998;background:"+color+";color:#fff;border:0;border-radius:999px;padding:13px 20px;font:600 14px/1.2 system-ui,sans-serif;box-shadow:0 10px 28px rgba(0,0,0,.22);cursor:pointer";
  var modal=document.createElement("div");
  modal.style.cssText="display:none;position:fixed;inset:0;z-index:999999;background:rgba(15,23,42,.55);align-items:center;justify-content:center;padding:16px";
  var box=document.createElement("div");
  box.style.cssText="position:relative;width:100%;max-width:940px;height:86vh;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,.35)";
  var close=document.createElement("button");
  close.type="button";close.innerHTML="&times;";close.setAttribute("aria-label","Close finance advisor");
  close.style.cssText="position:absolute;top:10px;right:12px;z-index:2;width:34px;height:34px;border-radius:50%;border:0;background:rgba(15,23,42,.08);font-size:22px;cursor:pointer";
  var frame=document.createElement("iframe");
  frame.title=brand+" AI Finance Pre-Qualification";
  frame.style.cssText="width:100%;height:100%;border:0";
  close.onclick=function(){{modal.style.display="none";}};
  modal.onclick=function(e){{if(e.target===modal)modal.style.display="none";}};
  btn.onclick=function(){{
    if(!frame.src)frame.src=uiOrigin.replace(/\\/$/,"")+"/embed/"+encodeURIComponent(key)+"?api="+encodeURIComponent(apiBase);
    modal.style.display="flex";
  }};
  box.appendChild(close);box.appendChild(frame);modal.appendChild(box);
  document.body.appendChild(btn);document.body.appendChild(modal);
}})();
"""
