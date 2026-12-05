"""End-to-end tests for the Global B2B SaaS capabilities:
- Deterministic Global Financing Modes (UK PCP/HP, UAE Murabaha, AU Chattel & Novated Lease, EV True Cost)
- Approval-Rescue & What-If Simulator (3 deterministic paths)
- Multi-Lender Broker Matrix Engine + No-Code Rate-Sheet Policy Builder
- Embeddable Dealer Widget (`/v1/widget/{key}/*`), GDPR/CCPA/PDPL soft-prequal consent, WhatsApp continuation & CRM sync
- 'Beat My Quote' Rival Offer Analyzer (numeric + uploaded document parsing)
- Zero-PII 'Deal Jacket' Builder (automatic SSN/Aadhaar/PAN/NI/bank account redaction, no raw storage)
- Merchant-of-Record SaaS Billing (Paddle / Lemon Squeezy checkout + HMAC-verified subscription webhooks)."""

import json
from decimal import Decimal

from fastapi.testclient import TestClient

from app.domain.global_finance import balloon_payment, ev_true_monthly_cost, quote_structure
from app.domain.money import emi, monthly_rate_from_nominal_annual
from app.domain.pii import redact_text
from app.integrations import sign_payload
from tests.conftest import as_user

OLIVER_UK = as_user("u-oliver", "t-thames-uk")
TARIQ_UAE = as_user("u-tariq", "t-crescent-ae")
CHLOE_AU = as_user("u-chloe", "t-southern-au")
TARA_ADMIN = as_user("u-tara", "t-northwind")
OMAR_OFFICER = as_user("u-omar", "t-northwind")


def test_deterministic_global_structures_and_ev_true_cost() -> None:
    # Balloon math with zero balloon equals exact standard EMI
    r = monthly_rate_from_nominal_annual(Decimal("0.079"))
    assert balloon_payment(Decimal("25000"), Decimal("0"), r, 48) == emi(Decimal("25000"), r, 48)

    # UK PCP has lower monthly payment than UK HP due to deferred GFV balloon
    hp = quote_structure(
        "uk_hp",
        vehicle_price=Decimal("30000"),
        down_payment=Decimal("3000"),
        annual_rate=Decimal("0.079"),
        tenure_months=48,
    )
    pcp = quote_structure(
        "uk_pcp",
        vehicle_price=Decimal("30000"),
        down_payment=Decimal("3000"),
        annual_rate=Decimal("0.079"),
        tenure_months=48,
    )
    assert pcp.monthly_payment < hp.monthly_payment
    assert pcp.balloon_amount == Decimal("11400.00")

    # UAE Islamic Murabaha uses transparent flat profit markup
    mur = quote_structure(
        "uae_murabaha",
        vehicle_price=Decimal("120000"),
        down_payment=Decimal("24000"),
        annual_rate=Decimal("0.04"),
        tenure_months=48,
    )
    # 96,000 * 4% * 4 years = 15,360 profit -> 111,360 / 48 = 2,320.00/mo
    assert mur.monthly_payment == Decimal("2320.00")
    assert mur.balloon_amount == Decimal("0")

    # Australia Novated Lease applies GST-free vehicle pricing and pre-tax salary saving
    nov = quote_structure(
        "au_novated",
        vehicle_price=Decimal("55000"),
        down_payment=Decimal("0"),
        annual_rate=Decimal("0.075"),
        tenure_months=60,
        marginal_tax_rate=Decimal("0.325"),
    )
    assert nov.tax_saving_monthly > Decimal("0")
    assert nov.effective_monthly_out_of_pocket < nov.monthly_payment

    # EV True Monthly Cost subtracts fuel & maintenance savings
    ev = ev_true_monthly_cost(
        ev_monthly_payment=Decimal("520"),
        ice_monthly_payment=Decimal("430"),
        monthly_distance_km=Decimal("1500"),
        fuel_price_per_litre=Decimal("1.80"),
        electricity_per_kwh=Decimal("0.20"),
    )
    assert Decimal(ev["monthly_fuel_savings"]) > Decimal("100")
    assert Decimal(ev["ev_true_monthly_loan_equivalent"]) < Decimal("430")


def test_zero_pii_redaction_scrubs_sensitive_identifiers() -> None:
    sample = (
        "Employee John Doe, SSN 123-45-6789, Aadhaar 4567 8901 2345, PAN ABCDE1234F, "
        "NI QQ 12 34 56 C, Bank Acct 001122334455, email john.doe@example.org. Net pay: 4850.00"
    )
    redacted, tags = redact_text(sample)
    assert "123-45-6789" not in redacted
    assert "4567 8901 2345" not in redacted
    assert "ABCDE1234F" not in redacted
    assert "001122334455" not in redacted
    assert "john.doe@example.org" not in redacted
    assert {"REDACTED-SSN", "REDACTED-AADHAAR", "REDACTED-PAN", "REDACTED-EMAIL"} <= set(tags)


def test_embeddable_widget_prequal_rescue_whatsapp_and_crm_lead_flow(client: TestClient) -> None:
    # 1. Public widget config & JS embed loader for UK broker tenant
    cfg_res = client.get("/v1/widget/wk_thames_uk_demo/config")
    assert cfg_res.status_code == 200
    cfg = cfg_res.json()
    assert cfg["currency"] == "GBP" and cfg["default_structure"] == "uk_pcp"
    assert cfg["whatsapp_available"] is True

    js_res = client.get("/v1/widget/wk_thames_uk_demo/embed.js")
    assert js_res.status_code == 200 and "__vlaWidgetLoaded" in js_res.text

    # 2. Simulate tight deal -> returns Approval-Rescue paths & EV True Cost
    applicant = {
        "income_amount": "3200",
        "income_frequency": "monthly",
        "credit_score": 710,
        "score_provider": "EXPERIAN",
        "employment_category": "salaried",
        "employment_months": 18,
        "existing_monthly_obligations": "950",
        "active_loans": 2,
        "requested_principal": "32000",
        "requested_tenure_months": 36,
        "down_payment_available": "2000",
        "currency": "GBP",
        "jurisdiction": "GB",
        "region": "GB-LON",
    }
    sim_res = client.post(
        "/v1/widget/wk_thames_uk_demo/simulate",
        json={"applicant": applicant, "structure": "uk_pcp", "target_vehicle_price": "34000"},
    )
    assert sim_res.status_code == 200
    sim = sim_res.json()
    assert sim["currency"] == "GBP"
    assert len(sim["structure_comparison"]) == 6
    path_ids = {p["id"] for p in sim["approval_rescue"]["paths"]}
    assert "PATH_A_DOWN_PAYMENT" in path_ids
    assert sim["ev_true_cost"] is not None

    # 3. Lead capture enforces explicit GDPR/CCPA/PDPL consent
    no_consent = client.post(
        "/v1/widget/wk_thames_uk_demo/leads",
        json={
            "buyer_name": "Sam Buyer",
            "buyer_phone": "+447700900111",
            "preferred_channel": "whatsapp",
            "consent_agreed": False,
            "applicant": applicant,
            "structure": "uk_pcp",
            "target_vehicle_price": "34000",
        },
    )
    assert no_consent.status_code == 428

    # 4. With consent, lead is stored encrypted, synced to sandbox CRM, and issues a WhatsApp continuation link + token
    lead_res = client.post(
        "/v1/widget/wk_thames_uk_demo/leads",
        json={
            "buyer_name": "Sam Buyer",
            "buyer_email": "sam@buyer.test",
            "buyer_phone": "+447700900111",
            "preferred_channel": "whatsapp",
            "consent_agreed": True,
            "applicant": applicant,
            "structure": "uk_pcp",
            "target_vehicle_price": "34000",
        },
    )
    assert lead_res.status_code == 201
    lead = lead_res.json()
    assert lead["whatsapp_url"].startswith("https://wa.me/442079460123")
    assert lead["crm_sync_status"] == "SANDBOX_LOGGED"

    # 5. Buyer can resume breakdown via WhatsApp token; broker sees lead in isolated tenant queue (not Northwind!)
    resumed = client.get(f"/v1/widget/whatsapp/{lead['whatsapp_token']}")
    assert resumed.status_code == 200 and resumed.json()["lead"]["id"] == lead["id"]

    uk_leads = client.get("/v1/saas/leads", headers=OLIVER_UK).json()
    assert len(uk_leads) == 1 and uk_leads[0]["buyer_name"] == "Sam Buyer"
    nw_leads = client.get("/v1/saas/leads", headers=OMAR_OFFICER).json()
    assert nw_leads == []  # strict multi-tenant isolation

    updated = client.patch(
        f"/v1/saas/leads/{lead['id']}",
        json={"status": "QUALIFIED"},
        headers=OLIVER_UK,
    )
    assert updated.status_code == 200 and updated.json()["status"] == "QUALIFIED"


def test_nocode_policy_builder_and_multi_lender_broker_matrix(client: TestClient) -> None:
    # Oliver (UK broker) adds a second lender tier via the No-Code Policy Builder and publishes immediately
    created = client.post(
        "/v1/saas/policies/nocode",
        headers=OLIVER_UK,
        json={
            "policy_code": "UK-EV-SPECIAL",
            "version": "2026.1",
            "lender_name": "Albion Green EV Finance",
            "min_credit_score": 680,
            "min_monthly_income": "2200",
            "max_dti_ratio": "0.45",
            "max_ltv_ratio": "0.92",
            "rate_bands": [
                {"min_score": 740, "max_score": 900, "annual_rate": "0.054"},
                {"min_score": 680, "max_score": 739, "annual_rate": "0.064"},
            ],
            "publish_immediately": True,
        },
    )
    assert created.status_code == 201 and created.json()["status"] == "PUBLISHED"

    # Evaluate a borrower with credit score 650: qualifies for UK-AUTO-PCP (min 620) and fails UK-EV-SPECIAL (min 680)
    matrix = client.post(
        "/v1/saas/lender-matrix",
        headers=OLIVER_UK,
        json={
            "income_amount": "4000",
            "income_frequency": "monthly",
            "credit_score": 650,
            "score_provider": "EXPERIAN",
            "employment_category": "salaried",
            "employment_months": 24,
            "existing_monthly_obligations": "300",
            "active_loans": 1,
            "requested_principal": "18000",
            "requested_tenure_months": 48,
            "down_payment_available": "3000",
            "currency": "GBP",
            "jurisdiction": "GB",
            "region": "GB-LON",
        },
    ).json()
    assert matrix["evaluated_policies"] == 2
    assert matrix["qualified_count"] == 1
    by_code = {m["policy_code"]: m for m in matrix["matches"]}
    assert by_code["UK-AUTO-PCP"]["outcome"] == "APPROVED"
    assert by_code["UK-EV-SPECIAL"]["outcome"] == "REJECTED"
    assert by_code["UK-EV-SPECIAL"]["failed_rules"][0]["clause_id"] == "UK-EV-SPECIAL-1"


def test_beat_my_quote_and_zero_pii_deal_jacket_endpoints(client: TestClient) -> None:
    # Beat My Quote upload parses rival offer and computes savings
    rival_doc = b"Rival Dealer Quote: Principal financed: 24,000 GBP, 13.9% APR, 48 months, Doc fee: 499, GAP add-on: 950"
    up = client.post(
        "/v1/saas/beat-my-quote/upload?credit_score=750",
        content=rival_doc,
        headers={**OLIVER_UK, "Content-Type": "text/plain"},
    )
    assert up.status_code == 200
    comp = up.json()["comparison"]
    assert comp is not None and comp["can_beat"] is True
    assert float(comp["total_savings"]) > 1000
    assert len(comp["red_flags"]) >= 2

    # Zero-PII Deal Jacket extracts income/DTI, scrubs SSN & account numbers, and retains no raw document
    pay_stub = (
        b"Pay Statement - SSN: 999-11-2222 - Bank Account: 987654321098\n"
        b"Gross Pay: 5400.00\nNet Pay: 4100.00\nLoan Payment Obligation: 410.00\n"
    )
    dj_res = client.post(
        "/v1/saas/deal-jacket",
        content=pay_stub,
        headers={**OLIVER_UK, "Content-Type": "text/plain"},
    )
    assert dj_res.status_code == 200
    dj = dj_res.json()
    assert dj["zero_pii_storage"] is True and dj["raw_document_retained"] is False
    assert dj["verified_summary"]["net_monthly_income"] == "4100.00"
    assert dj["verified_summary"]["pre_loan_dti_percent"] == "10.00"
    assert "REDACTED-SSN" in dj["pii_redacted_types"]
    assert "999-11-2222" not in json.dumps(dj)


def test_merchant_of_record_billing_checkout_and_signed_webhook(client: TestClient) -> None:
    # Configure Paddle webhook secret for Northwind
    secret = "whsec_paddle_test_secret_123456"
    cfg = client.put(
        "/v1/tenant/integrations/billing_mor",
        headers=TARA_ADMIN,
        json={
            "provider": "http",
            "mode": "sandbox",
            "config": {"url": "https://billing.example.test", "checkout_url": "https://checkout.paddle.test/pay"},
            "secret": secret,
            "enabled": True,
        },
    )
    assert cfg.status_code == 200

    checkout = client.post(
        "/v1/saas/billing/checkout",
        headers=TARA_ADMIN,
        json={"plan": "enterprise", "provider": "paddle"},
    )
    assert checkout.status_code == 200
    assert "plan=enterprise" in checkout.json()["checkout_url"]

    # Unsigned webhook is rejected
    payload = json.dumps({
        "event_type": "subscription.activated",
        "plan": "enterprise",
        "subscription_id": "sub_01hxyz",
        "customer_id": "ctm_01abc",
        "provider": "paddle",
    }).encode()
    bad = client.post("/v1/saas/webhooks/t-northwind/billing", content=payload)
    assert bad.status_code == 401

    # Valid HMAC-signed webhook updates tenant subscription tier & status
    sig = sign_payload(secret, payload)
    ok = client.post(
        "/v1/saas/webhooks/t-northwind/billing",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-VLA-Timestamp": sig["X-VLA-Timestamp"],
            "X-VLA-Signature": sig["X-VLA-Signature"],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["subscription_plan"] == "enterprise" and ok.json()["subscription_status"] == "ACTIVE"

    # Native Paddle (`Paddle-Signature: ts=...;h1=...`) and Lemon Squeezy (`X-Signature`) headers also verify
    import hashlib
    import hmac
    import time

    ts = str(int(time.time()))
    paddle_h1 = hmac.new(secret.encode(), f"{ts}:".encode() + payload, hashlib.sha256).hexdigest()
    p_ok = client.post(
        "/v1/saas/webhooks/t-northwind/billing",
        content=payload,
        headers={"Content-Type": "application/json", "Paddle-Signature": f"ts={ts};h1={paddle_h1}"},
    )
    assert p_ok.status_code == 200

    ls_sig = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    ls_ok = client.post(
        "/v1/saas/webhooks/t-northwind/billing",
        content=payload,
        headers={"Content-Type": "application/json", "X-Signature": ls_sig},
    )
    assert ls_ok.status_code == 200


def test_widget_cors_preflight_rls_token_and_self_serve_signup(client: TestClient) -> None:
    # 1. Cross-origin CORS preflight OPTIONS returns 204 with Access-Control-Allow-Origin
    pre = client.options(
        "/v1/widget/wk_thames_uk_demo/simulate",
        headers={"Origin": "https://dealer-site.example"},
    )
    assert pre.status_code == 204
    assert pre.headers["access-control-allow-origin"] == "https://dealer-site.example"

    # 2. Self-serve dealership trial signup provisions isolated tenant, published policy & working widget
    su = client.post(
        "/v1/saas/signup",
        json={
            "company_name": "Apex Motors London",
            "admin_name": "Alex Taylor",
            "admin_email": "alex@apexmotors.test",
            "market": "GB",
            "whatsapp_number": "+447700900555",
            "plan": "starter",
        },
    )
    assert su.status_code == 201
    created = su.json()
    wk = created["widget_public_key"]
    assert created["currency"] == "GBP" and created["subscription_status"] == "TRIALING"

    # 3. Newly signed-up dealer's widget works immediately and generates RLS-prefixed WhatsApp token
    cfg = client.get(f"/v1/widget/{wk}/config")
    assert cfg.status_code == 200 and cfg.json()["brand_name"] == "Apex Motors London"

    lead = client.post(
        f"/v1/widget/{wk}/leads",
        json={
            "buyer_name": "Jordan Lee",
            "buyer_phone": "+447700900888",
            "preferred_channel": "whatsapp",
            "consent_agreed": True,
            "applicant": {
                "income_amount": "4200",
                "income_frequency": "monthly",
                "credit_score": 730,
                "score_provider": "EXPERIAN",
                "employment_category": "salaried",
                "employment_months": 24,
                "existing_monthly_obligations": "300",
                "active_loans": 1,
                "requested_principal": "22000",
                "requested_tenure_months": 48,
                "down_payment_available": "3000",
                "currency": "GBP",
                "jurisdiction": "GB",
                "region": "GB-LON",
            },
            "structure": "uk_pcp",
            "target_vehicle_price": "25000",
        },
    )
    assert lead.status_code == 201
    token = lead.json()["whatsapp_token"]
    assert token.startswith(f"{created['tenant_id']}.wa_")
    resumed = client.get(f"/v1/widget/whatsapp/{token}")
    assert resumed.status_code == 200 and resumed.json()["brand_name"] == "Apex Motors London"

    # 4. Paid non-trial Starter plan enforces Pro feature gating on Beat My Quote
    admin_hdr = as_user(created["admin_user_id"], created["tenant_id"])
    secret = "whsec_starter_gate_secret_999"
    client.put(
        "/v1/tenant/integrations/billing_mor",
        headers=admin_hdr,
        json={"provider": "http", "mode": "sandbox", "config": {"url": "https://billing.test"}, "secret": secret},
    )
    ev = json.dumps({
        "event_type": "subscription.activated",
        "plan": "starter",
        "subscription_id": "sub_starter_1",
        "provider": "paddle",
    }).encode()
    sig = sign_payload(secret, ev)
    assert client.post(
        f"/v1/saas/webhooks/{created['tenant_id']}/billing",
        content=ev,
        headers={"Content-Type": "application/json", **sig},
    ).status_code == 200

    gated = client.post(
        f"/v1/widget/{wk}/beat-my-quote",
        json={"financed_amount": "20000", "rival_apr_percent": "11.5", "tenure_months": 48},
    )
    assert gated.status_code == 402 and gated.json()["error"]["code"] == "PLAN_UPGRADE_REQUIRED"
