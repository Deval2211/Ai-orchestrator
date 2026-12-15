# Open Questions

**Status:** U1–U6 closed by user decision on 2026-12-11; E1–E8 remain evidence items
**Canonical design:** [`../specs/v2-architecture.md`](../specs/v2-architecture.md) (v1 `design_draft.md` superseded; see [`../specs/v1-to-v2-decision-map.md`](../specs/v1-to-v2-decision-map.md))

The documentation is complete enough for design review. The decisions below were approved by the user; evidence items must not be claimed as supported before their acceptance signal exists.

## 1. Decisions for the user

All six were closed on 2026-12-11.

| ID | Question | Resolution |
|---|---|---|
| U1 | What is the final project name? | **AI Orchestrator** (kept as the final name) |
| U2 | Which model should run ambiguous System 1 classifications? | Local **Julia 1.5** decision model behind a typed `choice`/`score`/`noul` adapter, exact Julia-1 checkpoint fallback. Confidence threshold and shadow-promotion criteria are deferred until E6 evidence exists |
| U3 | Should FreeLLMAPI be restored as the primary model gateway? | **Deferred.** Keep direct configured resources usable; integrate FreeLLMAPI only later, after health/contract checks |
| U4 | Which coding CLIs belong in the first supported wave after the first vertical slice? | **OpenCode first, then Kiro**; add others through the same adapter/capability contract |
| U5 | Which task classes require mandatory human review? | **Consequential external writes only.** Internal repository mutations are calibrated by risk instead of requiring review |
| U6 | What are the event/artifact retention periods? | Raw provider frames ~7 days, normalized events ~90 days, artifacts kept until unreferenced |

## 2. Evidence to resolve during implementation

These are not reasons to keep redesigning on paper, but they prohibit claiming support before the evidence exists.

| ID | Evidence required | Acceptance signal |
|---|---|---|
| E1 | MCP transport and tool result behavior | Hermes discovers and calls the orchestrator tools; long output does not block continuity |
| E2 | Kanban lane contract | Worker completion/review/block handoffs and workspace correlation work end to end |
| E3 | OpenCode native protocol choice | ACP or HTTP/SDK path passes prompt, streaming, resume and cancellation tests on the installed version |
| E4 | Multi-account isolation | Two real accounts cannot observe each other's credentials, sessions, catalog or billing state |
| E5 | FreeLLMAPI capability access | Supported read path and schema versioning work without writes or secret exposure |
| E6 | Routing accuracy | Versioned task set meets an agreed threshold and handles confidential/failure cases correctly |
| E7 | Recovery semantics | Pre-/post-provider-acceptance crashes produce safe, tested recovery outcomes |
| E8 | Browser eligibility | One dedicated profile completes a sanctioned workflow and pauses correctly on manual verification |

## 3. Deliberately not open for redesign without new evidence

- Hermes remains the primary interface.
- The orchestrator covers heterogeneous resource types, not only LLM APIs.
- Smallest capable resource beats merely cheapest.
- Local model servers and browser resources remain in scope.
- Hermes `state.db` is not a direct write target.
- Python + SQLite + MCP/Kanban is the recommended minimal baseline, subject to design approval.
- T3 supplies patterns, not the initial runtime.

## 4. Review checkpoint

Before implementation, review and approve or amend:

1. [`../specs/design_draft.md`](../specs/design_draft.md)
2. the proposed choices in [`decisions.md`](decisions.md)
3. the phased acceptance criteria in [`../phases/`](../phases/)
4. U1–U6 above — **approved 2026-12-11** (see Section 1).
