# Feature Donor Map — AI Orchestrator

**Status:** living reference, realigned 2026-12-18 with the standalone architecture
([`../../specs/standalone-architecture.md`](../../specs/standalone-architecture.md)). Phase 1 foundation
code exists in the new `src/ai_orchestrator/` layout (21-package skeleton + relocated from-scratch
closure, import-verified); donor ports and their parity tests land per phase (2–6). The
pre-restructure 153-test suite is retired; parity tests are re-established with each port.
**Owner decisions baked in:** Python-only standalone orchestrator; Rust only for later,
profile-proven hot paths (PyO3/maturin at that point); reuse other projects' capabilities
**without adopting their products**; **Hermes is an optional client via MCP/agent API only — not a
runtime dependency, control plane, or provider of Kanban/pools/browser/SSH**; Julia 1.5 is an
**optional pluggable ranker** (`routing/mcq.py`) — the deterministic smallest-capable ranker is the
always-available default, with best-available → next-best fallback and no confidence-threshold gate.

## 1. Reuse tiers (be honest about which is which)

| Tier | Meaning | License duty |
|---|---|---|
| **Port logic** | Re-implement a donor's specific module in Python, keeping its semantics and field names where practical | Keep MIT/Apache-2.0 notice in the ported module, mark changes, add parity tests |
| **Vendor data** | Copy non-code artifacts (TOML detection rules, schemas, catalog semantics) | Keep the donor LICENSE + attribution beside the data |
| **Use library** | Add a Python dependency and call it | Normal dependency + license inventory |
| **Build in-app** | No donor provides it; the app owns it | Our license only |

The former "Already have (Hermes)" tier is **removed**: the standalone app owns its task lane,
credential pools, browser sessions and transport. Formerly Hermes-owned rows are reclassified in §3
(#10, #14, #18, #19).

## 2. Donor correction (important)

`ChrisCompton/omniroute` — assessed in `parts/05-api-gateway.md` — is a **fork** (`"fork": true`).
The upstream donor is **`cheaper-inference/OmniRoute`** (Diego Souza / diegosouzapw): ~93k stars,
MIT, TypeScript/Next.js, branch `release/v3.8.56`, pushed 2026-12-09. Verified from its README and
`package.json`: OpenAI-compatible `/v1` over 423 providers (66 with free access, 284 free models),
**quota-aware fallback**, per-quota tracking, **22 routing strategies**, token compression,
encrypted keys, better-sqlite3, MCP integration, `packages/browser-pool`, CLI-agent detection,
and `scripts/router-eval/` (`eval:router`, `eval:router:compare`). Node `>=22.22.2 <23 || >=24 <27`
— irrelevant to us at runtime because we **port**, we do not run it.

## 3. Feature → donor map

| # | Feature (our docs) | Donor project(s) | What we take | Tier / phase |
|---|---|---|---|---|
| 1 | Free-tier provider/model catalog + quota metadata | **OmniRoute**, local `~/freellmapi` | Catalog schema, free/quota/reset fields, sync + retirement logic | Port + data · P1 |
| 2 | Multi-account per provider, rotation on exhaustion | **OmniRoute**, LiteLLM, CC Switch | Account pool, per-account health/quota, rotation semantics | Port logic → `registry/accounts.py` + `routing/` · P1 |
| 3 | Cost-aware "smallest capable" routing | **RouteLLM** (Apache-2.0, Python), LiteLLM `lowest_cost`/`complexity_router` | Cost/quality threshold calibration, tier→route mapping, outcome learning | Use/port · P2 |
| 4 | System One MCQ decisions | **Julia 1.5** (Apache-2.0, optional), Kev-0.8B (fallback), vLLM-SR d3 (heavy fallback) | `choice/score/noul` adapter, option construction, malformed-output re-ask | Optional pluggable ranker → `routing/mcq.py`; deterministic default always available · P2 optional |
| 5 | Token compression for long context | **microsoft/LLMLingua** (MIT, Python), OmniRoute compression (reference) | Optional compressor with force-keep tokens + quality gate | Use library · P2/P3 optional |
| 6 | CLI watchability: capabilities + normalized events | **T3 Code** `provider-core` + `contracts` (MIT) | Adapter contract, event union, native session/thread/turn IDs | Port · P1/P3 |
| 7 | Watch running subagents / parent-child tree | **herdr-core** + `herdr` (Apache-2.0) | Registry with `parent:` links, snapshot+subscribe, `wait(children=recursive)`, completion notes | Port · P1/P3 |
| 8 | Agent state detection rules | **herdr** `detect/manifests/*.toml`, integration scripts | 20+ ready-made rules (claude, codex, opencode, kiro, pi…) | **Vendor data** · P3 |
| 9 | OpenCode/Kiro/Pi structured adapters | **T3 adapters**, ACP (`agentclientprotocol`), AionUi/aioncore seed data | OpenCode session/turn handling first; ACP as generic fallback | Port + ACP client lib · P3 |
| 10 | Durable lane, review/rework, artifacts, per-task model+skills | **T3** `EventSink`/`EffectWorker` (pattern) | App-owned Kanban-like lane; outbox only if a measured gap appears | Port logic → `tasks/` + `execution/outbox.py` · P1/P5 |
| 11 | Retry / cooldown / circuit breaker per account | CC Switch `provider_router`/`circuit_breaker`, LiteLLM cooldowns | Failure classes, cooldown windows, reset-aware switching | Port logic → `registry/cooldown.py` · P1/P2 |
| 12 | Cross-resource handoff with context bundle | T3 `ProviderSwitchService`, Pi handoff summaries | Bundle schema + privacy/workspace revalidation | Port · P3 |
| 13 | Worktree/workspace isolation | T3 `vcs/worktree*` | Safe create/cache/remove rules; only for mutating tasks | Port logic → `workspaces/worktrees.py` · P3 |
| 14 | Secret references only, no raw secrets | LiteLLM credential resolution; CC Switch as **anti-pattern** (plaintext) | Reference-only secrets, adapter-boundary redaction | Build in-app → `config/secrets.py` + `registry/accounts.py` · P1 |
| 15 | PII/privacy redaction in bundles and events | fast compiled regex/entropy secret detection (P1 baseline); **microsoft/presidio** (optional later) | Detection + redaction before persist/egress | Build in-app baseline → `privacy/redact.py`; presidio optional · P1 |
| 16 | Usage/cost per resource instance | CC Switch `usage_stats` + pricing calculator, OmniRoute usage accounting, LiteLLM spend tracking | Token/cost model, per-account/session rollups, unknown stays unknown | Port · P2/P5 |
| 17 | Router evaluation + labelled task set | **OmniRoute `scripts/router-eval`**, RouteLLM eval | Eval harness shape, evidence ledger, comparison reports | Port · P2 |
| 18 | Browser AI-provider sessions | **Playwright** (Python), persistent per-account `user_data_dir` profiles | Dedicated profiles, headful/VNC manual login/CAPTCHA pause, no cookie export; `browser-use` optional later | Build in-app → `adapters/browser.py` · P4 |
| 19 | Remote execution on laptop/spare hosts | app-owned Python reverse-SSH tunnel supervisor + FastAPI `--role agent` loopback API | Remote exec/file semantics only if the lane needs them | Build in-app → `transport/remote.py` + `server/agent_api.py` · P1/P5 |
| 20 | Per-task/thread MCP scoping | T3 `McpProviderSessions`/contracts | Session scoping + tool filters | Optional MCP client adapter → `mcp_server/server.py` · P3 |
| 21 | Operator UI: agent fleet, chat/terminal, worktrees, review | **Orca** (UI reference) | Layout/interaction patterns only — NOT React renderer components; our dashboard is FastAPI + SSE + HTMX/Alpine | Reference · P4/P5 |
| 22 | CLI agent compatibility: launch any CLI agent, session catalog, terminal bridge | **Orca** `src/cli`, `src/shared/agent-launch`, `src/shared/agent-*`, `src/main/runtime` | Agent launch catalog, session detection, terminal bridge patterns | Port/reference · P3 |
| 23 | Discussion table: heterogeneous seats, Chair synthesis with programmatic claim→seat citation validation, bounded rounds (max 2), role-dependent quorum | AionCore concepts (re-clone if needed); none drop-in | Seat/round/quorum + citation-validation semantics | Build in-app → `discussion/table.py` · P6 |
| 24 | Hard verification gate & second-agent code review | none | Output gate before `succeeded`; independent reviewer pass | Build from scratch → `execution/verification.py` · P2 |
| 25 | Versioned `AgentSpec`s & idempotent approval records | T3 contracts/persistence patterns | Immutable spec versions + heads; idempotent approvals | Port logic → `store/` · P2 |
| 26 | Artifact manifest & chunked hash-verified diff shipping over the tunnel (no large diffs in SSE) | T3 artifact/attachment patterns | Manifest + chunking + hashes | Port logic → `execution/` + `transport/` · P3/P5 |

## 4. Target Python package layout (current, `src/ai_orchestrator/`)

```text
src/ai_orchestrator/
  config/          # TOML schema + secret refs + save-validation (schema.py, secrets.py)
  store/           # SQLite WAL, migrations/, events.py (resumable seq), receipts.py (idempotency),
                   #   spine.py (slots, lineage, approvals, agent_specs, verification_results)
  registry/        # instances = type + driver + account + model-route scope; declared vs observed;
                   #   accounts.py, health.py, cooldown.py
  catalog/         # free-tier/provider catalog sync, quota observations, retirement (free_tiers.py, sync.py)
  routing/         # hard filters, ranked-MCQ option sets (mcq.py), rotation policy, cost_policy.py
  execution/       # plan/execute records, idempotency, attempts, outbox.py, verification.py, recovery.py
  events/          # T3-shaped normalized event models + event sink
  watch/           # Herdr-shaped process/subagent registry, parent-child tree, state detection
                   #   (+ detection/rules/*.toml vendored data)
  adapters/        # openai_compatible, cli/{opencode,kiro,pi} + CLI-compat layer, browser (P4)
  handoff/         # context bundles, privacy/workspace revalidation
  usage/           # token/cost accounting and rollups
  privacy/         # secret references, redaction (redact.py), trust classes
  eval/            # labelled task set, parity fixtures, routing reports
  tasks/           # durable task/review lane (app-owned Kanban-like)
  discussion/      # heterogeneous seats + Chair synthesis (table.py)
  credentials/     # account pools, multi-account auth
  acp/             # ACP client
  workspaces/      # worktree lifecycle (worktrees.py)
  transport/       # remote exec / tunnel / ws (remote.py)
  server/          # dashboard.py (FastAPI + SSE), agent_api.py (bearer /v1, --role agent)
  mcp_server/      # thin client-facing surface (optional MCP client adapter)
```

## 5. Extraction specs (source → Python module → parity test)

### 5.1 T3 Code — CLI watchability and execution semantics

Donor: `https://github.com/pingdotgg/t3code` (MIT). Research pin: `a6d2bed55b8ea1b4be27c9c77fdd65e0e7d479d5`
(`13_T3_CODE_ORCHESTRATION.md`); re-pin the extraction commit when cloning. Current `main` confirms
`packages/provider-core/src/server/` still contains the modules below.

| Donor source | Python target | Parity test |
|---|---|---|
| `packages/provider-core/src/server/ProviderAdapter.ts` (37 KB: capabilities, `ProviderAdapterV2Event`) | `events/models.py`, `adapters/base.py` | `test_event_schema_parity.py` — validate recorded donor events against our Pydantic models; `test_capability_truthfulness.py` — unsupported capability ⇒ reject/fallback, never pretend |
| `packages/contracts/` (event/thread schemas, `mcpToolkits.ts`) | `events/schemas.py`, `mcp_server/scoping.py` | `test_contract_field_names.py` — required fields and ID separation (app task vs native session/thread/turn) |
| `provider-core/src/server/ProviderHost.ts`, `ModelCatalog.ts`, `ProviderLatestVersions.ts` | `registry/`, `catalog/free_tiers.py` | `test_instance_isolation.py` — two instances of one driver share no session/catalog state |
| `provider-core/src/server/usage.ts`, `usageLimits.ts` | `usage/accounting.py` | `test_usage_rollup.py` — per-instance totals; unknown usage stays `None` |
| `apps/server/src/orchestration-v2/Adapters/OpenCode2AdapterV2.ts` | `adapters/cli/opencode.py` | `test_opencode_replay.py` — recorded native transcript → normalized events; live smoke gated on an installed CLI |
| `apps/server/src/.../EventSink.ts`, `EffectWorker.ts` | `execution/outbox.py` (only if the tasks lane proves insufficient) | `test_intent_before_side_effect.py`, `test_duplicate_idempotency_key.py` — repeat key ⇒ no second upstream call |
| `ProviderSwitchService.ts`, `ProviderRuntimeRecoveryService.ts` | `handoff/switch.py`, `execution/recovery.py` | `test_recovery_classes.py` — unaccepted ⇒ retry; accepted ⇒ resume/handoff; uncertain mutation ⇒ needs review, never blind replay |
| `apps/server/src/vcs/worktreeRemoval.ts`, `worktreeCheckoutCache.ts` | `workspaces/worktrees.py` | `test_worktree_safety.py` — locked/dirty/submodule cases refuse unsafe removal |

**Do not port:** `apps/web`, desktop, mobile, marketing, Effect-TS runtime, event/projection system
on day one, provider-specific conditionals inside the router.

### 5.2 Herdr — subagent watching and detection data

Donors: `herdrdev/herdr-core`, `herdrdev/herdr` (Apache-2.0). Source evidence: `parts/01-herdr.md`.
No published releases (`releases/latest` → 404), so this is a semantics/data donor, not a runtime dependency.

| Donor source | Python target | Parity test |
|---|---|---|
| `crates/herdr-core/src/terminals.rs`, `runtime.rs`, `notes.rs` | `watch/registry.py` | `test_watch_tree.py` — child registered with `parent:` appears in the tree; child completion notifies parent |
| `api.rs` + `schema/hc.openrpc.json` (`events.subscribe`, `terminal.wait`) | `watch/api.py` | `test_subscribe_snapshot_then_stream.py`; `test_wait_children_recursive.py` — returns only after all descendants finish |
| `runtime/persistence.rs`, `paths.py` equivalent | `watch/state.py` | `test_registry_survives_restart.py` — atomic write + rehydrate; watcher restart does not kill watched processes |
| `herdr/src/detect/manifests/*.toml` (20+ agents) | `watch/detection/rules/*.toml` (vendored data) | `test_detection_manifests.py` — every manifest parses; sample screen fixtures map to working/blocked/idle/done |
| `herdr/src/integration/` per-agent scripts, `distribution/agent-detection/` | `watch/detection/` reference data | `test_agent_command_map.py` — detection rule ↔ adapter/agent mapping is explicit, no silent defaults |

**Do not port:** the GUI/TUI, and the holder/PTY runtime unless we later support screen-scraped
agents. That PTY runtime is a legitimate **future Rust hot-path candidate**, not day-one scope.

### 5.3 OmniRoute — free-tier catalog, accounts, quota fallback

Donor: `cheaper-inference/OmniRoute` (MIT), branch `release/v3.8.56`.
Verified top-level layout only: `src/{app,domain,hooks,i18n,lib,middleware,mitm,models,server,shared,sse,store,types}`,
`open-sse/`, `packages/browser-pool`, `scripts/router-eval/`, `docs/reference/FREE_TIERS.md`.
**Exact account/quota files must be pinned by reading the clone during extraction — do not assume filenames.**

| Donor area | Python target | Parity test |
|---|---|---|
| Account/key pool + per-provider quota state (locate in `src/server`, `src/lib`, `src/domain`, `open-sse/`) | `registry/accounts.py`, `routing/rotation.py` | `test_account_rotation.py` — account A 429/quota ⇒ next eligible account, never a tier bump; provider-wide caps stay shared |
| Quota-aware fallback + reset handling | `routing/fallback.py` | `test_quota_fallback.py` — reset windows honored; exhausted account disabled until verified reset |
| Free-tier catalog + `docs/reference/FREE_TIERS.md` counting rules | `catalog/free_tiers.py`, `catalog/sync.py` | `test_catalog_sync.py` — entries carry source timestamp; deprecated entries become ineligible; free rows are observations, not constants |
| Usage/cost accounting | `usage/accounting.py` | `test_cost_rollup.py` — per-account and per-model totals reconcile with fixture usage |
| `scripts/router-eval/` (`eval:router`, `eval:router:compare`) | `eval/router_eval.py` | `test_eval_report.py` — labelled task set produces choice/outcome/verification report comparable across router versions |

**Do not port:** Next.js dashboard/UI, `src/mitm`, `packages/browser-pool` (revisit at P4),
Electron/desktop, i18n, and its 22 routing strategies wholesale — port only the strategies our
router actually uses (quota fallback, cost, capability tier).

### 5.4 Supporting donors

| Donor | Use for | Target / test |
|---|---|---|
| **lm-sys/RouteLLM** (Apache-2.0, Python) | Cost/quality threshold calibration, router evaluation ideas | `routing/cost_policy.py`; `test_cost_threshold.py` — calibrated threshold yields expected cheap/strong split on labelled tasks |
| **microsoft/LLMLingua** (MIT, Python, `llmlingua/prompt_compressor.py`) | Optional token compression of long context | `handoff/compress.py`; `test_compression_quality.py` — force-kept tokens/instructions survive; task success unchanged on fixtures |
| **SupersonicLabs/Julia-1.5** (Apache-2.0, optional), Kev-0.8B fallback | Ranked-MCQ scoring | `routing/mcq.py`; `test_julia_mcq.py` — valid probability distribution over options; malformed output ⇒ re-ask, never random execution |
| **microsoft/presidio** (MIT, Python — re-verify license at adoption; optional later) | NER-based PII redaction beyond the regex baseline | `privacy/redact.py`; `test_redaction_boundaries.py` — secrets/PII never persisted or sent cross-resource |
| **Playwright** (Python) + persistent per-account profiles | P4 browser provider sessions, manual-auth pause | `adapters/browser.py`; `test_browser_auth_pause.py` — login/CAPTCHA pauses for user; no cookie export |
| **LiteLLM** (MIT core; enterprise/ is commercial — exclude) | Reference for multi-deployment accounts, cooldowns, cost/complexity routing | Reference only; no enterprise code |
| **CC Switch** (MIT, Rust) | `ManagedAccount`/`AuthBinding` shape, circuit breaker, usage math | Port shapes only; **do not copy plaintext credential storage** |
| **AionUi/aioncore** (Apache-2.0, Rust) | ACP agent catalog + `acp_session` persistence ideas | `acp/`, `watch/state.py` references |

## 6. Build order (spike first, then delta)

| Step | Deliverable | Gate to proceed |
|---|---|---|
| **P0-a** | *(optional)* Julia 1.5 runs locally and scores a 5-option MCQ via `routing/mcq.py`; record latency on A1 (2 vCPU) and laptop | **Optional gate:** the deterministic default must work with **no** decision-model install; MCQ only if the owner requests it |
| **P0-b** | One direct API account + one coding CLI installed; the app runs a real task end to end through its own tasks lane | Real execution evidence, not mocks |
| **P1** | `registry/`, `catalog/`, `watch/` skeleton + T3 event models + app-owned tasks lane; read-only task with durable record | Events/queryable watch tree; no raw secrets; duplicate key safe |
| **P2** | Julia-optional ranked-MCQ routing hook + rotation + cost policy + eval set | Measured manual switches/week before vs after; cost per verified task |
| **P3** | OpenCode adapter, subagent watch with detection manifests, handoff bundles, worktrees, second-agent verification | Two-account isolation proof; cross-CLI handoff preserves lineage |
| **P4** | Browser provider sessions (Playwright persistent profiles, manual-auth pause) | Dedicated profile, manual-auth pause, no secret export |
| **Rust later** | Only after profiling: PTY daemon, high-rate event parsing, compression hot loops | Written profiling evidence naming the bottleneck |

## 7. Explicitly not built

A second chat UI; a from-scratch PTY runtime on day one; a 22-strategy routing engine; a full
OmniRoute/T3/Herdr/Orca fork; unbounded raw-provider-frame retention; direct writes to any other
tool's state store.

## 8. Verification status

- Verified 2026-12-09 from upstream API/README/package.json: OmniRoute upstream identity + capabilities,
  T3 `provider-core` module list, Herdr lack of releases, RouteLLM (Apache-2.0, Python), LLMLingua
  (MIT, Python), browser-use (MIT, Python ≥3.11).
- Verified locally: laptop has Python 3.14 in `.venv` + uv only (no Node/npm/pnpm/bun/cargo/rustc/go);
  old donor clones are gone from `~/.hermes/cache/scratch/`; `~/freellmapi` is TypeScript with 305 dirty files
  (reference only, do not build on that working tree).
- Verified 2026-12-18: donor material imported under `donors/` (pins in `donors/MANIFEST.md`), incl.
  Orca `stablyai/orca` @ `ec2431473fdc8596b9e143bd796dbc544b4db686` (MIT).
- **Not done:** no donor was executed; no extraction/parity test has run; OmniRoute's exact
  account/quota source files and Presidio's license are still to be pinned at adoption time.

## 9. Orca (stablyai/orca) — UI + CLI compatibility donor (added 2026-12-18)

Donor for **#21 (operator UI)** and **#22 (CLI agent compatibility)**. MIT license, pinned at
`ec2431473fdc8596b9e143bd796dbc544b4db686` (main, 2026-12-18). Whole-of-app source copied to
`donors/orca/` (UI renderer, CLI, main runtime, shared packages, docs) — mobile/, cloud/,
resources/, Casks/, native/ excluded as out of scope for these features.

- **UI reference:** `src/renderer/` (React) — chat/terminal duality, fleet/worktree dashboards,
  native-chat (`components/native-chat/`), sidebar/settings/terminal-pane. **Reference means
  layout/interaction patterns only — NOT React renderer components**; our dashboard is
  FastAPI + SSE + HTMX/Alpine (`server/dashboard.py`). Not run in-app, not a dependency.
- **CLI compatibility:** `src/cli/` (launch, sessions, specs, workspaces), `src/shared/agent-launch/`
  (agent launch catalog + permissions), `src/shared/agent-{session,status,usage,accounts,conversations}/`,
  `src/main/runtime/` (orchestration, terminal, workspaces, agent-session), `src/shared/plugins/`,
  `src/cli/mcp/`.
- **Port targets:** CLI adapter launch/detection semantics (#22) into `src/ai_orchestrator/adapters/cli/`;
  UI patterns inform the from-scratch dashboard — layout, component structure, interaction flows.
  Parity tests: launch-catalog parity vs recorded Orca fixtures where available
  (`src/cli/bot-orchestration-eval/`, `src/main/runtime/__fixtures__/`).
- **Not adopted:** Orca as runtime, Electron shell, mobile app, cloud/remote runtime, account
  sync (orca auth), or its IPC contract wholesale — port semantics only, per the reuse tiers (§1).
