"""MCP stdio surface: the four Phase 1 tools Hermes calls."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from .errors import OrchestratorError
from .service import Service

INSTRUCTIONS = (
    "AI Orchestrator plans tasks against configured resources, executes them "
    "idempotently, and returns durable execution records. It does not own the "
    "conversation or Hermes memory."
)


def _error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, OrchestratorError):
        return {"ok": False, "error": exc.to_dict()}
    return {
        "ok": False,
        "error": {
            "error_class": "internal",
            "message": f"{exc.__class__.__name__}: {exc}",
            "detail": {},
        },
    }


def build_server(service: Service) -> MCPServer:
    server = MCPServer("AI Orchestrator", version="0.1.0", instructions=INSTRUCTIONS)

    @server.tool(
        description=(
            "Plan a task: extract coarse requirements, filter configured resources "
            "on capability/privacy/health, and return the explained smallest-capable "
            "selection plus whether approval is required."
        )
    )
    def plan_task(
        goal: str,
        requirements: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        correlation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            plan = service.plan_task(
                goal=goal,
                requirements=requirements,
                idempotency_key=idempotency_key,
                correlation=correlation,
            )
            return {"ok": True, "plan": plan}
        except Exception as exc:  # noqa: BLE001 - surfaced as a structured tool error
            return _error(exc)

    @server.tool(
        description=(
            "Execute a previously created plan. The idempotency key is required; "
            "repeating it returns the stored execution without a second upstream call."
        )
    )
    def execute_task(
        plan_id: str,
        idempotency_key: str,
        approval_evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            execution = service.execute_task(
                plan_id=plan_id,
                idempotency_key=idempotency_key,
                approval_evidence=approval_evidence,
            )
            return {"ok": True, "execution": execution}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "Retrieve a durable execution record: state, plan, attempts, normalized "
            "events, artifacts and verification evidence."
        )
    )
    def get_execution(execution_id: str, event_limit: int = 200) -> dict[str, Any]:
        try:
            execution = service.get_execution(execution_id, event_limit=event_limit)
            return {"ok": True, "execution": execution}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "List configured resources and provider instances with observed health. "
            "Secrets and raw credentials are never returned."
        )
    )
    def list_resources() -> dict[str, Any]:
        try:
            return {"ok": True, "resources": service.list_resources()}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    return server


def main() -> None:
    service = Service.from_config()
    build_server(service).run(transport="stdio")


if __name__ == "__main__":
    main()
