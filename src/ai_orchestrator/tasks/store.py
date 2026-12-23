"""Durable task lane backed by the existing ``tasks`` table."""

from __future__ import annotations

from typing import Any

from ..errors import NotFoundError
from ..util import dumps, loads, new_id, utc_now

STATUSES = frozenset(
    {"todo", "in_progress", "review", "changes_requested", "done", "cancelled"}
)


def _view(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "objective": row["objective"],
        "status": row["status"],
        "assignee": row["assignee"],
        "priority": row["priority"],
        "parent_task_id": row["parent_task_id"],
        "execution_id": row["execution_id"],
        "links": loads(row["links_json"], {}),
        "metadata": loads(row["metadata_json"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class TaskStore:
    _view = staticmethod(_view)

    def __init__(self, db) -> None:
        self.db = db

    def create(
        self,
        objective: str,
        *,
        assignee: str | None = None,
        priority: int = 0,
        parent_task_id: str | None = None,
        execution_id: str | None = None,
        links: dict | None = None,
        metadata: dict | None = None,
    ) -> dict[str, Any]:
        if not objective:
            raise ValueError("objective is required")
        task_id = new_id("task")
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO tasks (
                    id, objective, status, assignee, priority, parent_task_id,
                    execution_id, links_json, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    objective,
                    "todo",
                    assignee,
                    priority,
                    parent_task_id,
                    execution_id,
                    dumps(links or {}),
                    dumps(metadata or {}),
                    now,
                    now,
                ),
            )
            return self._view(
                conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            )

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self.db.reader() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._view(row) if row else None

    def list(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status is not None and status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        sql = "SELECT * FROM tasks"
        params: list[Any] = []
        if status is not None:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY created_at, id LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        with self.db.reader() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._view(row) for row in rows]

    def update_status(self, task_id: str, status: str) -> dict[str, Any]:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"task {task_id!r} not found")
            if row["status"] == status:
                return self._view(row)
            conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), task_id),
            )
            return self._view(
                conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            )

    def request_review(self, task_id: str) -> dict[str, Any]:
        return self.update_status(task_id, "review")

    def request_changes(self, task_id: str) -> dict[str, Any]:
        return self.update_status(task_id, "changes_requested")

    def complete(self, task_id: str) -> dict[str, Any]:
        return self.update_status(task_id, "done")
