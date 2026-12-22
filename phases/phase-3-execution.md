# Phase 3 — Adapters (direct API, coding CLIs, browser scaffold)

**Status:** planned; not started
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md) §3

## Goal

Real resources behind the core spine: one direct-API provider, structured coding-CLI adapters with
a CLI-compatibility layer, and an honest browser scaffold backed by browser-use.

## Work items

### 3.1 Direct API adapter

- [ ] Port OmniRoute `open-sse/handlers/` + `executors/` OpenAI-compatible semantics
      (models, chat completions, error classes) to `adapters/openai_compatible`.
- [ ] Secret refs only; redaction at the adapter boundary; bounded raw-frame retention.

### 3.2 Coding-CLI adapters (first wave: OpenCode)

- [ ] Port T3 `packages/provider-opencode` open/start/stream/interrupt/resume/close with
      truthful capabilities; capture native session/thread/turn refs + changed-file artifacts.
- [ ] Port Orca CLI-compat layer (`src/shared/agent-launch`, `src/cli`) as the launch/detection
      layer beneath adapters: agent catalog, launch args, session discovery, terminal bridge.
- [ ] Recorded-transcript replay tests for normal regression; live smoke gated on installed CLI.
- [ ] Kiro/Pi adapters only after OpenCode proves the pattern (T3 `provider-kiro`/`provider-pi`).

### 3.3 Account & process isolation

- [ ] Per-instance HOME/XDG/env isolation; remove undeclared ambient credentials.
- [ ] Two-real-account proof that instances cannot observe each other before multi-account use.
- [ ] Terminate only owned process groups.

### 3.4 Browser scaffold

- [ ] Wrap browser-use (`browser_use/`) with dedicated profiles, manual-auth pause,
      observed auth state; never CAPTCHA-solve or export cookies.

## Acceptance

- Two-account isolation proof passes with a real CLI.
- Recorded-transcript replay green; live smoke recorded with execution IDs.
- Phase gate: owner review before Phase 4.
