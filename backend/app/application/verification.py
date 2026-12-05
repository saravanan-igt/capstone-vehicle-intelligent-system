"""External verification of applicant data (credit bureau, PAN KYC, bank-statement income) and malware scanning.

Every check requires the applicant's recorded consent for that purpose, is stored with the provider reference, and
is applied to the next evaluation: verified values replace self-declared ones (conservatively) and the decision
snapshot records which fields were verified and by which check."""

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application import services as svc
from app.application.compliance import require_consent
from app.application.errors import AppError, forbidden, unprocessable
from app.application.security import Principal
from app.config import Settings
from app.domain.applicant import ApplicantInput, qualifying_monthly_income
from app.infrastructure.models import Application, User, Verification
from app.integrations import IntegrationFailed, resolve_integration
from app.integrations import providers as prov


def verification_view(row: Verification) -> dict[str, Any]:
    return {"id": row.id, "application_id": row.application_id, "kind": row.kind, "provider": row.provider,
            "mode": row.mode, "status": row.status, "reference": row.reference,
            "result": json.loads(row.result_json), "created_by": row.created_by,
            "created_at": svc._iso(row.created_at)}


def _app_for_check(session: Session, p: Principal, app_id: str) -> Application:
    app = svc.get_application(session, p, app_id)
    if app.applicant_user_id != p.user_id and not p.has("application:review"):
        raise forbidden("Only the applicant or a loan officer can run verifications")
    return app


def _record(session: Session, p: Principal, app: Application, kind: str, cfg_provider: str, mode: str, status: str,
            reference: str, result: dict[str, Any], consent_id: str | None, cid: str | None) -> Verification:
    row = Verification(tenant_id=p.tenant_id, application_id=app.id, kind=kind, provider=cfg_provider, mode=mode,
                       status=status, reference=reference[:128], result_json=json.dumps(result, sort_keys=True),
                       consent_id=consent_id, created_by=p.user_id)
    session.add(row)
    app.updated_at = svc.utcnow()
    session.flush()
    svc.audit(session, p, f"verification.{kind.lower()}", "application", app.id,
              {"verification_id": row.id, "status": status, "provider": cfg_provider, "mode": mode}, cid)
    return row


def _pan(pan: str) -> str:
    clean = pan.strip().upper()
    if not prov.PAN.match(clean):
        raise unprocessable("INVALID_PAN", "Enter a valid 10-character PAN (e.g. ABCDE1234F)")
    return clean


def bureau_pull(session: Session, p: Principal, settings: Settings, app_id: str, pan: str,
                cid: str | None) -> dict[str, Any]:
    app = _app_for_check(session, p, app_id)
    clean = _pan(pan)
    consent = require_consent(session, p.tenant_id, app.applicant_user_id, "bureau_pull", app.id)
    cfg = resolve_integration(session, settings, p.tenant_id, "bureau")
    applicant = session.get(User, app.applicant_user_id)
    report = prov.pull_bureau(cfg, clean, applicant.display_name if applicant else "", consent.id)
    result = {"score": report.score, "bureau": report.bureau, "active_loans": report.active_loans,
              "monthly_obligations": str(report.monthly_obligations), "pan": prov.mask_pan(clean)}
    row = _record(session, p, app, "BUREAU", cfg.provider, cfg.mode, "VERIFIED", report.reference, result,
                  consent.id, cid)
    return verification_view(row)


def kyc_verify(session: Session, p: Principal, settings: Settings, app_id: str, pan: str, name: str,
               dob: str | None, cid: str | None) -> dict[str, Any]:
    app = _app_for_check(session, p, app_id)
    clean = _pan(pan)
    consent = require_consent(session, p.tenant_id, app.applicant_user_id, "kyc_collection", app.id)
    cfg = resolve_integration(session, settings, p.tenant_id, "kyc")
    res = prov.verify_kyc(cfg, clean, name, dob)
    result = {"pan": prov.mask_pan(clean), "name_match": res.status == "VERIFIED",
              "name_on_record": res.name_on_record}
    row = _record(session, p, app, "KYC", cfg.provider, cfg.mode, res.status, res.reference, result, consent.id, cid)
    return verification_view(row)


def income_verify(session: Session, p: Principal, settings: Settings, app_id: str, cid: str | None) -> dict[str, Any]:
    app = _app_for_check(session, p, app_id)
    applicant = ApplicantInput.model_validate_json(app.input_json)
    if applicant.income_amount is None:
        raise unprocessable("INCOME_MISSING", "Declare an income before verifying it")
    consent = require_consent(session, p.tenant_id, app.applicant_user_id, "income_verification", app.id)
    cfg = resolve_integration(session, settings, p.tenant_id, "income")
    declared = qualifying_monthly_income(applicant)
    res = prov.verify_income(cfg, app.id, declared, consent.id)
    status = "VERIFIED" if res.verified_monthly_income > 0 else "FAILED"
    result = {"declared_monthly_income": str(declared.quantize(Decimal("0.01"))),
              "verified_monthly_income": str(res.verified_monthly_income), "months_analysed": res.months_analysed}
    row = _record(session, p, app, "INCOME", cfg.provider, cfg.mode, status, res.reference, result, consent.id, cid)
    return verification_view(row)


def list_verifications(session: Session, p: Principal, app_id: str) -> list[dict[str, Any]]:
    app = svc.get_application(session, p, app_id)
    rows = session.scalars(select(Verification).where(Verification.tenant_id == p.tenant_id,
                                                      Verification.application_id == app.id)
                           .order_by(Verification.created_at.desc()))
    return [verification_view(r) for r in rows]


def latest_verified(session: Session, tenant_id: str, app_id: str) -> dict[str, Verification]:
    rows = session.scalars(select(Verification).where(Verification.tenant_id == tenant_id,
                                                      Verification.application_id == app_id,
                                                      Verification.status == "VERIFIED")
                           .order_by(Verification.created_at.asc()))
    return {r.kind: r for r in rows}


def apply_verified(session: Session, tenant_id: str, app_id: str,
                   applicant: ApplicantInput) -> tuple[ApplicantInput, dict[str, Any]]:
    """Verified data replaces declarations conservatively: bureau score and loan count as reported, obligations and
    income the less favourable of declared vs verified. Returns the effective input and its provenance."""
    checks = latest_verified(session, tenant_id, app_id)
    updates: dict[str, Any] = {}
    used: dict[str, str] = {}
    bureau = checks.get("BUREAU")
    if bureau is not None:
        r = json.loads(bureau.result_json)
        declared = applicant.existing_monthly_obligations or Decimal(0)
        updates.update(credit_score=int(r["score"]), score_provider=r["bureau"], active_loans=int(r["active_loans"]),
                       existing_monthly_obligations=max(declared, Decimal(r["monthly_obligations"])))
        used.update(dict.fromkeys(("credit_score", "score_provider", "active_loans",
                                   "existing_monthly_obligations"), bureau.id))
    income = checks.get("INCOME")
    if income is not None and applicant.income_amount is not None:
        r = json.loads(income.result_json)
        verified = Decimal(r["verified_monthly_income"])
        updates.update(income_amount=min(qualifying_monthly_income(applicant), verified).quantize(Decimal("0.01")),
                       income_frequency="monthly")
        used.update(income_amount=income.id, income_frequency=income.id)
    provenance = {"verified": bool(used), "verified_fields": used,
                  "kyc_verified": "KYC" in checks}
    return (applicant.model_copy(update=updates) if updates else applicant), provenance


def sanction_checks(session: Session, settings: Settings, tenant_id: str, app_id: str) -> None:
    if not settings.require_verification_for_sanction:
        return
    checks = latest_verified(session, tenant_id, app_id)
    missing = [k for k in ("BUREAU", "KYC") if k not in checks]
    if missing:
        raise AppError(409, "VERIFICATION_REQUIRED",
                       f"Complete {' and '.join(m.lower() for m in missing)} verification before sanctioning",
                       {"missing": missing})


def ensure_clean(session: Session, settings: Settings, p: Principal, data: bytes, filename: str,
                 cid: str | None) -> None:
    """Fails closed: an unreachable scanner rejects the upload rather than accepting unscanned content."""
    cfg = resolve_integration(session, settings, p.tenant_id, "malware_scan")
    try:
        clean, signature = prov.scan(cfg, data)
    except IntegrationFailed as exc:
        raise AppError(503, "SCAN_UNAVAILABLE", "The file could not be scanned; try again shortly") from exc
    if not clean:
        svc.audit(session, p, "upload.malware_blocked", "upload", filename[:64], {"signature": signature}, cid)
        session.commit()
        raise AppError(422, "MALWARE_DETECTED", "The file was rejected by the malware scanner")
