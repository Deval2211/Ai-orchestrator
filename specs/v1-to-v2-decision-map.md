# v1 → v2 Decision Map

**Date:** 2026-12-11. **Canonical design:** [`v2-architecture.md`](v2-architecture.md).
v1 documents remain as history and donor rationale; where they conflict with v2, **v2 wins**.

| v1 location | v1 position | v2 position |
|---|---|---|
| `references/decisions.md` D1; `design_draft.md` §4 item 1; `architecture.md` §2 item 1 | Hermes is the primary interface | Hermes is the **entry point on A1**; the application is **self-contained** and independently runnable, with its own queue, watcher, accounts, verification and dashboard (v2 §1–§2) |
| `references/decisions.md` D2 | Custom orchestration engine behind Hermes | Self-contained application with a discussion table + implementation bots; optional Hermes MCP integration (v2 §2) |
| `references/decisions.md` D7; `specs/session-continuity.md` | Unified **Hermes** session continuity | Continuity is owned by the app's execution/attempt/event/artifact lineage; Hermes is one optional viewer/client (v2 §2, §8) |
| `references/decisions.md` D8 | Hermes skills/native workflows are the extension mechanism | AgentSpecs + adapter plugins are the extension mechanism; agent creation is a no-code dashboard action (v2 §3) |
| `references/decisions.md` P3; `architecture.md` §9 Kanban row; `execution-and-adapters.md` §1 | Hermes Kanban owns task queue/review lifecycle | The app owns its async queue, outbox, review/rework and parent/child executions; Kanban is not a dependency (v2 §2, §10) |
| `design_draft.md` §4 item 7; `architecture.md` §7 FreeLLMAPI row; `resource-registry.md` §6.3 | FreeLLMAPI as optional gateway adapter | No gateway is adopted. Direct provider APIs and CLI/browser instances; donor logic is ported, not run as a product (v2 §1 item 6) |
| `system-1-router.md` §4.2–4.3; `design_draft.md` §8.3; `phase-2-intelligence.md` | Julia runs shadow-only until it beats deterministic rules; confidence thresholds gate promotion; low confidence ⇒ conservative fallback | Julia 1.5 supplies **ranked-MCQ scores**; choose best **available** option then next-best. **No confidence-threshold promotion gate.** Deterministic ranking is the fallback when Julia is unavailable/malformed (v2 §4, §6) |
| `system-1-router.md` §7 retry/fallback table | Retry same account on transient failure; fallback on 429/402 | **Ranked rotation to the next untried eligible instance**, bounded globally by `max_attempts=3` (hard ceiling 5); 429 honors `Retry-After` or uses jittered 60s→5m→30m cooldown; 402/quota disables until verified reset (v2 §6) |
| `architecture.md` §2 item 3; `system-1-router.md` §5.2 | Smallest-capable lexicographic ordering | Retained as the deterministic base ranking; later augmented by Julia MCQ scores, cost/quota evidence and per-plane budgets (v2 §6) |
| `architecture.md` §5 deployment shape | One local Python process | **A1 controller + laptop execution agent** over an app-owned reverse SSH tunnel; API-only work executes on A1, CLI/browser on the laptop; single-machine mode remains a dev option (v2 §8) |
| Earlier session rule (not a v1 doc) | All CLI/API execution happens on the laptop | Superseded by v2 4B: API-only execution on A1; CLI/browser on laptop; limit observations are keyed by account + egress plane/IP bucket |
| `execution-and-adapters.md` §5–§7; `design_draft.md` §16 | Durable outbox, normalized events, lineage | Retained; v2 adds resumable SSE (`since_seq`), artifact manifests for diff shipping, and no-remote-filesystem verification (v2 §8) |
| `autonomy-and-safety.md` §4 browser policy; `references/decisions.md` D6 | Browser AI access in a later phase, dedicated profiles/CDP | Retained; engine chosen as **Playwright Python** with persistent per-account profiles and visible manual-auth mode (v2 §7) |
| `autonomy-and-safety.md` §3 trust classes; U5 | Read-only auto-execute, consequential external writes need approval | Retained; approvals are one idempotent record actionable from dashboard and Hermes MCP (v2 §9) |
| `references/decisions.md` P1/P2 | Python 3.12+ / SQLite WAL | Retained (v2 §1, §9) |
| `references/decisions.md` D4/D5; `resource-registry.md` §4 | Multi-account instances and isolation requirements | Retained and strengthened: XDG/HOME overrides are baseline only; two-account proof required before enabling multi-account (v2 §3, §7) |
| `phases/phase-1-foundation.md` | Hermes-integrated read-only vertical slice | Kept as the existing code baseline, but its Hermes-host acceptance boxes remain open; v2 Step 2 fixes verification gating and adds rotation before any UI work (v2 §10) |

## Files marked superseded

`specs/design_draft.md`, `specs/architecture.md`, `specs/system-1-router.md`,
`specs/resource-registry.md`, `specs/execution-and-adapters.md`, `specs/autonomy-and-safety.md`,
`specs/session-continuity.md`, `specs/resource-catalog.md`, and the Hermes-centric rows of
`references/decisions.md` / `references/open-questions.md` carry a banner pointing here.
