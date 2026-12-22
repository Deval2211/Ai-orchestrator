# Phase 2 — Core spine (store, registry, routing, execution)

**Status:** planned; not started
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md) §3, §6

## Goal

Port the load-bearing core from donors so one task can be planned, executed with rotation and
verification, and recorded durably — with parity tests proving ported semantics.

## Work items

### 2.1 Store mechanics

- [ ] Re-clone T3 `apps/server/src/persistence`; port migration runner + event store (resumable
      `since_seq`) + idempotency receipts (`CommandReceiptStore` semantics).
- [ ] Re-author spine schema on the relocated migrations: resources, instances, accounts,
      observed_state, executions (+lineage), attempts, events, slots, approvals, agent_specs,
      verification_results, tasks, handoffs, usage.

### 2.2 Registry + rotation

- [ ] Port OmniRoute `src/domain/quota*` + `fallbackPolicy.ts` and cc-switch
      `proxy/{circuit_breaker,failover_switch}.rs` semantics: cooldown 60→300→1800 + jitter,
      `Retry-After` precedence, quota-disable, HTTP 402 mapping.
- [ ] Port LiteLLM `router_utils/cooldown_cache.py` eligibility logic (Python, usable as-is).
- [ ] Parity tests: 429-on-A⇒success-on-B; expired cooldown eligible; quota disables account.

### 2.3 Routing

- [ ] Port hard filters + smallest-capable deterministic rank (OmniRoute `costRules.ts`/
      `budgetWindow.ts`, cc-switch `provider_router.rs`); RouteLLM for cost calibration later.
- [ ] MCQ hook stub stays deterministic-only (Julia excluded per owner).

### 2.4 Execution + verification gate

- [ ] Port T3 `EffectWorker`/`EventSink`/`EffectOutbox`/`DispatchModeLimit` attempt loop with
      ranked rotation and attempt bounds (3, ceiling 5).
- [ ] Write the from-scratch verification gate (empty output, secret leak, missing finish_reason
      ⇒ `needs_review`).

## Acceptance

- `uv run pytest` green with parity tests for rotation, cooldown, idempotency, verification gate.
- One fake-resource plan→execute→verify cycle works end-to-end through the CLI.
- Phase gate: owner review before Phase 3.
