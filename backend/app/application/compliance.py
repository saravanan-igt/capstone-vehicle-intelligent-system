"""Compliance use cases: consent ledger, Key Fact Statement, data-subject access export and erasure requests."""

import html
import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application import services as svc
from app.application.errors import AppError, conflict, forbidden, not_found, unprocessable
from app.application.security import Principal
from app.domain import consent as consent_texts
from app.domain import eligibility
from app.domain.kfs import key_fact_statement
from app.infrastructure.models import (
    Application,
    ApplicationDocument,
    Consent,
    DataSubjectRequest,
    Decision,
    LoanContract,
    Tenant,
    TenantSettings,
    User,
    utcnow,
)

DSR_KINDS = ("ERASURE", "ACCESS")
DSR_RESOLUTIONS = ("APPROVED", "REJECTED", "RETAINED_LEGAL_OBLIGATION")


# ---------- consent ledger ----------

def consent_texts_view() -> list[dict[str, Any]]:
    return [{"purpose": c.purpose, "version": c.version, "title": c.title, "text": c.text,
             "required_for": c.required_for, "sha256": c.sha256} for c in consent_texts.CONSENT_TEXTS.values()]


def consent_view(row: Consent) -> dict[str, Any]:
    return {"id": row.id, "user_id": row.user_id, "application_id": row.application_id, "purpose": row.purpose,
            "text_version": row.text_version, "text_sha256": row.text_sha256, "channel": row.channel,
            "created_at": svc._iso(row.created_at),
            "withdrawn_at": svc._iso(row.withdrawn_at) if row.withdrawn_at else None,
            "active": row.withdrawn_at is None}


def grant_consent(session: Session, p: Principal, purpose: str, text_version: str, text_sha256: str,
                  application_id: str | None, channel: str, cid: str | None) -> dict[str, Any]:
    text = consent_texts.current(purpose)
    if text is None:
        raise unprocessable("UNKNOWN_PURPOSE", f"Unknown consent purpose '{purpose}'")
    if text_version != text.version or text_sha256 != text.sha256:
        raise conflict("CONSENT_TEXT_CHANGED", "The consent text has changed; reload and review it before agreeing")
    if application_id is not None:
        app = svc.get_application(session, p, application_id)
        if app.applicant_user_id != p.user_id:
            raise forbidden("Only the applicant can give consent for this application")
    row = Consent(tenant_id=p.tenant_id, user_id=p.user_id, application_id=application_id, purpose=purpose,
                  text_version=text.version, text_sha256=text.sha256, channel=channel[:32])
    session.add(row)
    session.flush()
    svc.audit(session, p, "consent.granted", "consent", row.id,
              {"purpose": purpose, "version": text.version, "application_id": application_id}, cid)
    return consent_view(row)


def withdraw_consent(session: Session, p: Principal, consent_id: str, cid: str | None) -> dict[str, Any]:
    row = session.scalar(select(Consent).where(Consent.tenant_id == p.tenant_id, Consent.id == consent_id,
                                               Consent.user_id == p.user_id))
    if row is None:
        raise not_found("Consent")
    if row.withdrawn_at is None:
        row.withdrawn_at = utcnow()
        svc.audit(session, p, "consent.withdrawn", "consent", row.id, {"purpose": row.purpose}, cid)
    return consent_view(row)


def list_consents(session: Session, p: Principal, user_id: str | None = None) -> list[dict[str, Any]]:
    target = user_id or p.user_id
    if target != p.user_id and not p.has("application:read_all"):
        raise forbidden("Not permitted to view another customer's consents")
    rows = session.scalars(select(Consent).where(Consent.tenant_id == p.tenant_id, Consent.user_id == target)
                           .order_by(Consent.created_at.desc()))
    return [consent_view(r) for r in rows]


def active_consent(session: Session, tenant_id: str, user_id: str, purpose: str,
                   application_id: str | None = None) -> Consent | None:
    """A general consent covers every application; an application-scoped one covers only that application."""
    text = consent_texts.current(purpose)
    rows = session.scalars(select(Consent).where(
        Consent.tenant_id == tenant_id, Consent.user_id == user_id, Consent.purpose == purpose,
        Consent.withdrawn_at.is_(None)).order_by(Consent.created_at.desc()))
    for row in rows:
        if text is not None and row.text_version != text.version:
            continue
        if row.application_id is None or row.application_id == application_id:
            return row
    return None


def require_consent(session: Session, tenant_id: str, user_id: str, purpose: str,
                    application_id: str | None = None) -> Consent:
    row = active_consent(session, tenant_id, user_id, purpose, application_id)
    if row is None:
        text = consent_texts.current(purpose)
        raise AppError(428, "CONSENT_REQUIRED",
                       f"The customer's consent for '{text.title if text else purpose}' is required first",
                       {"purpose": purpose, "version": text.version if text else None})
    return row


# ---------- Key Fact Statement ----------

def _tenant_disclosures(session: Session, tenant_id: str) -> dict[str, Any]:
    tenant = session.get(Tenant, tenant_id)
    ts = session.get(TenantSettings, tenant_id)
    return {
        "lender_name": (ts.brand_name if ts and ts.brand_name else tenant.name if tenant else tenant_id),
        "regulated_entity": ts.regulatory_entity if ts else None,
        "cooling_off_days": ts.cooling_off_days if ts else 3,
        "grievance_officer": {"name": ts.grievance_officer_name if ts else None,
                              "email": ts.grievance_officer_email if ts else None,
                              "phone": ts.grievance_officer_phone if ts else None},
        "support": {"email": ts.support_email if ts else None, "phone": ts.support_phone if ts else None},
    }


def kfs_for_decision(session: Session, p: Principal, decision_id: str) -> dict[str, Any]:
    d = svc.get_decision(session, p, decision_id)
    if d.outcome != eligibility.APPROVED:
        raise conflict("DECISION_NOT_APPROVED", "A Key Fact Statement is issued only for approved decisions")
    snap = json.loads(d.snapshot_json)
    result = snap["result"]
    facts = key_fact_statement(Decimal(result["eligible_principal"]), Decimal(result["annual_rate"]),
                               int(result["tenure_months"]), Decimal(result["processing_fee"]),
                               Decimal(result["emi"]))
    disclosures = _tenant_disclosures(session, p.tenant_id)
    return {
        "decision_id": d.id, "application_id": d.application_id, "issued_at": utcnow().isoformat(),
        "policy": {k: snap["policy"].get(k) for k in ("policy_code", "version")},
        **disclosures, **facts,
        "cooling_off": (f"You may exit the loan within {disclosures['cooling_off_days']} days of disbursement by "
                        "repaying the principal and proportionate interest, without any penalty."),
        "recovery": "Recovery agents, if engaged, act only as permitted by the lender's published fair-practices "
                    "code and RBI directions.",
        "indicative": True,
    }


def kfs_html(kfs: dict[str, Any]) -> str:
    e = html.escape
    rows = [("Lender", kfs["lender_name"]), ("Regulated entity", kfs.get("regulated_entity") or "-"),
            ("Loan amount (INR)", kfs["loan_amount"]),
            ("Processing fee (INR, upfront)", kfs["fees_and_charges"]["processing_fee"]),
            ("Net disbursed amount (INR)", kfs["net_disbursed_amount"]),
            ("Interest rate (fixed, nominal p.a.)", f"{kfs['interest_rate_annual_nominal_percent']}%"),
            ("Annual Percentage Rate (APR)", f"{kfs['annual_percentage_rate_percent']}%"),
            ("Tenure / instalments", f"{kfs['tenure_months']} monthly instalments"),
            ("EMI (INR)", kfs["emi"]), ("Total interest (INR)", kfs["total_interest"]),
            ("Total amount payable (INR)", kfs["total_amount_payable"]),
            ("Cooling-off period", kfs["cooling_off"]),
            ("Grievance redressal officer", ", ".join(v for v in kfs["grievance_officer"].values() if v) or "-"),
            ("Recovery", kfs["recovery"])]
    body = "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>" for k, v in rows)
    sched = "".join(f"<tr><td>{r['month']}</td><td>{r['opening_balance']}</td><td>{r['emi']}</td>"
                    f"<td>{r['interest']}</td><td>{r['principal']}</td><td>{r['closing_balance']}</td></tr>"
                    for r in kfs["repayment_schedule"])
    return ("<!doctype html><html><head><meta charset='utf-8'><title>Key Fact Statement</title>"
            "<style>body{font-family:sans-serif;max-width:860px;margin:24px auto}table{border-collapse:collapse;"
            "width:100%;margin-bottom:24px}th,td{border:1px solid #ccc;padding:6px;text-align:left}"
            "th{background:#f3f5fb;width:40%}</style></head><body>"
            f"<h1>Key Fact Statement</h1><p>Application {e(kfs['application_id'])} · issued {e(kfs['issued_at'])}</p>"
            f"<table>{body}</table><h2>Repayment schedule</h2><table><tr><th>Month</th><th>Opening</th><th>EMI</th>"
            f"<th>Interest</th><th>Principal</th><th>Closing</th></tr>{sched}</table></body></html>")


# ---------- data-subject rights ----------

def export_my_data(session: Session, p: Principal) -> dict[str, Any]:
    user = session.get(User, p.user_id)
    assert user is not None
    apps = list(session.scalars(select(Application).where(Application.tenant_id == p.tenant_id,
                                                          Application.applicant_user_id == p.user_id)))
    app_ids = [a.id for a in apps]
    decisions = list(session.scalars(select(Decision).where(Decision.tenant_id == p.tenant_id,
                                                            Decision.application_id.in_(app_ids)))) if app_ids else []
    docs = list(session.scalars(select(ApplicationDocument).where(
        ApplicationDocument.tenant_id == p.tenant_id, ApplicationDocument.application_id.in_(app_ids)))) \
        if app_ids else []
    svc.audit(session, p, "privacy.data_exported", "user", p.user_id)
    return {
        "exported_at": utcnow().isoformat(),
        "profile": {"user_id": user.id, "display_name": user.display_name, "email": user.email},
        "applications": [{"id": a.id, "created_at": svc._iso(a.created_at), "status": a.status,
                          "review_status": a.review_status, "input": json.loads(a.input_json),
                          "customer_note": a.customer_note} for a in apps],
        "decisions": [{"id": d.id, "application_id": d.application_id, "status": d.status, "outcome": d.outcome,
                       "evaluated_at": svc._iso(d.evaluated_at)} for d in decisions],
        "documents": [svc.application_document_view(x) for x in docs],
        "consents": list_consents(session, p),
    }


def _dsr_view(row: DataSubjectRequest) -> dict[str, Any]:
    return {"id": row.id, "user_id": row.user_id, "kind": row.kind, "status": row.status, "reason": row.reason,
            "resolution_note": row.resolution_note, "resolved_by": row.resolved_by,
            "created_at": svc._iso(row.created_at),
            "resolved_at": svc._iso(row.resolved_at) if row.resolved_at else None}


def has_legal_hold(session: Session, tenant_id: str, user_id: str) -> bool:
    """Sanctioned loans must be retained for the regulatory period (KYC/AML record keeping)."""
    app_ids = [a for a in session.scalars(select(Application.id).where(
        Application.tenant_id == tenant_id, Application.applicant_user_id == user_id,
        Application.review_status == "OFFICER_APPROVED"))]
    contract = session.scalar(select(LoanContract.id).join(
        Application, (Application.tenant_id == LoanContract.tenant_id) & (Application.id == LoanContract.application_id)
    ).where(LoanContract.tenant_id == tenant_id, Application.applicant_user_id == user_id).limit(1))
    return bool(app_ids) or contract is not None


def create_data_request(session: Session, p: Principal, kind: str, reason: str | None,
                        cid: str | None) -> dict[str, Any]:
    if kind not in DSR_KINDS:
        raise unprocessable("INVALID_KIND", "kind must be ERASURE or ACCESS")
    open_req = session.scalar(select(DataSubjectRequest).where(
        DataSubjectRequest.tenant_id == p.tenant_id, DataSubjectRequest.user_id == p.user_id,
        DataSubjectRequest.kind == kind, DataSubjectRequest.status.in_(("RECEIVED", "APPROVED"))))
    if open_req is not None:
        return _dsr_view(open_req)
    row = DataSubjectRequest(tenant_id=p.tenant_id, user_id=p.user_id, kind=kind, status="RECEIVED",
                             reason=(reason or "").strip()[:2000] or None)
    session.add(row)
    session.flush()
    svc.audit(session, p, "privacy.request_created", "data_subject_request", row.id, {"kind": kind}, cid)
    return _dsr_view(row)


def list_my_data_requests(session: Session, p: Principal) -> list[dict[str, Any]]:
    rows = session.scalars(select(DataSubjectRequest).where(DataSubjectRequest.tenant_id == p.tenant_id,
                                                            DataSubjectRequest.user_id == p.user_id)
                           .order_by(DataSubjectRequest.created_at.desc()))
    return [_dsr_view(r) for r in rows]


def list_data_requests(session: Session, p: Principal, status: str | None) -> list[dict[str, Any]]:
    p.require("privacy:manage")
    q = select(DataSubjectRequest).where(DataSubjectRequest.tenant_id == p.tenant_id)
    if status:
        q = q.where(DataSubjectRequest.status == status)
    out = []
    for row in session.scalars(q.order_by(DataSubjectRequest.created_at.desc()).limit(200)):
        view = _dsr_view(row)
        view["legal_hold"] = has_legal_hold(session, p.tenant_id, row.user_id)
        out.append(view)
    return out


def resolve_data_request(session: Session, p: Principal, request_id: str, status: str, note: str | None,
                         cid: str | None) -> dict[str, Any]:
    p.require("privacy:manage")
    if status not in DSR_RESOLUTIONS:
        raise unprocessable("INVALID_STATUS", f"status must be one of {', '.join(DSR_RESOLUTIONS)}")
    row = session.scalar(select(DataSubjectRequest).where(DataSubjectRequest.tenant_id == p.tenant_id,
                                                          DataSubjectRequest.id == request_id))
    if row is None:
        raise not_found("Data request")
    if row.status != "RECEIVED":
        raise conflict("ALREADY_RESOLVED", f"Request is already {row.status}")
    if status == "APPROVED" and row.kind == "ERASURE" and has_legal_hold(session, p.tenant_id, row.user_id):
        raise conflict("LEGAL_HOLD", "The customer has a sanctioned loan; records must be retained "
                                     "(resolve as RETAINED_LEGAL_OBLIGATION)")
    row.status = status
    row.resolution_note = (note or "").strip()[:2000] or None
    row.resolved_by = p.user_id
    row.resolved_at = utcnow()
    svc.audit(session, p, "privacy.request_resolved", "data_subject_request", row.id, {"status": status}, cid)
    return _dsr_view(row)
