"""Production readiness, part A: lender onboarding by the platform operator, lender self-administration (branding,
disclosures, staff, roles, integration credentials) and lender-owned SSO confined to that lender."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import Settings
from app.infrastructure.db import make_engine, make_session_factory, session_scope
from app.infrastructure.models import Membership, TenantSettings, UserIdentity
from app.infrastructure.oidc import OidcVerifier
from app.main import create_app
from tests.conftest import GOOD_APPLICANT, TODAY, as_user
from tests.test_oidc import CLIENT_ID, ISSUER, _StaticJwks, token

VERA, TARA, OMAR, LENA = as_user("u-vera"), as_user("u-tara"), as_user("u-omar"), as_user("u-lena")


def provision(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body = {"name": "Acme Auto Finance", "admin_email": "admin@acme.example", "admin_name": "Asha Admin",
            "regulatory_entity": "Acme Finance Ltd (NBFC)", "policy_template": "standard", **overrides}
    r = client.post("/v1/platform/tenants", headers=VERA, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_platform_admin_provisions_a_lender_without_seeing_lender_data(client: TestClient) -> None:
    assert client.post("/v1/platform/tenants", headers=TARA, json={
        "name": "Xy Corp", "admin_email": "x@x.example", "admin_name": "X Y"}).status_code == 403
    acme = provision(client)
    assert acme["id"] == "t-acme-auto-finance" and acme["staff_users"] == 1 and acme["draft_policy_version_id"]
    assert client.post("/v1/platform/tenants", headers=VERA, json={
        "name": "Acme Auto Finance", "admin_email": "b@acme.example", "admin_name": "Bo Admin"}).status_code == 409
    asha = as_user(acme["admin_user_id"])
    policies = client.get("/v1/policies", headers=asha).json()
    assert [p["status"] for p in policies] == ["DRAFT"] and policies[0]["policy_code"] == "ACME-AUTO-FINANCE-AUTO"
    lenders = {l["tenant_id"] for l in client.get("/v1/lenders").json()}
    assert "t-acme-auto-finance" in lenders and "t-platform" not in lenders
    # The platform operator holds no lending permissions and sees no lender applications.
    assert client.get("/v1/applications", headers=VERA).status_code == 403
    assert client.get("/v1/tenant/settings", headers=VERA).status_code == 403


def test_suspended_lender_blocks_staff_and_customers(client: TestClient) -> None:
    acme = provision(client)
    asha = as_user(acme["admin_user_id"])
    assert client.get("/v1/me", headers=asha).status_code == 200
    assert client.post("/v1/platform/tenants/t-acme-auto-finance/status", headers=VERA,
                       json={"status": "SUSPENDED"}).json()["status"] == "SUSPENDED"
    blocked = client.get("/v1/me", headers=asha)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "TENANT_SUSPENDED"
    otp = client.post("/v1/customer-auth/otp", json={"tenant_id": "t-acme-auto-finance", "email": "c@x.example"})
    assert otp.status_code == 422 and otp.json()["error"]["code"] == "UNKNOWN_LENDER"


def test_tenant_admin_manages_branding_disclosures_and_staff(client: TestClient) -> None:
    assert client.get("/v1/tenant/settings", headers=OMAR).status_code == 403
    bad = client.patch("/v1/tenant/settings", headers=TARA, json={"logo_url": "http://insecure.example/logo.png"})
    assert bad.status_code == 422
    updated = client.patch("/v1/tenant/settings", headers=TARA, json={
        "brand_name": "Northwind Cars", "primary_color": "#112233", "cooling_off_days": 5,
        "grievance_officer_name": "Neha Rao", "grievance_officer_email": "gro@northwind.example"})
    assert updated.status_code == 200 and updated.json()["cooling_off_days"] == 5
    assert client.get("/v1/lenders/t-northwind/branding").json()["brand_name"] == "Northwind Cars"
    assert client.get("/v1/me", headers=OMAR).json()["branding"]["primary_color"] == "#112233"
    app_id = client.post("/v1/applications", json=GOOD_APPLICANT, headers=as_user("u-alice")).json()["id"]
    d = client.post(f"/v1/applications/{app_id}/evaluate", headers=as_user("u-alice")).json()
    kfs = client.get(f"/v1/decisions/{d['id']}/kfs", headers=as_user("u-alice")).json()
    assert kfs["lender_name"] == "Northwind Cars" and kfs["cooling_off_days"] == 5
    assert kfs["grievance_officer"]["name"] == "Neha Rao"

    invited = client.post("/v1/tenant/users", headers=TARA, json={
        "email": "kiran@northwind.example", "display_name": "Kiran Credit", "roles": ["loan_officer"]})
    assert invited.status_code == 201
    kiran = invited.json()["user_id"]
    assert client.get("/v1/me", headers=as_user(kiran)).json()["roles"] == ["loan_officer"]
    assert client.post("/v1/tenant/users", headers=TARA, json={
        "email": "x@northwind.example", "display_name": "X", "roles": ["platform_admin"]}).status_code == 422
    assert client.post("/v1/tenant/users", headers=TARA, json={
        "email": "alice@example.test", "display_name": "Alice", "roles": ["loan_officer"]}).status_code == 409
    assert client.put(f"/v1/tenant/users/{kiran}/roles", headers=TARA,
                      json={"roles": ["loan_officer", "model_risk_officer"]}).json()["roles"] == \
        ["loan_officer", "model_risk_officer"]
    last = client.put("/v1/tenant/users/u-tara/roles", headers=TARA, json={"roles": ["loan_officer"]})
    assert last.status_code == 409 and last.json()["error"]["code"] == "LAST_ADMIN"
    assert client.delete("/v1/tenant/users/u-tara", headers=TARA).status_code == 409
    assert client.delete(f"/v1/tenant/users/{kiran}", headers=TARA).status_code == 204
    assert client.get("/v1/me", headers=as_user(kiran)).status_code == 403
    assert client.delete("/v1/tenant/users/u-lena", headers=TARA).status_code == 404  # another lender's staff


def test_integration_credentials_are_encrypted_validated_and_never_returned(
        client: TestClient, make_settings: Callable[..., Settings]) -> None:
    assert client.get("/v1/tenant/integrations", headers=OMAR).status_code == 403
    invalid = client.put("/v1/tenant/integrations/bureau", headers=TARA, json={"provider": "smtp"})
    assert invalid.status_code == 422
    insecure = client.put("/v1/tenant/integrations/bureau", headers=TARA, json={
        "provider": "http", "mode": "live", "config": {"url": "http://bureau.internal"}, "secret": "s3cr3t"})
    assert insecure.status_code == 422
    saved = client.put("/v1/tenant/integrations/bureau", headers=TARA, json={
        "provider": "http", "mode": "live", "config": {"url": "https://bureau.northwind.example"},
        "secret": "bureau-api-key-123"})
    assert saved.status_code == 200 and saved.json()["has_secret"] is True and "secret" not in saved.json()
    kept = client.put("/v1/tenant/integrations/bureau", headers=TARA, json={
        "provider": "http", "mode": "live", "config": {"url": "https://bureau2.northwind.example"}})
    assert kept.json()["has_secret"] is True
    listed = {i["kind"]: i for i in client.get("/v1/tenant/integrations", headers=TARA).json()}
    assert listed["bureau"]["config"]["url"] == "https://bureau2.northwind.example"
    assert "bureau-api-key-123" not in str(listed)
    engine = create_engine(make_settings().database_url)
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT secret FROM tenant_integrations WHERE kind='bureau'")).scalar()
    engine.dispose()
    assert stored == "bureau-api-key-123"  # no keyring in this test: encryption is exercised in test_production
    assert client.get("/v1/tenant/integrations", headers=as_user("u-lena")).status_code == 403


@pytest.fixture()
def multi_issuer_client(make_settings: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(OidcVerifier, "_client", lambda self: _StaticJwks())
    settings = make_settings(auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=CLIENT_ID)
    app = create_app(settings, today=lambda: TODAY)
    engine = make_engine(settings.database_admin_url or settings.database_url)
    with session_scope(make_session_factory(engine)) as s:
        ts = s.get(TenantSettings, "t-northwind")
        ts.staff_oidc_issuer, ts.staff_oidc_audience = "https://idp.northwind.example", "nw-staff"
        s.add(Membership(user_id="u-omar", tenant_id="t-southbay", role="loan_officer"))
        s.add(UserIdentity(issuer="https://idp.northwind.example", subject="nw-omar", user_id="u-omar"))
        s.add(UserIdentity(issuer=ISSUER, subject="platform-omar", user_id="u-omar"))
    engine.dispose()
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def test_lender_identity_provider_is_confined_to_that_lender(multi_issuer_client: TestClient) -> None:
    nw_token = token(iss="https://idp.northwind.example", sub="nw-omar", client_id="nw-staff")
    me = multi_issuer_client.get("/v1/me", headers={"Authorization": f"Bearer {nw_token}"})
    assert me.status_code == 200 and me.json()["available_tenants"] == ["t-northwind"]
    escalate = multi_issuer_client.get("/v1/me", headers={"Authorization": f"Bearer {nw_token}",
                                                          "X-Tenant-Id": "t-southbay"})
    assert escalate.status_code == 403
    wrong_aud = token(iss="https://idp.northwind.example", sub="nw-omar", client_id=CLIENT_ID)
    assert multi_issuer_client.get("/v1/me", headers={"Authorization": f"Bearer {wrong_aud}"}).status_code == 401
    platform = token(sub="platform-omar")
    both = multi_issuer_client.get("/v1/me", headers={"Authorization": f"Bearer {platform}"}).json()
    assert both["available_tenants"] == ["t-northwind", "t-southbay"]
