# AI Orchestrator — Standalone Architecture

**Status:** canonical, decided 2026-12-18. Supersedes [`v2-architecture.md`](v2-architecture.md) for
implementation planning (that doc stays for history; its invariants remain binding unless noted here).
**Owner decisions behind this doc:** standalone app (no Hermes runtime dependency); donors are the
source of truth — port from `donors/`, build from scratch only where no donor code exists; Julia
excluded for now; Orca added as UI + CLI-compatibility donor.

## 1. Product position

- **Standalone application.** Runs with zero Hermes dependency: its own store, task state,
  credentials, ACP client, worktrees, transport, and surfaces.
- **Hermes is a client, not a provider.** Hermes (or any MCP/HTTP agent) consumes the orchestrator
  through the MCP stdio surface and the bearer agent API. It never provides state, credentials, or
  coordination to the app.
- **Single-process, local-first.** One Python process (CLI / MCP server / API server / dashboard);
  SQLite is the only persistence. No background daemons beyond what a ported runtime requires.

## 2. Binding invariants (carried from v2, unchanged)

1. Smallest-capable resource, not merely cheapest; capability/confidentiality are hard filters.
2. Verification is a hard gate: any failed check ⇒ `needs_review`, never `succeeded`.
3. `max_attempts = 3`, hard ceiling 5; ranked rotation over eligible, untried instances.
4. Failure policy: rate-limit cooldowns 60s → 300s → 1800s (+jitter), `Retry-After` wins;
   quota-exhausted ⇒ account disabled; HTTP 402 ⇒ quota error.
5. Secrets never stored raw: secret references only, redaction at the adapter boundary.
6. Everything configurable (TOML + dashboard), validated on save, hot-reloaded; nothing hardcoded.
7. Evidence discipline: every claim about behavior has a test or a recorded execution behind it.

## 3. Component map — where each component comes from

Provider tiers: **port** = port donor logic to Python with a parity test; **use** = Python library
dependency; **reference** = read for semantics, write ours; **from-scratch** = no donor exists.

| Package | Responsibility | Provider (donor path in `donors/`) | Tier |
|---|---|---|---|
| `config/` | TOML schema, secret refs, save-validation | OmniRoute `open-sse/config` + key vault; cc-switch `app_config.rs` | port pattern; schema ours |
| `store/` | SQLite spine: migrations, events(seq), receipts, slots, lineage, approvals, agent specs | T3 `apps/server/src/persistence` (re-clone), T3 `EventStore.ts`/`CommandReceiptStore.ts`; cc-switch `store.rs` | port mechanics; schema ours |
| `registry/` | accounts, per-instance health, cooldown, eligibility | OmniRoute `src/domain/quota*`, `fallbackPolicy.ts`, `lib/monitoring/*`; cc-switch `proxy/circuit_breaker.rs`, `failover_switch.rs`; LiteLLM `router_utils/cooldown_cache.py` | port |
| `catalog/` | free-tier provider/model catalog, quota observations, retirement | OmniRoute `src/domain/quota*`, `docs/reference/FREE_TIERS.md` | port |
| `routing/` | hard filters, smallest-capable rank, cost policy, MCQ hook | RouteLLM `routellm/routers/` (Python); LiteLLM `router_core.py`; OmniRoute `costRules.ts`, `budgetWindow.ts`; cc-switch `proxy/provider_router.rs` | port; RouteLLM/LiteLLM usable as-is |
| `execution/` | attempts, ranked rotation, idempotency, recovery | T3 `orchestration-v2`: `EffectWorker.ts`, `EventSink.ts`, `EffectOutbox.ts`, `DispatchModeLimit.ts`, `Checkpoint*.ts`; OmniRoute `quotaBurnMetrics.ts`; LiteLLM `router_attempt.py` | port |
| `execution/verification` | output gate before `succeeded` | **none** | **from-scratch** |
| `events/` | normalized event contracts (field names, app-vs-native IDs) | T3 `packages/contracts` | port |
| `adapters/openai_compatible` | direct-API completions | OmniRoute `open-sse/handlers/`, `executors/`; LiteLLM | port/reuse semantics |
| `adapters/cli/{opencode,kiro,pi}` | structured coding-CLI adapters | T3 `packages/provider-{opencode,kiro,pi}` | port |
| `adapters/cli` compat layer | launch any CLI agent, session catalog, terminal bridge | **Orca** `src/cli`, `src/shared/agent-launch`, `src/shared/agent-*`, `src/main/runtime` | port/reference |
| `adapters/browser` | browser AI sessions | browser-use `browser_use/` | use (library) |
| `watch/` | subagent watch, parent-child tree, state detection | herdr-core `crates/herdr-core`; herdr `src/detect/manifests` (vendored) | port; vendor data |
| `usage/` | token/cost accounting | OmniRoute quota metrics; cc-switch `usage_*.rs`; LiteLLM cost (reference) | port |
| `privacy/` | secret + PII redaction | presidio `presidio-analyzer`, `presidio-anonymizer` | use (library) |
| `eval/` | labelled task set, router comparison | OmniRoute `scripts/router-eval`; RouteLLM `benchmarks` | port |
| `handoff/` | context bundles, provider switch/recovery | T3 `orchestration-v2` `ContextHandoff*`, `ProviderSwitch*` | port |
| `tasks/` | task/review state lane (kanban-like) | **none** | **from-scratch** |
| `discussion/` | multi-agent seats + synthesis | AionCore concepts (re-clone if needed); none drop-in | from-scratch (relocated: `discussion/table.py`) |
| `credentials/` | account pools, multi-account auth | OmniRoute key vault + quota domain; cc-switch auth shapes (NOT plaintext storage) | port |
| `acp/` | ACP client | T3 `packages/provider-acp`, `provider-acp-registry`, `effect-acp` (re-clone) | port |
| `workspaces/` | worktree lifecycle | T3 `apps/server/src/vcs` (copied) + `packages/source-control-*` (re-clone) | port |
| `transport/` | remote/ws transport (replaces deleted tunnel) | T3 `packages/ssh`, `packages/tailscale` (re-clone); OmniRoute `src/server/ws` | port or from-scratch |
| `server/dashboard` | operator UI + SSE | **none** (Orca UI as reference, not code) | **from-scratch** (relocated: `server/dashboard.py`) |
| `server/agent_api` | bearer `/v1` | OmniRoute `src/server/` (auth/authz/quota); LiteLLM proxy | port pattern |
| `mcp_server/` | MCP stdio surface | OmniRoute `open-sse/mcp-server/`; T3 contracts `orchestratorMcp.ts` | port pattern |

## 4. Current code state (2026-12-18)

- Skeleton: all 21 packages exist under `src/ai_orchestrator/`.
- Relocated from-scratch closure (compiles, self-contained imports verified): `errors.py`,
  `util.py`, `privacy/redact.py`, `config/schema.py`, `store/db.py` + `store/migrations/`.
- Relocated but dangling on unported deps: `discussion/table.py`, `server/dashboard.py`.
- Deleted this session (git-recoverable except noted): router/registry/execution/service/
  mcp_server/agent_server/adapters/`__main__`/`julia.py`; all of `tests/` (the untracked
  `test_julia.py` and `test_two_account_isolation.py` are permanently gone).
- `donors/` (~444M, untracked): 10 donors incl. Orca; pins in [`../donors/MANIFEST.md`](../donors/MANIFEST.md).

## 5. Runtime surfaces

- **CLI** — `ai-orchestrator` entry (from scratch, thin): init/health/plan/execute/resources/events.
- **MCP stdio** — Hermes and other agents discover tools here (port pattern; T3 contract field names).
- **Agent API** — bearer-token `/v1` for remote clients (port pattern from OmniRoute `src/server`).
- **Dashboard** — from-scratch operator console; Orca renderer as UI reference for layout/flows.

## 6. Data model (SQLite spine)

Product-specific schema (ours), mechanics ported. Tables: `resources`, `provider_instances`,
`accounts`, `observed_state` (health/cooldown/quota), `executions` (+parent/root lineage),
`attempts`, `events` (strictly increasing `seq`, resumable), `execution_slots`, `approvals`,
`agent_specs` (+heads), `verification_results`, `tasks` (lane), `handoffs`, `usage`.
Migrations live in `store/migrations/` (0001–0003 relocated; new spine migration to be re-authored
on top of the ported mechanics).

## 7. Delivery phases

See [`../phases/`](../phases/) — rewritten 2026-12-18 for the standalone build.

## 8. Open questions

1. cc-switch prune (Table B item) — pending owner approval.
2. `.donors-cache/orca/` scratch clone (582M) — pending owner approval to delete.
3. Re-clone list for porting: T3 `persistence`, T3 `provider-acp*`/`effect-acp`, T3
   `packages/source-control-*`, T3 `packages/ssh`+`tailscale`, AionCore (if discussion port chosen).
4. Orca UI port depth: patterns-only vs component-level port.
5. Stale docs purge (v1 specs, old research) — pending owner decision.
