# Discussion record — 2026-12-11 (self-contained application direction)

**Status:** discussion record, not a full design replacement yet. Written after reviewing the
Phase 1 implementation and after Deval redirected the product shape.
**Repo:** `/home/deval/Project/Ai-orchestrator`

## 1. New product requirement (Deval, 2026-12-11)

- The product is a **self-contained application** with all of the specialities below built in.
- Deval can **add any CLIs/APIs** to it (resources and accounts are pluggable, not hardcoded).
- It is **not built around Hermes**. Hermes may become an optional integration/client; it is not
  the required interface, memory, task queue, credential store, or runtime.

This supersedes the earlier Hermes-primary framing in `specs/` and `references/decisions.md`
(D1, D2, D7, D8, P3 and related text) **once the open questions in §6 are settled**. Those files
have not been rewritten yet.

## 2. Direction already agreed in this session

| Decision | Detail |
|---|---|
| Language | **Python-only** orchestrator; **Rust only later for profile-proven hot paths** |
| Reuse strategy | Extract capabilities from donor projects; **do not adopt whole products**. Port logic to Python with attribution; vendor data (e.g. Herdr detection TOMLs); use Python libraries where suitable. See `docs/research/FEATURE_DONOR_MAP.md` |
| Cost goal | Autonomously reduce cost and manual switching: free-tier/quota-aware catalog, smallest-capable selection, account/provider rotation |
| Multi-account | Multiple accounts on the **same CLI** and multiple keys on the **same provider**; instances are independent; delegate across them or rotate on exhaustion; never multiply a provider-wide cap |
| Routing brain | **Julia 1.5** (local, 144M) scores an **MCQ option set**; choose highest-confidence **available** option, then second-best, etc. **No looser/stricter threshold gate** |
| Failure loop | Task does **not** stop at first failure: Hermes/orchestrator fixes its own prompt/bundle/workspace issues, then the **next attempt goes to a different agent/account**, with lineage, until verified complete or only a human blocker remains (auth, approval, no privacy-eligible route) |
| Verification | Output checked against the task description; coding work additionally reviewed by a **second, different** agent; failed verification must not report success |
| Watchability | T3-shaped normalized events for CLI work (session/thread/turn, runtime requests, subagents); Herdr-shaped parent/child subagent watching |
| Free-tier catalog | Wanted: live catalog of free providers/models with quota/reset observations and timestamps (OmniRoute as donor), never a hardcoded constant |
| Token compression | Understood and optional: compress long context with quality checks (LLMLingua as Python donor); never for exact code/instructions/secrets |
| Connectivity | App owns a **reverse-SSH tunnel supervisor** from laptop to A1 so the control plane keeps a stable endpoint while the laptop is on; offline means fail-closed queueing, never fake liveness |
| Install constraint | No new CLIs/runtimes installed before the MVP; MVP uses fake adapters/fixtures, then real CLIs/APIs plug in |
| Live evidence so far | Phase 1 code exists; 34 tests pass. A live Groq smoke is claimed in README but no durable DB was found at the documented default path; Hermes-host smoke is still pending |

## 3. Phase 1 implementation review (confirmed by execution)

Confirmed defects to fix regardless of product shape:

1. **Failed verification can still end `succeeded`** — empty output produced
   `state: succeeded` with `output_nonempty: failed` (`execution.py:349-362`).
2. **No rotation/fallback** — account A 429 with healthy account B configured gave
   `attempts: 1`, `calls B: 0`; the plan carries no ranked fallback list or retry/fallback bounds.
3. **Broken helper import** — `adapters/base.py:67` `from .util import dumps` →
   `ModuleNotFoundError: ai_orchestrator.adapters.util` when `safe_event()` is used.

Secondary gaps: execution revalidates only `enabled` (not health/cooldown/privacy);
`retry_after` is captured but never becomes `cooldown_until`; `quota_remaining` is not selected
in `Registry.candidates()`; outbox has no worker/lease/startup reconciliation; `registered`
(unknown) health is eligible by default.

Documentation issues: `phases/phase-1-foundation.md:54-55` checks Hermes-discovery/tool-history
boxes while saying the Hermes-host smoke is pending; README:146 and `system-1-router.md:104`
still describe shadow-mode/threshold gating instead of ranked MCQ.

## 4. What "self-contained" changes — Hermes-owned pieces now need an owner

| Capability Hermes was going to provide | Self-contained application must now |
|---|---|
| Conversation / user interface | Provide its own UI/CLI/API (see Q1) |
| Orchestrator "brain" (understand goal, write prompt+skills bundle, judge output relevance) | Provide a controller agent with a pluggable provider, or explicitly remain a non-agent engine (see Q2) |
| Durable task queue, review/rework lifecycle | Own async worker queue + review states in SQLite (T3 `EventSink`/`EffectWorker` patterns) |
| Delegation to subagents | Own child-execution manager + watch tree (Herdr semantics) |
| Credential pools / fallback providers | Own per-account secret references, health, quota, rotation (OmniRoute/CC Switch patterns) |
| Memory, sessions, skills | Own execution history/artifacts; optional prompt-template/skill packs stored in-app |
| Browser automation | Use `browser-use`/Playwright directly instead of Hermes `browser_exec` |
| Approvals | Own approval records and policy gates (class A/B/C trust model already in specs) |
| MCP server for Hermes | Becomes an **optional interface adapter**, not the product's reason to exist |

Reusable from the current codebase: `config.py`, `registry.py`, `router.py` (deterministic base),
`execution.py` (after fixes), `redaction.py`, `db.py`, `adapters/base.py` +
`openai_compatible.py`, `fake.py`, tests/helpers. `mcp_server.py` stays as an optional integration.

## 5. Proposed self-contained shape (for discussion, not yet approved)

```text
ai-orchestrator application (Python)
├── core/            registry, routing (+Julia MCQ), execution, verification, events, watch
├── adapters/        openai_compatible, generic_acp, opencode/kiro/pi..., browser (later), fake
├── controller/      optional agent loop: goal → prompt+bundle → dispatch → verify → rotate
├── queue/           async workers, outbox, leases, recovery, review/rework
├── accounts/        per-account secrets refs, quota, cooldown, isolation policy
├── catalog/         free-tier/provider catalog sync with timestamps
├── connectivity/    reverse-SSH tunnel supervisor + execution-plane health
├── interfaces/      CLI + local HTTP API + watch dashboard; optional MCP adapter for Hermes
└── storage/         SQLite (WAL, migrations), artifact store, retention/redaction
```

One codebase, one install. The same package should be able to run as **controller** (A1) and as
**execution agent** (laptop), linked by the reverse tunnel; a single-machine install runs both roles.

## 6. Open questions to settle next (with recommendations)

1. **Primary interface.** Recommendation: local **HTTP API + small web watch dashboard** (the
   watchability Deval wants) plus a **CLI** for scripting; no Electron. Is a web UI required for the
   MVP, or is CLI+API enough for the first slice?
2. **Does the app contain its own LLM controller agent?** Julia only ranks options; it cannot judge
   output relevance or rewrite a failed prompt. Recommendation: include a thin controller loop whose
   provider/model is itself a routed resource, so the app can run the full autonomous
   goal→dispatch→verify→rotate cycle without Hermes. Alternative: keep the app a pure engine and let
   any external agent drive it through the API.
3. **Hermes role.** Recommendation: keep the existing MCP server as an optional plugin/interface;
   nothing in core imports or requires Hermes. Confirm Hermes is not required at runtime.
4. **Queue/delegation ownership.** Recommendation: own SQLite outbox + worker pool + child execution
   records (ports T3 patterns) instead of depending on Kanban. Accept the extra scope?
5. **Deployment.** Recommendation: same package supports controller and execution-agent roles;
   reverse tunnel connects them. Does A1 remain the controller host, or should the MVP target a
   single self-contained laptop install first?
6. **Adding resources.** Recommendation: OpenAI-compatible APIs and ACP-compatible CLIs are added by
   **TOML entries only** (no new code); other CLIs need a small Python adapter plugin implementing
   the existing `Adapter` contract. Is that the plugin model you want?

## 7. Immediate technical sequence once §6 is answered

1. Fix the three confirmed Phase 1 defects + add regression tests; make verification gate completion.
2. Add bounded rotation/fallback with ranked fallback candidates and cooldown handling.
3. Introduce the self-contained interface chosen in Q1 and the async queue from Q4, so no Hermes is
   required for an end-to-end run.
4. Add watcher + Julia MCQ adapter (stub first, real model when a runtime is authorized).
5. Add connectivity supervisor, then real CLI/API adapters one at a time with evidence.

Nothing in this file authorizes implementation; code changes still wait for Deval's explicit
"go ahead implement".

## 8. Product-shape refinement (2026-12-11, later in the day)

Deval's refined picture: **Paperclip-like mission control for agents, but with our specialities** —
multi-account/provider pooling and rotation, browser resources, free-tier/quota-aware routing —
with **T3 Code/Herdr-grade watchability**, and a UI/orchestration layer that feels **fast and snappy**:
the only acceptable speed bottleneck is the model taking time to think.

**Hermes stays at the top** (Deval talks to Hermes on the A1 box), connected to local execution through
the **reverse SSH tunnel**. So Hermes is the conversational entry point, while the application below it
is still self-contained: its own registry, queue, watcher, accounts, verification and dashboard.

### Two separated planes with an approval gate between them

```text
Deval ↔ Hermes (A1)
        │
        ▼
DISCUSSION TABLE (multi-agent deliberation)
  architect / researcher / cost-routing / security-privacy / verifier roles
  → debates a phase or part, produces a concrete proposal + evidence
  → Deval approves the part/phase
        │ approval gate: nothing below runs unapproved work
        ▼
IMPLEMENTATION BOTS (execution)
  coding CLI/API/browser resources, multi-account rotation, worktrees
  → T3-shaped events + Herdr-shaped parent/child watch tree
  → verification (second, different agent for coding) → report back to the table/Deval
        │
        ▼ reverse SSH tunnel (A1 controller ↔ laptop execution agent)
Local resources: CLIs, provider APIs, browser sessions
```

- The **discussion table is for deciding** (design, phase scope, trade-offs, review of results);
  **implementation bots are for doing** (only approved parts). Deliberation and execution must not be
  the same loop with the same unbounded budget.

### The table seats are heterogeneous resources too (Deval, 2026-12-11)

A seat is **not** "another name for the same API model". A seat is a real resource instance from the
same registry the implementation bots use:

```text
seat = role + resource instance (CLI | API | browser session) + account + privacy class + budget
```

Example table: architect (strong API model), repo inspector (OpenCode/Kiro/Pi CLI with read-only
repo access), web researcher (dedicated **browser session**), cost/router analyst (cheap free-tier API),
verifier (a **different** CLI/provider than the implementer). **Julia 1.5 is not a debater** — she only
scores MCQ option sets; she does not argue, summarize, or verify relevance.

Consequences:

- **One registry, two consumers.** Table seats and implementation bots draw from the same account/quota
  pool, so routing must budget them separately: approved implementation work gets priority over
  deliberation, and a discussion may not exhaust the accounts the bots need.
- **Read-only by default.** Discussion seats get no workspace writes; repository access is inspection
  only. Browser seats use their own dedicated profiles, never share cookies/credentials with other
  seats, and pause to Deval on login/CAPTCHA.
- **Privacy still binds.** A confidential phase cannot be deliberated on a seat whose provider may train
  on the content; browser seats carry the same training/retention checks as any other resource.
- **Latency isolation.** Seats answer in parallel and stream into the table; a slow browser or reasoning
  seat must not block the others. Optional/slow seats have timeouts and the table can conclude with the
  seats that answered (quorum), preserving the "only the model's thinking is slow" requirement.
- **Watchability covers the table too.** Each seat emits the same normalized events as implementation
  work, so the dashboard shows who is thinking, who is stuck, which account is being spent, and which
  seat produced which claim — with per-seat cost/quota attribution in the decision record.
### Agent creation must be node-simple (n8n / Paperclip ease) — Deval, 2026-12-11

Creating an agent must feel like **adding a node in n8n** or **hiring an employee in Paperclip**:
a form/flow in the dashboard, not a new Python module, not a restart, not a schema migration.

An **agent is not a resource**. A resource is an account/capability (this API key, that OpenCode login,
that browser profile). An **agent** is a declarative spec on top:

```text
agent = name + role + instructions/template + resource selector (explicit instance or "auto")
        + tools/capabilities + permissions (read-only default) + budget/quota + privacy class
```

Creation flow: pick a template (architect, repo inspector, web researcher, implementer, verifier…)
→ choose the resource/account **or leave it on `auto` and let the ranked-MCQ router assign one**
→ edit instructions → set tool/permission and budget limits → **test-run/preview** → save and enable.
Cloning an existing agent and editing two fields must be a complete, supported path.

Rules:

- **No code required** when the underlying resource already has a working adapter; new resource *types*
  still need an adapter plugin, but new agents never do.
- **Validation before save:** unknown resource, missing secret reference, unavailable capability,
  over-budget limit, or privacy mismatch fails with a specific reason — no silent "saved but broken" agents.
- **Safe defaults:** read-only, bounded attempts/spend, no secret values in the spec (references only),
  discussion seats cannot be given write permissions by accident.
- **Versioned specs:** every task/execution records the agent spec version it ran with; edits apply to new
  work, running work keeps its snapshot; deleting an agent disables it but preserves its history.
- **Instant visibility:** the new agent appears in the table/bot roster immediately with its health and
  test-run result, consistent with the snappy-UI requirement.

Open for the design pass: the `AgentSpec` schema, the template library, and whether agent specs live as
TOML files, SQLite rows with a UI editor, or both (file as source of truth, DB as observed state).

- Discussion rounds are **bounded** and produce durable artifacts: proposal, dissent, decision,
  approver, and the exact accepted phase/part ID. Implementation tasks link back to that decision ID.
- Approval granularity is the **phase or named part**, not every individual tool call; consequential
  external writes still follow the class C approval rule from the existing safety spec.
- Implementation bots inherit the specialities: instance=account model, quota/health rotation,
  free-tier catalog preference, privacy filtering, portable handoff bundles, and verified completion.

### Performance requirement (explicit product requirement)

Model thinking time is the only acceptable user-visible bottleneck. Therefore:

- persistent worker/adapter processes — no per-task cold starts or reinstall/boot storms;
- local SQLite WAL reads for the UI; event subscription/incremental updates rather than slow polling;
- async dispatch end to end; never block the discussion UI on an executing bot;
- cached catalog/health snapshots with timestamps, refreshed in the background;
- Julia MCQ scoring runs locally and must stay a small fraction of total task latency;
- discussion table uses the cheapest sufficient agents by default (cost goal applies to deliberation too),
  with bounded rounds so "agents discussing" cannot become an invisible token furnace;
- dashboard shows live bot/subagent status from the watch tree without re-running the agents.

### What this settles from §6 (inferred, pending Deval's confirmation)

- Q1: a **web dashboard is required** (discussion table + bot watch view), alongside CLI/API.
- Q2: the application **does contain agent loops** — the discussion table and the implementation bots,
  each using routed resources; Julia ranks options but does not replace the controller/verifier.
- Q3: **Hermes stays at the top** as the entry point; the application remains independently runnable.
- Q4: the app owns its async queue/child executions (no Hermes Kanban dependency).
- Q5: A1 controller + laptop execution agent via reverse tunnel; single-machine mode remains a dev option.

Still open for a later design pass: exact table roles and round limits, dashboard stack, the approval
record schema, and how phase/part IDs map to implementation task IDs.
