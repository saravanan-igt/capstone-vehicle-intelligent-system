"""B2C Consumer Auth, Subscription Billing, Runtime Environment Config, and Real-Time LangGraph AI Advisor API."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.langchain_rag import LANGCHAIN_AVAILABLE
from app.ai.langgraph_advisor import LANGGRAPH_AVAILABLE, run_advisor_graph
from app.api.deps import correlation_id, get_session
from app.application import b2c
from app.application.errors import AppError
from app.infrastructure.models import B2CCustomer
from app.infrastructure.snowflake_wh import SnowflakeWarehouse, enqueue_snowflake_sync, hash_pii_id
from app.ml.pytorch_model import TORCH_AVAILABLE

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
CidDep = Annotated[str | None, Depends(correlation_id)]


def _current_b2c_customer(
    request: Request,
    session: SessionDep,
    authorization: str | None = Header(default=None),
    x_b2c_token: str | None = Header(default=None),
) -> B2CCustomer:
    token = x_b2c_token
    if not token and authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    if not token:
        raise AppError(401, "UNAUTHENTICATED", "Sign in to your B2C account to access this endpoint")
    claims = b2c.verify_b2c_token(token, request.app.state.settings)
    customer = session.get(B2CCustomer, claims["sub"])
    if customer is None:
        raise AppError(401, "UNAUTHENTICATED", "Account not found")
    return customer


B2CCustomerDep = Annotated[B2CCustomer, Depends(_current_b2c_customer)]


class B2CRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    country_code: str = Field(default="US", min_length=2, max_length=8)
    currency: str = Field(default="USD", min_length=3, max_length=8)


class B2CLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class B2CCheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tier: Literal["BUYER_PASS_30D", "PLUS", "PRO"]
    provider: Literal["stripe", "razorpay"] | None = None
    success_url: str = Field(default="http://localhost:3000/pricing?upgraded=1", max_length=512)
    cancel_url: str = Field(default="http://localhost:3000/pricing?canceled=1", max_length=512)


class B2CPasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=320)


class B2CPasswordResetConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=2048)
    new_password: str = Field(min_length=8, max_length=128)


class B2CBillingPortalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    return_url: str = Field(default="http://localhost:3000/pricing", max_length=512)


class AdvisorGraphRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    age: int = Field(default=32, ge=18, le=85)
    credit_score: int = Field(default=720, ge=300, le=900)
    monthly_income: Decimal = Field(gt=0)
    existing_emi: Decimal = Field(default=Decimal("0"), ge=0)
    employment_months: int = Field(default=24, ge=0, le=600)
    vehicle_price: Decimal = Field(gt=0)
    down_payment: Decimal = Field(default=Decimal("0"), ge=0)
    tenure_months: int = Field(default=60, ge=12, le=96)
    annual_rate: Decimal = Field(default=Decimal("7.9"), gt=0, le=35)
    currency: str = Field(default="USD", min_length=3, max_length=8)
    financing_mode: str = Field(default="STANDARD_LOAN", max_length=32)
    is_ev: bool = False
    question: str = Field(
        default="Evaluate my eligibility, show monthly cost, and suggest approval rescue options if needed.",
        max_length=1000,
    )


@router.get("/runtime/config", tags=["runtime"])
def runtime_config(request: Request) -> dict[str, Any]:
    """Authoritative runtime mode descriptor so frontends strictly hide demo features in production."""
    s = request.app.state.settings
    is_demo = s.is_demo
    return {
        "app_env": s.app_env,
        "is_demo": is_demo,
        "is_production": s.is_production,
        "auth_mode": s.auth_mode,
        "features": {
            "demo_login": is_demo and s.auth_mode == "dev",
            "demo_banners": is_demo,
            "synthetic_seed_notice": is_demo,
            "b2c_registration": True,
            "b2c_subscriptions": True,
            "langgraph_advisor": True,
            "pytorch_ensemble": True,
            "huggingface_embeddings": True,
            "vector_db_backend": s.vector_store_backend,
            "redis_cache": bool(s.redis_cache_url),
            "bullmq_worker": bool(s.redis_queue_url),
            "snowflake_sync": s.snowflake_enabled,
            "aws_s3_storage": s.storage_backend == "s3",
        },
        "plans": list(b2c.B2C_PLANS.values()),
    }


@router.get("/ai/stack-status", tags=["ai"])
def ai_stack_status(request: Request) -> dict[str, Any]:
    """Live diagnostic status of the AI, Vector DB, Redis/BullMQ, Snowflake, and AWS stack."""
    s = request.app.state.settings
    cache = getattr(request.app.state, "cache", None)
    vdb = getattr(request.app.state, "vector_db", None)
    pt = getattr(request.app.state, "pytorch_model", None)
    sf = SnowflakeWarehouse(s)
    return {
        "app_env": s.app_env,
        "ai": {
            "langchain": {"enabled": True, "package_installed": LANGCHAIN_AVAILABLE},
            "langgraph": {"enabled": s.ai_orchestrator == "langgraph", "package_installed": LANGGRAPH_AVAILABLE},
            "pytorch": pt.info() if pt else {"torch_installed": TORCH_AVAILABLE},
            "huggingface": {"model": s.hf_embedding_model, "provider": s.embedding_provider},
            "gemini": {"configured": bool(s.gemini_api_key), "model": s.gemini_model},
        },
        "vector_db": vdb.health() if vdb else {"backend": s.vector_store_backend, "reachable": True},
        "redis_cache": cache.health() if cache else {"backend": "memory", "reachable": True},
        "bullmq": {"configured": bool(s.redis_queue_url), "document_processing": s.document_processing},
        "snowflake": sf.health(),
        "aws": {
            "region": s.s3_region,
            "storage_backend": s.storage_backend,
            "s3_bucket": s.s3_bucket if s.storage_backend == "s3" else None,
            "kms_enabled": bool(s.s3_kms_key_id),
            "secrets_manager": bool(s.aws_secrets_manager_secret_id),
            "ses_email": bool(s.aws_ses_from_email),
        },
    }


@router.get("/b2c/plans", tags=["b2c"])
def list_b2c_plans() -> list[dict[str, Any]]:
    return list(b2c.B2C_PLANS.values())


@router.post("/b2c/register", status_code=201, tags=["b2c"])
def b2c_register(body: B2CRegisterRequest, request: Request, session: SessionDep) -> dict[str, Any]:
    result = b2c.register_customer(
        session,
        request.app.state.settings,
        email=body.email,
        password=body.password,
        full_name=body.full_name,
        country_code=body.country_code,
        currency=body.currency,
    )
    session.commit()
    return result


@router.post("/b2c/login", tags=["b2c"])
def b2c_login(body: B2CLoginRequest, request: Request, session: SessionDep) -> dict[str, Any]:
    return b2c.login_customer(session, request.app.state.settings, email=body.email, password=body.password)


@router.get("/b2c/me", tags=["b2c"])
def b2c_me(customer: B2CCustomerDep) -> dict[str, Any]:
    return b2c.customer_view(customer)


@router.post("/b2c/checkout", tags=["b2c"])
def b2c_checkout(body: B2CCheckoutRequest, request: Request, customer: B2CCustomerDep,
                 session: SessionDep) -> dict[str, Any]:
    res = b2c.create_checkout(
        session,
        request.app.state.settings,
        customer,
        tier=body.tier,
        provider=body.provider,
        success_url=body.success_url,
        cancel_url=body.cancel_url,
    )
    session.commit()
    return res


@router.post("/b2c/password-reset/request", tags=["b2c"])
def b2c_password_reset_request(body: B2CPasswordResetRequest, request: Request,
                               session: SessionDep) -> dict[str, Any]:
    return b2c.request_password_reset(session, request.app.state.settings, email=body.email)


@router.post("/b2c/password-reset/confirm", tags=["b2c"])
def b2c_password_reset_confirm(body: B2CPasswordResetConfirm, request: Request,
                               session: SessionDep) -> dict[str, Any]:
    res = b2c.confirm_password_reset(session, request.app.state.settings, token=body.token,
                                     new_password=body.new_password)
    session.commit()
    return res


@router.post("/b2c/billing-portal", tags=["b2c"])
def b2c_billing_portal(body: B2CBillingPortalRequest, request: Request,
                       customer: B2CCustomerDep) -> dict[str, Any]:
    return b2c.create_billing_portal(request.app.state.settings, customer, return_url=body.return_url)


@router.post("/b2c/webhooks/stripe", tags=["b2c"])
async def b2c_stripe_webhook(request: Request, session: SessionDep) -> dict[str, Any]:
    settings = request.app.state.settings
    raw = await request.body()
    sig = request.headers.get("Stripe-Signature", "")
    if settings.stripe_webhook_secret:
        if not b2c.verify_stripe_signature(raw, sig, settings.stripe_webhook_secret):
            raise AppError(401, "INVALID_WEBHOOK_SIGNATURE", "Invalid Stripe webhook signature")
    elif settings.is_production:
        raise AppError(503, "WEBHOOK_SECRET_MISSING", "STRIPE_WEBHOOK_SECRET is required in production")

    event = json.loads(raw.decode("utf-8"))
    event_id = str(event.get("id") or f"evt-{uuid.uuid4().hex[:12]}")
    event_type = str(event.get("type") or "checkout.session.completed")
    obj = (event.get("data") or {}).get("object") or {}
    meta = obj.get("metadata") or {}
    customer_id = meta.get("customer_id") or obj.get("client_reference_id")
    tier = str(meta.get("tier") or "PLUS").upper()
    customer = session.get(B2CCustomer, customer_id) if customer_id else None
    if customer is None:
        raise AppError(404, "CUSTOMER_NOT_FOUND", "B2C customer referenced in webhook does not exist")

    status_map = {
        "checkout.session.completed": "ACTIVE",
        "invoice.paid": "ACTIVE",
        "invoice.payment_failed": "PAST_DUE",
        "customer.subscription.updated": str(obj.get("status") or "ACTIVE").upper(),
        "customer.subscription.deleted": "CANCELED",
    }
    applied = b2c.apply_subscription_change(
        session,
        customer,
        provider="stripe",
        event_id=event_id,
        event_type=event_type,
        tier=tier,
        status=status_map.get(event_type, "ACTIVE"),
        payload=event,
        billing_customer_id=obj.get("customer"),
        billing_subscription_id=obj.get("subscription"),
    )
    session.commit()
    return {"received": True, "applied": applied, "customer": b2c.customer_view(customer)}


@router.post("/b2c/webhooks/razorpay", tags=["b2c"])
async def b2c_razorpay_webhook(request: Request, session: SessionDep) -> dict[str, Any]:
    """Verifies Razorpay HMAC webhook and activates 30-Day Car Buyer Pass / Pro in INR."""
    from app.integrations.payments import verify_razorpay_webhook

    settings = request.app.state.settings
    raw = await request.body()
    sig = request.headers.get("X-Razorpay-Signature", "")
    if settings.razorpay_webhook_secret:
        if not verify_razorpay_webhook(raw, sig, settings.razorpay_webhook_secret):
            raise AppError(401, "INVALID_WEBHOOK_SIGNATURE", "Invalid Razorpay webhook signature")
    elif settings.is_production:
        raise AppError(503, "WEBHOOK_SECRET_MISSING", "RAZORPAY_WEBHOOK_SECRET is required in production")

    event = json.loads(raw.decode("utf-8"))
    event_type = str(event.get("event") or "payment.captured")
    entity = ((event.get("payload") or {}).get("payment") or {}).get("entity") or {}
    notes = entity.get("notes") or {}
    customer_id = notes.get("customer_id")
    tier = str(notes.get("tier") or "BUYER_PASS_30D").upper()
    customer = session.get(B2CCustomer, customer_id) if customer_id else None
    if customer is None:
        raise AppError(404, "CUSTOMER_NOT_FOUND", "B2C customer referenced in Razorpay webhook not found")

    event_id = str(entity.get("id") or f"rzp-{uuid.uuid4().hex[:12]}")
    status = "PAST_DUE" if "failed" in event_type else "ACTIVE"
    applied = b2c.apply_subscription_change(
        session,
        customer,
        provider="razorpay",
        event_id=event_id,
        event_type=event_type,
        tier=tier,
        status=status,
        payload=event,
        billing_customer_id=entity.get("email"),
        billing_subscription_id=entity.get("order_id"),
    )
    session.commit()
    return {"received": True, "applied": applied, "customer": b2c.customer_view(customer)}


@router.post("/b2c/advisor", tags=["b2c", "ai"])
def b2c_run_advisor(body: AdvisorGraphRequest, request: Request, customer: B2CCustomerDep,
                    session: SessionDep, cid: CidDep) -> dict[str, Any]:
    """Runs the stateful LangGraph + PyTorch + LangChain Vector DB advisor for a registered B2C customer."""
    b2c.consume_ai_quota(customer)
    s = request.app.state.settings
    result = run_advisor_graph(
        applicant={
            "age": body.age,
            "credit_score": body.credit_score,
            "monthly_income": float(body.monthly_income),
            "existing_emi": float(body.existing_emi),
            "employment_months": body.employment_months,
        },
        vehicle_price=body.vehicle_price,
        down_payment=body.down_payment,
        tenure_months=body.tenure_months,
        annual_rate=body.annual_rate,
        currency=body.currency,
        financing_mode=body.financing_mode,
        is_ev=body.is_ev,
        question=body.question,
        tenant_id=customer.tenant_id,
        customer_id=customer.id,
        sklearn_model=getattr(request.app.state, "eligibility_model", None),
        pytorch_model=getattr(request.app.state, "pytorch_model", None),
        knowledge=getattr(request.app.state, "knowledge", None),
        vector_db=getattr(request.app.state, "vector_db", None),
        session=session,
        gemini_api_key=s.gemini_api_key if s.ai_enabled else None,
        gemini_model=s.gemini_model,
    )
    enqueue_snowflake_sync(
        session,
        customer.tenant_id,
        "VLA_AI_TRACES",
        {
            "customer_hash": hash_pii_id(customer.id),
            "decision": result["decision"],
            "financing_mode": body.financing_mode,
            "currency": body.currency,
            "ml_probability": (result.get("ml_ensemble") or {}).get("ensemble_probability"),
            "nodes_executed": len(result.get("graph_trace") or []),
        },
        correlation_id=cid,
    )
    session.commit()
    return {
        "advisor": result,
        "account": b2c.customer_view(customer),
    }
