from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_principal, get_session, require_dev_bff
from app.application import documents as docs
from app.application import services as svc
from app.application import verification
from app.application.errors import AppError
from app.application.security import Principal
from app.infrastructure.observability import AI_BUDGET_DENIED, EXPLANATIONS
from app.domain.applicant import ApplicantInput
from app.infrastructure.models import Tenant, TenantSettings
from app.integrations.notify import notify

router = APIRouter(prefix="/v1")

SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
DevBffDep = Annotated[None, Depends(require_dev_bff)]
CidDep = Annotated[str | None, Depends(correlation_id)]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_\-:.]{8,128}$")]
VehicleStatus = Literal["AFFORDABLE", "NOT_AFFORDABLE", "UNVERIFIED", "NOT_ELIGIBLE"]
ReviewStatus = Literal[
    "SUBMITTED",
    "MANUAL_REVIEW_REQUESTED",
    "DOCS_REQUESTED",
    "OFFICER_APPROVED",
    "OFFICER_REJECTED",
]
DocType = Literal["id_proof", "income_proof", "bank_statement", "other"]
Money = Annotated[Decimal, Field(ge=0, le=Decimal("100000000"), max_digits=12, decimal_places=2)]


class CustomerRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=320)
    tenant_id: str = Field(min_length=2, max_length=64)


class SubmitApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["SUBMIT_FOR_SANCTION", "REQUEST_MANUAL_REVIEW"]
    selected_vehicle_id: str | None = Field(default=None, max_length=64)
    customer_note: str | None = Field(default=None, max_length=2000)


class OfficerReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["OFFICER_APPROVED", "OFFICER_REJECTED", "DOCS_REQUESTED"]
    officer_notes: str | None = Field(default=None, max_length=2000)


class DocumentReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["VERIFIED", "REJECTED"]
    reviewer_note: str | None = Field(default=None, max_length=1000)


class CreateVehicleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    make: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=80)
    variant: str = Field(min_length=1, max_length=80)
    body_type: Literal["hatchback", "sedan", "suv", "mpv", "coupe", "van"]
    fuel_type: Literal["petrol", "diesel", "cng", "hybrid", "electric"]
    category: Literal["private", "commercial"] = "private"
    transmission: Literal["manual", "automatic", "amt", "cvt", "dct"] = "manual"
    seating: int = Field(default=5, ge=2, le=12)
    power_kw: float | None = Field(default=None, gt=0, le=1000)
    claimed_efficiency: str | None = Field(default=None, max_length=80)
    warranty: str | None = Field(default="3 years / 1,00,000 km", max_length=120)
    service_interval: str | None = Field(default="12 months / 10,000 km", max_length=120)
    colours: list[str] = Field(default_factory=lambda: ["Pearl White", "Metallic Grey"])
    features: list[str] = Field(default_factory=lambda: ["6 airbags", "ABS with EBD"])
    region: str = Field(default="IN-MH", pattern=r"^[A-Z]{2}-[A-Z0-9]{1,3}$")
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    ex_showroom: Money
    registration: Money | None = None
    insurance: Money | None = None
    other_charges: Money | None = None
    price_date: date | None = None


class UpsertVehiclePriceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str = Field(default="IN-MH", pattern=r"^[A-Z]{2}-[A-Z0-9]{1,3}$")
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    ex_showroom: Money
    registration: Money | None = None
    insurance: Money | None = None
    other_charges: Money | None = None
    price_date: date | None = None


def _today(request: Request):  # type: ignore[no-untyped-def]
    return request.app.state.today()


@router.get("/me", tags=["identity"])
def me(p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    tenant = session.get(Tenant, p.tenant_id)
    ts = session.get(TenantSettings, p.tenant_id)
    return {"user_id": p.user_id, "email": p.email, "display_name": p.display_name,
            "tenant": {"id": p.tenant_id, "name": tenant.name if tenant else None,
                       "kind": tenant.kind if tenant else None},
            "branding": {"brand_name": (ts.brand_name if ts and ts.brand_name else tenant.name if tenant else None),
                         "logo_url": ts.logo_url if ts else None,
                         "primary_color": ts.primary_color if ts else None},
            "auth_method": p.auth_method,
            "roles": sorted(p.roles), "permissions": sorted(p.permissions),
            "available_tenants": list(p.available_tenants)}


@router.get("/dashboard", tags=["dashboard"])
def dashboard(request: Request, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.dashboard(session, p, _today(request))


@router.get("/live-state", tags=["dashboard"])
def live_state(p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.live_state(session, p)


@router.get("/customers", tags=["identity"])
def list_customers(_bff: DevBffDep, session: SessionDep) -> dict[str, Any]:
    return svc.list_customers(session)


@router.post("/customers", status_code=201, tags=["identity"])
def register_customer(
    body: CustomerRegistrationRequest,
    response: Response,
    _bff: DevBffDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    result = svc.register_customer(session, body.display_name, body.email, body.tenant_id, cid)
    session.commit()
    if not result["created"]:
        response.status_code = 200
    return result


@router.post("/applications", status_code=201, tags=["applications"])
def create_application(body: ApplicantInput, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    app = svc.create_application(session, p, body, cid)
    session.commit()
    return svc.full_application_view(session, app)


@router.get("/applications", tags=["applications"])
def list_applications(
    p: PrincipalDep,
    session: SessionDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    review_status: ReviewStatus | None = None,
) -> dict[str, Any]:
    return svc.list_applications(session, p, cursor, limit, review_status)


@router.get("/applications/{app_id}", tags=["applications"])
def get_application(app_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    app = svc.get_application(session, p, app_id)
    return svc.full_application_view(session, app)


@router.patch("/applications/{app_id}", tags=["applications"])
def update_application(app_id: str, body: ApplicantInput, p: PrincipalDep, session: SessionDep, cid: CidDep,
                       if_match: Annotated[int, Header(alias="If-Match")]) -> dict[str, Any]:
    app = svc.update_application(session, p, app_id, body, if_match, cid)
    session.commit()
    return svc.full_application_view(session, app)


@router.post("/applications/{app_id}/submit", tags=["applications"])
def submit_application(
    app_id: str,
    body: SubmitApplicationRequest,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = svc.submit_application_to_lender(
        session,
        p,
        app_id,
        body.action,
        body.selected_vehicle_id,
        body.customer_note,
        cid,
    )
    applicant = view["applicant"] or {}
    if applicant.get("email"):
        notify(session, request.app.state.settings, p.tenant_id, applicant["user_id"], "application_received",
               applicant["email"], {"name": applicant["display_name"], "application": app_id[:10]})
    session.commit()
    return view


@router.post("/applications/{app_id}/review", tags=["applications"])
def review_application(
    app_id: str,
    body: OfficerReviewRequest,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    settings = request.app.state.settings
    if body.decision == "OFFICER_APPROVED":
        p.require("application:review")
        svc.get_application(session, p, app_id)
        verification.sanction_checks(session, settings, p.tenant_id, app_id)
    view = svc.review_application(session, p, app_id, body.decision, body.officer_notes, cid)
    applicant = view["applicant"] or {}
    if applicant.get("email"):
        notify(session, settings, p.tenant_id, applicant["user_id"], "officer_decision", applicant["email"],
               {"name": applicant["display_name"], "application": app_id[:10],
                "status": body.decision.replace("_", " ").lower(), "note": body.officer_notes or ""})
    session.commit()
    return view


@router.post(
    "/applications/{app_id}/documents",
    status_code=201,
    tags=["application documents"],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                m: {"schema": {"type": "string", "format": "binary"}}
                for m in ("application/pdf", "image/png", "image/jpeg")
            },
        }
    },
)
async def upload_application_document(
    app_id: str,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
    x_filename: Annotated[str, Header(max_length=400)] = "document",
    x_doc_type: Annotated[DocType, Header()] = "other",
) -> dict[str, Any]:
    state = request.app.state
    if not state.quota.allow_upload(p.tenant_id):
        raise AppError(429, "RATE_LIMITED", "Too many uploads; try again in a minute")
    data = await _read_limited(request, state.settings.max_upload_bytes)
    filename = unquote(x_filename)
    await run_in_threadpool(verification.ensure_clean, session, state.settings, p, data, filename, cid)
    view = svc.upload_application_document(
        session,
        p,
        state.document_store,
        app_id,
        x_doc_type,
        data,
        request.headers.get("content-type", ""),
        filename,
        cid,
    )
    session.commit()
    return view


@router.get("/applications/{app_id}/documents", tags=["application documents"])
def list_application_documents(app_id: str, p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return svc.list_application_documents(session, p, app_id)


@router.get("/applications/{app_id}/documents/{doc_id}/file", tags=["application documents"])
def get_application_document_file(
    app_id: str,
    doc_id: str,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
) -> Response:
    data, mime, filename = svc.application_document_file(
        session, p, request.app.state.document_store, app_id, doc_id
    )
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.post("/applications/{app_id}/documents/{doc_id}/review", tags=["application documents"])
def review_application_document(
    app_id: str,
    doc_id: str,
    body: DocumentReviewRequest,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = svc.review_application_document(
        session, p, app_id, doc_id, body.status, body.reviewer_note, cid
    )
    session.commit()
    return view


@router.post("/applications/{app_id}/evaluate", tags=["decisions"])
def evaluate(app_id: str, request: Request, response: Response, p: PrincipalDep, session: SessionDep,
             cid: CidDep, idempotency_key: IdemKey = None) -> dict[str, Any]:
    decision, created = svc.evaluate_application(session, p, app_id, idempotency_key, _today(request), cid,
                                                 request.app.state.models.resolve(session, p.tenant_id))
    session.commit()
    response.status_code = 201 if created else 200
    if not created:
        response.headers["Idempotent-Replayed"] = "true"
    return svc.decision_view(decision)


@router.get("/applications/{app_id}/decision", tags=["decisions"])
def latest_decision(app_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.decision_view(svc.latest_decision(session, p, app_id))


@router.get("/decisions/{decision_id}", tags=["decisions"])
def get_decision(decision_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.decision_view(svc.get_decision(session, p, decision_id))


@router.get("/decisions/{decision_id}/summary", tags=["decisions"])
def decision_summary(decision_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    """Customer-facing summary (same shape as POST /predict), e.g. after re-evaluating with verified data."""
    from app.application import advisor

    return advisor.predict_view(svc.get_decision(session, p, decision_id))


@router.post("/decisions/{decision_id}/replay", tags=["decisions"])
def replay(decision_id: str, request: Request, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.replay_decision(session, p, decision_id,
                               request.app.state.models.resolve(session, p.tenant_id))


@router.post("/decisions/{decision_id}/explanation", tags=["explanations"])
def explain(decision_id: str, request: Request, p: PrincipalDep, session: SessionDep, cid: CidDep,
            refresh: bool = False) -> dict[str, Any]:
    state = request.app.state
    result = svc.explain_decision(session, p, decision_id, state.explainer, refresh, cid, state.quota,
                                  state.knowledge)
    session.commit()
    EXPLANATIONS.labels(result["source"]).inc()
    if result["fallback_reason"] == svc.AI_BUDGET_EXHAUSTED:
        AI_BUDGET_DENIED.inc()
    return result


@router.get("/decisions/{decision_id}/vehicles", tags=["vehicles"])
def decision_vehicles(decision_id: str, request: Request, p: PrincipalDep, session: SessionDep,
                      body_type: str | None = None, fuel_type: str | None = None,
                      status: VehicleStatus | None = None) -> dict[str, Any]:
    return svc.affordable_vehicles(session, p, decision_id, _today(request), body_type, fuel_type, status)


@router.get("/vehicles", tags=["vehicles"])
def list_vehicles(p: PrincipalDep, session: SessionDep, cursor: str | None = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 50, body_type: str | None = None,
                  fuel_type: str | None = None, make: str | None = None) -> dict[str, Any]:
    return svc.list_vehicles(session, p, cursor, limit, body_type, fuel_type, make)


@router.get("/vehicles/{vehicle_id}", tags=["vehicles"])
def get_vehicle(vehicle_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return svc.get_vehicle(session, p, vehicle_id)


@router.post("/vehicles", status_code=201, tags=["vehicles"])
def create_vehicle(
    body: CreateVehicleRequest,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = svc.create_vehicle(session, p, body.model_dump(), _today(request), cid)
    session.commit()
    return view


@router.post("/vehicles/{vehicle_id}/prices", tags=["vehicles"])
def upsert_vehicle_price(
    vehicle_id: str,
    body: UpsertVehiclePriceRequest,
    request: Request,
    p: PrincipalDep,
    session: SessionDep,
    cid: CidDep,
) -> dict[str, Any]:
    view = svc.upsert_vehicle_price(session, p, vehicle_id, body.model_dump(), _today(request), cid)
    session.commit()
    return view


@router.get("/policies", tags=["policies"])
def list_policies(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return svc.list_policies(session, p)


@router.get("/policies/{version_id}", tags=["policies"])
def get_policy(version_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    view = svc.get_policy(session, p, version_id)
    view["source_document_id"] = (docs.source_document_for_policy(session, p.tenant_id, version_id)
                                  if p.has("policy_document:read") else None)
    return view


@router.post("/policies", status_code=201, tags=["policies"])
def create_policy(p: PrincipalDep, session: SessionDep, cid: CidDep,
                  document: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    p.require("policy:write")
    row = svc.create_policy_draft(session, p, svc.parse_policy(document), cid)
    session.commit()
    return svc.policy_view(row)


@router.post("/policies/{version_id}/publish", tags=["policies"])
def publish_policy(version_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    row = svc.publish_policy(session, p, version_id, cid)
    session.commit()
    return svc.policy_view(row)


async def _read_limited(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise AppError(413, "PAYLOAD_TOO_LARGE", f"Uploads are limited to {limit // (1024 * 1024)} MB")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise AppError(413, "PAYLOAD_TOO_LARGE", f"Uploads are limited to {limit // (1024 * 1024)} MB")
    return bytes(buf)


@router.post("/policy-documents", tags=["policy documents"],
             openapi_extra={"requestBody": {"required": True, "content": {
                 m: {"schema": {"type": "string", "format": "binary"}}
                 for m in ("application/pdf", "image/png", "image/jpeg")}}})
async def upload_policy_document(request: Request, response: Response, p: PrincipalDep, session: SessionDep,
                                 cid: CidDep, x_filename: Annotated[str, Header(max_length=400)] = "document"
                                 ) -> dict[str, Any]:
    """Raw-body upload (Content-Type: application/pdf | image/png | image/jpeg). Stores the original, then transcribes
    in-request (201) or, with DOCUMENT_PROCESSING=queue, queues a background job (202). Re-uploading identical
    bytes returns the existing document (200)."""
    p.require("policy:write")
    state = request.app.state
    if not state.quota.allow_upload(p.tenant_id):
        raise AppError(429, "RATE_LIMITED", "Too many uploads for this organisation; try again in a minute")
    data = await _read_limited(request, state.settings.max_upload_bytes)
    queued = state.settings.document_processing == "queue"

    def run() -> tuple[dict[str, Any], bool]:
        verification.ensure_clean(session, state.settings, p, data, unquote(x_filename), cid)
        row, created = docs.upload_document(session, p, state.document_store, data,
                                            request.headers.get("content-type", ""), unquote(x_filename), cid)
        if created and queued:
            docs.request_processing(session, p, row.id, docs.TOPIC_TRANSCRIBE, cid)
        session.commit()
        if created and not queued:
            docs.transcribe_document(session, p, state.document_store, state.document_ai, row.id, cid, state.quota)
            session.commit()
        return docs.document_detail(session, p, row.id), created

    detail, created = await run_in_threadpool(run)
    response.status_code = (202 if queued else 201) if created else 200
    return detail


@router.get("/policy-documents", tags=["policy documents"])
def list_policy_documents(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return docs.list_documents(session, p)


@router.get("/policy-documents/{doc_id}", tags=["policy documents"])
def get_policy_document(doc_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return docs.document_detail(session, p, doc_id)


@router.get("/policy-documents/{doc_id}/file", tags=["policy documents"])
def get_policy_document_file(doc_id: str, request: Request, p: PrincipalDep, session: SessionDep) -> Response:
    data, mime, filename = docs.document_file(session, p, request.app.state.document_store, doc_id)
    return Response(content=data, media_type=mime,
                    headers={"Content-Disposition": f'inline; filename="{filename}"'})


@router.get("/policy-documents/{doc_id}/search", tags=["policy documents"])
def search_policy_document(doc_id: str, p: PrincipalDep, session: SessionDep,
                           q: Annotated[str, Query(min_length=2, max_length=200)],
                           limit: Annotated[int, Query(ge=1, le=25)] = 10) -> dict[str, Any]:
    return docs.search_document(session, p, doc_id, q, limit)


@router.post("/policy-documents/{doc_id}/transcribe", tags=["policy documents"])
def transcribe_policy_document(doc_id: str, request: Request, response: Response, p: PrincipalDep,
                               session: SessionDep, cid: CidDep) -> dict[str, Any]:
    state = request.app.state
    if state.settings.document_processing == "queue":
        docs.request_processing(session, p, doc_id, docs.TOPIC_TRANSCRIBE, cid)
        response.status_code = 202
    else:
        docs.transcribe_document(session, p, state.document_store, state.document_ai, doc_id, cid, state.quota)
    session.commit()
    return docs.document_detail(session, p, doc_id)


@router.post("/policy-documents/{doc_id}/extract", tags=["policy documents"])
def extract_policy_draft(doc_id: str, request: Request, response: Response, p: PrincipalDep, session: SessionDep,
                         cid: CidDep) -> dict[str, Any]:
    state = request.app.state
    if state.settings.document_processing == "queue":
        docs.request_processing(session, p, doc_id, docs.TOPIC_EXTRACT, cid)
        session.commit()
        response.status_code = 202
        return docs.document_detail(session, p, doc_id)
    detail = docs.extract_draft(session, p, state.document_ai, doc_id, cid, state.quota)
    session.commit()
    return detail


@router.post("/policy-documents/{doc_id}/policy-drafts", status_code=201, tags=["policy documents"])
def create_policy_draft_from_document(doc_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep,
                                      document: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """Reviewer-approved draft. Schema-validated and every clause must be grounded in the source pages.
    Creates a DRAFT policy version only; publishing remains a separate authorised action."""
    row = docs.create_draft_from_document(session, p, doc_id, document, cid)
    session.commit()
    return svc.policy_view(row)


@router.get("/audit-events", tags=["audit"])
def audit_events(p: PrincipalDep, session: SessionDep, cursor: str | None = None,
                 limit: Annotated[int, Query(ge=1, le=100)] = 50) -> dict[str, Any]:
    return svc.list_audit(session, p, cursor, limit)

