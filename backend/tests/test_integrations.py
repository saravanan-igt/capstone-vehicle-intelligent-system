"""Production readiness, part D: consent-gated verification (bureau, KYC, income) applied to decisions, malware
scanning, verification-gated sanction, post-sanction contract lifecycle, signed webhooks and provider adapters."""

import json
import socketserver
import threading
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.integrations import IntegrationConfig, IntegrationNotConfigured, resolve_integration, sign_payload
from app.integrations import providers as prov
from app.main import create_app
from tests.conftest import GOOD_APPLICANT, TODAY, as_user
from tests.test_production import consent, sign_in

OMAR, TARA = as_user("u-omar"), as_user("u-tara")
PAN = "ABCPS1234K"  # 5th character S = surname initial of "Riya Sharma"


def customer_with_application(client: TestClient, email: str = "riya@example.com") -> tuple[dict[str, str], str]:
    session = sign_in(client, email, "Riya Sharma")
    consent(client, session, "data_processing")
    app_id = client.post("/predict", json=GOOD_APPLICANT, headers=session).json()["application_id"]
    return session, app_id


def test_bureau_kyc_and_income_checks_need_consent_and_drive_the_decision(client: TestClient) -> None:
    session, app_id = customer_with_application(client)
    blocked = client.post(f"/v1/applications/{app_id}/verifications/bureau", headers=session, json={"pan": PAN})
    assert blocked.status_code == 428 and blocked.json()["error"]["details"]["purpose"] == "bureau_pull"
    assert client.post(f"/v1/applications/{app_id}/verifications/bureau", headers=session,
                       json={"pan": "BAD123"}).status_code == 422
    consent(client, session, "bureau_pull", app_id)
    bureau = client.post(f"/v1/applications/{app_id}/verifications/bureau", headers=session, json={"pan": PAN})
    assert bureau.status_code == 201
    report = bureau.json()["result"]
    assert report["pan"] == "XXXXX1234X" and report["score"] == 600 + 1234 % 251
    consent(client, session, "kyc_collection", app_id)
    wrong = client.post(f"/v1/applications/{app_id}/verifications/kyc", headers=session,
                        json={"pan": PAN, "name": "Riya Kapoor"}).json()
    assert wrong["status"] == "MISMATCH"
    assert client.post(f"/v1/applications/{app_id}/verifications/kyc", headers=session,
                       json={"pan": PAN, "name": "Riya Sharma"}).json()["status"] == "VERIFIED"
    consent(client, session, "income_verification", app_id)
    income = client.post(f"/v1/applications/{app_id}/verifications/income", headers=session).json()
    assert income["result"]["verified_monthly_income"] == "114000.00"

    decision = client.post(f"/v1/applications/{app_id}/evaluate", headers=OMAR).json()
    snap = decision["snapshot"]
    assert snap["input"]["credit_score"] == report["score"] and snap["input"]["score_provider"] == "CIBIL"
    assert snap["input"]["income_amount"] == "114000.00"
    assert snap["input"]["existing_monthly_obligations"] == "11500.00"  # bureau 11,500 > declared 10,000
    assert snap["input_provenance"]["verified"] is True and snap["input_provenance"]["kyc_verified"] is True
    assert set(snap["input_provenance"]["verified_fields"]) >= {"credit_score", "income_amount"}
    replay = client.post(f"/v1/decisions/{decision['id']}/replay", headers=OMAR).json()
    assert replay["reproducible"] is True
    listed = client.get(f"/v1/applications/{app_id}/verifications", headers=OMAR).json()
    assert {v["kind"] for v in listed} == {"BUREAU", "KYC", "INCOME"} and PAN not in json.dumps(listed)


def test_malware_uploads_are_rejected_and_audited(client: TestClient) -> None:
    alice = as_user("u-alice")
    app_id = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    infected = b"%PDF-1.7\n" + prov.EICAR + b"\n"
    r = client.post(f"/v1/applications/{app_id}/documents", content=infected, headers={
        **alice, "Content-Type": "application/pdf", "X-Filename": "slip.pdf", "X-Doc-Type": "income_proof"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "MALWARE_DETECTED"
    assert client.get(f"/v1/applications/{app_id}/documents", headers=alice).json() == []
    events = client.get("/v1/audit-events", headers=OMAR).json()["items"]
    assert any(e["action"] == "upload.malware_blocked" for e in events)


@pytest.fixture()
def strict_client(make_settings: Callable[..., Settings], explainer, document_ai, risk_model):  # type: ignore[no-untyped-def]
    app = create_app(make_settings(require_verification_for_sanction=True), explainer=explainer,
                     today=lambda: TODAY, document_ai=document_ai, eligibility_model=risk_model)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def test_sanction_requires_verification_and_contract_lifecycle_runs_end_to_end(strict_client: TestClient) -> None:
    client = strict_client
    session, app_id = customer_with_application(client)
    client.post(f"/v1/applications/{app_id}/submit", headers=session, json={"action": "SUBMIT_FOR_SANCTION"})
    gated = client.post(f"/v1/applications/{app_id}/review", headers=OMAR, json={"decision": "OFFICER_APPROVED"})
    assert gated.status_code == 409 and set(gated.json()["error"]["details"]["missing"]) == {"BUREAU", "KYC"}
    assert client.post(f"/v1/applications/{app_id}/contract", headers=OMAR).status_code == 409
    for purpose in ("bureau_pull", "kyc_collection"):
        consent(client, session, purpose, app_id)
    client.post(f"/v1/applications/{app_id}/verifications/bureau", headers=OMAR, json={"pan": PAN})
    client.post(f"/v1/applications/{app_id}/verifications/kyc", headers=OMAR, json={"pan": PAN, "name": "Riya Sharma"})
    client.post(f"/v1/applications/{app_id}/evaluate", headers=OMAR)
    assert client.post(f"/v1/applications/{app_id}/review", headers=OMAR,
                       json={"decision": "OFFICER_APPROVED", "officer_notes": "KYC ok"}).status_code == 200

    assert client.post(f"/v1/applications/{app_id}/contract", headers=session).status_code == 403
    contract = client.post(f"/v1/applications/{app_id}/contract", headers=OMAR).json()
    assert contract["esign_status"] == "PENDING" and contract["kfs"]["annual_percentage_rate_percent"]
    assert client.post(f"/v1/applications/{app_id}/contract", headers=OMAR).json()["id"] == contract["id"]
    agreement = client.get(f"/v1/applications/{app_id}/contract/agreement", headers=session)
    assert agreement.status_code == 200 and "Riya Sharma" in agreement.text
    assert client.post(f"/v1/applications/{app_id}/contract/disburse", headers=OMAR,
                       json={"reference": "UTR123"}).status_code == 409
    assert client.post(f"/v1/sandbox/esign/{contract['esign_reference']}/complete", headers=OMAR).status_code == 403
    signed = client.post(f"/v1/sandbox/esign/{contract['esign_reference']}/complete", headers=session).json()
    assert signed["esign_status"] == "SIGNED" and signed["mandate_status"] == "PENDING"
    ready = client.post(f"/v1/sandbox/enach/{signed['mandate_reference']}/complete", headers=session).json()
    assert ready["disbursement_status"] == "READY"
    done = client.post(f"/v1/applications/{app_id}/contract/disburse", headers=OMAR, json={"reference": "UTR123"})
    assert done.json()["disbursement_status"] == "DISBURSED"
    actions = [e["action"] for e in client.get("/v1/audit-events?limit=100", headers=OMAR).json()["items"]]
    assert {"contract.created", "contract.esign_signed", "contract.enach_active", "contract.disbursed"} <= set(actions)


def test_provider_webhooks_require_a_valid_signature(client: TestClient) -> None:
    session, app_id = customer_with_application(client)
    client.post(f"/v1/applications/{app_id}/submit", headers=session, json={"action": "SUBMIT_FOR_SANCTION"})
    client.post(f"/v1/applications/{app_id}/review", headers=OMAR, json={"decision": "OFFICER_APPROVED"})
    contract = client.post(f"/v1/applications/{app_id}/contract", headers=OMAR).json()
    body = json.dumps({"reference": contract["esign_reference"], "status": "SIGNED"}).encode()
    assert client.post("/v1/webhooks/t-northwind/esign", content=body).status_code == 403  # sandbox: no webhooks
    client.put("/v1/tenant/integrations/esign", headers=TARA, json={
        "provider": "http", "mode": "live", "config": {"url": "https://esign.example"}, "secret": "whsec-123"})
    bad = client.post("/v1/webhooks/t-northwind/esign", content=body,
                      headers={**sign_payload("wrong", body), "Content-Type": "application/json"})
    assert bad.status_code == 401
    stale = client.post("/v1/webhooks/t-northwind/esign", content=body,
                        headers=sign_payload("whsec-123", body, timestamp=1_000_000_000))
    assert stale.status_code == 401
    ok = client.post("/v1/webhooks/t-northwind/esign", content=body, headers=sign_payload("whsec-123", body))
    assert ok.status_code == 200 and ok.json()["esign_status"] == "SIGNED"
    assert ok.json()["mandate_status"] == "PENDING"  # e-NACH is still the sandbox provider
    replayed = client.post("/v1/webhooks/t-northwind/esign", content=body, headers=sign_payload("whsec-123", body))
    assert replayed.status_code == 200  # duplicate deliveries are idempotent
    assert client.post("/v1/webhooks/t-southbay/esign", content=body,
                       headers=sign_payload("whsec-123", body)).status_code == 403


def test_sandbox_providers_are_refused_in_production(client: TestClient) -> None:
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as s:
        with pytest.raises(IntegrationNotConfigured):
            resolve_integration(s, Settings(app_env="production"), "t-northwind", "bureau")
        assert resolve_integration(s, Settings(app_env="development"), "t-northwind", "bureau").provider == "sandbox"


def test_http_bureau_adapter_signs_requests_and_validates_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_post(url: str, content: bytes, headers: dict[str, str], timeout: float) -> httpx.Response:
        seen.update(url=url, body=json.loads(content), headers=headers)
        return httpx.Response(200, json={"score": 812, "bureau": "experian", "active_loans": 2,
                                         "monthly_obligations": "15250.5", "report_id": "EXP-77"})

    monkeypatch.setattr(httpx, "post", fake_post)
    cfg = IntegrationConfig("t-x", "bureau", "http", "live", {"url": "https://int.lender.example"}, "k3y")
    report = prov.pull_bureau(cfg, PAN, "Riya Sharma", "consent-1")
    assert report.score == 812 and report.bureau == "EXPERIAN" and report.monthly_obligations == Decimal("15250.50")
    assert seen["url"] == "https://int.lender.example/bureau/report" and seen["body"]["consent_reference"] == "consent-1"
    assert seen["headers"]["X-VLA-Signature"].startswith("sha256=") and seen["headers"]["Authorization"] == "Bearer k3y"
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json={"score": 1200}))
    with pytest.raises(Exception, match="score|active_loans"):
        prov.pull_bureau(cfg, PAN, "Riya Sharma", "consent-1")


def test_clamav_instream_protocol() -> None:
    received: list[bytes] = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            data = b""
            while not data.endswith(b"\0\0\0\0"):
                data += self.request.recv(65536)
            received.append(data)
            verdict = b"stream: Win.Test.EICAR_HDB-1 FOUND\0" if prov.EICAR in data else b"stream: OK\0"
            self.request.sendall(verdict)

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cfg = IntegrationConfig("t-x", "malware_scan", "clamav", "live",
                                {"host": "127.0.0.1", "port": server.server_address[1]})
        assert prov.scan(cfg, b"%PDF-1.7 clean") == (True, None)
        clean, signature = prov.scan(cfg, prov.EICAR)
        server.shutdown()
    assert clean is False and signature == "Win.Test.EICAR_HDB-1"
    assert received[0].startswith(b"zINSTREAM\0")
