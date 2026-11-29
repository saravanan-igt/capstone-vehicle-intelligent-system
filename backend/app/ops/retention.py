"""Data retention and erasure, run as the database owner (Kubernetes CronJob / scheduled task):

    python -m app.ops.retention run [--dry-run]

1. Executes erasure requests approved by a lender's privacy administrator: deletes the customer's applications,
   decisions, explanations, verifications, documents and sessions in that lender, then anonymises the user record
   once no lender relationship remains. Consent and audit records are kept as evidence; they hold ids, not content.
2. Purges applications that never reached a sanctioned loan once they are older than RETENTION_DAYS_UNSANCTIONED.
Applications with a sanctioned loan are never purged here (regulatory record-keeping)."""

import argparse
import json
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.bootstrap import configure_runtime, store_from_settings
from app.config import Settings
from app.infrastructure.db import bind_tenant, make_engine, make_session_factory, session_scope
from app.infrastructure.models import (
    Application,
    ApplicationDocument,
    AuditEvent,
    CustomerSession,
    DataSubjectRequest,
    Decision,
    Explanation,
    LoanContract,
    Membership,
    Notification,
    PolicySourceDocument,
    User,
    Verification,
    utcnow,
)
from app.infrastructure.storage import DocumentStore

log = logging.getLogger("vla.retention")
SYSTEM_ACTOR = "system:retention"


def _audit(s: Session, tenant_id: str, action: str, entity_type: str, entity_id: str, details: dict[str, Any]) -> None:
    s.add(AuditEvent(tenant_id=tenant_id, actor_user_id=SYSTEM_ACTOR, action=action, entity_type=entity_type,
                     entity_id=entity_id, details_json=json.dumps(details, sort_keys=True)))


def _blob_in_use(s: Session, key: str, excluding: set[str]) -> bool:
    other_doc = s.scalar(select(func.count()).select_from(ApplicationDocument).where(
        ApplicationDocument.storage_key == key, ApplicationDocument.id.not_in(excluding or {""})))
    policy_doc = s.scalar(select(func.count()).select_from(PolicySourceDocument).where(
        PolicySourceDocument.storage_key == key))
    return bool(other_doc or policy_doc)


def purge_applications(s: Session, store: DocumentStore, tenant_id: str, app_ids: list[str],
                       dry_run: bool) -> dict[str, int]:
    if not app_ids:
        return {"applications": 0, "documents": 0}
    docs = list(s.scalars(select(ApplicationDocument).where(ApplicationDocument.tenant_id == tenant_id,
                                                            ApplicationDocument.application_id.in_(app_ids))))
    counts = {"applications": len(app_ids), "documents": len(docs)}
    if dry_run:
        return counts
    doc_ids = {d.id for d in docs}
    keys = {d.storage_key for d in docs}
    decision_ids = list(s.scalars(select(Decision.id).where(Decision.tenant_id == tenant_id,
                                                            Decision.application_id.in_(app_ids))))
    if decision_ids:
        s.execute(delete(Explanation).where(Explanation.tenant_id == tenant_id,
                                            Explanation.decision_id.in_(decision_ids)))
    s.execute(delete(Decision).where(Decision.tenant_id == tenant_id, Decision.application_id.in_(app_ids)))
    s.execute(delete(Verification).where(Verification.tenant_id == tenant_id,
                                         Verification.application_id.in_(app_ids)))
    s.execute(delete(ApplicationDocument).where(ApplicationDocument.id.in_(doc_ids or {""})))
    s.execute(delete(Application).where(Application.tenant_id == tenant_id, Application.id.in_(app_ids)))
    s.flush()
    for key in keys:
        if not _blob_in_use(s, key, doc_ids):
            store.delete(key)
    return counts


def execute_erasures(s: Session, store: DocumentStore, dry_run: bool) -> list[dict[str, Any]]:
    done = []
    for req in list(s.scalars(select(DataSubjectRequest).where(DataSubjectRequest.kind == "ERASURE",
                                                               DataSubjectRequest.status == "APPROVED"))):
        bind_tenant(s, req.tenant_id)
        held = s.scalar(select(func.count()).select_from(LoanContract).join(
            Application, (Application.tenant_id == LoanContract.tenant_id) &
            (Application.id == LoanContract.application_id)).where(
            LoanContract.tenant_id == req.tenant_id, Application.applicant_user_id == req.user_id))
        sanctioned = s.scalar(select(func.count()).select_from(Application).where(
            Application.tenant_id == req.tenant_id, Application.applicant_user_id == req.user_id,
            Application.review_status == "OFFICER_APPROVED"))
        if held or sanctioned:
            if not dry_run:
                req.status, req.resolution_note = "RETAINED_LEGAL_OBLIGATION", "Sanctioned loan on record"
                req.resolved_at, req.resolved_by = utcnow(), SYSTEM_ACTOR
            done.append({"request": req.id, "result": "RETAINED_LEGAL_OBLIGATION"})
            continue
        app_ids = list(s.scalars(select(Application.id).where(Application.tenant_id == req.tenant_id,
                                                              Application.applicant_user_id == req.user_id)))
        counts = purge_applications(s, store, req.tenant_id, app_ids, dry_run)
        if not dry_run:
            s.execute(delete(Notification).where(Notification.tenant_id == req.tenant_id,
                                                 Notification.user_id == req.user_id))
            for sess in s.scalars(select(CustomerSession).where(CustomerSession.user_id == req.user_id,
                                                                CustomerSession.tenant_id == req.tenant_id)):
                sess.revoked_at = sess.revoked_at or utcnow()
            s.execute(delete(Membership).where(Membership.user_id == req.user_id,
                                               Membership.tenant_id == req.tenant_id,
                                               Membership.role == "applicant"))
            s.flush()
            if not s.scalar(select(func.count()).select_from(Membership).where(Membership.user_id == req.user_id)):
                user = s.get(User, req.user_id)
                if user is not None:
                    user.email, user.display_name = f"erased-{user.id}@erased.invalid", "Erased customer"
            req.status, req.resolved_at = "COMPLETED", utcnow()
            req.resolution_note = f"Erased {counts['applications']} application(s), {counts['documents']} document(s)"
            req.reason = None
            _audit(s, req.tenant_id, "privacy.erasure_completed", "data_subject_request", req.id, counts)
        done.append({"request": req.id, "result": "COMPLETED", **counts})
    return done


def purge_expired(s: Session, store: DocumentStore, days: int, dry_run: bool) -> dict[str, int]:
    cutoff = utcnow() - timedelta(days=days)
    contracted = select(LoanContract.application_id)
    rows = list(s.execute(select(Application.tenant_id, Application.id).where(
        Application.updated_at < cutoff,
        or_(Application.review_status.is_(None), Application.review_status != "OFFICER_APPROVED"),
        Application.id.not_in(contracted))))
    totals = {"applications": 0, "documents": 0}
    by_tenant: dict[str, list[str]] = {}
    for tenant_id, app_id in rows:
        by_tenant.setdefault(tenant_id, []).append(app_id)
    for tenant_id, ids in by_tenant.items():
        bind_tenant(s, tenant_id)
        counts = purge_applications(s, store, tenant_id, ids, dry_run)
        if not dry_run:
            _audit(s, tenant_id, "privacy.retention_purge", "tenant", tenant_id, {**counts, "older_than_days": days})
        totals = {k: totals[k] + counts[k] for k in totals}
    return totals


def run(settings: Settings, dry_run: bool, store: DocumentStore | None = None) -> dict[str, Any]:
    configure_runtime(settings)
    engine = make_engine(settings.database_admin_url or settings.database_url)
    store = store or store_from_settings(settings)
    try:
        with session_scope(make_session_factory(engine)) as s:
            erasures = execute_erasures(s, store, dry_run)
            purged = purge_expired(s, store, settings.retention_days_unsanctioned, dry_run)
            if dry_run:
                s.rollback()
    finally:
        engine.dispose()
    return {"dry_run": dry_run, "erasures": erasures, "retention_purge": purged}


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ops.retention")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(Settings(), args.dry_run), indent=2))


if __name__ == "__main__":
    main()
