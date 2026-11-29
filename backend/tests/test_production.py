"""Production readiness, part B: environment guard, encryption at rest, log redaction, customer OTP sign-in,
consent enforcement, Key Fact Statement and data-subject rights (export, erasure with legal hold)."""

import json
import logging
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.bootstrap import UnsafeConfiguration
from app.config import Settings, production_problems
from app.domain.kfs import key_fact_statement
from app.infrastructure import crypto
from app.infrastructure.observability import redact
from app.main import create_app
from app.ops import retention
from tests.conftest import GOOD_APPLICANT, TODAY, as_user

OMAR, TARA = as_user("u-omar"), as_user("u-tara")
KEYS = crypto.generate_key_spec("k1")


@pytest.fixture()
def secure_client(make_settings: Callable[..., Settings], explainer, document_ai,
                  risk_model) -> Iterator[TestClient]:
    app = create_app(make_settings(data_encryption_keys=KEYS), explainer=explainer, today=lambda: TODAY,
                     document_ai=document_ai, eligibility_model=risk_model)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()
    crypto.configure(None)


def sign_in(client: TestClient, email: str, name: str | None = "Riya Customer",
            tenant: str = "t-northwind") -> dict[str, str]:
    otp = client.post("/v1/customer-auth/otp", json={"tenant_id": tenant, "email": email})
    assert otp.status_code == 200, otp.text
    body = otp.json()
    verified = client.post("/v1/customer-auth/verify", json={
        "tenant_id": tenant, "challenge_id": body["challenge_id"], "email": email, "code": body["dev_code"],
        "display_name": name})
    assert verified.status_code == 200, verified.text
    return {"X-Customer-Session": verified.json()["session_token"]}


def consent(client: TestClient, headers: dict[str, str], purpose: str, application_id: str | None = None) -> None:
    text_ = next(t for t in client.get("/v1/consent-texts").json() if t["purpose"] == purpose)
    r = client.post("/v1/consents", headers=headers, json={
        "purpose": purpose, "text_version": text_["version"], "text_sha256": text_["sha256"],
        "application_id": application_id})
    assert r.status_code == 201, r.text


def test_production_guard_rejects_demo_settings(tmp_path: Path) -> None:
    unsafe = Settings(app_env="production", database_url=f"sqlite:///{tmp_path / 'p.db'}")
    problems = production_problems(unsafe)
    assert any("AUTH_MODE" in p for p in problems) and any("DATA_ENCRYPTION_KEYS" in p for p in problems)
    assert any("PostgreSQL" in p for p in problems) and any("STORAGE_BACKEND" in p for p in problems)
    with pytest.raises(UnsafeConfiguration):
        create_app(unsafe)
    assert production_problems(Settings(app_env="development")) == []


def test_secret_files_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "gemini").write_text("from-file\n", "utf-8")
    monkeypatch.setenv("GEMINI_API_KEY_FILE", str(tmp_path / "gemini"))
    assert Settings().gemini_api_key == "from-file"


def test_log_messages_are_scrubbed_of_personal_data(caplog: pytest.LogCaptureFixture) -> None:
    assert redact("mail riya@example.com pan ABCDE1234F phone +91 9876543210 otp=123456") == \
        "mail [email] pan [pan] phone [phone] otp=[redacted]"
    from app.infrastructure.observability import install_log_redaction

    install_log_redaction()
    with caplog.at_level(logging.INFO):
        logging.getLogger("vla.test").info("customer %s signed in", "riya@example.com")
    assert "riya@example.com" not in caplog.text and "[email]" in caplog.text


def test_personal_data_is_encrypted_at_rest(secure_client: TestClient, make_settings: Callable[..., Settings],
                                            tmp_path: Path) -> None:
    alice = as_user("u-alice")
    app_id = secure_client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    assert secure_client.post(f"/v1/applications/{app_id}/evaluate", headers=alice).status_code == 201
    up = secure_client.post(f"/v1/applications/{app_id}/documents", content=b"%PDF-1.7\nsalary\n", headers={
        **alice, "Content-Type": "application/pdf", "X-Filename": "slip.pdf", "X-Doc-Type": "income_proof"})
    assert up.status_code == 201
    engine = create_engine(make_settings().database_url)
    with engine.connect() as conn:
        raw_input = conn.execute(text("SELECT input_json FROM applications WHERE id = :i"), {"i": app_id}).scalar()
        raw_snap = conn.execute(text("SELECT snapshot_json FROM decisions WHERE application_id = :i"),
                                {"i": app_id}).scalar()
    engine.dispose()
    assert raw_input.startswith("enc:v1:k1:") and "120000" not in raw_input
    assert raw_snap.startswith("enc:v1:k1:")
    assert secure_client.get(f"/v1/applications/{app_id}", headers=alice).json()["input"]["credit_score"] == 780
    blobs = [p for p in (tmp_path / "docs").rglob("*") if p.is_file()]
    assert blobs and all(p.read_bytes().startswith(crypto.BLOB_MAGIC) for p in blobs)
    doc_id = up.json()["id"]
    file = secure_client.get(f"/v1/applications/{app_id}/documents/{doc_id}/file", headers=alice)
    assert file.content == b"%PDF-1.7\nsalary\n"


def test_customer_otp_sign_in_consent_and_session_lifecycle(client: TestClient) -> None:
    email = "riya@example.com"
    otp = client.post("/v1/customer-auth/otp", json={"tenant_id": "t-northwind", "email": email}).json()
    wrong = client.post("/v1/customer-auth/verify", json={"tenant_id": "t-northwind", "challenge_id":
                        otp["challenge_id"], "email": email, "code": "000000" if otp["dev_code"] != "000000"
                        else "111111", "display_name": "Riya"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "OTP_INVALID"
    no_name = client.post("/v1/customer-auth/verify", json={"tenant_id": "t-northwind", "challenge_id":
                          otp["challenge_id"], "email": email, "code": otp["dev_code"]})
    assert no_name.status_code == 422 and no_name.json()["error"]["code"] == "NAME_REQUIRED"
    session = sign_in(client, email, "Riya Customer")
    me = client.get("/v1/me", headers=session).json()
    assert me["roles"] == ["applicant"] and me["tenant"]["id"] == "t-northwind"

    blocked = client.post("/predict", json=GOOD_APPLICANT, headers=session)
    assert blocked.status_code == 428 and blocked.json()["error"]["code"] == "CONSENT_REQUIRED"
    stale = client.post("/v1/consents", headers=session, json={"purpose": "data_processing", "text_version": "2025.1",
                                                              "text_sha256": "0" * 64})
    assert stale.status_code == 409
    consent(client, session, "data_processing")
    pred = client.post("/predict", json=GOOD_APPLICANT, headers=session)
    assert pred.status_code == 201
    app_id = pred.json()["application_id"]
    doc = client.post(f"/v1/applications/{app_id}/documents", content=b"%PDF-1.7\nid\n", headers={
        **session, "Content-Type": "application/pdf", "X-Filename": "id.pdf", "X-Doc-Type": "id_proof"})
    assert doc.status_code == 428
    consent(client, session, "kyc_collection", app_id)
    doc = client.post(f"/v1/applications/{app_id}/documents", content=b"%PDF-1.7\nid\n", headers={
        **session, "Content-Type": "application/pdf", "X-Filename": "id.pdf", "X-Doc-Type": "id_proof"})
    assert doc.status_code == 201
    # The customer cannot see another customer's application or act as staff.
    assert client.get("/v1/applications", headers=session).json()["items"][0]["id"] == app_id
    assert client.post(f"/v1/applications/{app_id}/review", headers=session,
                       json={"decision": "OFFICER_APPROVED"}).status_code == 403
    # Demo headers cannot be combined to escalate: the customer session wins.
    assert client.get("/v1/me", headers={**session, **OMAR}).json()["roles"] == ["applicant"]

    client.post("/v1/customer-auth/logout", headers=session)
    expired = client.get("/v1/me", headers=session)
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "SESSION_EXPIRED"


def test_staff_emails_cannot_use_customer_sign_in(client: TestClient) -> None:
    otp = client.post("/v1/customer-auth/otp", json={"tenant_id": "t-northwind", "email": "omar@example.test"}).json()
    r = client.post("/v1/customer-auth/verify", json={"tenant_id": "t-northwind", "challenge_id": otp["challenge_id"],
                                                     "email": "omar@example.test", "code": otp["dev_code"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STAFF_ACCOUNT"


def test_otp_lockout_and_request_rate_limit(client: TestClient) -> None:
    email = "lock@example.com"
    otp = client.post("/v1/customer-auth/otp", json={"tenant_id": "t-northwind", "email": email}).json()
    bad = "000000" if otp["dev_code"] != "000000" else "111111"
    for _ in range(5):
        client.post("/v1/customer-auth/verify", json={"tenant_id": "t-northwind", "challenge_id": otp["challenge_id"],
                                                     "email": email, "code": bad, "display_name": "L"})
    locked = client.post("/v1/customer-auth/verify", json={"tenant_id": "t-northwind", "challenge_id":
                         otp["challenge_id"], "email": email, "code": otp["dev_code"], "display_name": "Lock"})
    assert locked.status_code == 429 and locked.json()["error"]["code"] == "OTP_LOCKED"
    for _ in range(4):
        client.post("/v1/customer-auth/otp", json={"tenant_id": "t-northwind", "email": email})
    limited = client.post("/v1/customer-auth/otp", json={"tenant_id": "t-northwind", "email": email})
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "OTP_RATE_LIMITED"


def test_key_fact_statement_apr_includes_upfront_fee(client: TestClient) -> None:
    facts = key_fact_statement(Decimal("800000"), Decimal("0.0975"), 60, Decimal("8000"))
    assert facts["emi"] == "16899.39"
    assert Decimal(facts["annual_percentage_rate_percent"]) > Decimal("9.75")
    assert Decimal(facts["annual_percentage_rate_percent"]) < Decimal("10.5")
    assert facts["repayment_schedule"][-1]["closing_balance"] == "0.00"
    alice = as_user("u-alice")
    app_id = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    d = client.post(f"/v1/applications/{app_id}/evaluate", headers=alice).json()
    kfs = client.get(f"/v1/decisions/{d['id']}/kfs", headers=alice)
    assert kfs.status_code == 200 and kfs.json()["cooling_off_days"] == 3
    html_ = client.get(f"/v1/decisions/{d['id']}/kfs?format=html", headers=alice)
    assert html_.status_code == 200 and "Annual Percentage Rate" in html_.text


def test_access_export_and_erasure_with_legal_hold(client: TestClient, make_settings: Callable[..., Settings]) -> None:
    session = sign_in(client, "erase@example.com", "Erase Me")
    consent(client, session, "data_processing")
    app_id = client.post("/predict", json=GOOD_APPLICANT, headers=session).json()["application_id"]
    export = client.get("/v1/me/export", headers=session).json()
    assert export["applications"][0]["id"] == app_id and export["consents"]

    req = client.post("/v1/me/data-requests", headers=session, json={"kind": "ERASURE", "reason": "closing"}).json()
    assert client.get("/v1/data-requests", headers=OMAR).status_code == 403
    queue = client.get("/v1/data-requests?status=RECEIVED", headers=TARA).json()
    assert queue[0]["id"] == req["id"] and queue[0]["legal_hold"] is False
    assert client.post(f"/v1/data-requests/{req['id']}/resolve", headers=TARA,
                       json={"status": "APPROVED"}).json()["status"] == "APPROVED"

    result = retention.run(make_settings(), dry_run=False, store=client.app.state.document_store)  # type: ignore[attr-defined]
    assert result["erasures"][0]["result"] == "COMPLETED"
    assert client.get("/v1/me", headers=session).status_code == 401
    assert client.get(f"/v1/applications/{app_id}", headers=OMAR).status_code == 404

    held = sign_in(client, "held@example.com", "Held Customer")
    consent(client, held, "data_processing")
    held_app = client.post("/predict", json=GOOD_APPLICANT, headers=held).json()["application_id"]
    client.post(f"/v1/applications/{held_app}/submit", headers=held, json={"action": "SUBMIT_FOR_SANCTION"})
    client.post(f"/v1/applications/{held_app}/review", headers=OMAR, json={"decision": "OFFICER_APPROVED"})
    held_req = client.post("/v1/me/data-requests", headers=held, json={"kind": "ERASURE"}).json()
    hold = client.post(f"/v1/data-requests/{held_req['id']}/resolve", headers=TARA, json={"status": "APPROVED"})
    assert hold.status_code == 409 and hold.json()["error"]["code"] == "LEGAL_HOLD"


def test_retention_purges_only_old_unsanctioned_applications(client: TestClient,
                                                            make_settings: Callable[..., Settings]) -> None:
    alice = as_user("u-alice")
    old = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    kept = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    engine = create_engine(make_settings().database_url)
    with engine.begin() as conn:
        conn.execute(text("UPDATE applications SET updated_at = '2020-01-01 00:00:00' WHERE id IN (:a, :b)"),
                     {"a": old, "b": kept})
        conn.execute(text("UPDATE applications SET review_status = 'OFFICER_APPROVED' WHERE id = :b"), {"b": kept})
    engine.dispose()
    preview = retention.run(make_settings(), dry_run=True, store=client.app.state.document_store)  # type: ignore[attr-defined]
    assert preview["retention_purge"]["applications"] == 1
    assert client.get(f"/v1/applications/{old}", headers=alice).status_code == 200
    retention.run(make_settings(), dry_run=False, store=client.app.state.document_store)  # type: ignore[attr-defined]
    assert client.get(f"/v1/applications/{old}", headers=alice).status_code == 404
    assert client.get(f"/v1/applications/{kept}", headers=alice).status_code == 200
    events = client.get("/v1/audit-events", headers=OMAR).json()["items"]
    assert any(e["action"] == "privacy.retention_purge" for e in events)
    assert json.dumps(events).count("120000") == 0


def test_live_state_stream_rate_limits_and_security_headers(make_settings: Callable[..., Settings], explainer,
                                                            document_ai, risk_model) -> None:
    app = create_app(make_settings(rate_limit_per_minute=8, sse_poll_seconds=0.2), explainer=explainer,
                     today=lambda: TODAY, document_ai=document_ai, eligibility_model=risk_model)
    with TestClient(app) as c:
        with c.stream("GET", "/v1/events/stream?max_events=1", headers=OMAR) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            body = "".join(r.iter_text())
        event = json.loads(body.split("data: ", 1)[1].split("\n", 1)[0])
        assert event["tenant_id"] == "t-northwind" and "pending_officer_review" in event
        assert c.get("/v1/events/stream?max_events=1").status_code == 401
        headers = c.get("/v1/me", headers=TARA).headers
        assert headers["X-Frame-Options"] == "DENY" and "default-src 'none'" in headers["Content-Security-Policy"]
        statuses = [c.get("/v1/me", headers=TARA).status_code for _ in range(10)]
        assert 429 in statuses
        limited = c.get("/v1/me", headers=TARA)
        assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
        assert c.get("/v1/me", headers=OMAR).status_code == 200  # limits are per client
        assert c.get("/healthz").status_code == 200
    app.state.engine.dispose()


def test_s3_store_uses_kms_and_application_encryption() -> None:
    from app.infrastructure.storage import EncryptingStore, S3DocumentStore

    class FakeS3:
        def __init__(self) -> None:
            self.objects: dict[str, bytes] = {}
            self.calls: list[dict[str, str]] = []

        def put_object(self, Bucket: str, Key: str, Body: bytes, **extra: str) -> None:  # noqa: N803
            self.objects[Key] = Body
            self.calls.append({"Bucket": Bucket, "Key": Key, **extra})

        def get_object(self, Bucket: str, Key: str) -> dict:  # noqa: N803
            import io

            return {"Body": io.BytesIO(self.objects[Key])}

        def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
            self.objects.pop(Key, None)

    crypto.configure(KEYS)
    try:
        fake = FakeS3()
        store = EncryptingStore(S3DocumentStore("bucket", "docs", kms_key_id="alias/vla", client=fake))
        digest = "a" * 64
        key = store.put_kind("t-northwind", digest, b"salary slip", "contract")
        assert key == f"t-northwind/contract/{digest}"
        assert fake.calls[0]["Key"] == f"docs/{key}" and fake.calls[0]["ServerSideEncryption"] == "aws:kms"
        assert fake.objects[f"docs/{key}"].startswith(crypto.BLOB_MAGIC)
        assert store.get(key) == b"salary slip"
        store.delete(key)
        assert not fake.objects
        with pytest.raises(ValueError):
            store.get("../etc/passwd")
    finally:
        crypto.configure(None)
