"""B2C consumer registration, password auth, JWT sessions, subscription billing (Stripe/Paddle),
and quota-gated real-time AI advisor execution."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.errors import AppError
from app.config import Settings
from app.infrastructure.aws_runtime import send_ses_email
from app.infrastructure.models import B2CCustomer, B2CSubscriptionEvent, utcnow
from app.infrastructure.snowflake_wh import enqueue_snowflake_sync, hash_pii_id
from app.integrations import payments

B2C_PLANS: dict[str, dict[str, Any]] = {
    "FREE": {
        "tier": "FREE",
        "name": "Free Starter",
        "billing_cycle": "free",
        "price_monthly_usd": 0,
        "price_inr": 0,
        "monthly_ai_runs_limit": 5,
        "features": [
            "2 Free Public Dealer Quote Audits + 5 Account Runs",
            "Global Auto Loan, UK PCP, UAE Murabaha & EV Calculators",
            "Instant DTI & LTV Approval Odds Check",
        ],
    },
    "BUYER_PASS_30D": {
        "tier": "BUYER_PASS_30D",
        "name": "30-Day Car Buyer Pass",
        "billing_cycle": "one_time_30d",
        "price_monthly_usd": 29,
        "price_inr": 999,
        "monthly_ai_runs_limit": 500,
        "features": [
            "One-Time Payment — No Recurring Subscription",
            "Unlimited Real Dealer Quote PDF Audits & Hidden Fee Detection",
            "AI Negotiation Brief & Line-by-Line Counter-Offer Script",
            "Approval-Rescue 3-Path Simulator & Zero-PII Deal Jacket",
        ],
    },
    "PLUS": {
        "tier": "PLUS",
        "name": "Buyer Plus",
        "billing_cycle": "monthly",
        "price_monthly_usd": 19,
        "price_inr": 799,
        "monthly_ai_runs_limit": 100,
        "features": [
            "100 Real-Time LangGraph AI Advisor Runs / month",
            "Approval-Rescue 3-Path Simulator",
            "UK HP/PCP, UAE Murabaha, AU Novated & EV True Cost",
            "Beat My Quote Rival Offer Analyzer",
        ],
    },
    "PRO": {
        "tier": "PRO",
        "name": "Dealer / Broker Pro",
        "billing_cycle": "monthly",
        "price_monthly_usd": 49,
        "price_inr": 2999,
        "monthly_ai_runs_limit": 10000,
        "features": [
            "Unlimited Real-Time AI Advisor & PDF Quote Audits",
            "Embeddable Website Widget (/embed) & Multi-Tenant CRM Webhooks",
            "Multi-Lender Rate Matrix & White-Label Branding",
            "Priority Support & Full Audit Export",
        ],
    },
}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return "pbkdf2_sha256$200000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters_s, salt_b64, dk_b64 = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters_s))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def issue_b2c_token(customer: B2CCustomer, settings: Settings) -> str:
    now = int(time.time())
    payload = {
        "sub": customer.id,
        "email": customer.email,
        "name": customer.full_name,
        "tenant_id": customer.tenant_id,
        "tier": customer.subscription_tier,
        "scope": "b2c_customer",
        "iat": now,
        "exp": now + settings.customer_session_ttl_minutes * 60,
    }
    return jwt.encode(payload, settings.b2c_jwt_secret, algorithm="HS256")


def verify_b2c_token(token: str, settings: Settings) -> dict[str, Any]:
    try:
        claims = jwt.decode(token, settings.b2c_jwt_secret, algorithms=["HS256"])
        if claims.get("scope") != "b2c_customer":
            raise AppError(401, "INVALID_TOKEN", "Invalid B2C customer token scope")
        return dict(claims)
    except AppError:
        raise
    except Exception as exc:
        raise AppError(401, "INVALID_TOKEN", "B2C session token is invalid or expired") from exc


def customer_view(c: B2CCustomer) -> dict[str, Any]:
    plan = B2C_PLANS.get(c.subscription_tier, B2C_PLANS["FREE"])
    return {
        "id": c.id,
        "email": c.email,
        "full_name": c.full_name,
        "country_code": c.country_code,
        "currency": c.currency,
        "subscription_tier": c.subscription_tier,
        "subscription_status": c.subscription_status,
        "billing_provider": c.billing_provider,
        "monthly_ai_runs_used": c.monthly_ai_runs_used,
        "monthly_ai_runs_limit": c.monthly_ai_runs_limit,
        "remaining_ai_runs": max(0, c.monthly_ai_runs_limit - c.monthly_ai_runs_used),
        "plan": plan,
        "current_period_end": c.current_period_end.isoformat() if c.current_period_end else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def register_customer(
    session: Session,
    settings: Settings,
    *,
    email: str,
    password: str,
    full_name: str,
    country_code: str = "US",
    currency: str = "USD",
) -> dict[str, Any]:
    norm_email = email.strip().lower()
    existing = session.scalar(select(B2CCustomer).where(B2CCustomer.email == norm_email))
    if existing is not None:
        raise AppError(409, "EMAIL_ALREADY_REGISTERED", "An account with this email already exists")

    from app.infrastructure.models import Tenant

    tenant_id = settings.b2c_default_tenant_id
    if session.get(Tenant, tenant_id) is None:
        first_tenant = session.scalar(select(Tenant.id).limit(1))
        if first_tenant:
            tenant_id = first_tenant

    cid = f"b2c-{uuid.uuid4().hex[:12]}"
    customer = B2CCustomer(
        id=cid,
        tenant_id=tenant_id,
        email=norm_email,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        country_code=country_code.upper()[:8],
        currency=currency.upper()[:8],
        subscription_tier="FREE",
        subscription_status="ACTIVE",
        monthly_ai_runs_used=0,
        monthly_ai_runs_limit=B2C_PLANS["FREE"]["monthly_ai_runs_limit"],
    )
    session.add(customer)
    session.flush()
    enqueue_snowflake_sync(
        session,
        customer.tenant_id,
        "VLA_B2C_SUBSCRIPTIONS",
        {
            "customer_hash": hash_pii_id(customer.id),
            "event_type": "REGISTERED",
            "subscription_tier": "FREE",
            "subscription_status": "ACTIVE",
            "country_code": customer.country_code,
            "currency": customer.currency,
        },
    )
    send_ses_email(
        customer.email,
        "Welcome to Vehicle Loan Advisor AI",
        f"Hi {customer.full_name}, your account is active on the Free Starter plan.",
        settings.aws_ses_from_email,
        settings.s3_region,
    )
    token = issue_b2c_token(customer, settings)
    return {"access_token": token, "token_type": "Bearer", "customer": customer_view(customer)}


def login_customer(session: Session, settings: Settings, *, email: str, password: str) -> dict[str, Any]:
    norm_email = email.strip().lower()
    customer = session.scalar(select(B2CCustomer).where(B2CCustomer.email == norm_email))
    if customer is None or not verify_password(password, customer.password_hash):
        raise AppError(401, "INVALID_CREDENTIALS", "Invalid email or password")
    token = issue_b2c_token(customer, settings)
    return {"access_token": token, "token_type": "Bearer", "customer": customer_view(customer)}


def create_checkout(
    session: Session,
    settings: Settings,
    customer: B2CCustomer,
    *,
    tier: str,
    success_url: str,
    cancel_url: str,
    provider: str | None = None,
) -> dict[str, Any]:
    tier_u = tier.upper()
    if tier_u not in ("BUYER_PASS_30D", "PLUS", "PRO"):
        raise AppError(400, "INVALID_TIER", "Choose BUYER_PASS_30D, PLUS, or PRO")

    chosen = (provider or settings.b2c_billing_provider or "stripe").lower()
    plan = B2C_PLANS[tier_u]
    one_time = tier_u == "BUYER_PASS_30D"

    # Live Razorpay (India UPI/Cards)
    if chosen == "razorpay" and settings.razorpay_key_id and settings.razorpay_key_secret:
        res = payments.create_razorpay_order(
            settings,
            customer_id=customer.id,
            tier=tier_u,
            amount_paise=int(plan.get("price_inr", 999)) * 100,
            currency="INR",
        )
        return res.to_dict()

    # Live Stripe (Global one-time 30-day Buyer Pass or recurring subscription with automatic tax invoices)
    price_map = {
        "BUYER_PASS_30D": settings.stripe_price_pass_30d,
        "PLUS": settings.stripe_price_plus,
        "PRO": settings.stripe_price_pro,
    }
    if settings.stripe_secret_key:
        res = payments.create_stripe_checkout(
            settings,
            customer_id=customer.id,
            customer_email=customer.email,
            tier=tier_u,
            one_time_pass=one_time,
            amount_cents=int(plan["price_monthly_usd"]) * 100,
            price_id=price_map.get(tier_u),
            success_url=success_url,
            cancel_url=cancel_url,
        )
        return res.to_dict()

    # In production, never auto-activate without a real payment gateway
    if settings.is_production:
        raise AppError(503, "BILLING_NOT_CONFIGURED", "Payment gateway (Stripe/Razorpay) is not configured")

    # In demo/development mode, allow instant sandbox activation so evaluators can test paid tiers end-to-end
    apply_subscription_change(
        session,
        customer,
        provider="demo_sandbox",
        event_id=f"demo-{uuid.uuid4().hex[:12]}",
        event_type="checkout.session.completed",
        tier=tier_u,
        status="ACTIVE",
        payload={"tier": tier_u, "mode": "demo_sandbox"},
    )
    return {
        "provider": "demo_sandbox",
        "mode": "demo_instant_activation",
        "tier": tier_u,
        "checkout_url": success_url,
        "customer": customer_view(customer),
    }


def verify_stripe_signature(raw_body: bytes, sig_header: str, secret: str) -> bool:
    return payments.verify_stripe_webhook(raw_body, sig_header, secret)


def apply_subscription_change(
    session: Session,
    customer: B2CCustomer,
    *,
    provider: str,
    event_id: str,
    event_type: str,
    tier: str,
    status: str,
    payload: dict[str, Any],
    billing_customer_id: str | None = None,
    billing_subscription_id: str | None = None,
) -> bool:
    """Idempotently applies a subscription update and queues a Snowflake analytics sync."""
    if session.get(B2CSubscriptionEvent, event_id) is not None:
        return False
    tier_u = tier.upper() if tier.upper() in B2C_PLANS else "FREE"
    status_u = status.upper()
    customer.subscription_tier = "FREE" if status_u == "CANCELED" else tier_u
    customer.subscription_status = status_u
    customer.billing_provider = provider
    if billing_customer_id:
        customer.billing_customer_id = billing_customer_id
    if billing_subscription_id:
        customer.billing_subscription_id = billing_subscription_id
    customer.monthly_ai_runs_limit = B2C_PLANS[customer.subscription_tier]["monthly_ai_runs_limit"]
    customer.current_period_end = datetime.now(timezone.utc) + timedelta(days=30)
    customer.updated_at = utcnow()
    session.add(
        B2CSubscriptionEvent(
            id=event_id,
            customer_id=customer.id,
            provider=provider,
            event_type=event_type,
            tier=customer.subscription_tier,
            status=status_u,
            payload_json=json.dumps(payload, default=str),
        )
    )
    enqueue_snowflake_sync(
        session,
        customer.tenant_id,
        "VLA_B2C_SUBSCRIPTIONS",
        {
            "customer_hash": hash_pii_id(customer.id),
            "event_type": event_type,
            "subscription_tier": customer.subscription_tier,
            "subscription_status": status_u,
            "country_code": customer.country_code,
            "currency": customer.currency,
        },
    )
    return True


def consume_ai_quota(customer: B2CCustomer) -> None:
    if customer.subscription_status not in ("ACTIVE", "TRIALING"):
        raise AppError(402, "SUBSCRIPTION_INACTIVE", "Your subscription is inactive. Please update billing.")
    if customer.monthly_ai_runs_used >= customer.monthly_ai_runs_limit:
        raise AppError(
            402,
            "AI_QUOTA_EXCEEDED",
            f"Monthly AI quota ({customer.monthly_ai_runs_limit}) reached on {customer.subscription_tier}. "
            "Upgrade to Plus or Pro to continue.",
            {"tier": customer.subscription_tier, "limit": customer.monthly_ai_runs_limit},
        )
    customer.monthly_ai_runs_used += 1
    customer.updated_at = utcnow()


def request_password_reset(session: Session, settings: Settings, *, email: str) -> dict[str, Any]:
    """Generates a 15-minute signed password-reset token and emails it via AWS SES."""
    norm_email = email.strip().lower()
    customer = session.scalar(select(B2CCustomer).where(B2CCustomer.email == norm_email))
    # Always return a generic message to avoid user enumeration
    out: dict[str, Any] = {"sent": True, "message": "If an account exists for that email, a reset link has been sent."}
    if customer is None:
        return out
    now = int(time.time())
    reset_token = jwt.encode(
        {"sub": customer.id, "email": customer.email, "scope": "b2c_password_reset", "iat": now, "exp": now + 900},
        settings.b2c_jwt_secret,
        algorithm="HS256",
    )
    send_ses_email(
        customer.email,
        "Reset your Vehicle Loan Advisor password",
        f"Use this reset token within 15 minutes to set a new password:\n\n{reset_token}",
        settings.aws_ses_from_email,
        settings.s3_region,
    )
    if settings.is_demo:
        out["dev_reset_token"] = reset_token
    return out


def confirm_password_reset(session: Session, settings: Settings, *, token: str, new_password: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(token, settings.b2c_jwt_secret, algorithms=["HS256"])
        if claims.get("scope") != "b2c_password_reset":
            raise AppError(400, "INVALID_RESET_TOKEN", "Invalid password reset token")
    except AppError:
        raise
    except Exception as exc:
        raise AppError(400, "INVALID_RESET_TOKEN", "Password reset token is invalid or expired") from exc

    customer = session.get(B2CCustomer, claims["sub"])
    if customer is None:
        raise AppError(404, "CUSTOMER_NOT_FOUND", "Account not found")
    customer.password_hash = hash_password(new_password)
    customer.updated_at = utcnow()
    return {"reset": True, "email": customer.email}


def create_billing_portal(settings: Settings, customer: B2CCustomer, *, return_url: str) -> dict[str, Any]:
    """Creates a Stripe Customer Portal URL so subscribers can manage cards, invoices, or cancel."""
    if settings.stripe_secret_key and customer.billing_customer_id:
        resp = httpx.post(
            "https://api.stripe.com/v1/billing_portal/sessions",
            auth=(settings.stripe_secret_key, ""),
            data={"customer": customer.billing_customer_id, "return_url": return_url},
            timeout=15.0,
        )
        if resp.status_code >= 400:
            raise AppError(502, "BILLING_PROVIDER_ERROR", "Could not open Stripe billing portal")
        return {"provider": "stripe", "mode": "live", "portal_url": resp.json().get("url")}
    if settings.is_production:
        raise AppError(400, "NO_ACTIVE_BILLING_PROFILE", "No active Stripe billing profile found for this account")
    return {"provider": "demo_sandbox", "mode": "demo", "portal_url": return_url}


def reset_monthly_quotas(session: Session) -> int:
    """Resets monthly_ai_runs_used to 0 for all B2C customers (intended for monthly scheduled cron)."""
    customers = list(session.scalars(select(B2CCustomer)))
    now = utcnow()
    for c in customers:
        c.monthly_ai_runs_used = 0
        c.updated_at = now
    return len(customers)
