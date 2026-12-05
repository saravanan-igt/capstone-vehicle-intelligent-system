"""Production readiness, part C: lender-owned credit-risk models with validation report, maker-checker approval,
activation, tamper-evident artifacts and drift monitoring."""

import importlib.util
import io
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.infrastructure import crypto
from tests.conftest import GOOD_APPLICANT, as_user

ROOT = Path(__file__).resolve().parents[2]
PRIYA, MIRA, OMAR, TARA = as_user("u-priya"), as_user("u-mira"), as_user("u-omar"), as_user("u-tara")


def _generator():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("generate_loans", ROOT / "data" / "generate_loans.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.generate


def dataset(rows: int = 900, with_segment: bool = True) -> bytes:
    df = _generator()(rows, 7)
    if with_segment:
        df["audit_segment"] = np.where(np.random.default_rng(1).random(len(df)) < 0.5, "group_a", "group_b")
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode()


@pytest.fixture()
def model_client(client: TestClient) -> Iterator[TestClient]:
    client.app.state.training_algorithms = ("logistic_regression",)  # type: ignore[attr-defined]
    yield client


def upload(client: TestClient, headers: dict[str, str], data: bytes) -> dict:  # type: ignore[type-arg]
    r = client.post("/v1/models/datasets", content=data,
                    headers={**headers, "Content-Type": "text/csv", "X-Filename": "history.csv"})
    assert r.status_code == 202, r.text
    return r.json()


def test_dataset_validation_and_permissions(model_client: TestClient) -> None:
    assert model_client.post("/v1/models/datasets", content=dataset(), headers={
        **OMAR, "Content-Type": "text/csv"}).status_code == 403
    bad = model_client.post("/v1/models/datasets", content=b"a,b\n1,2\n", headers={**PRIYA, "Content-Type": "text/csv"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "DATASET_REJECTED"
    assert any("missing column" in p for p in bad.json()["error"]["details"]["problems"])
    small = model_client.post("/v1/models/datasets", content=dataset(100),
                              headers={**PRIYA, "Content-Type": "text/csv"})
    assert small.status_code == 422


def test_train_review_activate_and_use_a_lender_model(model_client: TestClient) -> None:
    client = model_client
    started = upload(client, PRIYA, dataset())
    assert started["status"] == "TRAINING"
    trained = client.get(f"/v1/models/{started['id']}", headers=OMAR).json()
    assert trained["status"] == "PENDING_APPROVAL", trained.get("error")
    report = trained["report"]
    assert report["calibration"]["bins"] and report["protected_attributes_used_as_features"] is False
    assert {"employment_category", "audit_segment"} <= set(report["fairness"])
    assert "feature_baseline" not in report and trained["card"]["artifact_sha256"] == trained["artifact_sha256"]

    assert client.post(f"/v1/models/{started['id']}/review", headers=PRIYA,
                       json={"decision": "APPROVED", "note": "self"}).status_code == 403
    assert client.post(f"/v1/models/{started['id']}/review", headers=MIRA,
                       json={"decision": "APPROVED"}).status_code == 422
    assert client.post(f"/v1/models/{started['id']}/activate", headers=MIRA).status_code == 409
    approved = client.post(f"/v1/models/{started['id']}/review", headers=MIRA,
                           json={"decision": "APPROVED", "note": "Validated: AUC and calibration acceptable"})
    assert approved.json()["status"] == "APPROVED"
    assert client.get("/v1/models/active", headers=MIRA).json()["source"] == "platform_baseline"
    active = client.post(f"/v1/models/{started['id']}/activate", headers=MIRA).json()
    assert active["status"] == "ACTIVE"
    assert client.get("/v1/models/active", headers=MIRA).json()["source"] == "lender"

    alice = as_user("u-alice")
    app_id = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    decision = client.post(f"/v1/applications/{app_id}/evaluate", headers=alice).json()
    assert decision["snapshot"]["model"]["model_version"] == f"t-northwind-{active['version']}"
    assert decision["snapshot"]["model"]["artifact_sha256"] == active["artifact_sha256"]
    # Southbay still uses the platform baseline: models never cross lenders.
    assert client.get("/v1/models", headers=as_user("u-lena")).json() == []

    second = upload(client, PRIYA, dataset(950))
    client.post(f"/v1/models/{second['id']}/review", headers=MIRA, json={"decision": "APPROVED", "note": "ok"})
    client.post(f"/v1/models/{second['id']}/activate", headers=MIRA)
    statuses = {m["id"]: m["status"] for m in client.get("/v1/models", headers=MIRA).json()}
    assert statuses == {started["id"]: "RETIRED", second["id"]: "ACTIVE"}
    actions = {e["action"] for e in client.get("/v1/audit-events?limit=100", headers=TARA).json()["items"]}
    assert {"model.training_started", "model.trained", "model.approved", "model.activated", "model.retired"} <= actions


def test_one_person_cannot_train_and_approve_the_same_model(model_client: TestClient) -> None:
    sam = model_client.post("/v1/tenant/users", headers=TARA, json={
        "email": "sam@northwind.example", "display_name": "Sam Both",
        "roles": ["policy_admin", "model_risk_officer"]}).json()
    started = upload(model_client, as_user(sam["user_id"]), dataset())
    own = model_client.post(f"/v1/models/{started['id']}/review", headers=as_user(sam["user_id"]),
                            json={"decision": "APPROVED", "note": "mine"})
    assert own.status_code == 403


def test_tampered_artifact_sends_applications_to_manual_review(model_client: TestClient, tmp_path: Path) -> None:
    client = model_client
    started = upload(client, PRIYA, dataset())
    client.post(f"/v1/models/{started['id']}/review", headers=MIRA, json={"decision": "APPROVED", "note": "ok"})
    active = client.post(f"/v1/models/{started['id']}/activate", headers=MIRA).json()
    blob = tmp_path / "docs" / "t-northwind" / "model" / active["artifact_sha256"]
    assert blob.exists()
    blob.write_bytes(crypto.encrypt_bytes(b"not a model"))
    alice = as_user("u-alice")
    app_id = client.post("/v1/applications", json=GOOD_APPLICANT, headers=alice).json()["id"]
    decision = client.post(f"/v1/applications/{app_id}/evaluate", headers=alice).json()
    assert decision["status"] == "NEEDS_REVIEW"
    assert decision["snapshot"]["result"]["reason_codes"] == ["CREDIT_RISK_MODEL_UNAVAILABLE"]


def test_drift_monitoring_compares_live_applications_with_training(model_client: TestClient) -> None:
    client = model_client
    started = upload(client, PRIYA, dataset())
    alice = as_user("u-alice")
    early = client.get(f"/v1/models/{started['id']}/monitoring", headers=MIRA).json()
    assert early["drift"]["status"] == "insufficient_data"
    for i in range(32):
        shifted = {**GOOD_APPLICANT, "income_amount": str(900000 + i * 1000), "credit_score": 880}
        client.post("/v1/applications", json=shifted, headers=alice)
    monitored = client.get(f"/v1/models/{started['id']}/monitoring", headers=MIRA).json()
    assert monitored["applications"] >= 32
    assert monitored["drift"]["features"]["monthly_income"]["level"] == "significant"
    assert monitored["drift"]["status"] == "significant"
