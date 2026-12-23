"""Resumable execution event store.

Mechanics ported from T3 Code `apps/server/src/persistence/OrchestrationEventStore.ts`
(MIT, pin a6d2bed): strictly increasing per-stream sequence numbers, append/read
with an `afterSequence` cursor, and read-your-writes ordering.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..errors import NotFoundError
from ..privacy.redact import bound_text, redact
from ..util import dumps, loads, utc_now


def append_event(
    conn: sqlite3.Connection,
    execution_id: str,
    event_type: str,
    payload: dict[str, Any],
    *,
    attempt_id: str | None = None,
    provider_instance_id: str | None = None,
    max_event_bytes: int = 65_536,
) -> int:
    """Append one event inside an existing transaction and return its seq."""
    cleaned, _ = bound_text(dumps(redact(payload)), max_event_bytes)
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS seq FROM events WHERE execution_id = ?",
        (execution_id,),
    ).fetchone()
    seq = int(row["seq"]) + 1
    conn.execute(
        """
        INSERT INTO events (
            execution_id, attempt_id, seq, ts, provider_instance_id, type, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            execution_id,
            attempt_id,
            seq,
            utc_now(),
            provider_instance_id,
            event_type,
            cleaned,
        ),
    )
    return seq


class EventStore:
    def __init__(self, db, max_event_bytes: int = 65_536) -> None:
        self.db = db
        self.max_event_bytes = max_event_bytes

    def append(
        self,
        execution_id: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        attempt_id: str | None = None,
        provider_instance_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        if conn is not None:
            return append_event(
                conn,
                execution_id,
                event_type,
                payload,
                attempt_id=attempt_id,
                provider_instance_id=provider_instance_id,
                max_event_bytes=self.max_event_bytes,
            )
        with self.db.transaction() as tx:
            return append_event(
                tx,
                execution_id,
                event_type,
                payload,
                attempt_id=attempt_id,
                provider_instance_id=provider_instance_id,
                max_event_bytes=self.max_event_bytes,
            )

    def read(
        self, execution_id: str, since_seq: int = 0, limit: int = 500
    ) -> list[dict[str, Any]]:
        with self.db.reader() as conn:
            exists = conn.execute(
                "SELECT 1 FROM executions WHERE id = ?", (execution_id,)
            ).fetchone()
            if exists is None:
                raise NotFoundError(f"execution {execution_id!r} not found")
            rows = conn.execute(
                "SELECT id, seq, ts, type, provider_instance_id, payload_json, attempt_id "
                "FROM events WHERE execution_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (execution_id, max(0, int(since_seq)), max(1, min(int(limit), 1000))),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "seq": row["seq"],
                "ts": row["ts"],
                "type": row["type"],
                "attempt_id": row["attempt_id"],
                "provider_instance_id": row["provider_instance_id"],
                "payload": loads(row["payload_json"], {}),
            }
            for row in rows
        ]

    def latest_seq(self, execution_id: str) -> int:
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS seq FROM events WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
        return int(row["seq"])
