-- Initial durable schema: registry, plans, executions, attempts, events,
-- artifacts, verification, outbox and idempotent receipts.

-- ---------------------------------------------------------------------------
-- Registry: declared configuration is separate from observed runtime state.
-- ---------------------------------------------------------------------------

CREATE TABLE resources (
    id                 TEXT PRIMARY KEY,
    type               TEXT NOT NULL,
    adapter            TEXT NOT NULL,
    enabled            INTEGER NOT NULL DEFAULT 1,
    capabilities_json  TEXT NOT NULL DEFAULT '{}',
    privacy_json       TEXT NOT NULL DEFAULT '{}',
    selection_json     TEXT NOT NULL DEFAULT '{}',
    catalog_json       TEXT NOT NULL DEFAULT '{}',
    updated_at         TEXT NOT NULL
);

CREATE TABLE provider_instances (
    id                     TEXT PRIMARY KEY,
    resource_id            TEXT NOT NULL REFERENCES resources(id),
    enabled                INTEGER NOT NULL DEFAULT 1,
    auth_json              TEXT NOT NULL DEFAULT '{}',
    environment_json       TEXT NOT NULL DEFAULT '{}',
    process_json           TEXT NOT NULL DEFAULT '{}',
    privacy_overrides_json TEXT NOT NULL DEFAULT '{}',
    limits_json            TEXT NOT NULL DEFAULT '{}',
    endpoint_json          TEXT NOT NULL DEFAULT '{}',
    updated_at             TEXT NOT NULL
);

CREATE INDEX idx_provider_instances_resource ON provider_instances(resource_id);

CREATE TABLE provider_state (
    provider_instance_id  TEXT PRIMARY KEY REFERENCES provider_instances(id),
    status                TEXT NOT NULL DEFAULT 'registered',
    available             INTEGER,
    cooldown_until        TEXT,
    quota_remaining       INTEGER,
    last_error_class      TEXT,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    last_used_at          TEXT,
    last_verified_at      TEXT,
    active_executions     INTEGER NOT NULL DEFAULT 0,
    catalog_version       TEXT
);

CREATE TABLE catalog_snapshots (
    id                    TEXT PRIMARY KEY,
    provider_instance_id  TEXT REFERENCES provider_instances(id),
    version               TEXT NOT NULL,
    fetched_at            TEXT NOT NULL,
    source                TEXT NOT NULL,
    payload_json          TEXT NOT NULL
);

CREATE INDEX idx_catalog_snapshots_instance ON catalog_snapshots(provider_instance_id, fetched_at);

-- ---------------------------------------------------------------------------
-- Plans and executions.
-- ---------------------------------------------------------------------------

CREATE TABLE plans (
    id                           TEXT PRIMARY KEY,
    idempotency_key              TEXT NOT NULL UNIQUE,
    request_hash                 TEXT NOT NULL,
    goal                         TEXT NOT NULL,
    requirements_json            TEXT NOT NULL DEFAULT '{}',
    selected_provider_instance_id TEXT,
    plan_json                    TEXT NOT NULL,
    approval_required            INTEGER NOT NULL DEFAULT 0,
    created_at                   TEXT NOT NULL
);

CREATE TABLE executions (
    id                    TEXT PRIMARY KEY,
    plan_id               TEXT NOT NULL REFERENCES plans(id),
    idempotency_key       TEXT NOT NULL UNIQUE,
    request_hash          TEXT NOT NULL,
    state                 TEXT NOT NULL,
    provider_instance_id  TEXT,
    workspace             TEXT,
    result_json           TEXT,
    error_json            TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE INDEX idx_executions_plan ON executions(plan_id);
CREATE INDEX idx_executions_state ON executions(state);

CREATE TABLE attempts (
    id                 TEXT PRIMARY KEY,
    execution_id       TEXT NOT NULL REFERENCES executions(id),
    attempt_number     INTEGER NOT NULL,
    state              TEXT NOT NULL,
    provider_native_id TEXT,
    started_at         TEXT,
    finished_at        TEXT,
    usage_json         TEXT,
    error_json         TEXT,
    UNIQUE(execution_id, attempt_number)
);

CREATE TABLE events (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id          TEXT NOT NULL REFERENCES executions(id),
    attempt_id            TEXT REFERENCES attempts(id),
    seq                   INTEGER NOT NULL,
    ts                    TEXT NOT NULL,
    provider_instance_id  TEXT,
    type                  TEXT NOT NULL,
    payload_json          TEXT NOT NULL,
    UNIQUE(execution_id, seq)
);

CREATE INDEX idx_events_execution ON events(execution_id, seq);

CREATE TABLE artifacts (
    id            TEXT PRIMARY KEY,
    execution_id  TEXT NOT NULL REFERENCES executions(id),
    kind          TEXT NOT NULL,
    path          TEXT NOT NULL,
    bytes         INTEGER NOT NULL,
    sha256        TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX idx_artifacts_execution ON artifacts(execution_id);

CREATE TABLE verification_results (
    id            TEXT PRIMARY KEY,
    execution_id  TEXT NOT NULL REFERENCES executions(id),
    check_name    TEXT NOT NULL,
    status        TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);

CREATE INDEX idx_verification_execution ON verification_results(execution_id);

-- ---------------------------------------------------------------------------
-- Durable dispatch and idempotent receipts.
-- ---------------------------------------------------------------------------

CREATE TABLE outbox (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id  TEXT NOT NULL UNIQUE REFERENCES executions(id),
    state         TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    available_at  TEXT,
    lease_owner   TEXT,
    lease_until   TEXT,
    last_error    TEXT,
    updated_at    TEXT NOT NULL
);

CREATE INDEX idx_outbox_state ON outbox(state, available_at);

CREATE TABLE receipts (
    idempotency_key TEXT NOT NULL,
    operation       TEXT NOT NULL,
    request_hash    TEXT NOT NULL,
    response_json   TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (idempotency_key, operation)
);
