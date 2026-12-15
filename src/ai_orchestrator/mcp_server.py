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

    @server.tool(
        description=(
            "Read normalized events for one execution after a sequence number. Use this "
            "to resume a stream without duplicating events."
        )
    )
    def get_events(
        execution_id: str, since_seq: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                "events": service.get_events(execution_id, since_seq=since_seq, limit=limit),
            }
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description="Show an execution together with its child executions."
    )
    def get_execution_tree(execution_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "tree": service.get_execution_tree(execution_id)}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "Cancel a queued or running execution. Terminal executions are returned "
            "unchanged, so the call is safe to repeat."
        )
    )
    def cancel_execution(execution_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "execution": service.cancel_execution(execution_id)}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "Record one approval decision for a plan, part, phase or execution. "
            "Repeating the idempotency key with identical input returns the same record."
        )
    )
    def record_approval(
        scope_type: str,
        scope_id: str,
        actor: str,
        decision: str,
        idempotency_key: str | None = None,
        reasons: list[Any] | None = None,
        evidence: dict[str, Any] | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        try:
            approval = service.create_approval(
                scope_type=scope_type,
                scope_id=scope_id,
                actor=actor,
                decision=decision,
                idempotency_key=idempotency_key,
                reasons=reasons,
                evidence=evidence,
                expires_at=expires_at,
            )
            return {"ok": True, "approval": approval}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description="List approval records, optionally filtered by scope."
    )
    def list_approvals(
        scope_type: str | None = None, scope_id: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                "approvals": service.list_approvals(
                    scope_type=scope_type, scope_id=scope_id, limit=limit
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "Create a discussion table: parallel seats take positions on a topic and a "
            "chair synthesizes claims, dissent and evidence."
        )
    )
    def create_discussion(
        topic: str,
        seats: list[dict[str, Any]] | None = None,
        phase: str | None = None,
        chair_agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            discussion = service.create_discussion(
                topic,
                seats=seats,
                phase=phase,
                chair_agent_spec_id=chair_agent_spec_id,
            )
            return {"ok": True, "discussion": discussion}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(description="Run one round of an existing discussion table.")
    def run_discussion(discussion_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "discussion": service.run_discussion(discussion_id)}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description="Show a discussion with its seats, messages and chair proposal."
    )
    def get_discussion(discussion_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "discussion": service.get_discussion(discussion_id)}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(description="List agent specs (name, role, version, selector, tools).")
    def list_agent_specs() -> dict[str, Any]:
        try:
            return {"ok": True, "agent_specs": service.list_agent_specs()}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    @server.tool(
        description=(
            "Create or version an agent spec. Updating a name writes a new immutable "
            "version and moves the head pointer."
        )
    )
    def create_agent_spec(
        name: str,
        role: str,
        instructions: str = "",
        template: str | None = None,
        resource_selector: dict[str, Any] | None = None,
        tools: list[Any] | None = None,
        permissions: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        privacy_class: str = "public",
    ) -> dict[str, Any]:
        try:
            spec = service.create_agent_spec(
                name=name,
                role=role,
                instructions=instructions,
                template=template,
                resource_selector=resource_selector,
                tools=tools,
                permissions=permissions,
                budget=budget,
                privacy_class=privacy_class,
            )
            return {"ok": True, "agent_spec": spec}
        except Exception as exc:  # noqa: BLE001
            return _error(exc)

    return server


def main() -> None:
    service = Service.from_config()
    build_server(service).run(transport="stdio")


if __name__ == "__main__":
    main()
