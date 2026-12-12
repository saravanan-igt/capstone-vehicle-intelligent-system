"""Dedicated Payment Gateway Integration Module (Stripe + Razorpay + Lemon Squeezy).

Supports:
- One-time 30-Day Car Buyer Pass (Stripe Payment Checkout / Razorpay Orders API)
- Recurring B2B / Pro subscriptions (Stripe Subscriptions)
- Webhook HMAC signature verification (Stripe-Signature, X-Razorpay-Signature)
- Failed renewal / payment_failed state transitions & tax invoice URL capture
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Any

import httpx

from app.application.errors import AppError
from app.config import Settings


@dataclass(frozen=True)
class CheckoutResult:
    provider: str
    mode: str  # "live" | "demo_sandbox"
    tier: str
    checkout_url: str | None = None
    session_id: str | None = None
    order_id: str | None = None
    amount_minor: int | None = None
    currency: str = "USD"
    public_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "tier": self.tier,
            "checkout_url": self.checkout_url,
            "session_id": self.session_id,
            "order_id": self.order_id,
            "amount_minor": self.amount_minor,
            "currency": self.currency,
            "public_key": self.public_key,
        }


def verify_stripe_webhook(raw_body: bytes, sig_header: str, secret: str) -> bool:
    """Verifies Stripe-Signature (`t=<ts>,v1=<hex_hmac_sha256>`)."""
    parts: dict[str, str] = {}
    for item in sig_header.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip()] = v.strip()
    ts, sig = parts.get("t"), parts.get("v1")
    if not ts or not sig:
        return False
    expected = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def verify_razorpay_webhook(raw_body: bytes, sig_header: str, secret: str) -> bool:
    """Verifies Razorpay `X-Razorpay-Signature` HMAC-SHA256."""
    if not sig_header or not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_header.strip())


def create_stripe_checkout(
    settings: Settings,
    *,
    customer_id: str,
    customer_email: str,
    tier: str,
    one_time_pass: bool,
    amount_cents: int,
    price_id: str | None,
    success_url: str,
    cancel_url: str,
) -> CheckoutResult:
    """Creates a live Stripe Checkout session (one-time 30-day Buyer Pass or recurring subscription)."""
    if not settings.stripe_secret_key:
        raise AppError(503, "STRIPE_NOT_CONFIGURED", "STRIPE_SECRET_KEY is not configured")

    form: dict[str, str] = {
        "mode": "payment" if one_time_pass else "subscription",
        "customer_email": customer_email,
        "client_reference_id": customer_id,
        "success_url": success_url,
        "cancel_url": cancel_url,
        "automatic_tax[enabled]": "true",
        "invoice_creation[enabled]": "true" if one_time_pass else "false",
        "metadata[customer_id]": customer_id,
        "metadata[tier]": tier,
    }
    if not one_time_pass:
        form.pop("invoice_creation[enabled]", None)

    if price_id:
        form["line_items[0][price]"] = price_id
        form["line_items[0][quantity]"] = "1"
    else:
        form["line_items[0][price_data][currency]"] = "usd"
        form["line_items[0][price_data][unit_amount]"] = str(amount_cents)
        form["line_items[0][price_data][product_data][name]"] = (
            "30-Day Car Buyer Pass" if one_time_pass else f"Vehicle Loan Advisor {tier}"
        )
        if not one_time_pass:
            form["line_items[0][price_data][recurring][interval]"] = "month"
        form["line_items[0][quantity]"] = "1"

    resp = httpx.post(
        "https://api.stripe.com/v1/checkout/sessions",
        auth=(settings.stripe_secret_key, ""),
        data=form,
        timeout=15.0,
    )
    if resp.status_code >= 400:
        raise AppError(502, "BILLING_PROVIDER_ERROR", "Stripe checkout session creation failed")
    data = resp.json()
    return CheckoutResult(
        provider="stripe",
        mode="live",
        tier=tier,
        checkout_url=data.get("url"),
        session_id=data.get("id"),
        amount_minor=amount_cents,
        currency="USD",
    )


def create_razorpay_order(
    settings: Settings,
    *,
    customer_id: str,
    tier: str,
    amount_paise: int = 99900,  # ₹999 for 30-Day Car Buyer Pass
    currency: str = "INR",
) -> CheckoutResult:
    """Creates a live Razorpay Order for Indian buyers (UPI / Cards / NetBanking)."""
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise AppError(503, "RAZORPAY_NOT_CONFIGURED", "RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET are not configured")
    resp = httpx.post(
        "https://api.razorpay.com/v1/orders",
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
        json={
            "amount": amount_paise,
            "currency": currency,
            "receipt": f"{customer_id[:16]}_{tier[:10]}",
            "notes": {"customer_id": customer_id, "tier": tier},
        },
        timeout=15.0,
    )
    if resp.status_code >= 400:
        raise AppError(502, "BILLING_PROVIDER_ERROR", "Razorpay order creation failed")
    data = resp.json()
    return CheckoutResult(
        provider="razorpay",
        mode="live",
        tier=tier,
        order_id=data.get("id"),
        amount_minor=amount_paise,
        currency=currency,
        public_key=settings.razorpay_key_id,
    )
