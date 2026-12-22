# FUTURE_ISSUES — known risks & probable fixes

**Updated:** 2026-12-18
**Sources:** two external design analyses (pasted 2026-12-18) + direct repo-state audit of
`src/ai_orchestrator/` after the standalone restructure. Each entry: **issue → trigger → probable fix
→ owner phase**. Nothing here is implemented yet; this is the risk register the phases burn down.

---

## A. Operational failure modes (from the analyses)

### A1. Free-tier maintenance treadmill
- **Issue:** free endpoints, model IDs, RPM caps and ToS rules shift constantly; some providers add
  IP-level throttling or flag multi-account rotation patterns. Catalogs and adapters are never
  "build once and done".
- **Trigger:** provider deprecation waves; IP reputation changes; quota-header format drift.
- **Probable fix:**
  - Catalog data fully separate from runtime code: one updatable TOML/JSON catalog with
    `last_verified_at` timestamps, never hardcoded in adapters (Phase 0 vendors
    `catalog/data/FREE_TIERS.md`; `catalog/sync.py` owns retirement).
  - Auto-quarantine dead models: on `404` / `model_not_found` / deprecation text, mark that model
    route `unavailable` in SQLite immediately instead of retrying across accounts
    (`registry/health.py` + `catalog/`).
  - Passive discovery only: lightweight daily health probe or update-on-failure; no live scraper.
  - Prefer standard OpenAI-compatible endpoints (Groq, NVIDIA NIM, OpenRouter) as workhorses;
    experimental free gateways are secondary.
- **Owner phase:** 1 (catalog), 6 (probe/eval).

### A2. CLI isolation & update drift
- **Issue:** `HOME`/`XDG_*` overrides hold until a CLI update starts reading a system keyring, a
  global socket, or a cached daemon. Maintaining adapters for fast-moving CLIs (OpenCode, Kiro, Pi)
  plus Playwright sessions is far more fragile than OpenAI-compatible HTTP.
- **Trigger:** CLI version bumps; keyring/daemon adoption; Playwright/Chromium upgrades.
- **Probable fix:**
  - Tiering: OpenAI-compatible APIs = Tier 1 (Discussion seats, triage, verification); CLIs =
    Tier 2. Zero PTY quirks, zero keyring leaks, trivial multi-key isolation for Tier 1.
  - Version pin + automated canary before multi-account on any CLI: smoke test writes a marker
    under Instance A's `HOME`/`XDG_*` and asserts Instance B cannot read it; re-run automatically
    when `<cli> --version` changes (tracked in SQLite); fall back to single-account mode while the
    new version is unverified (`adapters/cli/` + `registry/accounts.py`).
  - ACP / structured JSON / headless output over terminal parsing whenever the CLI supports it
    (`acp/`, T3 `provider-acp` port).
- **Owner phase:** 3.

### A3. Deliberation tax
- **Issue:** multi-seat Discussion Table + Chair synthesis + rebuttal rounds + triage notes +
  post-merge verification adds real latency and quota burn. On 5-minute coding tasks it will feel
  slower than running one CLI directly.
- **Trigger:** everyday low-risk tasks routed through the table.
- **Probable fix:**
  - Explicit fast path: `mode = direct | table`. Small, well-defined, low-risk tasks go straight to
    Implementation Bot + automated tests + single-pass Verifier, bypassing the table entirely.
    Table reserved for architecture changes, multi-file refactors, or `high_risk` tags
    (`tasks/` routing field).
  - Hard time/round budget: round 1 = cheap fast API seats with a 20–30s soft timeout; never put a
    slow browser session on a decision critical path (`discussion/table.py`).
  - Decision cache: link follow-up tasks to existing approved decision IDs so same-phase tweaks
    don't re-trigger deliberation (`store/` approvals reuse).
- **Owner phase:** 6 (table), 5 (tasks routing).

### A4. Cross-agent context loss on rotation
- **Issue:** when Bot A fails and Bot B takes over on a different model/CLI, triage note + truncated
  diff + failure log bounds tokens but loses repo conventions and partial exploration state on
  complex tasks. Rotation shines on well-scoped test-backed tasks, struggles on vague sprawling ones.
- **Trigger:** rotation onto a weaker/different-tier model mid-task; sprawling objectives.
- **Probable fix:**
  - Standardized compact handoff bundle (fixed structure, not a raw dump):
    1. original objective + exact acceptance tests;
    2. repo conventions snippet (`AGENTS.md` / `DESIGN.md`);
    3. Bot A's `git diff --stat` + key hunks (preserved on a branch/artifact);
    4. exact failing test/command output (tail + error lines);
    5. triage note: suspected root cause + what not to repeat
    (`handoff/bundles.py`, Phase 5).
  - Test-backed scoping: require a verification command on every mutating coding task so the
    acceptance gate is deterministic (`pytest`/typecheck/lint), not prose review
    (`execution/verification.py`, Phase 2).
  - Escalate, don't just rotate sideways: on attempt 2+, bias the fallback selector toward a
    **stronger** tier when the failure was a logic/test error (not just `429`), so Bot B doesn't
    repeat the same capability-ceiling mistake (`routing/rank.py`).
- **Owner phase:** 2 (verification), 5 (bundles), 4 (rank bias).

### A5. Solo-builder scope gravity
- **Issue:** the single biggest risk to the concept working in reality. Paperclip-style UI +
  versioned specs + tunnel supervision + Playwright manual-auth + porting T3/Herdr/OmniRoute/Orca is
  a multi-month platform; if the core loop isn't running real daily work within a week or two,
  maintenance fatigue wins before the cool features arrive.
- **Trigger:** feature breadth ahead of daily-driver utility.
- **Probable fix:**
  - Kill-switch: freeze all new architecture docs until the current slice runs on real work.
  - Three hard gates:
    - **Week 1 (daily-driver CLI):** hard verification gate + `429`/`402` cooldown rotation +
      deterministic ranking + two real API accounts executing a real coding task in a worktree.
    - **Week 2 (watchability + one CLI):** minimal FastAPI + SSE watch stream + one real CLI adapter
      (OpenCode) + second-agent verification.
    - **Only after daily use:** Discussion Table UI, AgentSpec form builder, reverse-SSH tunnel
      supervisor, Julia 1.5, Playwright browser seats.
  - Lean stack to protect RAM/build steps: single Python process + SQLite WAL + HTMX/SSE + regex
    redaction (no Presidio until needed).
- **Owner phase:** sequencing rule for all phases (see `phases/`).

---

## B. Repo-state issues (verified against the tree, 2026-12-18)

### B1. The app currently runs nothing
- **Issue:** `execution/`, `registry/`, `routing/`, `adapters/`, `service.py`, `mcp_server/`,
  `agent_server/`, `__main__.py` were deleted in the restructure; only the 21-package skeleton and
  the relocated from-scratch closure (`config/`, `store/`, `privacy/`, `errors.py`, `util.py`) exist.
- **Probable fix:** Phase 2 (core spine) is the first runnable slice; Phase 1 remainder rebuilds the
  CLI entry + `run.sh`.
- **Owner phase:** 1 (entry), 2 (spine).

### B2. Dangling modules
- **Issue:** `discussion/table.py` and `server/dashboard.py` compile but fail to import
  (`adapters`, `service` absent).
- **Probable fix:** resolves as Phase 2/3 ports land; until then they are dead weight in imports.
- **Owner phase:** 2–4.

### B3. No test suite
- **Issue:** the 153-test suite was deleted with the old implementation; nothing proves current
  behavior (only import-smoke of the relocated closure).
- **Probable fix:** parity tests land with each port under `tests/parity/`; regression tests for the
  relocated closure (config schema, store migrations, redaction) first, in Phase 2.
- **Owner phase:** 2 onward.

### B4. Entry points broken
- **Issue:** `run.sh` and the `ai-orchestrator` CLI reference deleted modules.
- **Probable fix:** rewrite `__main__.py` + `run.sh` against the new layout (Phase 1 remainder).
- **Owner phase:** 1.

### B5. `donors/` is untracked and large (~444M)
- **Issue:** a future `git add -A` would commit 444M of third-party source into history;
  alternatively losing the laptop loses all port material.
- **Probable fix:** owner decision: commit vs gitignore + external backup (the box already backs up
  `~/.hermes` weekly; add `donors/` or a tarball to that flow).
- **Owner phase:** housekeeping, now.

### B6. Pending deletions / prunes awaiting approval
- **Issue:** `.donors-cache/orca/` (582M scratch clone) and the cc-switch prune (18M → <1M) are
  blocked on owner approval; stale v1 specs / 2026-12-11 docs / README body also await a purge call.
- **Probable fix:** single owner decision pass; then execute and update `donors/MANIFEST.md` +
  `docs/file_system.md`.
- **Owner phase:** housekeeping, now.

### B7. Missing re-clones for planned ports
- **Issue:** Phase 2/5 need T3 `apps/server/src/persistence`, `packages/provider-acp*`,
  `packages/source-control-*`, `packages/ssh`/`tailscale`, and possibly AionCore — none are in
  `donors/` (`.donors-cache/` was wiped).
- **Probable fix:** re-clone into `.donors-cache/` at the start of the phase that needs them and
  record pins in `donors/MANIFEST.md`.
- **Owner phase:** 2, 5.

### B8. Migrations vs ported mechanics
- **Issue:** relocated `store/migrations/000{1,2,3}.sql` describe the OLD flat implementation's
  schema; the ported store mechanics (Phase 2) may need a new spine migration on top.
- **Probable fix:** re-author the spine migration in Phase 2 against the ported mechanics; keep
  0001–0003 as history until then.
- **Owner phase:** 2.

### B9. Python version drift
- **Issue:** `pyproject.toml` says `requires-python >=3.12`; the working `.venv` is 3.14.9. Not a
  bug, but the test matrix and any donor Python libs (RouteLLM, LiteLLM, presidio, browser-use)
  must be verified on 3.14 before adoption.
- **Probable fix:** verify each library import on 3.14 at adoption time; bump `requires-python` if
  a dependency demands it.
- **Owner phase:** per library adoption.

---

## C. Gate 1 status (answer to the analysis's closing question)

> "Which part of Gate 1 is left unbuilt in `src/ai_orchestrator/` right now?"

**All of it.** Gate 1 = hard verification gate + `429`/`402` cooldown rotation + deterministic
ranking + two real API accounts executing a real coding task in a worktree. Current tree has only
the skeleton plus relocated `config/`, `store/` (schema+migrations), `privacy/redact.py`,
`errors.py`, `util.py`. The closest existing assets are the store schema and config schema; the
four Gate 1 behaviors are exactly Phase 2 (verification, rotation, ranking) plus a Phase 3 slice
(two real accounts in worktrees). Nothing in Gate 1 is built.
