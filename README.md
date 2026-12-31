# AI Orchestrator

An intelligent, extensible resource-orchestration engine that turns **Hermes** into a unified control center for LLM APIs and gateways, coding agents and CLI accounts, local model servers, and sanctioned browser-based AI services—with task-based allocation and complete execution continuity.

> **Status:** standalone rebuild in progress (2026-12-18). Old flat implementation deleted;
> new 21-package layout skeletoned; donor material imported under [`donors/`](donors/).
> **Project path:** `/home/deval/Project/Ai-orchestrator`
> **Start here:** [`specs/standalone-architecture.md`](specs/standalone-architecture.md)
> **Phase plan:** [`phases/`](phases/) — rewritten for the standalone build

## Vision

```text
You
  → Hermes: primary conversation, memory, skills, tools, approvals, Kanban
    → AI Orchestrator: resource intelligence + execution coordination
      → LLM APIs/gateways | coding CLIs | local model servers | browser AI | MCP
```

Hermes remains primary. The orchestrator does not replace its interface, memory, skills, sessions, or native skill-creation process.

## Core principles

1. **Smallest capable resource, not merely cheapest.** Capability, confidentiality and safety are hard constraints.
2. **Hermes stays primary.** Use MCP, Kanban and supported integration surfaces; never write directly to Hermes `state.db`.
3. **Unified resource pool.** Every provider instance/account has explicit authentication, privacy, capabilities, limits and observed health.
4. **Continuity without fiction.** One Hermes conversation can inspect and resume linked executions. Native CLI sessions stay native; cross-resource continuation uses explicit context bundles.
5. **Local-first control plane.** The orchestrator and its records are local. Cloud inference and optional local model servers are both valid resources.
6. **Autonomy with evidence.** Bounded retries/fallback/escalation, approval for consequential actions, isolated accounts/workspaces, recovery and verification before completion.
7. **No static free-tier mythology.** Model availability, limits and privacy terms are refreshed and dated.

## Proposed architecture

| Layer | Responsibility |
|---|---|
| Hermes | Conversation, memory, skills, approvals, native tools, durable task/review workflows |
| MCP + Kanban lane | Interactive and long-running orchestration surfaces |
| System 1 Router | Requirement extraction, policy/capability filters, smallest-capable selection and escalation |
| Registry | Resources, independent accounts, capabilities, privacy, catalog metadata and health |
| Execution coordinator | Adapters, normalized events, idempotency, artifacts, cancellation and resource checkpoints |
| Continuity layer | Hermes correlation, native resume, context bundles, handoff and recovery |
| Optional FreeLLMAPI adapter | Model-axis discovery/inference/fallback when restored and verified—not a second orchestrator |

The recommended initial stack is Python 3.12+, SQLite, native MCP, a small Kanban lane, and thin provider adapters. T3 Code is used as a source-inspected reference for adapter, event, account-isolation and recovery patterns, not as the runtime.

## Documentation map

### Canonical design

- [Complete design draft](specs/design_draft.md)
- [Architecture](specs/architecture.md)
- [System 1 Router](specs/system-1-router.md)
- [Resource Registry](specs/resource-registry.md)
- [Execution and Adapters](specs/execution-and-adapters.md)
- [Session Continuity](specs/session-continuity.md)
- [Autonomy and Safety](specs/autonomy-and-safety.md)
- [Candidate Resource Catalog](specs/resource-catalog.md)

### Decisions and delivery

- [Approved requirements and proposed choices](references/decisions.md)
- [Open questions](references/open-questions.md)
- [Documentation status and research guide](docs/README.md)

### Implementation phases

| Phase | Outcome |
|---|---|
| [1 — Foundation](phases/phase-1-foundation.md) | Standalone 21-package skeleton; from-scratch closure relocated; donors imported |
| [2 — Core spine](phases/phase-2-core-spine.md) | Store/registry/routing/execution ports + verification gate, with parity tests |
| [3 — Adapters](phases/phase-3-execution.md) | Direct API, coding CLIs (OpenCode first) with CLI-compat layer, account isolation, browser scaffold |
| [4 — Surfaces](phases/phase-4-surfaces.md) | MCP stdio, bearer agent API, from-scratch dashboard (Orca UI reference) |
| [5 — Standalone capabilities](phases/phase-5-standalone-capabilities.md) | Task lane, credentials, ACP, workspaces, handoff, transport, watch |
| [6 — Intelligence & eval](phases/phase-6-intelligence-eval.md) | Catalog, usage accounting, router eval, discussion, optional extras |

### Research

- [Research brief and requirements](docs/research/01_RESEARCH_BRIEF_AND_REQUIREMENTS.md), [Hermes/current-state audit](docs/research/02_HERMES_AND_CURRENT_STATE_AUDIT.md), and [candidate landscape](docs/research/03_CANDIDATE_LANDSCAPE.md) — reconstructed series foundation; originals were never committed
- [T3 Code orchestration analysis](docs/research/13_T3_CODE_ORCHESTRATION.md) — commit-pinned, source-inspected on 2026-11-19
- [Free-resource primary-source review](docs/research/14_FREE_RESOURCE_PRIMARY_SOURCE_REVIEW.md) — detailed verification of 12 coding/inference resources
- [Source register](docs/research/11_SOURCE_REGISTER.md) — historical register with current updates
- [`docs/research/`](docs/research/) — earlier research retained for context; read the [status guide](docs/README.md#research-status) before relying on it
- [`multi-account-cli-isolation-analysis.md`](multi-account-cli-isolation-analysis.md) — earlier account-isolation analysis; verify against current CLI versions

## Running the prototype

One entry point covers environment, database and servers:

```bash
./run.sh                 # check uv/python, sync .venv, init DB, serve dashboard (+ agent API if a token is set)
./run.sh setup           # environment only
./run.sh init            # environment + starter config + database
./run.sh dashboard       # http://127.0.0.1:8765/
./run.sh agent           # /v1 API on 127.0.0.1:8766 (needs AI_ORCHESTRATOR_AGENT_TOKEN)
./run.sh cli smoke --goal "Summarize this public README in three bullets."
./run.sh test            # pytest inside .venv
```

`run.sh` requires `uv` and Python 3.12+, creates `.venv` when missing and installs
into it. It reads `AI_ORCHESTRATOR_CONFIG` (default
`~/.config/ai-orchestrator/config.toml`) and writes an offline starter config with
the `fake` adapter when that file does not exist yet.

## Dashboard

`./run.sh` serves the dashboard at <http://127.0.0.1:8765/>. It is the no-code
operator surface for the whole app:

- **Flow canvas** on the home page (`/`): n8n/Paperclip-style drag-and-drop
  node workspace for **Goal**, **API**, **CLI**, and **Browser** nodes. Drag from
  the palette or click to add, move nodes, connect output→input ports, pan/zoom,
  delete with `Delete`, and click **Configure** to open a popup that defines the
  node's role (planner/executor/verifier/chair/custom), domains, confidentiality,
  and type-specific settings. The popup saves validated resource/instance entries
  to `config.toml` with secret **references only** (`env:NAME`, never raw keys).
  Graph positions, edges and roles persist in SQLite (`canvas_workflows`, migration 0005).
  **Run flow** submits the ordered chain (domains, confidentiality, preferred
  instance) through the existing deterministic `plan_task`/`execute_task` service
  and streams live SSE events into the canvas log.
- **CLI detection & setup (no secrets stored)**: `./run.sh detect` (or `ai-orchestrator detect [--json]`)
  detects known coding CLIs (`opencode`, `kiro`, `claude`, `codex`, `gemini`, `aider`, `pi`, `qwen`)
  plus other AI/CLI executables on `PATH`; `./run.sh configure` (or `ai-orchestrator setup`)
  guides adding OpenAI-compatible API or CLI resources. API keys are never written to
  `config.toml` — config stores only `env:NAME` and setup prints the `export NAME=...` hint.
  Non-interactive examples:
  ```bash
  ./run.sh configure -- --add-openai --non-interactive --resource-id groq-api \
    --instance-id groq-api:default --base-url https://api.groq.com/openai/v1 \
    --model llama-3.3-70b-versatile --secret-env GROQ_API_KEY
  export GROQ_API_KEY='...'   # set in your shell only
  ./run.sh cli init && ./run.sh cli health
  ```
- **Settings** (`/settings`): edit storage paths, attempt limits, failure policy,
  ranking source, feature flags, web/tunnel options, and every resource/account
  (type, adapter, domains, strength/cost tier, privacy, secret references, base
  URL, model, temperature, max tokens, concurrency, CLI process settings, browser
  profile). Add, update or delete resources and instances. Changes are validated,
  saved atomically to the TOML file and hot-reloaded for new plans.
- **Agents** (`/agents`): create or version AgentSpecs and disable them without
  losing history.
- **Approvals** (`/approvals`): record idempotent approval decisions; plans that
  require approval show the approve/execute flow on their plan page.
- **Resources**, **Executions** (live SSE events, attempts, verification,
  artifacts, cancellation) and **Discussions** (parallel seats + proposal).

A raw TOML editor is available under Settings → Advanced for anything the forms
do not cover. Invalid TOML, unknown adapters, bad limits or raw credentials are
rejected on save with a specific reason and leave the previous config intact.

The equivalent manual steps:

```bash
uv sync --extra dev                       # Python 3.12+, SQLite, MCP SDK, httpx, FastAPI
cp examples/config.groq.toml ~/.config/ai-orchestrator/config.toml
export GROQ_API_KEY=...                   # never put the key in the config file
uv run ai-orchestrator init
uv run ai-orchestrator health
uv run ai-orchestrator smoke --goal "Summarize this public README in three bullets."
uv run ai-orchestrator dashboard          # local web dashboard + SSE (127.0.0.1:8765)
uv run ai-orchestrator serve              # MCP over stdio for Hermes
```

`examples/config.groq.toml` uses Groq's OpenAI-compatible endpoint and a
currently listed model. `examples/config.toml` is the generic OpenAI-compatible
template; edit `base_url`, `model` and the secret reference for another provider.

Execution behavior is configuration too: `[limits]` (`max_attempts`, `hard_ceiling`,
`slot_reclaim_seconds`), `[failure_policy]` (`cooldown_seconds`, `jitter_max`,
`quota_disables_account`), `[routing]` (`ranking_source = "deterministic" | "julia"`),
`[features]` (optional surfaces), `[web]` (host/port) and `[tunnel]` (reverse-SSH
command). Defaults match v2 §6/§11; a `julia` setting falls back to deterministic
ranking when Julia is not installed, so the app runs with zero decision-model
dependencies.

The deterministic `fake` adapter runs the whole path without network access; see
[`tests/`](tests/) and the CLI `smoke` command. The MCP server exposes planning,
execution, events, approvals, discussions and agent-spec tools over stdio.
Run `uv run pytest` for the test suite.

Other CLI commands: `agents`, `agent-create`, `agent-disable`, `approvals`,
`approve`, `discussions`, `discuss`, `show-discussion`, `events`, `tree`, `cancel`,
`executions`, `resources`, `health`, `plan`, `execute`, `show`, and `agent-server`
(bearer token from `AI_ORCHESTRATOR_AGENT_TOKEN`).

## Repository layout

```text
Ai-orchestrator/
├── README.md
├── pyproject.toml
├── src/ai_orchestrator/
│   ├── config.py          # declarative config + secret references
│   ├── db.py              # SQLite WAL + migrations
│   ├── registry.py        # resources, accounts, observed health, slots
│   ├── router.py          # deterministic smallest-capable planning
│   ├── execution.py       # durable idempotent execution, lineage, events
│   ├── service.py         # facade: plans, executions, agents, approvals
│   ├── discussion.py      # parallel-seat discussion table + chair synthesis
│   ├── webapp.py          # FastAPI dashboard, SSE, htmx actions
│   ├── agent_server.py    # bearer-authenticated /v1 remote agent API
│   ├── tunnel.py          # reverse-SSH tunnel supervisor
│   ├── adapters/          # OpenAI-compatible, CLI subprocess, browser, fake
│   ├── migrations/        # 0001 schema, 0002 app spine, 0003 discussions
│   └── mcp_server.py      # stdio MCP surface
├── tests/                 # pytest suite
├── docs/V2_BUILD_CONTRACT.md  # service/agent integration contract
├── examples/config.toml   # direct-API example (no raw secrets)
├── specs/                 # Canonical proposed system design
│   ├── design_draft.md
│   ├── architecture.md
│   ├── system-1-router.md
│   ├── resource-registry.md
│   ├── execution-and-adapters.md
│   ├── session-continuity.md
│   ├── autonomy-and-safety.md
│   ├── resource-catalog.md
│   └── undecided.md       # Pointer to the consolidated question list
├── phases/                # Six verified-vertical-slice delivery phases
├── references/            # Decisions and resolved questions
└── docs/
    ├── README.md          # Documentation and evidence guide
    └── research/          # Dated source research and historical analysis
```

## Current verification notes

- Phase 1 is implemented and verified locally: deterministic planning, durable SQLite records, idempotent execution, redaction, health checks, an OpenAI-compatible adapter, and the MCP tools. The test suite runs without network access via the `fake` adapter.
- Step 2 hardening (2026-12-15): verification now gates success, failures rotate through ranked eligible accounts with lineage and attempt bounds (3, ceiling 5), rate limits/quota apply cooldowns or disable the account, HTTP 402 is mapped, and expired cooldowns become eligible again. Limits, failure policy and ranking source are validated TOML config with the shipped defaults.
- Steps 3–5 (2026-12-15): schema spine (AgentSpec versions + heads, idempotent approvals, parent/child executions, concurrency slots, resumable `since_seq` events), FastAPI dashboard with SSE, discussion table, remote agent API + tunnel supervisor, CLI subprocess adapter and an honest browser scaffold. CLI and MCP surfaces were re-smoked against a temp database. `uv run pytest -q` → **140 passed**.
- Live smoke passed on 2026-12-11 through Groq `openai/gpt-oss-20b`: `/models` health was healthy, one bounded completion returned three bullets, all verification checks passed, and a repeated execute key returned the same execution with no second upstream request.
- The actual Hermes-host smoke (tool discovery/history inside Hermes) is still pending; the MCP stdio handshake was verified with the official MCP client.
- T3 Code was inspected at commit `a6d2bed55b8ea1b4be27c9c77fdd65e0e7d479d5`; the analysis corrects older claims about account instances and PR support.
- FreeLLMAPI's service was inactive when checked on 2026-11-19. It remains optional until restored and contract-tested; integration is deferred by U3.
- OpenCode's official catalog showed free-model churn, and a direct DeepSeek free-model smoke test passed. Its ACP bridge was not used for the final research delegation because the bridge smoke test failed.
- System 1 decision model selected on 2026-12-07: local Julia 1.5 (144M, Apache-2.0) behind a typed `choice`/`score`/`noul` adapter. Under v2 it is an **optional** ranking source only; the deterministic ranker is always available. See [`specs/system-1-router.md`](specs/system-1-router.md) §4.2 and [`specs/v2-architecture.md`](specs/v2-architecture.md).

## Next checkpoint

Run the MCP server from the actual Hermes host and confirm discovery of the MCP tools plus one live task in Hermes tool history. Then wire the real CLI wave (OpenCode first, then Kiro/Pi) and the two-account isolation proof; keep the Julia 1.5 classifier optional and in shadow mode.
