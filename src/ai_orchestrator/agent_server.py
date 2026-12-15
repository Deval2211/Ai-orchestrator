"""Agent-plane HTTP transport (v2 §8, ruling 4D).

The same FastAPI codebase runs on the laptop with ``--role agent``, bound to
loopback and reached through the reverse-forwarded port. A1 initiates every
connection and presents a bearer token resolved from a secret reference; the
token is held in memory only and is never logged.
"""

from __future__ import annotations

import asyncio
import hmac
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, FastAPI, Header
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.requests import Request

from .errors import (
    ApprovalRequiredError,
    ConflictError,
    NotFoundError,
    OrchestratorError,
)

TERMINAL_STATES = {"succeeded", "failed", "cancelled", "needs_review"}

#: SSE tuning: poll cadence, heartbeat cadence, page size for one events read.
POLL_SECONDS = 0.5
HEARTBEAT_SECONDS = 15.0
EVENT_PAGE = 200


class ExecutionRequest(BaseModel):
    """Body for ``POST /v1/executions`` (idempotent dispatch)."""

    plan_id: str
    idempotency_key: str
    approval_evidence: dict[str, Any] | None = None
    parent_execution_id: str | None = None


class UnauthorizedError(Exception):
    """Raised when the bearer token is missing or wrong."""


def _error_status(exc: OrchestratorError) -> int:
    if isinstance(exc, NotFoundError):
        return 404
    if isinstance(exc, ConflictError):
        return 409
    if isinstance(exc, ApprovalRequiredError):
        return 403
    return 400


def _error_response(exc: OrchestratorError) -> JSONResponse:
    return JSONResponse(
        status_code=_error_status(exc),
        content={"error": exc.error_class, "message": str(exc), "detail": exc.detail},
    )


def _sse_frame(event: dict[str, Any]) -> str:
    payload = json.dumps(event, default=str, separators=(",", ":"), sort_keys=True)
    return f"id: {event.get('seq')}\nevent: {event.get('type')}\ndata: {payload}\n\n"


def _execution_state(payload: dict[str, Any] | None) -> str | None:
    """Read the state from ``get_execution`` output (nested under ``execution``)."""
    if not isinstance(payload, dict):
        return None
    execution = payload.get("execution")
    if isinstance(execution, dict) and "state" in execution:
        return str(execution["state"])
    state = payload.get("state")
    return str(state) if state is not None else None


async def _event_stream(
    service: Any, execution_id: str, since_seq: int
) -> AsyncIterator[str]:
    """Poll durable events and stream them as SSE, resumable via ``since_seq``."""
    cursor = max(0, int(since_seq))
    idle = 0.0
    while True:
        events = await asyncio.to_thread(service.get_events, execution_id, cursor, EVENT_PAGE)
        fresh = [event for event in events if int(event.get("seq", 0)) > cursor]
        for event in fresh:
            cursor = int(event["seq"])
            yield _sse_frame(event)
        if fresh:
            idle = 0.0
            continue
        try:
            payload = await asyncio.to_thread(
                lambda: service.get_execution(execution_id, event_limit=1)
            )
        except NotFoundError:
            break
        if _execution_state(payload) in TERMINAL_STATES:
            break
        idle += POLL_SECONDS
        if idle >= HEARTBEAT_SECONDS:
            idle = 0.0
            yield ": heartbeat\n\n"
        await asyncio.sleep(POLL_SECONDS)


def create_agent_app(service: Any, token: str) -> FastAPI:
    """Build the agent-plane app bound to ``service`` and one bearer token."""
    if not token:
        raise ValueError("agent bearer token must be a non-empty string")

    app = FastAPI(
        title="ai-orchestrator agent",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    async def _require_bearer(authorization: str | None = Header(default=None)) -> None:
        scheme, _, presented = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            presented.strip(), token
        ):
            raise UnauthorizedError("unauthorized")

    async def _unauthorized_handler(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    async def _orchestrator_handler(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, OrchestratorError)
        return _error_response(exc)

    app.add_exception_handler(UnauthorizedError, _unauthorized_handler)
    app.add_exception_handler(OrchestratorError, _orchestrator_handler)

    router = APIRouter(prefix="/v1", dependencies=[Depends(_require_bearer)])

    @router.get("/health")
    def health() -> dict[str, Any]:
        """Liveness plus the applied schema version."""
        return {"ok": True, "schema_version": service.db.schema_version()}

    @router.post("/executions")
    def execute(body: ExecutionRequest) -> dict[str, Any]:
        """Dispatch an approved plan (idempotent on ``idempotency_key``)."""
        if body.parent_execution_id:
            return service.execute_task(
                body.plan_id,
                body.idempotency_key,
                body.approval_evidence,
                parent_execution_id=body.parent_execution_id,
            )
        return service.execute_task(
            body.plan_id, body.idempotency_key, body.approval_evidence
        )

    @router.get("/executions/{execution_id}/events")
    async def events(execution_id: str, since_seq: int = 0) -> StreamingResponse:
        """Stream execution events; terminal executions close after the last one."""
        await asyncio.to_thread(
            lambda: service.get_execution(execution_id, event_limit=1)
        )
        return StreamingResponse(
            _event_stream(service, execution_id, since_seq),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/executions/{execution_id}/cancel")
    def cancel(execution_id: str) -> dict[str, Any]:
        """Request cancellation of a queued or running execution."""
        return service.cancel_execution(execution_id)

    app.include_router(router)
    return app


def run(service: Any, token: str, host: str = "127.0.0.1", port: int = 8766) -> None:
    """Serve the agent app on loopback (the token is never logged)."""
    import uvicorn

    uvicorn.run(create_agent_app(service, token), host=host, port=port, log_level="warning")
