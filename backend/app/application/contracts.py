"""Post-sanction lifecycle: Key Fact Statement + loan agreement -> e-sign -> e-NACH mandate -> ready -> disbursed.

Provider callbacks arrive on signed webhooks; state only moves forward, and every transition is audited and
notified to the customer."""

import hashlib
import html
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application import compliance
from app.application import services as svc
from app.application.errors import AppError, conflict, forbidden, not_found
from app.application.security import Principal
from app.config import Settings
from app.infrastructure.models import Application, AuditEvent, Decision, LoanContract, User, Vehicle, utcnow
from app.infrastructure.storage import EncryptingStore
from app.integrations import IntegrationConfig, resolve_integration, verify_signature
from app.integrations import providers as prov
from app.integrations.notify import notify

ESIGN_STATES = {"PENDING": {"SIGNED", "FAILED"}, "FAILED": {"PENDING"}}
MANDATE_STATES = {"PENDING": {"ACTIVE", "FAILED"}, "FAILED": {"PENDING"}}


def contract_view(c: LoanContract, include_kfs: bool = True) -> dict[str, Any]:
    iso = lambda dt: svc._iso(dt) if dt else None  # noqa: E731
    view = {"id": c.id, "application_id": c.application_id, "decision_id": c.decision_id,
            "agreement_sha256": c.agreement_sha256, "esign_status": c.esign_status, "esign_provider": c.esign_provider,
            "esign_reference": c.esign_ref, "esign_url": c.esign_url, "signed_at": iso(c.signed_at),
            "mandate_status": c.mandate_status, "mandate_provider": c.mandate_provider,
            "mandate_reference": c.mandate_ref, "mandate_url": c.mandate_url, "mandate_at": iso(c.mandate_at),
            "disbursement_status": c.disbursement_status, "disbursement_reference": c.disbursement_ref,
            "disbursed_at": iso(c.disbursed_at), "created_at": iso(c.created_at), "updated_at": iso(c.updated_at)}
    if include_kfs:
        view["kfs"] = json.loads(c.kfs_json)
    return view


def _latest_approved(session: Session, tenant_id: str, app_id: str) -> Decision:
    d = session.scalar(select(Decision).where(Decision.tenant_id == tenant_id, Decision.application_id == app_id)
                       .order_by(Decision.evaluated_at.desc()).limit(1))
    if d is None or d.outcome != "APPROVED":
        raise conflict("DECISION_NOT_APPROVED", "The latest decision must be approved")
    return d


def agreement_html(kfs: dict[str, Any], borrower: User, vehicle: Vehicle | None, contract_id: str) -> str:
    e = html.escape
    veh = f"{vehicle.make} {vehicle.model} {vehicle.variant}" if vehicle else "the vehicle stated in the invoice"
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>Loan agreement</title></head><body>"
        f"<h1>Vehicle loan agreement</h1><p>Agreement {e(contract_id)} between {e(kfs['lender_name'])} "
        f"(the Lender) and {e(borrower.display_name)} (the Borrower).</p>"
        f"<p>The Lender agrees to lend INR {e(kfs['loan_amount'])} for the purchase of {e(veh)}, repayable in "
        f"{e(str(kfs['tenure_months']))} monthly instalments of INR {e(kfs['emi'])} at a fixed interest rate of "
        f"{e(kfs['interest_rate_annual_nominal_percent'])}% per annum (APR {e(kfs['annual_percentage_rate_percent'])}%)."
        f" A processing fee of INR {e(kfs['fees_and_charges']['processing_fee'])} is payable upfront.</p>"
        f"<p>{e(kfs['cooling_off'])}</p><p>The Key Fact Statement issued with this agreement forms part of it. "
        "The vehicle is hypothecated to the Lender until the loan is repaid in full.</p>"
        "<p><em>Template agreement: the lender's legal team must approve the final wording.</em></p></body></html>")


def _cfg(session: Session, settings: Settings, tenant_id: str, kind: str) -> IntegrationConfig:
    return resolve_integration(session, settings, tenant_id, kind)


def _notify_borrower(session: Session, settings: Settings, tenant_id: str, user_id: str, template: str,
                     context: dict[str, Any]) -> None:
    user = session.get(User, user_id)
    if user is not None:
        notify(session, settings, tenant_id, user.id, template, user.email, {"name": user.display_name, **context})


def create_contract(session: Session, p: Principal, settings: Settings, store: EncryptingStore, app_id: str,
                    cid: str | None) -> dict[str, Any]:
    p.require("contract:manage")
    app = svc.get_application(session, p, app_id)
    existing = session.scalar(select(LoanContract).where(LoanContract.tenant_id == p.tenant_id,
                                                         LoanContract.application_id == app.id))
    if existing is not None:
        return contract_view(existing)
    if app.review_status != "OFFICER_APPROVED":
        raise conflict("NOT_SANCTIONED", "An officer must approve and sanction the application first")
    decision = _latest_approved(session, p.tenant_id, app.id)
    kfs = compliance.kfs_for_decision(session, p, decision.id)
    borrower = session.get(User, app.applicant_user_id)
    assert borrower is not None
    vehicle = session.get(Vehicle, app.selected_vehicle_id) if app.selected_vehicle_id else None
    contract = LoanContract(tenant_id=p.tenant_id, application_id=app.id, decision_id=decision.id,
                            kfs_json=json.dumps(kfs, sort_keys=True), agreement_sha256="", agreement_key="",
                            created_by=p.user_id)
    session.add(contract)
    session.flush()
    doc = agreement_html(kfs, borrower, vehicle, contract.id).encode("utf-8")
    digest = hashlib.sha256(doc).hexdigest()
    contract.agreement_sha256 = digest
    contract.agreement_key = store.put_kind(p.tenant_id, digest, doc, "contract")
    cfg = _cfg(session, settings, p.tenant_id, "esign")
    req = prov.start_esign(cfg, contract.id, digest, {"name": borrower.display_name, "email": borrower.email},
                           settings.api_public_url)
    contract.esign_provider, contract.esign_ref, contract.esign_url = cfg.provider, req.reference, req.url
    contract.esign_status = "PENDING"
    session.flush()
    svc.audit(session, p, "contract.created", "loan_contract", contract.id,
              {"application_id": app.id, "agreement_sha256": digest, "esign_provider": cfg.provider}, cid)
    _notify_borrower(session, settings, p.tenant_id, borrower.id, "contract_ready", {"link": req.url})
    return contract_view(contract)


def get_contract(session: Session, p: Principal, app_id: str) -> LoanContract:
    app = svc.get_application(session, p, app_id)
    contract = session.scalar(select(LoanContract).where(LoanContract.tenant_id == p.tenant_id,
                                                         LoanContract.application_id == app.id))
    if contract is None:
        raise not_found("Loan contract")
    return contract


def agreement_file(session: Session, p: Principal, store: EncryptingStore, app_id: str) -> bytes:
    contract = get_contract(session, p, app_id)
    data = store.get(contract.agreement_key)
    if hashlib.sha256(data).hexdigest() != contract.agreement_sha256:
        raise AppError(500, "DOCUMENT_INTEGRITY_FAILED", "Stored agreement does not match its recorded hash")
    return data


def _event(session: Session, tenant_id: str, actor: str, action: str, contract: LoanContract,
           details: dict[str, Any], cid: str | None) -> None:
    session.add(AuditEvent(tenant_id=tenant_id, actor_user_id=actor, action=action, entity_type="loan_contract",
                           entity_id=contract.id, correlation_id=cid, details_json=json.dumps(details, sort_keys=True)))


def apply_provider_event(session: Session, settings: Settings, tenant_id: str, kind: str, reference: str,
                         status: str, actor: str, cid: str | None) -> LoanContract:
    """Applies an e-sign or e-NACH status change. Transitions only move forward; duplicates are idempotent."""
    column = LoanContract.esign_ref if kind == "esign" else LoanContract.mandate_ref
    contract = session.scalar(select(LoanContract).where(LoanContract.tenant_id == tenant_id, column == reference))
    if contract is None:
        raise not_found("Loan contract")
    now = utcnow()
    app = session.scalar(select(Application).where(Application.tenant_id == tenant_id,
                                                   Application.id == contract.application_id))
    assert app is not None
    if kind == "esign":
        if contract.esign_status == status:
            return contract
        if status not in ESIGN_STATES.get(contract.esign_status, set()):
            raise conflict("INVALID_TRANSITION", f"e-sign cannot move from {contract.esign_status} to {status}")
        contract.esign_status = status
        if status == "SIGNED":
            contract.signed_at = now
            cfg = _cfg(session, settings, tenant_id, "enach")
            kfs = json.loads(contract.kfs_json)
            borrower = session.get(User, app.applicant_user_id)
            mandate = prov.start_mandate(cfg, contract.id, Decimal(kfs["emi"]) * Decimal("1.5"),
                                         {"name": borrower.display_name if borrower else "",
                                          "email": borrower.email if borrower else ""}, settings.api_public_url)
            contract.mandate_provider, contract.mandate_ref, contract.mandate_url = (cfg.provider, mandate.reference,
                                                                                     mandate.url)
            contract.mandate_status = "PENDING"
            _notify_borrower(session, settings, tenant_id, app.applicant_user_id, "mandate_ready",
                             {"link": mandate.url})
    else:
        if contract.mandate_status == status:
            return contract
        if status not in MANDATE_STATES.get(contract.mandate_status, set()):
            raise conflict("INVALID_TRANSITION", f"mandate cannot move from {contract.mandate_status} to {status}")
        contract.mandate_status = status
        if status == "ACTIVE":
            contract.mandate_at = now
            if contract.esign_status == "SIGNED":
                contract.disbursement_status = "READY"
    contract.updated_at = now
    _event(session, tenant_id, actor, f"contract.{kind}_{status.lower()}", contract, {"reference": reference}, cid)
    session.flush()
    return contract


def verify_webhook(session: Session, settings: Settings, tenant_id: str, kind: str, body: bytes, timestamp: str,
                   signature: str) -> None:
    cfg = _cfg(session, settings, tenant_id, kind)
    if cfg.provider == "sandbox" or not cfg.secret:
        raise forbidden("Webhooks require a live provider with a signing secret")
    if not verify_signature(cfg.secret, body, timestamp, signature):
        raise AppError(401, "INVALID_SIGNATURE", "Webhook signature verification failed")


def sandbox_complete(session: Session, p: Principal, settings: Settings, kind: str, reference: str,
                     cid: str | None) -> dict[str, Any]:
    """Simulates the customer completing the provider's page. Only for sandbox-mode providers (never production)."""
    cfg = _cfg(session, settings, p.tenant_id, kind)
    if cfg.provider != "sandbox" or settings.app_env == "production":
        raise forbidden("Sandbox completion is only available for sandbox providers")
    column = LoanContract.esign_ref if kind == "esign" else LoanContract.mandate_ref
    contract = session.scalar(select(LoanContract).where(LoanContract.tenant_id == p.tenant_id, column == reference))
    if contract is None:
        raise not_found("Loan contract")
    app = svc.get_application(session, p, contract.application_id)
    if app.applicant_user_id != p.user_id:
        raise forbidden("Only the borrower can sign")
    updated = apply_provider_event(session, settings, p.tenant_id, kind, reference,
                                   "SIGNED" if kind == "esign" else "ACTIVE", p.user_id, cid)
    return contract_view(updated)


def mark_disbursed(session: Session, p: Principal, settings: Settings, app_id: str, reference: str,
                   cid: str | None) -> dict[str, Any]:
    p.require("contract:manage")
    contract = get_contract(session, p, app_id)
    if contract.disbursement_status == "DISBURSED":
        return contract_view(contract)
    if contract.disbursement_status != "READY":
        raise conflict("NOT_READY", "Disbursement needs a signed agreement and an active e-NACH mandate")
    contract.disbursement_status, contract.disbursement_ref = "DISBURSED", reference
    contract.disbursed_at = contract.updated_at = datetime.now(timezone.utc)
    svc.audit(session, p, "contract.disbursed", "loan_contract", contract.id, {"reference": reference}, cid)
    app = svc.get_application(session, p, app_id)
    _notify_borrower(session, settings, p.tenant_id, app.applicant_user_id, "disbursed",
                     {"application": app.id[:10], "reference": reference})
    return contract_view(contract)
