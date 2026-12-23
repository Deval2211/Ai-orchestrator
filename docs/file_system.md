# Filesystem Layout — AI Orchestrator (standalone)

**Updated:** 2026-12-18, after the standalone restructure. Canonical component map:
[`../specs/standalone-architecture.md`](../specs/standalone-architecture.md).

```text
Ai-orchestrator/
├── run.sh  pyproject.toml  README.md  AGENTS.md  DESIGN.md   # entry, deps, docs, agent rules
├── .gitignore                        # .venv/, __pycache__/, .donors-cache/, dist/, build/
├── specs/
│   ├── standalone-architecture.md    # CANONICAL architecture (2026-12-18)
│   └── v2-architecture.md            # history; invariants binding, Hermes-reuse ruling withdrawn
│   └── (v1 specs: superseded banners; purge pending owner decision)
├── phases/
│   ├── phase-0-donor-import.md       # vendor donor runtime data into src/ (planned)
│   ├── phase-1-foundation.md         # skeleton + relocation + donors (~complete)
│   ├── phase-2-core-spine.md         # store/registry/routing/execution ports
│   ├── phase-3-execution.md          # API + CLI adapters, isolation, browser scaffold
│   ├── phase-4-surfaces.md           # MCP, agent API, dashboard
│   ├── phase-5-standalone-capabilities.md
│   └── phase-6-intelligence-eval.md
├── docs/
│   ├── file_system.md                # this file
│   ├── README.md  V2_BUILD_CONTRACT.md  DISCUSSION/IMPLEMENTATION_STATUS (2026-12-11, stale)
│   └── research/
│       ├── FEATURE_DONOR_MAP.md      # donor → feature map (realigned 2026-12-18)
│       └── 01..14_*.md, parts/       # historical research
├── references/  examples/            # decisions, open questions; config examples
├── multi-account-cli-isolation-analysis.md   # historical analysis
│
├── src/ai_orchestrator/              # THE APP (21 packages)
│   ├── __init__.py  errors.py  util.py
│   ├── config/       schema.py  __init__.py          # TOML + secret refs (relocated)
│   ├── store/        db.py  migrations/000{1,2,3}.sql # SQLite spine (relocated)
│   ├── privacy/      redact.py                        # redaction (relocated)
│   ├── discussion/   table.py                         # seats (relocated; dangles on adapters)
│   ├── server/       dashboard.py                     # operator UI (relocated; dangles)
│   ├── registry/  catalog/  routing/  execution/  events/  adapters/
│   ├── watch/  usage/  eval/  handoff/  tasks/  credentials/  acp/
│   ├── workspaces/  transport/  mcp_server/           # skeletons (empty __init__.py)
│
├── donors/                           # READ-ONLY port material (untracked; ~444M)
│   ├── MANIFEST.md                   # pins, licenses, copied paths, prunes
│   ├── orca/        364M  # UI + CLI-compat reference (ec24314, MIT)
│   ├── t3code/       27M  # provider-core, contracts, opencode/kiro/pi, orchestration-v2, vcs, usage
│   ├── cc-switch/    18M  # circuit breaker / account shapes (prune pending approval)
│   ├── routellm/     16M  # cost calibration + benchmarks
│   ├── herdr-core/  7.1M  # watch registry semantics
│   ├── litellm/     5.6M  # model_prices json only
│   ├── presidio/    4.4M  # analyzer + anonymizer
│   ├── herdr/       1.2M  # 22 detection manifests + integration
│   ├── omniroute/   1.0M  # src/{domain,server}, router-eval, FREE_TIERS.md
│   └── browser-use/ 980K  # browser sessions library
│
└── .venv/  (Python 3.14.9)           # uv-managed; gitignored
```

**Runtime paths (outside repo):** config `~/.config/ai-orchestrator/config.toml`;
SQLite `~/.local/share/ai-orchestrator/`.

**Vendored in Phase 0** (executed 2026-12-22):
- `src/ai_orchestrator/watch/detection/rules/*.toml` (22 herdr manifests) and
  `src/ai_orchestrator/watch/detection/*.toml` (22 manifests + `index.toml` reference data) with
  `LICENSE` + `NOTICE.md`.
- `src/ai_orchestrator/catalog/data/FREE_TIERS.md` with `LICENSE` + `NOTICE.md` (MIT).
- `src/ai_orchestrator/usage/data/model_prices.json` with `LICENSE` + `NOTICE.md` (MIT).
- `tests/` now holds regression tests for the relocated closure, CLI and vendored data.

**Git notes:** `donors/` is untracked (~444M) — commit strategy pending owner decision;
`.donors-cache/` is gitignored scratch (currently holds the 582M Orca clone; delete pending
approval). Stale v1 specs / 2026-12-11 docs purge pending owner decision.
