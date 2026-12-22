# Phase 5 — Standalone capabilities (state, credentials, ACP, workspaces, handoff, transport, watch)

**Status:** planned; not started
**Architecture:** [`../specs/standalone-architecture.md`](../specs/standalone-architecture.md) §3

## Goal

Everything the app needs to run without Hermes: its own task state, credential pools, ACP client,
worktree lifecycle, handoff bundles, transport, and subagent watch.

## Work items

### 5.1 Task/review lane (from scratch)

- [ ] `tasks/`: durable task records with objective, status, assignee, links, review decisions —
      the standalone replacement for the Kanban lane.
- [ ] Idempotent review flow: request-review → request-changes → complete.

### 5.2 Credentials

- [ ] Port OmniRoute key-vault + quota-domain account shapes; cc-switch `ManagedAccount`/
      `AuthBinding` shape (NOT its plaintext storage).
- [ ] Per-instance env isolation wired to `registry/` accounts.

### 5.3 ACP client

- [ ] Re-clone T3 `packages/provider-acp`, `provider-acp-registry`, `effect-acp`; port client.
- [ ] Capability truthfulness: unsupported capability ⇒ reject/fallback, never pretend.

### 5.4 Workspaces + handoff

- [ ] Port T3 `apps/server/src/vcs` worktree safety (locked/dirty/submodule ⇒ refuse unsafe
      removal) + `packages/source-control-*` (re-clone).
- [ ] Port T3 `ContextHandoff*` bundles: schema, privacy revalidation, lineage links,
      omitted-context record.

### 5.5 Transport + watch

- [ ] Port T3 `packages/ssh`/`tailscale` or write from scratch: remote exec/file semantics only
      where the lane needs them.
- [ ] Port herdr-core watch registry (parent-child, wait-recursive, restart-survival);
      vendor herdr detection manifests (22) into `watch/detection/rules/` with LICENSE.

## Acceptance

- Cross-CLI handoff preserves lineage; worktree safety tests pass (locked/dirty/submodule).
- Two agents under one parent produce a correct watch tree; watcher restart doesn't kill children.
- Phase gate: owner review before Phase 6.
