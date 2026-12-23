"""Execution outbox state transitions.

The intent row is written before any adapter side effect, following the T3
EffectOutbox pattern: pending -> running -> terminal state, with the attempt
number and last error retained for recovery.
"""

from __future__ import annotations

import sqlite3


def create_intent(conn: sqlite3.Connection, execution_id: str, now: str) -> None:
    conn.execute(
        "INSERT INTO outbox (execution_id, state, attempts, available_at, updated_at) "
        "VALUES (?, 'pending', 0, ?, ?)",
        (execution_id, now, now),
    )


def start_attempt(
    conn: sqlite3.Connection, execution_id: str, attempt_number: int, now: str
) -> None:
    conn.execute(
        "UPDATE outbox SET state = 'running', attempts = ?, available_at = ?, "
        "updated_at = ? WHERE execution_id = ?",
        (attempt_number, now, now, execution_id),
    )


def record_error(
    conn: sqlite3.Connection, execution_id: str, error: str, now: str
) -> None:
    conn.execute(
        "UPDATE outbox SET last_error = ?, updated_at = ? WHERE execution_id = ?",
        (error, now, execution_id),
    )


def finish(
    conn: sqlite3.Connection,
    execution_id: str,
    state: str,
    now: str,
    error: str | None = None,
) -> None:
    conn.execute(
        "UPDATE outbox SET state = ?, lease_owner = NULL, lease_until = NULL, "
        "last_error = COALESCE(?, last_error), updated_at = ? WHERE execution_id = ?",
        (state, error, now, execution_id),
    )


def cancel(conn: sqlite3.Connection, execution_id: str, now: str) -> None:
    conn.execute(
        "UPDATE outbox SET state = 'cancelled', updated_at = ? WHERE execution_id = ?",
        (now, execution_id),
    )
