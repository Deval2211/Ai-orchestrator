# v2 build contract (2026-12-15)

Temporary integration contract for parallel implementation. Canonical design:
[`../specs/v2-architecture.md`](../specs/v2-architecture.md).

## Ownership (avoid concurrent edits)

| Owner | Files |
|---|---|
| main agent | `config.py`, `registry.py`, `router.py`, `execution.py`, `service.py`, `__main__.py`, `mcp_server.py`, `adapters/__init__.py`, migrations, docs, README |
| adapter agent | `adapters/cli_subprocess.py`, `adapters/browser.py`, `tests/test_cli_adapter.py`, `tests/test_browser_adapter.py` |
| discussion agent | `discussion.py`, `tests/test_discussion.py` |
| web agent | `webapp.py`, `tests/test_webapp.py`, `web/templates/` (if needed) |
| transport agent | `agent_server.py`, `tunnel.py`, `tests/test_agent_server.py`, `tests/test_tunnel.py` |

Do not edit files owned by another agent. New files only unless your brief says otherwise.

## Service API the web/transport agents may call

```python
service.plan_task(goal, requirements=None, idempotency_key=None, correlation=None,
                  agent_spec_id=None) -> dict
service.execute_task(plan_id, idempotency_key, approval_evidence=None,
                     parent_execution_id=None) -> dict
service.get_execution(execution_id, event_limit=200) -> dict
service.get_events(execution_id, since_seq=0, limit=500) -> list[dict]
service.list_executions(limit=20) -> list[dict]
service.get_execution_tree(execution_id) -> dict
service.cancel_execution(execution_id) -> dict
service.list_resources() -> list[dict]
service.health_check(instance_id=None) -> list[dict]

# Agent specs
service.create_agent_spec(name, role, instructions="", template=None,
                          resource_selector=None, tools=None, permissions=None,
                          budget=None, privacy_class="public") -> dict
service.update_agent_spec(name, **changes) -> dict
service.get_agent_spec(name_or_id) -> dict
service.list_agent_specs(include_disabled=False) -> list[dict]
service.disable_agent_spec(name) -> dict

# Approvals
service.create_approval(scope_type, scope_id, actor, decision,
                        idempotency_key=None, reasons=None, evidence=None,
                        expires_at=None) -> dict
service.get_approval(approval_id) -> dict
service.list_approvals(scope_type=None, scope_id=None, limit=50) -> list[dict]

# Discussion table
service.create_discussion(topic, seats, phase=None, chair_agent_spec_id=None) -> dict
service.run_discussion(discussion_id) -> dict
service.get_discussion(discussion_id) -> dict
service.list_discussions(limit=20) -> list[dict]
```

Seat input shape: `{"role": str, "provider_instance_id": str, "required": bool,
"agent_spec_id": str | None}`. Discussion result:
`{"id","topic","phase","status","chair_agent_spec_id","proposal","error",
"created_at","updated_at","seats":[{"id","role","provider_instance_id","required",
"status","response","error"}],"messages":[{"id","seat_id","role","content","evidence","created_at"}]}`.

## Error handling

- Raise `ai_orchestrator.errors.OrchestratorError` subclasses; web/transport map them to JSON.
- Never persist raw credentials. Use `resolve_secret` and `redact`.
- Tests run offline with the `fake` adapter.
