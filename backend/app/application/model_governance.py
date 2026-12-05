"""Lender-owned credit-risk models: upload historical data -> train -> validation report -> independent approval
(maker-checker) -> activation. Exactly one ACTIVE model per lender; every step is audited."""

import hashlib
import io
import json
import logging
from datetime import timedelta
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application import services as svc
from app.application.errors import conflict, forbidden, not_found, unprocessable
from app.application.security import Principal
from app.domain.applicant import ApplicantInput
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import Application, AuditEvent, Decision, ModelVersion, utcnow
from app.infrastructure.storage import EncryptingStore
from app.ml.features import from_applicant
from app.ml.validation import drift

log = logging.getLogger(__name__)
MAX_DATASET_BYTES = 50 * 1024 * 1024
MODEL_NAME = "vla-eligibility"  # the model family referenced by lending policies (credit_risk.model_name)


def version_view(row: ModelVersion, detail: bool = False) -> dict[str, Any]:
    iso = lambda dt: svc._iso(dt) if dt else None  # noqa: E731
    card = json.loads(row.card_json) if row.card_json else None
    report = json.loads(row.report_json) if row.report_json else None
    view: dict[str, Any] = {
        "id": row.id, "name": row.name, "version": row.version, "status": row.status,
        "dataset_sha256": row.dataset_sha256, "artifact_sha256": row.artifact_sha256, "error": row.error,
        "created_by": row.created_by, "created_at": iso(row.created_at), "reviewed_by": row.reviewed_by,
        "reviewed_at": iso(row.reviewed_at), "review_note": row.review_note, "activated_at": iso(row.activated_at),
        "algorithm": card["algorithm"] if card else None,
        "test_metrics": card["test_metrics"] if card else None,
        "warnings": (report or {}).get("warnings", []),
    }
    if detail:
        view["card"] = card
        view["report"] = ({k: v for k, v in report.items() if k != "feature_baseline"}
                          if report and "warnings" in report else None)
    return view


def _get(session: Session, p: Principal, version_id: str) -> ModelVersion:
    row = session.scalar(select(ModelVersion).where(ModelVersion.tenant_id == p.tenant_id,
                                                    ModelVersion.id == version_id))
    if row is None:
        raise not_found("Model version")
    return row


def submit_dataset(session: Session, p: Principal, store: EncryptingStore, data: bytes, filename: str,
                   cid: str | None) -> ModelVersion:
    p.require("model:train")
    if not data or len(data) > MAX_DATASET_BYTES:
        raise unprocessable("INVALID_DATASET", "Upload a non-empty CSV of at most 50 MB")
    try:
        raw = pd.read_csv(io.BytesIO(data))
    except Exception as exc:
        raise unprocessable("INVALID_CSV", "The file could not be parsed as CSV") from exc
    from app.ml.pipeline import validate_dataset

    problems = validate_dataset(raw)
    if problems:
        raise unprocessable("DATASET_REJECTED", "The dataset does not meet the training requirements",
                            {"problems": problems})
    if session.scalar(select(ModelVersion.id).where(ModelVersion.tenant_id == p.tenant_id,
                                                    ModelVersion.status == "TRAINING")):
        raise conflict("TRAINING_IN_PROGRESS", "Another model is training; wait for it to finish")
    digest = hashlib.sha256(data).hexdigest()
    key = store.put_kind(p.tenant_id, digest, data, "dataset")
    today = utcnow().strftime("%Y.%m.%d")
    seq = (session.scalar(select(func.count()).select_from(ModelVersion).where(
        ModelVersion.tenant_id == p.tenant_id, ModelVersion.version.like(f"{today}.%"))) or 0) + 1
    row = ModelVersion(tenant_id=p.tenant_id, name=MODEL_NAME, version=f"{today}.{seq}", status="TRAINING",
                       dataset_sha256=digest, dataset_key=key, created_by=p.user_id,
                       report_json=json.dumps({"source_file": filename[:120]}))
    session.add(row)
    session.flush()
    svc.audit(session, p, "model.training_started", "model_version", row.id,
              {"rows": int(len(raw)), "dataset_sha256": digest}, cid)
    return row


def run_training(sessions: sessionmaker[Session], store: EncryptingStore, tenant_id: str, version_id: str,
                 algorithms: tuple[str, ...] | None = None) -> None:
    """Background job: trains from the stored dataset and records the artifact, card and validation report."""
    import joblib

    from app.ml.pipeline import train_from_frame

    with sessions() as s:
        bind_tenant(s, tenant_id)
        row = s.scalar(select(ModelVersion).where(ModelVersion.tenant_id == tenant_id, ModelVersion.id == version_id))
        if row is None or row.status != "TRAINING":
            return
        try:
            data = store.get(row.dataset_key)
            source = json.loads(row.report_json or "{}").get("source_file", "dataset.csv")
            model, card, _, report = train_from_frame(pd.read_csv(io.BytesIO(data)), row.name,
                                                      f"{tenant_id}-{row.version}", source, row.dataset_sha256,
                                                      algorithms)
            buf = io.BytesIO()
            joblib.dump(model, buf)
            artifact = buf.getvalue()
            sha = hashlib.sha256(artifact).hexdigest()
            card["artifact_sha256"] = sha
            row.artifact_key = store.put_kind(tenant_id, sha, artifact, "model")
            row.artifact_sha256, row.card_json, row.report_json = sha, json.dumps(card), json.dumps(report)
            row.status = "PENDING_APPROVAL"
            action, details = "model.trained", {"algorithm": card["algorithm"],
                                               "roc_auc": card["test_metrics"]["roc_auc"]}
        except Exception as exc:
            log.exception("model training failed for %s", version_id)
            row.status, row.error = "FAILED", f"{type(exc).__name__}: {str(exc)[:500]}"
            action, details = "model.training_failed", {"error": type(exc).__name__}
        s.add(AuditEvent(tenant_id=tenant_id, actor_user_id="system:trainer", action=action,
                         entity_type="model_version", entity_id=version_id, details_json=json.dumps(details)))
        s.commit()


def fail_stale_training(sessions: sessionmaker[Session], older_than: timedelta = timedelta(hours=2)) -> int:
    """Startup sweep: a process restart interrupts in-process training; mark it failed so it can be retried."""
    with sessions() as s:
        rows = list(s.scalars(select(ModelVersion).where(ModelVersion.status == "TRAINING",
                                                         ModelVersion.created_at < utcnow() - older_than)))
        for row in rows:
            row.status, row.error = "FAILED", "Training was interrupted; upload the dataset again"
        s.commit()
        return len(rows)


def list_versions(session: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("model:read")
    rows = session.scalars(select(ModelVersion).where(ModelVersion.tenant_id == p.tenant_id)
                           .order_by(ModelVersion.created_at.desc()))
    return [version_view(r) for r in rows]


def get_version(session: Session, p: Principal, version_id: str) -> dict[str, Any]:
    p.require("model:read")
    return version_view(_get(session, p, version_id), detail=True)


def review(session: Session, p: Principal, version_id: str, decision: str, note: str | None,
           cid: str | None) -> dict[str, Any]:
    p.require("model:approve")
    row = _get(session, p, version_id)
    if row.status != "PENDING_APPROVAL":
        raise conflict("NOT_PENDING", f"Only models pending approval can be reviewed (status {row.status})")
    if row.created_by == p.user_id:
        raise forbidden("Maker-checker: the person who trained a model cannot approve it")
    if decision == "APPROVED" and not (note or "").strip():
        raise unprocessable("NOTE_REQUIRED", "Record the validation rationale when approving a model")
    row.status, row.review_note = decision, (note or "").strip()[:2000] or None
    row.reviewed_by, row.reviewed_at = p.user_id, utcnow()
    svc.audit(session, p, f"model.{decision.lower()}", "model_version", row.id, {}, cid)
    return version_view(row, detail=True)


def activate(session: Session, p: Principal, version_id: str, cid: str | None) -> dict[str, Any]:
    p.require("model:approve")
    row = _get(session, p, version_id)
    if row.status != "APPROVED":
        raise conflict("NOT_APPROVED", "Only an approved model can be activated")
    for current in session.scalars(select(ModelVersion).where(ModelVersion.tenant_id == p.tenant_id,
                                                              ModelVersion.status == "ACTIVE")):
        current.status = "RETIRED"
        svc.audit(session, p, "model.retired", "model_version", current.id, {"replaced_by": row.id}, cid)
    session.flush()
    row.status, row.activated_at = "ACTIVE", utcnow()
    svc.audit(session, p, "model.activated", "model_version", row.id, {"artifact_sha256": row.artifact_sha256}, cid)
    return version_view(row, detail=True)


def retire(session: Session, p: Principal, version_id: str, cid: str | None) -> dict[str, Any]:
    p.require("model:approve")
    row = _get(session, p, version_id)
    if row.status not in ("ACTIVE", "APPROVED"):
        raise conflict("NOT_RETIRABLE", f"A {row.status} model cannot be retired")
    row.status = "RETIRED"
    svc.audit(session, p, "model.retired", "model_version", row.id, {}, cid)
    return version_view(row, detail=True)


def monitoring(session: Session, p: Principal, version_id: str, days: int) -> dict[str, Any]:
    """Feature drift (PSI) of recent applications against the training baseline, plus live decision mix."""
    p.require("model:read")
    row = _get(session, p, version_id)
    report = json.loads(row.report_json or "{}")
    baseline = report.get("feature_baseline")
    if not baseline:
        raise conflict("NO_BASELINE", "This model has no training baseline to compare against")
    since = utcnow() - timedelta(days=days)
    apps = list(session.scalars(select(Application).where(Application.tenant_id == p.tenant_id,
                                                          Application.created_at >= since)))
    rows = []
    for app in apps:
        try:
            applicant = ApplicantInput.model_validate_json(app.input_json)
            if applicant.income_amount is not None:
                rows.append(from_applicant(applicant))
        except Exception:  # incomplete drafts are skipped
            continue
    decisions = list(session.scalars(select(Decision.outcome).where(Decision.tenant_id == p.tenant_id,
                                                                    Decision.evaluated_at >= since)))
    approved = sum(1 for d in decisions if d == "APPROVED")
    result: dict[str, Any] = {"model_version_id": row.id, "window_days": days, "applications": len(rows),
                              "decisions": len(decisions),
                              "approval_rate": round(approved / len(decisions), 4) if decisions else None,
                              "training_approval_rate": json.loads(row.card_json or "{}").get(
                                  "training_data", {}).get("approval_rate")}
    if len(rows) < 30:
        result["drift"] = {"status": "insufficient_data", "features": {}, "max_psi": None}
    else:
        result["drift"] = drift(baseline, pd.DataFrame(rows))
    return result
