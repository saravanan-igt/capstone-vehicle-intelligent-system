"""Server-Sent Events: pushes the caller's live state (queue counts, latest change) whenever it changes.

Works across API replicas without shared state: each stream re-reads its tenant-scoped summary from the database on
a short interval and only sends when it differs. Streams end after STREAM_MAX_SECONDS so that EventSource reconnects
and re-authenticates (expired customer sessions and removed staff stop receiving updates)."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.api.deps import get_principal
from app.application import services as svc
from app.application.security import Principal
from app.infrastructure.db import bind_tenant

router = APIRouter(prefix="/v1")
PrincipalDep = Annotated[Principal, Depends(get_principal)]
STREAM_MAX_SECONDS = 600
HEARTBEAT_SECONDS = 15


def _snapshot(request: Request, p: Principal) -> dict:  # type: ignore[type-arg]
    with request.app.state.session_factory() as s:
        bind_tenant(s, p.tenant_id)
        return svc.live_state(s, p)


@router.get("/events/stream", tags=["dashboard"])
async def stream(request: Request, p: PrincipalDep,
                 max_events: Annotated[int | None, Query(ge=1, le=100)] = None) -> StreamingResponse:
    interval = max(0.2, float(request.app.state.settings.sse_poll_seconds))

    async def events() -> AsyncIterator[bytes]:
        started = last_beat = time.monotonic()
        last, sent = "", 0
        yield f"retry: {int(interval * 1000) + 1000}\n\n".encode()
        while time.monotonic() - started < STREAM_MAX_SECONDS:
            if await request.is_disconnected():
                return
            state = await run_in_threadpool(_snapshot, request, p)
            body = json.dumps(state, sort_keys=True)
            if body != last:
                last = body
                sent += 1
                yield f"event: state\ndata: {body}\n\n".encode()
                if max_events is not None and sent >= max_events:
                    return
            elif time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                last_beat = time.monotonic()
                yield b": heartbeat\n\n"
            await asyncio.sleep(interval)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})
