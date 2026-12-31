-- Phase 4: durable operator flow canvas (nodes, edges and role metadata).

CREATE TABLE canvas_workflows (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT 'Main flow',
    graph_json  TEXT NOT NULL DEFAULT '{"nodes":[],"edges":[]}',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
