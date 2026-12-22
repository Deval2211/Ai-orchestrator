Ai-orchestrator/                        # standalone app — Hermes is a client only (MCP/agent API)
├── run.sh  pyproject.toml  README.md  AGENTS.md  DESIGN.md
├── .gitignore                          # .donors-cache/, runtime artifacts
├── donors/                             # verbatim port material + MANIFEST.md (unchanged)
├── specs/  docs/  phases/  examples/   # design, status, config examples
│
├── src/ai_orchestrator/
│   ├── __main__.py                     # CLI entry                      (#14 glue)
│   ├── service.py                      # facade                         (#14 glue)
│   │
│   ├── config/                         # config + secret refs + validation   (#1)
│   │   ├── schema.py                   #   TOML schema, save-validation
│   │   └── secrets.py                  #   secret refs / key vault
│   ├── store/                          # SQLite spine                         (#2)
│   │   ├── db.py                       #   conn, WAL, migration runner
│   │   ├── migrations/*.sql
│   │   ├── events.py                   #   resumable event store (since_seq)
│   │   ├── receipts.py                 #   idempotency receipts
│   │   └── spine.py                    #   slots, lineage, approvals, agent specs
│   ├── registry/                       # accounts / health / cooldown          (#3)
│   │   ├── accounts.py  health.py  cooldown.py
│   ├── catalog/                        # free-tier catalog + quota observations
│   │   ├── free_tiers.py  sync.py
│   ├── routing/                        # router                               (#4)
│   │   ├── filters.py                  #   hard filters
│   │   ├── rank.py                     #   smallest-capable deterministic
│   │   ├── cost_policy.py              #   RouteLLM calibration
│   │   └── mcq.py                      #   ranker hook (deterministic for now)
│   ├── execution/                      # engine                               (#5)
│   │   ├── engine.py                   #   attempts + ranked rotation
│   │   ├── outbox.py                   #   effect outbox (T3 pattern)
│   │   ├── verification.py             #   gate — FROM SCRATCH (#5b)
│   │   └── recovery.py                 #   recovery classes (T3)
│   ├── events/                         # normalized event contracts (T3 port)
│   │   ├── models.py  schemas.py
│   ├── adapters/
│   │   ├── base.py
│   │   ├── openai_compatible.py        #   OmniRoute open-sse semantics    (#6)
│   │   ├── cli/opencode.py  kiro.py  pi.py   # T3 provider-* port          (#7)
│   │   └── browser.py                  #   browser-use                     (#8)
│   ├── watch/                          # subagent watch + state detection (herdr port)
│   │   ├── registry.py  state.py
│   │   └── detection/rules/*.toml      #   vendored herdr manifests + LICENSE
│   ├── usage/                          # token/cost accounting
│   │   └── accounting.py
│   ├── privacy/                        # redaction                            (#9)
│   │   └── redact.py                   #   presidio wrapper
│   ├── eval/                           # router eval harness
│   │   ├── router_eval.py  fixtures/
│   ├── handoff/                        # context bundles + provider switch   (#20)
│   │   ├── bundles.py  switch.py
│   ├── tasks/                          # standalone task/review lane         (#16)
│   │   ├── lane.py  review.py
│   ├── discussion/                     # multi-agent seats                   (#13)
│   │   └── table.py
│   ├── credentials/                    # pools / multi-account auth          (#17)
│   │   ├── pools.py  vault.py
│   ├── acp/                            # ACP client                           (#18)
│   │   └── client.py
│   ├── workspaces/                     # worktree lifecycle                   (#19)
│   │   └── worktrees.py
│   ├── transport/                      # remote / ws transport                (#21)
│   │   ├── remote.py  ws.py
│   ├── server/
│   │   ├── dashboard.py                # operator UI + SSE — FROM SCRATCH  (#11)
│   │   ├── agent_api.py                # bearer /v1                          (#12)
│   │   └── templates/
│   └── mcp_server/                     # MCP surface                          (#10)
│       └── server.py
│
└── tests/
    ├── parity/                         # donor parity tests (schema, rotation, events)
    └── test_*.py
