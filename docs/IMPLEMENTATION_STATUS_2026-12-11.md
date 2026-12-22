# Implementation Status — 2026-12-11

**Purpose:** handoff for the next implementing model. Read this before editing code.
**Canonical architecture:** [`../specs/v2-architecture.md`](../specs/v2-architecture.md)
**Old→new mapping:** [`../specs/v1-to-v2-decision-map.md`](../specs/v1-to-v2-decision-map.md)
**Current verification:** `uv run pytest -q` → **140 passed** (2026-12-15, after Steps 3–5).
**Step 2 (Phase 1 defect fixes): COMPLETE as of 2026-12-15.** See the update note below.
**Step 3 (app spine): COMPLETE as of 2026-12-15.** See §0b.

## 0b. Update — 2026-12-15 (Step 3 + Step 4/5 scaffolding)

`migrations/0002_app_spine.sql` and `0003_discussions.sql` add the durable spine:

- **AgentSpecs** are immutable version rows (`agent_specs`) with one head per name
  (`agent_spec_heads`). `update_agent_spec` writes a new version and moves the head; `disable_agent_spec`
  only flips the head flag, so history and execution lineage survive. Executions store the exact
  `agent_spec_id` they used.
- **Approvals** are one idempotent record (`approvals`) scoped to `plan|part|phase|execution` with actor,
  decision, reasons/evidence, expiry and an idempotency key + request hash. Same key + same input returns
  the same record; a different input is a `ConflictError`. `execute_task(approval_evidence={"approval_id"})`
  enforces scope, decision and expiry.
- **Lineage:** `executions.parent_execution_id` / `root_execution_id`, `get_execution_tree`.
- **Slot reservation:** `execution_slots` enforces per-instance `limits.concurrency` (default 1, never
  unlimited) without blocking; a full instance is ineligible in ranking; `reclaim_slots` frees slots held
  by terminal executions or past `[limits].slot_reclaim_seconds`.
- **Resumable events:** `get_events(execution_id, since_seq, limit)` returns strictly increasing `seq`
  values for SSE and MCP clients.

Surfaces added on top: `discussion.py` + `0003_discussions.sql`, `webapp.py` (FastAPI dashboard with SSE),
`agent_server.py` (bearer-authenticated `/v1` API), `tunnel.py` (reverse-SSH supervisor),
`adapters/cli_subprocess.py`, `adapters/browser.py` (honest scaffold). `[features]`, `[web]` and
`[tunnel]` are now validated config sections. CLI and MCP expose agents, approvals, discussions, events,
tree, cancel and the two servers. `docs/V2_BUILD_CONTRACT.md` records the integration contract.


## 0. Update — 2026-12-15 (Step 2 complete)

All four confirmed Phase 1 defects in §3 and the Step 2 list in §4 are fixed:

- `adapters/base.py` import fixed; `safe_event()` now genuinely bounds its output bytes and has a
  direct regression test.
- Verification is a hard gate: any failed check (empty output, secret leak, missing `finish_reason`)
  produces `needs_review`, never `succeeded`; attempt and outbox states match.
- `execution.py` now runs a ranked rotation loop: it re-reads live registry state before each
  attempt, creates one `attempts` row per try, emits `attempt.started`/`attempt.failed` with
  lineage, records the instance actually used, and stops at `max_attempts` (3, clamped to 5).
- `Registry.failure_policy()` is wired into per-attempt failure handling; `record_health()` gets the
  status/cooldown, success calls `record_success()`, and finalization does not double-count failures.
- HTTP 402 maps to `QuotaExhaustedError`; `Retry-After` takes precedence over exponential backoff.
- Expired `cooldown` rows become eligible again; `quota_remaining <= 0` stays ineligible.
- New tests cover rotation, 30s `Retry-After`, 60→300→1800 backoff, 402 disable, expired cooldown,
  attempt bound, verification gating, `safe_event`, and ranked plan fallbacks. **44 passed.**
- **Item 9 complete (same day):** `[limits]`, `[failure_policy]` and `[routing]` are now validated
  TOML config with the shipped values as defaults; the plan snapshots them. `ranking_source = "julia"`
  is accepted and falls back to the deterministic ranker with no Julia install. Quota-disable behavior
  and cooldown steps are overridable. **56 passed.**


## 1. Documentation completed

- `specs/v2-architecture.md` — locked product/architecture rulings: self-contained app with Hermes as
  A1 entry point, discussion table + implementation bots, heterogeneous seats, no-code AgentSpecs,
  ranked-MCQ fallback, global `max_attempts=3` / hard ceiling 5, cooldown policy, merge policy,
  controller/agent transport and artifact shipping, approval/interface/budget decisions.
- `specs/v1-to-v2-decision-map.md` — old → new decision mapping.
- Superseded banners added to `specs/{design_draft,architecture,system-1-router,resource-registry,
  execution-and-adapters,autonomy-and-safety,session-continuity,resource-catalog}.md` and
  `references/decisions.md`; `references/open-questions.md` now points at v2.
- `docs/DISCUSSION_2026-12-11.md` — session decisions, table/bot design, Phase 1 review findings.
- `docs/research/FEATURE_DONOR_MAP.md` — feature → donor project → Python module → parity test map.
- `docs/research/parts/05-api-gateway.md` — OmniRoute correction (`ChrisCompton/omniroute` is a fork;
  upstream is `cheaper-inference/OmniRoute`).

## 2. Code changes already present (retained, do not duplicate)

### `src/ai_orchestrator/registry.py`

- `candidates()` now selects and exposes **`quota_remaining`** in observed state (lines ~197, ~230).
- Added **`failure_policy(instance_id, error_class, detail)`** (~line 295) returning
  `(status, cooldown_until)`:
  - `rate_limited`: uses `detail.retry_after` when present; otherwise jittered exponential
    **60s → 300s → 1800s cap** based on consecutive failures, with deterministic 0–20% `_jitter`.
  - `quota_exhausted`: returns **`disabled`** (optionally carrying a known reset timestamp).
  - `authentication`: returns `authentication_required`.
  - other failures: `degraded`.
- Supporting `_COOLDOWN_SECONDS` and `_jitter` are defined at module top.
- **Not wired into execution yet.** `record_health()` still performs the actual write/failure counter.

### `src/ai_orchestrator/router.py`

- Added **`ranked_instances(requirements)`** (~line 87) and extracted `_evaluate()`; eligible candidates
  come back best-first using the existing smallest-capable/cost/ID ordering.
- Plan payload now includes **`ranked_candidates`**, **`fallback_candidates`**, and
  **`limits: {max_attempts: 3, hard_ceiling: 5}`** (~lines 165–177).
- Cooldown eligibility is now **time-aware** (expired cooldowns become eligible again; invalid timestamps
  are rejected) and `quota_remaining <= 0` is ineligible (~lines 208–226).

## 3. Phase 1 defects found 2026-12-11 (all fixed 2026-12-15, retained as history)

These were reproduced on 2026-12-11 and are **fixed** in the current tree (see §0):

1. **Broken import:** `adapters/base.py:67` still has `from .util import dumps`; calling
   `safe_event()` raises `ModuleNotFoundError: ai_orchestrator.adapters.util`.
   Required: `from ..util import dumps`.
2. **Verification does not gate success:** `execution.py:362` still uses
   `state = "needs_review" if patterns else "succeeded"`. Empty output was observed to end
   `succeeded` with `output_nonempty: failed`.
   Required: `needs_review` (or the v2 retry/rework path) whenever **any** verification check fails;
   `succeeded` only when all checks pass.
3. **No rotation/fallback:** `execution.py` still performs one dispatch and stops. Reproduced:
   account A 429 + healthy account B ⇒ `attempts: 1`, `calls B: 0`.
4. **No 402 mapping:** `adapters/openai_compatible.py` maps 401/403/429/404/5xx but not 402.
   Required: HTTP 402 → `QuotaExhaustedError`.

## 4. Step 2 work list (completed 2026-12-15)

Kept as the checklist that was executed; see §0 for evidence.

1. Fix `adapters/base.py` import and add a direct `safe_event()` regression test.
2. Enforce hard verification gating in `execution.py`; add regression tests for empty output and
   missing `finish_reason` (must not be `succeeded`).
3. Implement the execution attempt loop using `Router.ranked_instances()`:
   - read `plan["limits"]`, default **3 attempts**, clamp to hard ceiling **5**;
   - each attempt selects the next **untried** eligible instance and re-reads live registry state;
   - create one `attempts` row per attempt, emit `attempt.failed`/terminal events with lineage, and
     update `executions.provider_instance_id` to the instance actually used;
   - final failure only after bounds are exhausted or no eligible untried instance remains.
4. Wire `Registry.failure_policy()` into adapter-failure handling, then call `record_health()` with the
   returned status/cooldown. Do not double-increment failures when finalizing the execution.
5. Map HTTP 402 to `QuotaExhaustedError`; keep `Retry-After` precedence over exponential backoff.
6. Add regression tests:
   - 429 on A ⇒ success on B, two attempts, A in cooldown, B called once;
   - `retry_after="30"` produces a ~30s cooldown;
   - missing `Retry-After` produces 60s → 300s → 1800s (plus documented jitter) across failures;
   - 402/quota ⇒ account `disabled` and excluded from the next plan;
   - expired cooldown becomes eligible again;
   - all candidates failing stops at the global attempt bound;
   - plan exposes ranked fallbacks and attempt limits.
7. Update `tests/test_execution.py::test_adapter_failure_is_recorded_durably` when wiring cooldowns:
   it currently expects `degraded`; a rate-limited account should now be `cooldown` with
   `last_error_class == "rate_limited"`.
8. Run `uv run pytest -q` and keep all 34 existing tests passing alongside the new ones.
9. **Externalize defaults into configuration:** `router.py` currently writes `max_attempts: 3` /
   `hard_ceiling: 5` into the plan, and `registry.py` defines `_COOLDOWN_SECONDS = (60, 300, 1800)`.
   Per v2 §11 these must become documented config values with those values as defaults, not fixed
   constants; add tests proving config overrides work and that the app runs with no Julia installed.
   **DONE 2026-12-15:** `[limits]`, `[failure_policy]`, `[routing]` parsed/validated in `config.py`,
   snapshotted into the plan; overrides covered by tests (56 passed).

## 5. Later steps — reuse-first plan

**Step 3 (app spine) COMPLETE 2026-12-15**; Steps 4–5 landed as scaffolding the same day.

- [x] SQLite additions: `agent_specs` + `agent_spec_heads`, `approvals`, parent/child executions
  (`parent_execution_id`, `root_execution_id`), `execution_slots` slot reservation, resumable
  `get_events(execution_id, since_seq)` (`migrations/0002_app_spine.sql`).
- [x] FastAPI + SSE web dashboard (`webapp.py`) and a fake-seat discussion table (`discussion.py`,
  `migrations/0003_discussions.sql`).
- [x] Remote agent API (`agent_server.py`, bearer token from an env var). **Tunnel supervision removed:**
  the Hermes ssh terminal backend (already live to laptop) and `hermes peer` (cross-machine bot DMs)
  carry A1↔laptop communication; no Python reverse-SSH supervisor needed.
- [x] CLI subprocess adapter (`adapters/cli_subprocess.py`) and an honest browser adapter scaffold
  (`adapters/browser.py`, refuses rather than faking success). **ACP handled by `hermes acp`** on PATH;
  no from-scratch ACP adapter module.
- [x] CLI + MCP surfaces extended (agents, approvals, discussions, events, tree, cancel, dashboard,
  agent-server).
- [x] Julia 1.5 MCQ adapter (`src/ai_orchestrator/julia.py`) + router integration: optional ranker only,
  deterministic fallback always available.
- [ ] **Real CLI wave (OpenCode first, then Kiro/Pi) and two-account isolation proof.**
  Use `hermes auth add/list/reset/priority` for pooled credentials and `hermes fallback list/add/remove`
  for the provider chain — do not rebuild account rotation or fallback logic in Python.
- [ ] **Handoff bundles → Hermes Kanban tasks + `delegate_task` context.** Kanban tasks already carry
  objective, comments, attachments, parent→child links, assignee, status. Cross-resource handoff privacy
  revalidation is a thin wrapper over Kanban task fields.
- [ ] **Worktree merge queue → `hermes worktree` + `hermes kanban link`.** Worktree audit/reclaim and
  Kanban dependency gating already exist; second-agent verification = Kanban
  `request-review` → `request-changes` → `complete` flow.
- [ ] **Browser automation body** (Playwright persistent profiles, visible manual-auth mode).
- [ ] **From-scratch modules removed:** `tunnel.py`, `adapters/acp.py`, `handoff.py` were deleted.
  They duplicated Hermes primitives (`hermes acp`, `hermes kanban`, `hermes peer`, ssh terminal backend).
  Per FEATURE_DONOR_MAP reuse tiers: "already have" = do not rebuild.


## 6. Evidence caveats

- `phases/phase-1-foundation.md` still checks Hermes-discovery/tool-history boxes while the Hermes-host
  smoke is pending; treat Phase 1 as **not Hermes-verified**.
- README claims a live Groq smoke on 2026-12-11, but no durable DB was found at the documented default
  path (`~/.local/share/ai-orchestrator/`). Do not cite it as verified without the execution record.
- No real CLI, multi-account isolation, quota behavior or browser flow has been proven. Fake adapters
  prove contracts only.

## 7. Additional locked requirement (2026-12-11)

- **No System One dependency:** the app must plan, execute, rotate, verify and show watch events with
  **no Julia/decision-model install at all**. Julia is an optional configured ranking source; any
  outage/malformed output falls back to the deterministic ranker without stopping work.
- **Everything configurable, nothing hardcoded:** resources/accounts, agents/seats, ranking source,
  attempt limits, budgets, cooldown steps, catalogs, optional features and retention are TOML/dashboard
  configuration (n8n/Paperclip/OmniRoute style), with validation on save, hot-reload for new plans, and
  documented overridable defaults. See `specs/v2-architecture.md` §1 items 8–9 and §11.

