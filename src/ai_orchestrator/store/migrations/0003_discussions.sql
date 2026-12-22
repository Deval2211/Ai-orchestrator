-- v2 Step 4: discussion table persisted records (one parallel round + chair).

CREATE TABLE discussions (
    id                  TEXT PRIMARY KEY,
    topic               TEXT NOT NULL,
    phase               TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',  -- pending|running|completed|failed
    chair_agent_spec_id TEXT REFERENCES agent_specs(id),
    proposal_json       TEXT,
    error_json          TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE discussion_seats (
    id                   TEXT PRIMARY KEY,
    discussion_id        TEXT NOT NULL REFERENCES discussions(id),
    role                 TEXT NOT NULL,
    agent_spec_id        TEXT REFERENCES agent_specs(id),
    provider_instance_id TEXT,
    required             INTEGER NOT NULL DEFAULT 1,
    status               TEXT NOT NULL DEFAULT 'pending',
    response_json        TEXT,
    error_json           TEXT,
    created_at           TEXT NOT NULL
);

CREATE INDEX idx_discussion_seats ON discussion_seats(discussion_id);

CREATE TABLE discussion_messages (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    discussion_id  TEXT NOT NULL REFERENCES discussions(id),
    seat_id        TEXT REFERENCES discussion_seats(id),
    role           TEXT NOT NULL,                -- seat | chair
    content        TEXT NOT NULL,
    evidence_json  TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL
);

CREATE INDEX idx_discussion_messages ON discussion_messages(discussion_id, id);
