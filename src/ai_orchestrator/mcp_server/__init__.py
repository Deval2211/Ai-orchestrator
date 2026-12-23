"""MCP stdio surface (minimal, mcp>=2 / MCPServer API)."""

from __future__ import annotations

from typing import Any

from ..service import Service


def build_mcp_server(service: Service):
    # mcp 2.x renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("ai-orchestrator")

    @server.tool()
    def plan_task(goal: str, requirements: dict[str, Any] | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
        """Create a deterministic plan for a goal."""
        return service.plan_task(goal, requirements=requirements, idempotency_key=idempotency_key)

    @server.tool()
    def execute_task(plan_id: str, idempotency_key: str) -> dict[str, Any]:
        """Execute a planned task by plan id."""
        return service.execute_task(plan_id, idempotency_key)

    @server.tool()
    def get_execution(execution_id: str) -> dict[str, Any]:
        """Get execution record with attempts/events/verification."""
        return service.get_execution(execution_id)

    @server.tool()
    def list_resources() -> dict[str, Any]:
        """List declared resources and provider instances."""
        return {"resources": service.list_resources()}

    @server.tool()
    def get_events(execution_id: str, since_seq: int = 0, limit: int = 200) -> dict[str, Any]:
        """Read execution events after a sequence number."""
        return {"events": service.get_events(execution_id, since_seq=since_seq, limit=limit)}

    @server.tool()
    def health_check(instance_id: str | None = None) -> dict[str, Any]:
        """Check adapter/instance health."""
        return {"health": service.health_check(instance_id=instance_id)}

    @server.tool()
    def record_approval(
        scope_id: str,
        decision: str = "approved",
        actor: str = "operator",
        scope_type: str = "plan",
        reasons: list[str] | None = None,
        expires_at: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Record an idempotent approval decision; plan approvals unlock execution."""
        return service.approve(
            decision=decision,
            actor=actor,
            scope_type=scope_type,
            scope_id=scope_id,
            reasons=reasons or [],
            expires_at=expires_at,
            idempotency_key=idempotency_key,
        )

    @server.tool()
    def list_approvals(
        scope_type: str | None = None,
        scope_id: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List approval records, optionally filtered by scope."""
        return {
            "approvals": service.list_approvals(
                scope_type=scope_type, scope_id=scope_id, limit=limit
            )
        }

    @server.tool()
    def create_discussion(
        topic: str,
        seats: list[dict[str, Any]],
        phase: str | None = None,
    ) -> dict[str, Any]:
        """Create a pending multi-seat discussion; each seat names a provider instance."""
        return service.create_discussion(topic, seats, phase=phase)

    @server.tool()
    def run_discussion(discussion_id: str) -> dict[str, Any]:
        """Run parallel seat responses and chair synthesis for a discussion."""
        return service.run_discussion(discussion_id)

    @server.tool()
    def get_discussion(discussion_id: str) -> dict[str, Any]:
        """Read a discussion with seats, messages and proposal."""
        return service.get_discussion(discussion_id)

    @server.tool()
    def list_discussions(limit: int = 20) -> dict[str, Any]:
        """List recent discussions."""
        return {"discussions": service.list_discussions(limit=limit)}

    @server.tool()
    def list_agent_specs() -> dict[str, Any]:
        """List versioned agent specs."""
        return {"agent_specs": service.list_agent_specs()}

    @server.tool()
    def create_agent_spec(
        name: str,
        role: str | None = None,
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Create an agent spec version."""
        return service.create_agent_spec(
            name=name, role=role, system_prompt=system_prompt
        )

    @server.tool()
    def disable_agent_spec(spec_id: str) -> dict[str, Any]:
        """Disable an agent spec without deleting its history."""
        return service.disable_agent_spec(spec_id)

    return server


def serve_stdio(config_path: str | None = None) -> None:
    service = Service.from_config(config_path)
    server = build_mcp_server(service)
    server.run(transport="stdio")
