"""Verification, post-sanction contract and provider-webhook endpoints."""

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.deps import correlation_id, get_principal, get_session
from app.application import contracts, verification
from app.application.errors import AppError, unprocessable
from app.application.security import Principal
from app.infrastructure.db import bind_tenant
from app.infrastructure.models import Tenant

router = APIRouter(prefix="/v1")
SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
CidDep = Annotated[str | None, Depends(correlation_id)]
ProviderKind = Literal["esign", "enach"]


class BureauRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pan: str = Field(min_length=10, max_length=10)


class KycRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pan: str = Field(min_length=10, max_length=10)
    name: str = Field(min_length=2, max_length=120)
    dob: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class DisburseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=3, max_length=128)


class ProviderEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=3, max_length=128)
    status: Literal["SIGNED", "FAILED", "ACTIVE", "PENDING"]
    event_id: str | None = Field(default=None, max_length=128)


@router.post("/applications/{app_id}/verifications/bureau", status_code=201, tags=["verification"])
def bureau(app_id: str, body: BureauRequest, request: Request, p: PrincipalDep, session: SessionDep,
           cid: CidDep) -> dict[str, Any]:
    view = verification.bureau_pull(session, p, request.app.state.settings, app_id, body.pan, cid)
    session.commit()
    return view


@router.post("/applications/{app_id}/verifications/kyc", status_code=201, tags=["verification"])
def kyc(app_id: str, body: KycRequest, request: Request, p: PrincipalDep, session: SessionDep,
        cid: CidDep) -> dict[str, Any]:
    view = verification.kyc_verify(session, p, request.app.state.settings, app_id, body.pan, body.name, body.dob,
                                   cid)
    session.commit()
    return view


@router.post("/applications/{app_id}/verifications/income", status_code=201, tags=["verification"])
def income(app_id: str, request: Request, p: PrincipalDep, session: SessionDep, cid: CidDep) -> dict[str, Any]:
    view = verification.income_verify(session, p, request.app.state.settings, app_id, cid)
    session.commit()
    return view


@router.get("/applications/{app_id}/verifications", tags=["verification"])
def verifications(app_id: str, p: PrincipalDep, session: SessionDep) -> list[dict[str, Any]]:
    return verification.list_verifications(session, p, app_id)


@router.post("/applications/{app_id}/contract", status_code=201, tags=["contracts"])
def create_contract(app_id: str, request: Request, p: PrincipalDep, session: SessionDep,
                    cid: CidDep) -> dict[str, Any]:
    state = request.app.state
    view = contracts.create_contract(session, p, state.settings, state.document_store, app_id, cid)
    session.commit()
    return view


@router.get("/applications/{app_id}/contract", tags=["contracts"])
def get_contract(app_id: str, p: PrincipalDep, session: SessionDep) -> dict[str, Any]:
    return contracts.contract_view(contracts.get_contract(session, p, app_id))


@router.get("/applications/{app_id}/contract/agreement", tags=["contracts"], response_class=HTMLResponse)
def agreement(app_id: str, request: Request, p: PrincipalDep, session: SessionDep) -> HTMLResponse:
    data = contracts.agreement_file(session, p, request.app.state.document_store, app_id)
    return HTMLResponse(data.decode("utf-8"), headers={"Content-Security-Policy": "default-src 'none'"})


@router.post("/applications/{app_id}/contract/disburse", tags=["contracts"])
def disburse(app_id: str, body: DisburseRequest, request: Request, p: PrincipalDep, session: SessionDep,
             cid: CidDep) -> dict[str, Any]:
    view = contracts.mark_disbursed(session, p, request.app.state.settings, app_id, body.reference, cid)
    session.commit()
    return view


@router.post("/webhooks/{tenant_id}/{kind}", tags=["webhooks"])
async def provider_webhook(tenant_id: str, kind: ProviderKind, request: Request, session: SessionDep, cid: CidDep,
                           x_vla_timestamp: Annotated[str, Header()] = "",
                           x_vla_signature: Annotated[str, Header()] = "") -> dict[str, Any]:
    """Signed callback from an e-sign / e-NACH provider (HMAC-SHA256 over `timestamp.body`, 5-minute window)."""
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.kind != "lender":
        raise AppError(404, "NOT_FOUND", "Unknown tenant")
    body = await request.body()
    if len(body) > 64 * 1024:
        raise AppError(413, "PAYLOAD_TOO_LARGE", "Webhook payload too large")
    bind_tenant(session, tenant_id)
    settings = request.app.state.settings
    contracts.verify_webhook(session, settings, tenant_id, kind, body, x_vla_timestamp, x_vla_signature)
    try:
        event = ProviderEvent.model_validate(json.loads(body))
    except (ValueError, ValidationError) as exc:
        raise unprocessable("INVALID_EVENT", "Webhook body is not a valid provider event") from exc
    contract = contracts.apply_provider_event(session, settings, tenant_id, kind, event.reference, event.status,
                                              f"provider:{kind}", cid)
    session.commit()
    return {"contract_id": contract.id, "esign_status": contract.esign_status,
            "mandate_status": contract.mandate_status, "disbursement_status": contract.disbursement_status}


@router.post("/sandbox/{kind}/{reference}/complete", tags=["webhooks"])
def sandbox_complete(kind: ProviderKind, reference: str, request: Request, p: PrincipalDep, session: SessionDep,
                     cid: CidDep) -> dict[str, Any]:
    view = contracts.sandbox_complete(session, p, request.app.state.settings, kind, reference, cid)
    session.commit()
    return view
