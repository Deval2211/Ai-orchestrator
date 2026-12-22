# Phase 0 — Donor import into the app filesystem

**Status:** planned; not executed (awaits owner go-ahead per `AGENTS.md` phase gate)
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md)

## Goal

Place the donor **runtime data and vendored artifacts** the app reads at runtime into the
`src/ai_orchestrator/` filesystem we created — so ports and runtime code never reach into
`donors/`. `donors/` stays read-only reference; only the files listed here land in `src/`.

## Work items

### 0.1 Vendored detection rules (vendor-data tier)

- [ ] Copy `donors/herdr/src/detect/manifests/*.toml` (22 manifests) →
      `src/ai_orchestrator/watch/detection/rules/`.
- [ ] Copy `donors/herdr/distribution/agent-detection/*.toml` →
      `src/ai_orchestrator/watch/detection/` as reference data.
- [ ] Add herdr Apache-2.0 attribution notice beside the copied data (license duty, donor map §1).

### 0.2 Catalog + pricing data

- [ ] Copy `donors/omniroute/docs/reference/FREE_TIERS.md` →
      `src/ai_orchestrator/catalog/data/FREE_TIERS.md` (dated observation reference; entries are
      observations, not constants).
- [ ] Copy `donors/litellm/model_prices_and_context_window.json` →
      `src/ai_orchestrator/usage/data/model_prices.json` (pricing dataset for cost accounting).
- [ ] Keep source attribution + license notes beside both.

### 0.3 Contract references (no code)

- [ ] Do **not** copy T3/Orca TypeScript into `src/`. Contracts are ported with parity tests in
      Phases 2–3; `donors/` remains the only place TS/Rust source lives.

## Acceptance

- Vendored files exist under `src/ai_orchestrator/{watch,detection,usage/data,catalog/data}/` with
  attribution notices.
- Nothing in `src/` imports from `donors/` (grep-verified).
- `donors/MANIFEST.md` + `docs/file_system.md` updated to list the vendored paths.
- Import smoke: `uv run python -c "import ai_orchestrator"` still passes.
