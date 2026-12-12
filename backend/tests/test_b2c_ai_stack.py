"""Tests for B2C registration/subscriptions, demo vs production mode separation,
LangGraph/LangChain/PyTorch/HuggingFace AI stack, Vector DB, Redis cache, and Snowflake BullMQ sync."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings, production_problems
from app.infrastructure.cache import build_cache
from app.infrastructure.snowflake_wh import TOPIC_SNOWFLAKE_SYNC
from app.ml.pytorch_model import PyTorchEligibilityModel
from app.rag.vector_db import PgVectorDB, VectorRecord
from app.worker import handle as worker_handle


def test_demo_vs_production_runtime_guard(tmp_path: Path) -> None:
    assert production_problems(Settings(app_env="demo")) == []
    assert production_problems(Settings(app_env="development")) == []

    prod_bad = Settings(
        app_env="production",
        database_url=f"sqlite:///{tmp_path / 'bad.db'}",
        vector_store_backend="local",
    )
    problems = production_problems(prod_bad)
    assert any("B2C_JWT_SECRET" in p for p in problems)
    assert any("VECTOR_STORE_BACKEND" in p for p in problems)
    assert any("REDIS_CACHE_URL" in p for p in problems)


def test_runtime_config_and_ai_stack_status(client: TestClient) -> None:
    cfg = client.get("/v1/runtime/config")
    assert cfg.status_code == 200, cfg.text
    body = cfg.json()
    assert body["is_demo"] is True
    assert body["features"]["b2c_registration"] is True
    assert body["features"]["langgraph_advisor"] is True

    stack = client.get("/v1/ai/stack-status")
    assert stack.status_code == 200, stack.text
    sbody = stack.json()
    assert "langchain" in sbody["ai"]
    assert "langgraph" in sbody["ai"]
    assert "pytorch" in sbody["ai"]
    assert "huggingface" in sbody["ai"]
    assert "snowflake" in sbody
    assert "aws" in sbody


def test_b2c_register_login_advisor_quota_and_stripe_webhook(
    make_settings, explainer, document_ai, risk_model
) -> None:
    from app.main import create_app

    webhook_secret = "whsec_test_b2c_stripe_secret_123456"
    app = create_app(
        make_settings(stripe_webhook_secret=webhook_secret),
        explainer=explainer,
        document_ai=document_ai,
        eligibility_model=risk_model,
    )
    try:
        with TestClient(app) as c:
            # 1. Register
            reg = c.post(
                "/v1/b2c/register",
                json={
                    "email": "buyer@example.com",
                    "password": "StrongPassword123!",
                    "full_name": "Jordan Buyer",
                    "country_code": "US",
                    "currency": "USD",
                },
            )
            assert reg.status_code == 201, reg.text
            token = reg.json()["access_token"]
            customer_id = reg.json()["customer"]["id"]
            assert reg.json()["customer"]["subscription_tier"] == "FREE"
            assert reg.json()["customer"]["monthly_ai_runs_limit"] == 5

            # Duplicate email fails with 409
            dup = c.post(
                "/v1/b2c/register",
                json={
                    "email": "buyer@example.com",
                    "password": "StrongPassword123!",
                    "full_name": "Duplicate",
                },
            )
            assert dup.status_code == 409

            # 2. Login
            login = c.post(
                "/v1/b2c/login",
                json={"email": "buyer@example.com", "password": "StrongPassword123!"},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {token}"}

            # 3. Run real-time LangGraph + PyTorch + Vector DB RAG advisor
            adv = c.post(
                "/v1/b2c/advisor",
                headers=headers,
                json={
                    "age": 34,
                    "credit_score": 680,
                    "monthly_income": "4500",
                    "existing_emi": "1400",
                    "employment_months": 36,
                    "vehicle_price": "48000",
                    "down_payment": "2000",
                    "tenure_months": 60,
                    "annual_rate": "8.5",
                    "currency": "USD",
                    "financing_mode": "STANDARD_LOAN",
                    "is_ev": True,
                },
            )
            assert adv.status_code == 200, adv.text
            advisor = adv.json()["advisor"]
            nodes = [t["node"] for t in advisor["graph_trace"]]
            assert "intake" in nodes
            assert "ml_ensemble_score" in nodes
            assert "policy_and_finance" in nodes
            assert "vector_rag_explain" in nodes
            assert "approval_rescue" in nodes
            assert "synthesize" in nodes
            assert len(advisor["rescue_paths"]) == 3
            assert advisor["ev_comparison"] is not None
            assert adv.json()["account"]["monthly_ai_runs_used"] == 1

            # 4. Exhaust remaining 4 FREE quota runs -> 6th run hits 402
            for _ in range(4):
                r = c.post(
                    "/v1/b2c/advisor",
                    headers=headers,
                    json={"monthly_income": "8000", "vehicle_price": "30000", "down_payment": "6000"},
                )
                assert r.status_code == 200
            blocked = c.post(
                "/v1/b2c/advisor",
                headers=headers,
                json={"monthly_income": "8000", "vehicle_price": "30000", "down_payment": "6000"},
            )
            assert blocked.status_code == 402

            # 5. Upgrade via signed Stripe webhook -> quota unlocked to PRO
            event_payload = json.dumps({
                "id": "evt_test_upgrade_pro_1",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "customer": "cus_123",
                        "subscription": "sub_123",
                        "metadata": {"customer_id": customer_id, "tier": "PRO"},
                    }
                },
            }).encode("utf-8")
            ts = "1733400000"
            sig = hmac.new(webhook_secret.encode(), f"{ts}.".encode() + event_payload, hashlib.sha256).hexdigest()
            wh = c.post(
                "/v1/b2c/webhooks/stripe",
                content=event_payload,
                headers={"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"},
            )
            assert wh.status_code == 200, wh.text
            assert wh.json()["applied"] is True
            assert wh.json()["customer"]["subscription_tier"] == "PRO"
            assert wh.json()["customer"]["monthly_ai_runs_limit"] == 10000

            # Now advisor succeeds again on PRO
            after = c.post(
                "/v1/b2c/advisor",
                headers=headers,
                json={"monthly_income": "8000", "vehicle_price": "30000", "down_payment": "6000"},
            )
            assert after.status_code == 200

            # 6. Password reset flow + billing portal + monthly quota reset
            req_reset = c.post("/v1/b2c/password-reset/request", json={"email": "buyer@example.com"})
            assert req_reset.status_code == 200 and req_reset.json().get("dev_reset_token")
            conf_reset = c.post(
                "/v1/b2c/password-reset/confirm",
                json={"token": req_reset.json()["dev_reset_token"], "new_password": "NewStrongPassword456!"},
            )
            assert conf_reset.status_code == 200
            new_login = c.post(
                "/v1/b2c/login",
                json={"email": "buyer@example.com", "password": "NewStrongPassword456!"},
            )
            assert new_login.status_code == 200

            portal = c.post("/v1/b2c/billing-portal", headers=headers, json={"return_url": "http://localhost:3000/pricing"})
            assert portal.status_code == 200 and portal.json()["portal_url"]

            from app.application.b2c import reset_monthly_quotas

            with app.state.session_factory() as s:
                assert reset_monthly_quotas(s) >= 1
                s.commit()
            me_after = c.get("/v1/b2c/me", headers=headers)
            assert me_after.status_code == 200 and me_after.json()["monthly_ai_runs_used"] == 0
    finally:
        app.state.engine.dispose()


def test_pytorch_model_cache_pgvector_and_snowflake_worker(client: TestClient) -> None:
    pt = PyTorchEligibilityModel.load_or_default()
    p_good = pt.predict_proba({"age": 38, "credit_score": 790, "monthly_income": 140000, "existing_emi": 5000,
                               "employment_months": 60, "requested_amount": 700000, "down_payment": 300000})
    p_bad = pt.predict_proba({"age": 22, "credit_score": 520, "monthly_income": 25000, "existing_emi": 15000,
                              "employment_months": 3, "requested_amount": 1500000, "down_payment": 50000})
    assert 0.0 < p_bad < 1.0 and 0.0 < p_good < 1.0

    cache = build_cache(None)
    cache.set_json("k1", {"ok": True}, ttl_seconds=60)
    assert cache.get_json("k1") == {"ok": True}

    vdb = PgVectorDB()
    with client.app.state.session_factory() as s:
        vdb.upsert(
            s,
            [
                VectorRecord(id="v1", tenant_id="t-demo", kind="policy", text="Min credit score is 660",
                             vector=[1.0, 0.0, 0.0], metadata={"section": "3.1"}),
                VectorRecord(id="v2", tenant_id="t-demo", kind="policy", text="Max LTV is 85%",
                             vector=[0.0, 1.0, 0.0], metadata={"section": "4.2"}),
            ],
        )
        s.commit()
        hits = vdb.search(s, [0.95, 0.05, 0.0], tenant_id="t-demo", kind="policy", limit=1)
        assert len(hits) == 1 and hits[0].id == "v1"

        from app.ai.langchain_rag import PolicyVectorRetriever

        retriever = PolicyVectorRetriever(knowledge=None, k=2, vector_db=vdb, session=s)
        retrieved = retriever.invoke("credit score 660", kind="policy", tenant_id="t-demo")
        assert len(retrieved) >= 1 and retrieved[0].metadata["vector_backend"] == "pgvector"

    outcome = worker_handle(
        client.app.state.session_factory,
        client.app.state.document_store,
        client.app.state.document_ai,
        client.app.state.quota,
        "job-sf-1",
        TOPIC_SNOWFLAKE_SYNC,
        {"v": 1, "tenant_id": "t-demo", "table": "VLA_DECISIONS", "record": {"decision_id": "d1"}},
        True,
        settings=client.app.state.settings,
    )
    assert outcome == "noop"


def test_public_quote_audit_gate_calculators_and_razorpay_webhook(
    make_settings, explainer, document_ai, risk_model
) -> None:
    from app.main import create_app

    rzp_secret = "rzp_whsec_test_123456"
    app = create_app(
        make_settings(razorpay_webhook_secret=rzp_secret),
        explainer=explainer,
        document_ai=document_ai,
        eligibility_model=risk_model,
    )
    try:
        with TestClient(app) as c:
            # 1. Public markets, calculator, and approval-odds work with zero login
            assert c.get("/v1/public/markets").status_code == 200
            calc = c.post(
                "/v1/public/calculator",
                json={
                    "market": "GB",
                    "structure": "uk_pcp",
                    "vehicle_price": "32000",
                    "down_payment": "3500",
                    "tenure_months": 48,
                    "include_ev_comparison": True,
                },
            )
            assert calc.status_code == 200, calc.text
            assert calc.json()["ev_comparison"] is not None

            odds = c.post(
                "/v1/public/approval-odds",
                json={
                    "market": "US",
                    "credit_score": 740,
                    "monthly_income": "9000",
                    "existing_monthly_debt": "500",
                    "vehicle_price": "36000",
                    "down_payment": "6000",
                },
            )
            assert odds.status_code == 200 and odds.json()["approval_odds"] == "HIGH"

            # 2. Public dealer quote audit allows 2 free checks, then gates 3rd with 402
            q_body = {
                "market": "US",
                "credit_score": 740,
                "vehicle_price": "38000",
                "down_payment": "4000",
                "tenure_months": 60,
                "quoted_apr_percent": "10.5",
                "quoted_monthly_payment": "790",
                "quoted_addons_total": "2000",
            }
            r1 = c.post("/v1/public/quote-audit", json=q_body)
            assert r1.status_code == 200 and r1.json()["remaining_free_audits"] == 1
            r2 = c.post("/v1/public/quote-audit", json=q_body)
            assert r2.status_code == 200 and r2.json()["remaining_free_audits"] == 0
            r3 = c.post("/v1/public/quote-audit", json=q_body)
            assert r3.status_code == 402

            # 3. Register B2C buyer & activate 30-Day Car Buyer Pass via signed Razorpay webhook
            reg = c.post(
                "/v1/b2c/register",
                json={"email": "india.buyer@example.com", "password": "StrongPassword123!", "full_name": "Arjun",
                      "country_code": "IN", "currency": "INR"},
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            cid = reg.json()["customer"]["id"]

            rzp_payload = json.dumps({
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_test_999",
                            "order_id": "order_test_999",
                            "email": "india.buyer@example.com",
                            "notes": {"customer_id": cid, "tier": "BUYER_PASS_30D"},
                        }
                    }
                },
            }).encode("utf-8")
            rzp_sig = hmac.new(rzp_secret.encode(), rzp_payload, hashlib.sha256).hexdigest()
            wh = c.post(
                "/v1/b2c/webhooks/razorpay",
                content=rzp_payload,
                headers={"X-Razorpay-Signature": rzp_sig, "Content-Type": "application/json"},
            )
            assert wh.status_code == 200, wh.text
            assert wh.json()["customer"]["subscription_tier"] == "BUYER_PASS_30D"

            # Now quote audit + PDF audit are unlocked with full AI negotiation script
            unlocked = c.post("/v1/public/quote-audit", json=q_body, headers={"Authorization": f"Bearer {token}"})
            assert unlocked.status_code == 200 and unlocked.json()["unlocked_full_report"] is True
            assert unlocked.json()["negotiation_script"] is not None

            pdf_res = c.post(
                "/v1/public/quote-audit/pdf",
                files={"file": ("dealer-quote.pdf", b"%PDF-1.7\nMonthly $790 APR 10.5%\n", "application/pdf")},
                data={"market": "US", "credit_score": "740"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert pdf_res.status_code == 200, pdf_res.text
    finally:
        app.state.engine.dispose()
