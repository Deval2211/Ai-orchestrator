-- Phase 2: remaining spine tables from the standalone data model.
-- Runtime behavior for tasks/handoffs/usage lands in Phases 5-6; schema first.

CREATE TABLE tasks (
    id             TEXT PRIMARY KEY,
    objective      TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'open',  -- open|in_progress|review|done|blocked
    assignee       TEXT,
    priority       INTEGER NOT NULL DEFAULT 0,
    parent_task_id TEXT REFERENCES tasks(id),
    execution_id   TEXT REFERENCES executions(id),
    links_json     TEXT NOT NULL DEFAULT '{}',
    metadata_json  TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX idx_tasks_status ON tasks(status, priority);
CREATE INDEX idx_tasks_parent ON tasks(parent_task_id);

CREATE TABLE handoffs (
    id               TEXT PRIMARY KEY,
    execution_id     TEXT REFERENCES executions(id),
    from_instance_id TEXT,
    to_instance_id   TEXT,
    bundle_json      TEXT NOT NULL,
    omitted_json     TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL
);

CREATE INDEX idx_handoffs_execution ON handoffs(execution_id);

CREATE TABLE usage (
    id                   TEXT PRIMARY KEY,
    execution_id         TEXT REFERENCES executions(id),
    attempt_id           TEXT REFERENCES attempts(id),
    provider_instance_id TEXT REFERENCES provider_instances(id),
    model                TEXT,
    prompt_tokens        INTEGER,
    completion_tokens    INTEGER,
    cost_usd             REAL,
    raw_json             TEXT NOT NULL DEFAULT '{}',
    recorded_at          TEXT NOT NULL
);

CREATE INDEX idx_usage_instance ON usage(provider_instance_id, recorded_at);
CREATE INDEX idx_usage_execution ON usage(execution_id);
