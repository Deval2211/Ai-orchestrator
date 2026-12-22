# Phase 1 — Foundation (skeleton, relocation, donors)

**Status:** ~complete 2026-12-18 (skeleton + relocation + donor import done; entry-point rebuild pending)
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md)

## Goal

Restructure the repo into the standalone 21-package layout, relocate the from-scratch closure, and
import donor material as read-only port reference. No behavior changes promised beyond imports.

## Work items

- [x] Create the 21-package skeleton under `src/ai_orchestrator/`.
- [x] Relocate from-scratch closure: `config/schema.py`, `store/db.py` + `store/migrations/`,
      `privacy/redact.py`, `errors.py`, `util.py` (compiles; self-contained imports verified).
- [x] Relocate `discussion/table.py`, `server/dashboard.py` (compile; dangle on unported deps).
- [x] Delete donor-covered modules (`router`, `registry`, `execution`, `service`, `adapters`,
      `mcp_server`, `agent_server`, `__main__`, `julia.py`) and `tests/` — git-recoverable.
- [x] Import donors into `donors/` (10 incl. Orca) + `donors/MANIFEST.md`; sanitize per Table B
      (litellm package, omniroute lib/open-sse, llmlingua, aioncore removed).
- [x] Update `docs/research/FEATURE_DONOR_MAP.md` (+Orca §9) and mark v2 architecture superseded.
- [ ] Rebuild CLI entry (`__main__.py`) + `run.sh` against the new layout.
- [ ] Decide git strategy for `donors/` (untracked, ~444M): commit vs keep local.
- [ ] Pending owner approvals: cc-switch prune; delete `.donors-cache/orca/` (582M scratch).

## Acceptance

- `uv run python -c "import ai_orchestrator.{errors,util,privacy.redact,config.schema,store.db}"` passes.
- `donors/MANIFEST.md` matches disk exactly.
- Phase gate: owner agrees to proceed to Phase 2 before any porting code is written.
