# Phase 4 — Surfaces (MCP, agent API, dashboard)

**Status:** planned; not started
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md) §5

## Goal

Expose the spine through its three surfaces and rebuild the operator dashboard from scratch,
using Orca's renderer as UI reference (patterns, not code).

## Work items

### 4.1 MCP stdio surface

- [ ] Port pattern from OmniRoute `open-sse/mcp-server/` + T3 `orchestratorMcp.ts` contracts:
      plan_task, execute_task, get_execution, list_resources, events, approvals.
- [ ] Field names + app-vs-native ID separation per T3 `packages/contracts` parity.
- [ ] Verify handshake + one live task from a real MCP client (Hermes included, as client).

### 4.2 Bearer agent API

- [ ] Port OmniRoute `src/server/` auth/authz/quota patterns to `server/agent_api` (`/v1`).
- [ ] Token from env only; no raw credentials in config or logs.

### 4.3 Dashboard (from scratch)

- [ ] Operator console on the relocated `server/dashboard.py`: run task, plan approval,
      resources/instances, executions (SSE events), attempts, verification, artifacts, cancel.
- [ ] Orca UI reference: fleet/worktree layout, chat-vs-terminal duality, sidebar structure —
      port interaction flows and layout ideas, not components.
- [ ] Settings editing with validated TOML save + hot reload (config not hardcoded).

## Acceptance

- MCP client discovers tools and completes one task; execution record durable.
- Agent API returns 401 without token, correct payloads with it.
- Dashboard shows a live execution end-to-end.
- Phase gate: owner review before Phase 5.
