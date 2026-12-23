# AI Orchestrator — Implementation Report (review)

Date: 2026-12-23 (IST)
Branch: `incomespare` (working tree dirty; this pass adds implementation + tests)
Tests: `58 passed` (`.venv/bin/python -m pytest -q`)

## Scope / method
- Verified the codebase against `docs/V2_BUILD_CONTRACT.md` and `phases/phase-0..6`.
- Used 2 background subagents for leaf work:
  - `sa-0-a9d83817`: Phase 3 adapter modules + tests.
  - `sa-1-c2a86b83`: Phase 5/6 leaf modules + tests.
- Main agent wired surfaces/config/CLI/service compatibility, rebuilt the dashboard UI, and fixed regressions.
- Dashboard verified in headless Chromium at 1440px and 390px on all main pages: no horizontal page overflow and no console errors.

## Path check against phases

| Phase | Status | Notes |
|---|---|---|
| 0 — Donor import | Reference only | `donors/` stays untracked/read-only, not a runtime dependency. |
| 1 — Foundation | Done | Config schema/TOML loader, SQLite store + migrations 0001-0004, redaction, errors/util. |
| 2 — Core spine | Done | Registry + cooldown policy, deterministic router, durable execution engine, verification gate, outbox, fake adapter end-to-end. |
| 3 — Execution adapters | Minimal real/scaffold | OpenAI-compatible + CLI subprocess adapters are real; browser adapter is an honest scaffold. |
| 4 — Surfaces | Minimal runnable | MCP stdio server, bearer agent API, CLI, `run.sh`, and rebuilt dashboard UI. |
| 5 — Standalone capabilities | Slices done | tasks store, credentials env overlay, workspace safety guards, handoff bundles, local transport, watch manifest loader. |
| 6 — Intelligence/eval | Slices done | catalog loader (vendored metadata), usage ledger; routing stays deterministic, no fake benchmark claims. |

## What is done (verified)

### Phase 1-2 baseline
- SQLite store + migrations 0001-0004, config schema/TOML loader, redaction, errors/util.
- Registry + cooldown policy (60/300/1800 + jitter, Retry-After precedence, 402/quota disables).
- Deterministic router (smallest-capable, confidentiality/domain filters).
- Execution engine: durable intent, idempotency, ranked rotation, attempt bounds (3 / ceiling 5), verification gate, outbox, bounded/redacted artifacts/events.
- Fake adapter end-to-end path.

### Phase 3 (minimal real/scaffold adapters)
- `adapters/openai_compatible.py`: OpenAI-compatible chat completions via httpx; secret-ref/env auth; maps 401/403 auth, 402 quota, 429 rate-limit (retry_after), others provider_error; bounded/redacted output; lightweight `/models` health probe.
- `adapters/cli.py`: subprocess CLI scaffold; command from endpoint config; bounded stdout/stderr capture; owned process-group termination on timeout; nonzero exit -> provider_error.
- `adapters/browser.py`: honest scaffold (no real browsing/CAPTCHA/cookie export); manual_auth signal; echo-only invoke mode.
- `adapters/__init__.py`: registers fake/openai/openai_compatible/cli/cli_subprocess/browser.
- Tests: `tests/test_openai_compatible_adapter.py`, `tests/test_cli_browser_adapters.py`.

### Phase 4 (surfaces, minimal but runnable)
- MCP stdio server: `mcp_server/__init__.py` (mcp v2 `MCPServer` API) exposes `plan_task`, `execute_task`, `get_execution`, `list_resources`, `get_events`, `health_check`.
- Bearer agent API: `server/agent_api.py` (`/healthz`, `/v1/resources`, `/v1/plans`, `/v1/executions`, events, cancel) with env token auth (`AI_ORCHESTRATOR_AGENT_TOKEN`).
- Dashboard: rebuilt `server/dashboard.py` — warm editorial visual system (serif headings, mono labels, accent color, light/dark theme persisted in localStorage), responsive mobile nav/touch targets, command palette (`Ctrl/Cmd+K`), task-run dialog, toast feedback, execution/resource/agent/approval/discussion/settings pages, SSE event stream, bounded tables with horizontal scroll, favicon route, `Cache-Control: no-store` on HTML pages.
- CLI: `ai-orchestrator serve|dashboard|agent|...` wired in `__main__.py`; `run.sh` supports `init/setup/cli/dashboard/agent/serve/test`.
- Config: added `config_to_toml`/save helpers + adapter aliases (`openai`, `cli`) for compat.
- Tests: `tests/test_surfaces_service.py`, `tests/test_cli.py`, `tests/test_config.py`.

### Phase 5 (standalone capability slices)
- `tasks/store.py`: durable task records + idempotent review transitions (todo/in_progress/review/changes_requested/done/cancelled).
- `credentials/env.py`: per-instance env overlay + strips undeclared ambient credential-like keys.
- `workspaces/safety.py`: refuses unsafe worktree removal markers (dirty/lock/submodule markers) via read-only checks.
- `handoff/bundle.py`: redacted context bundle with lineage/result/verification/omitted-context.
- `transport/local.py`: local subprocess transport.
- `watch/loader.py`: loads vendored detection manifests (`watch/detection/*.toml`).

### Phase 6 (intelligence/eval slices)
- `catalog/loader.py`: loads vendored `FREE_TIERS.md` + `model_prices.json` with observed_at/source metadata (no guessing).
- `usage/ledger.py`: records usage rows and totals by instance (unknown stays absent/None).
- `eval/` left minimal (no fake benchmark claims); routing remains deterministic default.

## Smoke verified this pass
- `.venv/bin/python -m pytest -q` => **58 passed**.
- `.venv/bin/python -m compileall -q src` => clean.
- Fresh temp config: plan+execute(fake) succeeded; MCP server, agent API app, dashboard app import/build OK.
- Headless Chromium UI pass: desktop 1440px + mobile 390px across `/`, `/settings`, `/executions`, `/resources`, `/agents`, `/approvals`, `/discussions`; no page-level horizontal overflow, no console errors.
- `ruff` and `mypy` are not installed in `.venv`; lint/type checks could not be run.

## Decisions needed from you
1. **Live provider/auth smoke** — make sure `AI_ORCHESTRATOR_AGENT_TOKEN`, one OpenAI-compatible endpoint key, and one CLI binary are configured in `.venv`/env; then decide whether to promote CLI adapter command templates or add provider-specific presets. No real key/CLI smoke was possible here.
2. **Browser adapter scope** — keep it as an honest manual-auth/echo scaffold, or invest in a real headless browser adapter (requires cookie/session handling, CAPTCHA policy, security review). Recommend keeping scaffold until a concrete provider needs it.
3. **Donor-parity scope** — decide which donor slices to port next (OpenCode/Kiro/Pi/ACP/workspace/transport/watch); current code covers Phase 5 slices rather than full donor ports. Recommend porting only slices needed by the next live workflow.
4. **Deployment boundary** — agent API is bearer-token/local only; dashboard has no end-user login. Decide whether it stays loopback-only/local-operator tool, or needs TLS/reverse-proxy auth before any shared exposure. Recommend loopback-only until auth is decided.
5. **Data model** — no new migrations were added beyond 0004; `discussion/table.py` still contains legacy assumptions. Decide whether discussion/watch need dedicated tables or can stay JSON/event-backed for now.
6. **Donors directory** — `donors/` (~444M) stays untracked/read-only vs archived/vendored elsewhere; `.donors-cache/` untouched. Recommend keeping untracked and documenting the read-only contract.

## Files to review first
- `src/ai_orchestrator/service.py` (facade/compat)
- `src/ai_orchestrator/adapters/openai_compatible.py`, `cli.py`, `browser.py`, `__init__.py`
- `src/ai_orchestrator/mcp_server/__init__.py`
- `src/ai_orchestrator/server/agent_api.py`, `server/dashboard.py`
- `src/ai_orchestrator/tasks/store.py`, `usage/ledger.py`, `catalog/loader.py`, `watch/loader.py`, `handoff/bundle.py`, `workspaces/safety.py`, `credentials/env.py`
- `src/ai_orchestrator/__main__.py`, `run.sh`, `src/ai_orchestrator/config/schema.py`
- tests: `tests/test_openai_compatible_adapter.py`, `tests/test_cli_browser_adapters.py`, `tests/test_phase5_modules.py`, `tests/test_surfaces_service.py`
