"""Bearer-protected agent API (minimal /v1 surface)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException

from ..errors import NotFoundError, OrchestratorError
from ..service import Service


def create_app(service: Service, token: str | None = None) -> FastAPI:
    expected = token or os.environ.get("AI_ORCHESTRATOR_AGENT_TOKEN")
    app = FastAPI(title="AI Orchestrator Agent API")

    def auth(authorization: str | None = Header(default=None)) -> None:
        if not expected:
            raise HTTPException(status_code=503, detail="agent token not configured")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="missing bearer token")
        if authorization.removeprefix("Bearer ").strip() != expected:
            raise HTTPException(status_code=401, detail="invalid bearer token")

    def _ok(fn, *a, **k):
        try:
            return fn(*a, **k)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OrchestratorError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/v1/resources")
    def resources(_: None = Depends(auth)):
        return _ok(service.list_resources)

    @app.post("/v1/plans")
    def plans(body: dict[str, Any], _: None = Depends(auth)):
        return _ok(service.plan_task, body.get("goal", ""), body.get("requirements"), body.get("idempotency_key"))

    @app.post("/v1/executions")
    def executions(body: dict[str, Any], _: None = Depends(auth)):
        return _ok(
            service.execute_task,
            body.get("plan_id", ""),
            body.get("idempotency_key", ""),
            approval_evidence=body.get("approval_evidence"),
        )

    @app.get("/v1/executions/{execution_id}")
    def execution(execution_id: str, _: None = Depends(auth)):
        return _ok(service.get_execution, execution_id)

    @app.get("/v1/executions/{execution_id}/events")
    def events(execution_id: str, since_seq: int = 0, limit: int = 200, _: None = Depends(auth)):
        return _ok(service.get_events, execution_id, since_seq, limit)

    @app.post("/v1/executions/{execution_id}/cancel")
    def cancel(execution_id: str, _: None = Depends(auth)):
        return _ok(service.cancel_execution, execution_id)

    @app.get("/v1/approvals")
    def approvals(
        scope_type: str | None = None,
        scope_id: str | None = None,
        limit: int = 20,
        _: None = Depends(auth),
    ):
        return _ok(
            service.list_approvals,
            scope_type=scope_type,
            scope_id=scope_id,
            limit=limit,
        )

    @app.post("/v1/approvals")
    def record_approval(body: dict[str, Any], _: None = Depends(auth)):
        return _ok(
            service.approve,
            decision=body.get("decision", "approved"),
            actor=body.get("actor", "operator"),
            scope_type=body.get("scope_type", "plan"),
            scope_id=body.get("scope_id") or body.get("plan_id", ""),
            reasons=body.get("reasons") or [],
            expires_at=body.get("expires_at"),
            idempotency_key=body.get("idempotency_key"),
        )

    return app


def run(config_path: str | None = None, host: str = "127.0.0.1", port: int = 8766) -> None:
    import uvicorn

    service = Service.from_config(config_path)
    uvicorn.run(create_app(service), host=host, port=port, log_level="info")
