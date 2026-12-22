# AI Orchestrator — v2 Architecture

> **SUPERSEDED (2026-12-18) for implementation planning.** The canonical architecture is now
> [`standalone-architecture.md`](standalone-architecture.md): the app is standalone with **no Hermes
> runtime dependency** (Hermes is a client via MCP/agent API only), built by porting donor source
> from `donors/`. This document is kept for history; its invariants (§1 product rules, §5
> verification, §6 rotation/cooldowns, §11 configurability, §12 evidence discipline) remain binding
> unless the standalone doc explicitly overrides them. Its "reuse Hermes primitives first" ruling is
> **withdrawn** — the standalone decision replaces it.

**Status:** approved direction 2026-12-11; implementation in progress.
**Supersedes:** the Hermes-centric v1 specs. See [`v1-to-v2-decision-map.md`](v1-to-v2-decision-map.md).
**Product:** self-contained, cost-free-aiming AI agent orchestration. Agents are cheap declarative
specs bound to heterogeneous resources (coding CLIs, provider APIs, browser sessions) — not personas
on one paid API. Hermes remains the conversational entry point on A1; the application remains
independently runnable and owns its registry, queue, watcher, accounts, verification and dashboard.

## 1. Product invariants

1. **Cost-free is a policy, not a promise.** Prefer free-capable eligible resources, rotate before
   paying, and queue/ask when nothing free fits. Never silently spend.
2. **Verification precedes completion.** A process exit or provider 200 is not success. Any failed
   verification check prevents the `succeeded` state.
3. **Tasks do not stop at the first failure.** Triage what we can fix ourselves, then rotate to a
   different eligible agent/account with lineage. Stop only on exhausted bounds or a human blocker.
4. **Model latency is the only acceptable visible bottleneck.** Persistent workers, async dispatch,
   local SQLite WAL reads, event subscription, cached health/catalog snapshots.
5. **Python only.** Rust is introduced later solely for a profile-proven hot path.
6. **No whole-product adoption.** Port donor logic (T3 Code, Herdr, OmniRoute), vendor data with
   attribution, or use Python libraries. See `docs/research/FEATURE_DONOR_MAP.md`.
7. **Secrets are references only.** No raw credentials in specs, registry rows, events, artifacts,
   logs, approval records or handoff bundles.
8. **System One is optional.** The application is fully functional with **zero decision-model install**.
   Julia 1.5 is a pluggable ranker/accelerator, never a runtime dependency: unavailable, uninstalled,
   slow or malformed ⇒ the configured deterministic ranker keeps planning, rotating and completing work.
9. **Configuration over hardcoding.** Like n8n, Paperclip and OmniRoute, behavior is operator-configurable
   from TOML and the dashboard. Providers, models, accounts, agents, seats, adapters, budgets, attempt
   limits, cooldowns, ranking rules, catalogs and feature flags are data, not constants buried in code.

## 2. Planes

```text
Deval ↔ Hermes (A1 entry point)
        │
        ▼
DISCUSSION TABLE — heterogeneous seats deliberate a phase/part
        │  structured proposal + dissent + evidence links
        ▼  Deval approves the phase/part (durable approval record)
IMPLEMENTATION BOTS — only approved work executes
        │  normalized events, parent/child watch tree, second-agent verification
        ▼
Resources: CLI / API / browser instances, each with independent accounts
```

Deliberation and execution are separate loops with separate budgets. Approved implementation work
has priority over deliberation on shared accounts.

## 3. Resources, accounts and agents

- **Instance = type + driver/provider + account + model-route scope.** Two accounts of one CLI are
  independent instances with independent auth, health, quota and session state.
- **Provider-wide limits stay shared.** Account rotation never farms a provider-wide cap.
- **AgentSpec = name + role + instructions/template + resource selector (explicit instance or `auto`)
  + tools/capabilities + permissions + budget + privacy class.** Creating an agent is a dashboard
  form action (n8n-node / Paperclip-employee ease), never a code change or restart.
- Agent specs are versioned; executions record the spec version; deletion disables but preserves history.
- Declared config (TOML) is separate from observed state (SQLite): status, cooldown, quota,
  consecutive failures, last verification, active executions.

## 4. Discussion table rulings

| ID | Ruling |
|---|---|
| 1A | A **Chair/Synthesizer** writes one structured proposal; raw seat responses are preserved and linked. **Schema citation check:** every material claim must reference its originating seat/evidence; dissent is first-class; the Chair may not introduce new claims during synthesis. |
| 1B | **One parallel round by default**; one critique/rebuttal round only on material disagreement or high-risk scope. Hard cap: two rounds. |
| 1C | **Required seats** (privacy for confidential work, verifier for coding) rotate to the next ranked eligible account; if none exists, the table pauses. **Optional seats** may be lost to quorum, recorded in the proposal. Mandatory verification can never be quorum-ed away. |
| 1D | Seat = role + resource instance + account + privacy class + budget. Seats are read-only by default; browser seats use dedicated profiles and pause on login/CAPTCHA. Seats answer in parallel; slow/optional seats have timeouts and cannot block quorum. |
| 1E | Julia 1.5 scores MCQ option sets; she is **not** a debater and does not synthesize or verify relevance. |

## 5. Execution, triage and verification

| ID | Ruling |
|---|---|
| 2A | A lightweight **Triage/Controller** diagnoses first and patches the bundle. The next bot receives original task + structured failure log + workspace diff + triage note. Triage must state suspected cause and changed fields; it cannot add requirements or suppress evidence. |
| 2B | Default **reset to the pre-attempt checkpoint**, preserving the previous bot's diff as an artifact/branch. Fix-forward only when explicitly chosen for a related, testable change. Crash-after-mutation ⇒ `needs_review`; never blind reset/replay. |
| 2C | **Parallel merge policy:** bots never commit to the target branch. Each works in its own worktree/branch and is verified there. Approved results enter a **serialized merge queue** into an **integration branch**, with base/head/merge SHAs recorded. A **second, different agent verifies the merged result** and tests run again (semantic conflicts). Merge conflict ⇒ pause for human review. Promotion to `main` only after merged verification passes. |
| 2D | Verification gating is hard: `succeeded` requires every check passed. Secret-pattern findings ⇒ `needs_review` immediately. |

## 6. Rotation, cooldowns and attempt bounds

- **Ranked fallback rotation:** the plan carries ranked eligible candidates and fallback IDs. Each new
  attempt uses the next **untried** eligible instance, revalidating enabled/health/cooldown/privacy at
  attempt time. The **configured deterministic smallest-capable ranker is the always-available default**;
  Julia's MCQ scoring is an optional ranking source selected by configuration, and any Julia outage or
  malformed output falls back to this deterministic ranking without stopping the task.
- **Global `max_attempts = 3`, hard ceiling 5** across the whole execution (not per seat/account).
- **429 with `Retry-After`:** provider value wins for `cooldown_until`.
- **429 without it:** jittered exponential per-account cooldown **60s → 5m → 30m (cap)**, reset on the
  next success. Cooldowns are observed state; workers never sleep waiting on a cooling account.
- **402 / quota-exhausted:** **disable the account until a verified reset**, not exponential retry.
- Unknown quota/limit values stay unknown; they are never treated as unlimited or as $0.

## 7. Isolation

| ID | Ruling |
|---|---|
| 3A | Per-instance `HOME`/`XDG_CONFIG_HOME`/`XDG_DATA_HOME`/`XDG_CACHE_HOME` + env credentials + separate ports is the **baseline, not proof**. Each CLI needs an isolation matrix (config/data/cache/runtime, keychain, sockets/ports, global servers, logs, ambient credentials). Multi-account is enabled only after a two-account non-observability proof; otherwise the CLI is single-account. |
| 3B | **Playwright (Python)** with persistent per-account `user_data_dir` profiles; headful/VNC/noVNC on the laptop for manual login/CAPTCHA. `browser-use` is an optional higher-level wrapper later. No cookie export, no CAPTCHA solving. |

## 8. Controller/agent split and transport

| ID | Ruling |
|---|---|
| 4A | **Julia 1.5 runs on A1** with the controller, so routing works while the laptop is asleep. |
| 4B | **Execution-plane split:** API-only resources execute on **A1 (`execution_plane=controller`)**; local CLIs and browser sessions execute on the **laptop (`execution_plane=agent`)**. This supersedes the earlier "all CLI/API execution locally" rule. **IP-bucket split:** registry/limit observations are keyed by account **and egress plane/IP bucket** where a provider rates by IP; an account exhausted from one plane must not be assumed exhausted or fresh from another without evidence. |
| 4C | **App-owned Python reverse-SSH tunnel supervisor** (child process; optional systemd user unit when authorized), heartbeat + backoff reconnect, fail-closed queueing when offline. |
| 4D | **Transport:** same FastAPI codebase runs on the laptop in `--role agent` on a loopback port, reached through the reverse-forwarded loopback port. A1 initiates all connections: `POST /v1/executions` (idempotent dispatch), `GET /v1/executions/{id}/events` (SSE, resumable with `since_seq`), `POST .../cancel`, `GET /v1/health`. Agent binds loopback and still requires a bearer token from a secret reference. |
| 4E | **Diff shipping:** `ExecutionResult` carries an **artifact manifest** (base/head SHA, worktree/branch, changed-file list, diff reference, truncated command/test logs, sizes, SHA-256). Small artifacts may be inline within byte caps; large artifacts are chunked over the same tunnel and hash-verified. **A1's Verifier/Triage never needs remote filesystem access.** Full files only via explicit allow-listed artifact requests. Events stay small; no large diffs inside SSE frames. |

## 9. Approvals, interface and budgets

| ID | Ruling |
|---|---|
| 5A | Approvals are actionable in **both dashboard and Hermes MCP**, backed by **one idempotent approval record** (actor, scope, decision, timestamp, expiry, idempotency key). CAPTCHA/login is `manual_action_required` on the laptop's visible browser, not an approval. |
| 5B | **FastAPI + SSE + HTMX/Alpine**, one Python process, no Node build. SQLite WAL reads; SSE for the watch/event stream. |
| 5C | Budget units: **requests + tokens first**, per-window quota where exposed, estimated USD optional/derived. Plus **`max_attempts` and `max_duration`** for every agent/execution. |

## 10. Implementation sequence

1. **Step 1:** lock this spec and mark superseded v1 specs with the decision mapping.
2. **Step 2 (current):** fix `adapters/base.py` secret/event import; enforce hard verification gating;
   implement ranked fallback rotation, `retry_after` + jittered exponential cooldowns and
   402/quota-exhausted disabling, with regression tests.
3. **Step 3:** SQLite schema additions — `agent_specs`, `approvals`, parent/child executions, event
   sequencing, slot-reserving registry.
4. **Step 4:** one FastAPI+SSE path and one discussion-table run with fake seats end to end.
5. **Step 5:** expand dashboard (Table / Bots / Resources), then wire real CLIs/APIs one at a time with
   evidence (OpenCode first, then Kiro/Pi). Browser phase follows the isolation and manual-auth rules.

## 11. Configurability contract (n8n / Paperclip / OmniRoute style)

Everything an operator needs to change is editable as configuration — **no code edits, no rebuild,
no hardcoded provider/model/account assumptions**:

| Config area | Examples | Source of truth |
|---|---|---|
| Resources & accounts | provider type, base URL, model, secret refs, enabled flag, execution plane | TOML + dashboard editor |
| AgentSpecs & seats | role, instructions, template, resource selector or `auto`, permissions | Versioned agent specs |
| Routing | ranking source (`deterministic` \| `julia`), tier/cost order, required features, privacy policy | Routing config |
| Limits & budgets | `max_attempts` (default 3, ceiling 5), max duration, request/token/quota budgets | Per-agent and global config |
| Failure policy | cooldown steps (default 60s/300s/1800s), jitter, quota-disable behavior, rotation bounds | Policy config |
| Catalogs | free-tier/provider metadata, quota windows, refresh interval, timestamped observations | Catalog sync config, never a permanent model list |
| Optional features | System One ranker, token compression, browser resources, tunnel, dashboard modules | Feature flags |
| Storage & retention | DB/artifact paths, event/artifact size caps, retention periods | Orchestrator config |

Rules:

- **Zero-install default:** a fresh install with only deterministic configuration must plan, execute,
  rotate, verify and show watch events end to end (with fake adapters in dev, real resources when added).
- **Hot-reload where safe:** config/resource/agent edits apply to new plans without restarting the app;
  running executions keep their original plan/spec snapshot.
- **Validation on load/save:** unknown adapter, missing secret reference, invalid limit, unsupported
  ranking source or privacy conflict fails with a specific reason instead of a silent default.
- **Defaults are documented values, not hidden constants:** every shipped default (attempts, cooldowns,
  ranking order, retention) is named in config and can be overridden.
- **No hardcoded free-model or provider catalog:** catalogs are timestamped observations refreshed from
  configured sources; deprecated entries become ineligible automatically.
- **Reuse Hermes primitives first:** before adding a Python module, check whether Hermes already
  provides it — Kanban for task/handoff state, `delegate_task` for cross-resource context,
  `hermes fallback`/`hermes auth` for provider chains and credential pools, `hermes acp` for ACP,
  `hermes worktree` for worktree lifecycle, `hermes peer` for cross-machine communication, and the
  ssh terminal backend for A1↔laptop transport. Build only what Hermes does not already provide
  (per FEATURE_DONOR_MAP reuse tiers: "already have" = do not rebuild).

## 12. Evidence discipline

Fake adapters prove contracts, never real CLI/provider support. Multi-account isolation, native CLI
protocol behavior, quota semantics and browser eligibility remain evidence items (E3/E4/E7/E8).
No capability is advertised before its acceptance test passes.
