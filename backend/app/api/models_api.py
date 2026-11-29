"""Lender model-governance endpoints (dataset upload, training, review, activation, drift monitoring)."""

from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_principal, get_session
from app.application import model_governance as gov
from app.application import verification
from app.application.errors import AppError
from app.application.security import Principal

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
CidDep = Annotated[str | None, Depends(correlation_id)]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APPROVED", "REJECTED"]
    note: str | None = Field(default=None, max_length=2000)


@router.post("/models/datasets", status_code=202, tags=["models"],
             openapi_extra={"requestBody": {"required": True,
                                            "content": {"text/csv": {"schema": {"type": "string"}}}}})
async def upload_dataset(request: Request, background: BackgroundTasks, p: PrincipalDep, session: SessionDep,
                         cid: CidDep, x_filename: Annotated[str, Header(max_length=400)] = "dataset.csv"
                         ) -> dict[str, Any]:
    """Raw CSV body (historical applications with outcomes). Training runs in the background; poll the version."""
    p.require("model:train")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > gov.MAX_DATASET_BYTES:
        raise AppError(413, "PAYLOAD_TOO_LARGE", "Datasets are limited to 50 MB")
    data = await request.body()
    state = request.app.state
    filename = unquote(x_filename)

    def run() -> dict[str, Any]:
        verification.ensure_clean(session, state.settings, p, data, filename, cid)
        row = gov.submit_dataset(session, p, state.document_store, data, filename, cid)
        session.commit()
        return gov.version_view(row)

    view = await run_in_threadpool(run)
    background.add_task(gov.run_training, state.session_factory, state.document_store, p.tenant_id, view["id"],
                        getattr(state, "training_algorithms", None))
    return view


@router.get("/models", tags=["models"])
def list_models(p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return gov.list_versions(session, p)


@router.get("/models/active", tags=["models"])
def active_model(request: Request, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    p.require("model:read")
    registry = request.app.state.models
    row = registry.active_version(session, p.tenant_id)
    if row is not None:
        return {"source": "lender", "model_version": gov.version_view(row)}
    baseline = registry.baseline if registry.allow_baseline else None
    return {"source": "platform_baseline" if baseline else "none",
            "model_version": None if baseline is None else {
                "name": baseline.card.get("name"), "version": baseline.card.get("version"),
                "algorithm": baseline.card.get("algorithm")}}


@router.get("/models/{version_id}", tags=["models"])
def get_model(version_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return gov.get_version(session, p, version_id)


@router.post("/models/{version_id}/review", tags=["models"])
def review_model(version_id: str, body: Review, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = gov.review(session, p, version_id, body.decision, body.note, cid)
    session.commit()
    return view


@router.post("/models/{version_id}/activate", tags=["models"])
def activate_model(version_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = gov.activate(session, p, version_id, cid)
    session.commit()
    return view


@router.post("/models/{version_id}/retire", tags=["models"])
def retire_model(version_id: str, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = gov.retire(session, p, version_id, cid)
    session.commit()
    return view


@router.get("/models/{version_id}/monitoring", tags=["models"])
def monitor_model(version_id: str, p: PrincipalDep, session: SessionDep,
                  days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict[str, Any]:
    return gov.monitoring(session, p, version_id, days)
