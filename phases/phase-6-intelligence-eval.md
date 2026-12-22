# Phase 6 — Intelligence, evaluation and optional extras

**Status:** planned; not started
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md) §3

## Goal

Make routing evidence-based, account for usage, and add the optional surfaces — only on measured
evidence.

## Work items

### 6.1 Catalog + usage

- [ ] Port OmniRoute free-tier catalog semantics: timestamped observations, retirement,
      quota/reset fields — never a static free-tier mythology.
- [ ] Port usage accounting (OmniRoute quota metrics, cc-switch `usage_*.rs`): per-account and
      per-model totals; unknown stays unknown.

### 6.2 Router evaluation

- [ ] Port OmniRoute `scripts/router-eval` + RouteLLM benchmarks shape: labelled task set,
      choice/outcome/verification report, comparable across router versions.
- [ ] RouteLLM cost/quality threshold calibration; measure before/after manual switches.

### 6.3 Discussion (multi-agent seats)

- [ ] Build on the relocated `discussion/table.py`; AionCore concepts (re-clone) if the port
      path is chosen, else keep the from-scratch table.

### 6.4 Optional (only on demonstrated need)

- [ ] Full browser provider sessions (browser-use manual-auth flows) beyond the Phase 3 scaffold.
- [ ] Token compression (re-add LLMLingua donor) for long-context handoffs.
- [ ] Parallel agents: decompose only independent acceptance criteria; explicit merge review.
- [ ] Julia/decision-model ranker — **excluded by owner 2026-12-18**; revisit only on request.

## Acceptance

- Eval report exists for at least two router configurations with measured outcomes.
- Usage totals reconcile with fixture usage; unknown usage stays `None`.
- No optional feature ships without a measured requirement behind it.
