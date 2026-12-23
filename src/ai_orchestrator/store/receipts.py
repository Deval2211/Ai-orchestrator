"""Idempotency receipts.

Mechanics ported from T3 Code `apps/server/src/persistence/OrchestrationCommandReceipts.ts`
(MIT, pin a6d2bed): `insertIfAbsent` returns False when a command id already exists;
`upsert` replaces the row. Request hashes are added here so a reused key with
different input is a conflict rather than a silent duplicate.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..errors import ConflictError
from ..util import dumps, loads, utc_now


class ReceiptStore:
    def __init__(self, db) -> None:
        self.db = db

    @staticmethod
    def _view(row) -> dict[str, Any]:
        return {
            "idempotency_key": row["idempotency_key"],
            "operation": row["operation"],
            "request_hash": row["request_hash"],
            "response": loads(row["response_json"], {}),
            "created_at": row["created_at"],
        }

    def get(
        self,
        operation: str,
        idempotency_key: str,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> dict[str, Any] | None:
        if conn is not None:
            row = conn.execute(
                "SELECT * FROM receipts WHERE idempotency_key = ? AND operation = ?",
                (idempotency_key, operation),
            ).fetchone()
        else:
            with self.db.reader() as tx:
                row = tx.execute(
                    "SELECT * FROM receipts WHERE idempotency_key = ? AND operation = ?",
                    (idempotency_key, operation),
                ).fetchone()
        return self._view(row) if row else None

    def insert_if_absent(
        self,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        response: dict[str, Any],
        *,
        conn: sqlite3.Connection | None = None,
    ) -> bool:
        params = (idempotency_key, operation, request_hash, dumps(response), utc_now())
        sql = (
            "INSERT OR IGNORE INTO receipts "
            "(idempotency_key, operation, request_hash, response_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)"
        )
        if conn is not None:
            return conn.execute(sql, params).rowcount == 1
        with self.db.transaction() as tx:
            return tx.execute(sql, params).rowcount == 1

    def upsert(
        self,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        response: dict[str, Any],
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        params = (idempotency_key, operation, request_hash, dumps(response), utc_now())
        sql = (
            "INSERT INTO receipts "
            "(idempotency_key, operation, request_hash, response_json, created_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(idempotency_key, operation) DO UPDATE SET "
            "request_hash = excluded.request_hash, "
            "response_json = excluded.response_json, "
            "created_at = excluded.created_at"
        )
        if conn is not None:
            conn.execute(sql, params)
            return
        with self.db.transaction() as tx:
            tx.execute(sql, params)

    def resolve(
        self,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> dict[str, Any] | None:
        """Return the stored receipt, or raise ConflictError on a hash mismatch."""
        existing = self.get(operation, idempotency_key, conn=conn)
        if existing is None:
            return None
        if existing["request_hash"] != request_hash:
            raise ConflictError(
                f"idempotency key was already used with different {operation} input",
                detail={
                    "operation": operation,
                    "idempotency_key": idempotency_key,
                },
            )
        return existing
