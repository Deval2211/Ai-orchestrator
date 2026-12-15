-- v2 Step 3: AgentSpecs, approvals, parent/child executions, slot reservation.

-- ---------------------------------------------------------------------------
-- AgentSpecs are immutable versions with one active head per name.
-- Deletion disables the head but preserves every version for execution lineage.
-- ---------------------------------------------------------------------------

CREATE TABLE agent_specs (
    id                     TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    version                INTEGER NOT NULL,
    role                   TEXT NOT NULL,
    instructions           TEXT NOT NULL DEFAULT '',
    template               TEXT,
    resource_selector_json TEXT NOT NULL DEFAULT '{}',
    tools_json             TEXT NOT NULL DEFAULT '[]',
    permissions_json       TEXT NOT NULL DEFAULT '{}',
    budget_json            TEXT NOT NULL DEFAULT '{}',
    privacy_class          TEXT NOT NULL DEFAULT 'public',
    created_at             TEXT NOT NULL,
    UNIQUE(name, version)
);

CREATE INDEX idx_agent_specs_name ON agent_specs(name, version);

CREATE TABLE agent_spec_heads (
    name            TEXT PRIMARY KEY,
    agent_spec_id   TEXT NOT NULL REFERENCES agent_specs(id),
    enabled         INTEGER NOT NULL DEFAULT 1,
    updated_at      TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Approvals: one idempotent record per scope decision, actionable by any client.
-- ---------------------------------------------------------------------------

CREATE TABLE approvals (
    id              TEXT PRIMARY KEY,
    scope_type      TEXT NOT NULL,              -- plan | part | phase | execution
    scope_id        TEXT NOT NULL,
    actor           TEXT NOT NULL,
    decision        TEXT NOT NULL,              -- approved | rejected
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash    TEXT NOT NULL,
    reasons_json    TEXT NOT NULL DEFAULT '[]',
    evidence_json   TEXT NOT NULL DEFAULT '{}',
    expires_at      TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX idx_approvals_scope ON approvals(scope_type, scope_id);

-- ---------------------------------------------------------------------------
-- Execution lineage and the AgentSpec version actually used.
-- ---------------------------------------------------------------------------

ALTER TABLE plans ADD COLUMN agent_spec_id TEXT REFERENCES agent_specs(id);

ALTER TABLE executions ADD COLUMN agent_spec_id TEXT REFERENCES agent_specs(id);
ALTER TABLE executions ADD COLUMN parent_execution_id TEXT REFERENCES executions(id);
ALTER TABLE executions ADD COLUMN root_execution_id TEXT;

CREATE INDEX idx_executions_parent ON executions(parent_execution_id);
CREATE INDEX idx_executions_root ON executions(root_execution_id);

-- ---------------------------------------------------------------------------
-- Slot reservations enforce per-instance concurrency without sleeping workers.
-- ---------------------------------------------------------------------------

CREATE TABLE execution_slots (
    execution_id         TEXT PRIMARY KEY REFERENCES executions(id),
    provider_instance_id TEXT NOT NULL REFERENCES provider_instances(id),
    acquired_at          TEXT NOT NULL,
    released_at          TEXT
);

CREATE INDEX idx_execution_slots_active
    ON execution_slots(provider_instance_id, released_at);
