# Phase 1: Foundation

**Status:** Phase 1 complete against a live resource; Hermes-host smoke pending

## Goal

Deliver one working vertical slice: Hermes can plan and execute a small read-only task through one configured resource, then retrieve its durable execution record.

## Preconditions

- Approve the baseline design and open decisions in [`../references/open-questions.md`](../references/open-questions.md). **Approved 2026-12-11 (U1–U6).**
- Choose one currently healthy direct API/gateway resource for the smoke path; do not hardcode a historical free model.
- FreeLLMAPI is optional until its service and contracts are freshly verified.

## Work items

### 1.1 Hermes integration

- [x] Implement the minimal MCP surface: `plan_task`, `execute_task`, `get_execution`, `list_resources`.
- [x] Start with stdio transport; discovery and calls verified with the official MCP client. **Hermes-host verification still pending.**
- [x] Preserve Hermes memory, skills, sessions and native tool behavior (the orchestrator never writes Hermes stores).
- [x] Add correlation and idempotency inputs/outputs.

### 1.2 Registry and account model

- [x] Validate resource, provider-instance/account, capability, privacy and observed-health schemas.
- [x] Store declared configuration separately from observed runtime state.
- [x] Support secret references and reject raw secret values.
- [x] Discover the smoke resource's current model/catalog data instead of embedding a permanent free-model list (adapter reads `/models` and stores a catalog snapshot; live probe pending).
- [x] Include local-model and browser resource types in the schema even though their adapters come later.

### 1.3 Execution store

- [x] Add versioned SQLite migrations and WAL configuration.
- [x] Persist plans, executions, attempts, event index, artifacts and verification results.
- [x] Implement idempotent receipts and the initial durable outbox.
- [x] Apply redaction and event/artifact size limits at the adapter boundary.

### 1.4 One direct resource adapter

- [x] Implement side-effect-free health and live capability discovery.
- [x] Execute one bounded read-only prompt with normalized result/error events.
- [x] Record provider-reported usage where available; leave unknown values unknown.
- [x] Keep model/key fallback with the selected provider/gateway; do not build another model router.

## Deliverable

From Hermes, run a request such as “Summarize this public README in three bullets.” Hermes shows the explained plan, executes it after any required approval, and can retrieve the result and execution metadata afterward.

**Local evidence:** the same path runs end to end through the CLI and MCP stdio using the deterministic `fake` adapter ([`../tests/`](../tests/)) and against Groq `openai/gpt-oss-20b` (health, one bounded completion, durable artifact, idempotent replay).

## Acceptance criteria

- [x] Hermes's MCP client discovers and calls every Phase 1 MCP tool (verified with the official MCP client; Hermes host smoke pending).
- [x] A real task completes through a currently available resource (Groq `openai/gpt-oss-20b`). **Appearing in the actual Hermes tool history still needs the host smoke.**
- [x] SQLite contains the correlated plan/execution/attempt and normalized completion evidence.
- [x] Repeating the execute idempotency key produces no second upstream request.
- [x] Registry/config/artifacts contain no raw secret values.
- [x] Disabling or deprecating the resource makes the next plan ineligible with a clear reason.
- [x] Health checks produce no model call, login, billing, hook or workspace mutation.

## Explicitly deferred

Coding CLI writes, model-based classification, browser automation, parallel agents and remote workers.
