"""Durable execution coordinator.

Intent is persisted before any provider side effect. Repeated idempotency
keys return the stored execution instead of dispatching again.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapters import AdapterFactory, build_adapter
from .adapters.base import AdapterRequest
from .config import OrchestratorConfig
from .db import Database
from .errors import (
    AdapterError,
    ApprovalRequiredError,
    ConflictError,
    NotFoundError,
    OrchestratorError,
    SecretResolutionError,
)
from .redaction import bound_text, find_secret_patterns, redact
from .registry import Registry
from .router import Requirements, Router
from .util import dumps, loads, new_id, request_hash, sha256_text, utc_now

TERMINAL_STATES = {"succeeded", "failed", "cancelled", "needs_review"}

#: v2 §6 attempt bounds; the plan may lower the count but never exceed the ceiling.
DEFAULT_MAX_ATTEMPTS = 3
HARD_CEILING = 5


class Executor:
    def __init__(
        self,
        db: Database,
        registry: Registry,
        config: OrchestratorConfig,
        adapter_factory: AdapterFactory | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self.config = config
        self.adapter_factory = adapter_factory
        self.router = Router(registry, config)

    # -- public operations -----------------------------------------------------

    def execute(
        self,
        plan_id: str,
        idempotency_key: str,
        approval_evidence: dict | None = None,
        parent_execution_id: str | None = None,
    ) -> dict[str, Any]:
        plan = self._load_plan(plan_id)
        digest = request_hash(
            {
                "plan_id": plan_id,
                "approval": approval_evidence or {},
                "parent_execution_id": parent_execution_id,
            }
        )

        existing_id: str | None = None
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise ConflictError(
                        "idempotency key was already used with different execution input",
                        detail={"execution_id": existing["id"]},
                    )
                existing_id = existing["id"]
            else:
                if plan["approval_required"] and not approval_evidence:
                    raise ApprovalRequiredError(
                        "plan requires explicit approval evidence before execution",
                        detail={"plan_id": plan_id, "reasons": plan["approval_reasons"]},
                    )
                self._verify_approval_evidence(plan_id, approval_evidence)
                execution_id = self._create_intent(
                    conn, plan, idempotency_key, digest, parent_execution_id
                )

        if existing_id is not None:
            return self.get_execution(existing_id)

        self._dispatch(execution_id, plan)
        return self.get_execution(execution_id)

    def get_execution(self, execution_id: str, *, event_limit: int = 200) -> dict[str, Any]:
        with self.db.reader() as conn:
            execution = conn.execute(
                "SELECT * FROM executions WHERE id = ?", (execution_id,)
            ).fetchone()
            if execution is None:
                raise NotFoundError(f"execution {execution_id!r} not found")
            plan_row = conn.execute(
                "SELECT * FROM plans WHERE id = ?", (execution["plan_id"],)
            ).fetchone()
            attempts = conn.execute(
                "SELECT * FROM attempts WHERE execution_id = ? ORDER BY attempt_number",
                (execution_id,),
            ).fetchall()
            events = conn.execute(
                "SELECT * FROM events WHERE execution_id = ? ORDER BY seq LIMIT ?",
                (execution_id, event_limit),
            ).fetchall()
            artifacts = conn.execute(
                "SELECT * FROM artifacts WHERE execution_id = ? ORDER BY created_at",
                (execution_id,),
            ).fetchall()
            verification = conn.execute(
                "SELECT * FROM verification_results WHERE execution_id = ? ORDER BY created_at",
                (execution_id,),
            ).fetchall()
            outbox = conn.execute(
                "SELECT * FROM outbox WHERE execution_id = ?", (execution_id,)
            ).fetchone()

        result = loads(execution["result_json"], None)
        return {
            "execution": {
                "id": execution["id"],
                "plan_id": execution["plan_id"],
                "idempotency_key": execution["idempotency_key"],
                "state": execution["state"],
                "provider_instance_id": execution["provider_instance_id"],
                "workspace": execution["workspace"],
                "agent_spec_id": execution["agent_spec_id"],
                "parent_execution_id": execution["parent_execution_id"],
                "root_execution_id": execution["root_execution_id"],
                "result": redact(result) if result is not None else None,
                "error": loads(execution["error_json"], None),
                "created_at": execution["created_at"],
                "updated_at": execution["updated_at"],
            },
            "plan": self._plan_view(plan_row),
            "attempts": [
                {
                    "id": row["id"],
                    "attempt_number": row["attempt_number"],
                    "state": row["state"],
                    "provider_native_id": row["provider_native_id"],
                    "started_at": row["started_at"],
                    "finished_at": row["finished_at"],
                    "usage": loads(row["usage_json"], None),
                    "error": loads(row["error_json"], None),
                }
                for row in attempts
            ],
            "events": [
                {
                    "seq": row["seq"],
                    "ts": row["ts"],
                    "type": row["type"],
                    "provider_instance_id": row["provider_instance_id"],
                    "payload": loads(row["payload_json"], {}),
                }
                for row in events
            ],
            "artifacts": [
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "path": row["path"],
                    "bytes": row["bytes"],
                    "sha256": row["sha256"],
                    "created_at": row["created_at"],
                }
                for row in artifacts
            ],
            "verification": [
                {
                    "check": row["check_name"],
                    "status": row["status"],
                    "evidence": loads(row["evidence_json"], {}),
                    "created_at": row["created_at"],
                }
                for row in verification
            ],
            "outbox": (
                {
                    "state": outbox["state"],
                    "attempts": outbox["attempts"],
                    "last_error": outbox["last_error"],
                    "updated_at": outbox["updated_at"],
                }
                if outbox
                else None
            ),
        }

    def list_executions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.reader() as conn:
            rows = conn.execute(
                "SELECT id, plan_id, state, provider_instance_id, agent_spec_id, "
                "parent_execution_id, root_execution_id, created_at, updated_at "
                "FROM executions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_events(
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
                (execution_id, max(0, since_seq), max(1, min(limit, 1000))),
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

    def get_execution_tree(self, execution_id: str) -> dict[str, Any]:
        root = self.get_execution(execution_id)
        with self.db.reader() as conn:
            rows = conn.execute(
                "SELECT id FROM executions WHERE parent_execution_id = ? ORDER BY created_at",
                (execution_id,),
            ).fetchall()
        return {
            "execution": root["execution"],
            "children": [self.get_execution(row["id"])["execution"] for row in rows],
        }

    def cancel_execution(self, execution_id: str) -> dict[str, Any]:
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT state FROM executions WHERE id = ?", (execution_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"execution {execution_id!r} not found")
        if row["state"] in TERMINAL_STATES:
            return self.get_execution(execution_id)

        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE executions SET state = 'cancelled', updated_at = ? WHERE id = ?",
                (now, execution_id),
            )
            conn.execute(
                "UPDATE attempts SET state = 'cancelled', finished_at = ? "
                "WHERE execution_id = ? AND state IN ('starting', 'running')",
                (now, execution_id),
            )
            conn.execute(
                "UPDATE outbox SET state = 'cancelled', updated_at = ? WHERE execution_id = ?",
                (now, execution_id),
            )
            self._append_event(
                conn,
                execution_id,
                None,
                "execution.cancelled",
                {"state": "cancelled"},
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO receipts
                (idempotency_key, operation, request_hash, response_json, created_at)
                VALUES (?, 'execute', ?, ?, ?)
                """,
                (
                    self._execution_key(conn, execution_id),
                    self._execution_hash(conn, execution_id),
                    dumps({"execution_id": execution_id, "state": "cancelled"}),
                    now,
                ),
            )
        self.registry.release_slot(execution_id)
        return self.get_execution(execution_id)

    # -- intent ----------------------------------------------------------------

    def _load_plan(self, plan_id: str) -> dict[str, Any]:
        with self.db.reader() as conn:
            row = conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"plan {plan_id!r} not found")
        plan = loads(row["plan_json"], {})
        plan["approval_required"] = bool(row["approval_required"])
        plan["approval_reasons"] = plan.get("approval_reasons") or []
        if row["agent_spec_id"]:
            plan["agent_spec_id"] = row["agent_spec_id"]
        return plan

    def _verify_approval_evidence(
        self, plan_id: str, evidence: dict | None
    ) -> None:
        """When evidence references a durable approval, enforce its scope and expiry."""
        if not isinstance(evidence, dict):
            return
        approval_id = evidence.get("approval_id")
        if not approval_id:
            return
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (str(approval_id),)
            ).fetchone()
        if row is None:
            raise ApprovalRequiredError(
                "approval record not found", detail={"approval_id": approval_id}
            )
        if row["scope_type"] != "plan" or row["scope_id"] != plan_id:
            raise ApprovalRequiredError(
                "approval does not cover this plan",
                detail={"approval_id": approval_id, "scope_type": row["scope_type"]},
            )
        if row["decision"] != "approved":
            raise ApprovalRequiredError(
                "approval was not granted", detail={"approval_id": approval_id}
            )
        expires_at = row["expires_at"]
        if expires_at:
            try:
                until = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ApprovalRequiredError(
                    "approval has an invalid expiry", detail={"approval_id": approval_id}
                ) from exc
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            if until <= datetime.now(timezone.utc):
                raise ApprovalRequiredError(
                    "approval has expired", detail={"approval_id": approval_id}
                )

    def _create_intent(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        idempotency_key: str,
        digest: str,
        parent_execution_id: str | None = None,
    ) -> str:
        execution_id = new_id("exec")
        now = utc_now()
        chosen = plan.get("chosen") or {}
        instance_id = chosen.get("provider_instance_id")
        agent_spec_id = plan.get("agent_spec_id")
        root_execution_id = execution_id
        if parent_execution_id:
            parent = conn.execute(
                "SELECT COALESCE(root_execution_id, id) AS root FROM executions WHERE id = ?",
                (parent_execution_id,),
            ).fetchone()
            if parent is None:
                raise NotFoundError(f"parent execution {parent_execution_id!r} not found")
            root_execution_id = parent["root"]
        try:
            conn.execute(
                """
                INSERT INTO executions (
                    id, plan_id, idempotency_key, request_hash, state,
                    provider_instance_id, workspace, agent_spec_id,
                    parent_execution_id, root_execution_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    plan["id"],
                    idempotency_key,
                    digest,
                    instance_id,
                    (plan.get("requirements") or {}).get("workspace"),
                    agent_spec_id,
                    parent_execution_id,
                    root_execution_id,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                "idempotency key was already used concurrently",
                detail={"idempotency_key": idempotency_key},
            ) from exc
        conn.execute(
            "INSERT INTO outbox (execution_id, state, attempts, available_at, updated_at) "
            "VALUES (?, 'running', 0, ?, ?)",
            (execution_id, now, now),
        )
        self._append_event(conn, execution_id, None, "execution.started", {
            "plan_id": plan["id"],
            "selected_provider_instance_id": instance_id,
        }, provider_instance_id=instance_id)
        return execution_id

    # -- dispatch --------------------------------------------------------------

    def _dispatch(self, execution_id: str, plan: dict[str, Any]) -> None:
        goal = (
            plan.get("goal")
            or plan.get("request", {}).get("goal")
            or "Run the requested task."
        )
        requirements = Requirements.from_dict(plan.get("requirements"), goal)
        limits = plan.get("limits") or {}
        hard_ceiling = int(limits.get("hard_ceiling", HARD_CEILING))
        max_attempts = max(
            1, min(int(limits.get("max_attempts", DEFAULT_MAX_ATTEMPTS)), hard_ceiling)
        )

        attempted: set[str] = set()
        last_error: OrchestratorError | None = None
        last_instance: str | None = None
        last_attempt: str | None = None

        self.registry.reclaim_slots()

        for number in range(1, max_attempts + 1):
            # Re-read live observed state each round: a failed account may now be in
            # cooldown or disabled, so the next-best eligible instance is chosen.
            candidates = self.router.ranked_instances(requirements)
            candidate = next(
                (item for item in candidates if item["instance"]["id"] not in attempted),
                None,
            )
            if candidate is None:
                break

            instance_id = candidate["instance"]["id"]
            attempted.add(instance_id)
            if not self.registry.reserve_slot(execution_id, instance_id):
                self._append_event(
                    None,
                    execution_id,
                    None,
                    "attempt.skipped",
                    {
                        "provider_instance_id": instance_id,
                        "reason": "concurrency_limit",
                    },
                    provider_instance_id=instance_id,
                )
                continue

            try:
                attempt_id = self._start_attempt(execution_id, number, instance_id)
                last_attempt = attempt_id
                last_instance = instance_id

                try:
                    result = self._run_attempt(
                        execution_id, attempt_id, instance_id, candidate, plan, goal
                    )
                except (AdapterError, SecretResolutionError) as exc:
                    last_error = exc
                    self._record_attempt_failure(execution_id, attempt_id, instance_id, exc)
                    continue
                except Exception as exc:  # noqa: BLE001 - unexpected adapter bug is evidence
                    last_error = OrchestratorError(
                        f"unexpected adapter failure: {exc.__class__.__name__}",
                        detail={"message": str(exc)},
                    )
                    self._record_attempt_failure(
                        execution_id, attempt_id, instance_id, last_error
                    )
                    continue

                self._complete(execution_id, attempt_id, instance_id, result)
                return
            finally:
                self.registry.release_slot(execution_id)

        if last_error is None:
            last_error = OrchestratorError(
                "no eligible provider instance is available",
                detail={"error_class": "no_eligible_resource"},
            )
        self._finalize_failure(
            execution_id,
            last_error,
            attempt_id=last_attempt,
            instance_id=last_instance,
        )

    def _start_attempt(self, execution_id: str, number: int, instance_id: str) -> str:
        attempt_id = new_id("att")
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO attempts (id, execution_id, attempt_number, state, started_at) "
                "VALUES (?, ?, ?, 'running', ?)",
                (attempt_id, execution_id, number, now),
            )
            conn.execute(
                "UPDATE executions SET state = 'running', provider_instance_id = ?, "
                "updated_at = ? WHERE id = ?",
                (instance_id, now, execution_id),
            )
            conn.execute(
                "UPDATE outbox SET state = 'running', attempts = ?, available_at = ?, "
                "updated_at = ? WHERE execution_id = ?",
                (number, now, now, execution_id),
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                "attempt.started",
                {"attempt_number": number, "provider_instance_id": instance_id},
                provider_instance_id=instance_id,
            )
        return attempt_id

    def _run_attempt(
        self,
        execution_id: str,
        attempt_id: str,
        instance_id: str,
        candidate: dict[str, Any],
        plan: dict[str, Any],
        goal: str,
    ):
        chosen = plan.get("chosen") or {}
        model = candidate["instance"].get("endpoint", {}).get("model")
        if not model and chosen.get("provider_instance_id") == instance_id:
            model = chosen.get("model")
        request = AdapterRequest(
            prompt=goal,
            model=model,
            workspace=(plan.get("requirements") or {}).get("workspace"),
            timeout_seconds=self.config.adapter_timeout_seconds,
        )

        def emit(event_type: str, payload: dict[str, Any]) -> None:
            self._append_event(
                None,
                execution_id,
                attempt_id,
                event_type,
                payload,
                provider_instance_id=instance_id,
            )

        adapter = build_adapter(
            candidate["resource"], candidate["instance"], self.adapter_factory
        )
        return adapter.execute(request, emit)

    def _record_attempt_failure(
        self,
        execution_id: str,
        attempt_id: str,
        instance_id: str,
        exc: OrchestratorError,
    ) -> None:
        """Persist one failed attempt and apply the account's observed-state policy."""
        error_class = getattr(exc, "error_class", "internal")
        detail = getattr(exc, "detail", {}) or {}
        status, cooldown_until = self.registry.failure_policy(
            instance_id, error_class, detail
        )
        payload = exc.to_dict() if hasattr(exc, "to_dict") else {"message": str(exc)}
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE attempts SET state = 'failed', finished_at = ?, error_json = ? "
                "WHERE id = ?",
                (now, dumps(payload), attempt_id),
            )
            conn.execute(
                "UPDATE outbox SET last_error = ?, updated_at = ? WHERE execution_id = ?",
                (str(exc), now, execution_id),
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                "attempt.failed",
                {
                    "error_class": error_class,
                    "message": str(exc),
                    "observed_status": status,
                    "cooldown_until": cooldown_until,
                },
                provider_instance_id=instance_id,
            )
        self.registry.record_health(
            instance_id,
            status,
            error_class=error_class,
            cooldown_until=cooldown_until,
        )

    def _complete(self, execution_id: str, attempt_id: str, instance_id: str, result) -> None:
        output = result.output if isinstance(result.output, str) else str(result.output)
        safe_output = redact(output)
        artifact = self._write_artifact(execution_id, "provider_output", safe_output, "txt")
        patterns = find_secret_patterns(output)
        checks = [
            ("output_nonempty", "passed" if output.strip() else "failed", {"characters": len(output)}),
            (
                "no_secret_leak",
                "failed" if patterns else "passed",
                {"patterns": patterns} if patterns else {},
            ),
            (
                "provider_completed",
                "passed" if result.finish_reason is not None else "failed",
                {"finish_reason": result.finish_reason},
            ),
        ]
        failed_checks = [name for name, status, _ in checks if status != "passed"]
        state = "needs_review" if failed_checks else "succeeded"
        now = utc_now()
        preview, truncated = bound_text(output, min(self.config.max_event_bytes, 4_000))
        result_payload = {
            "output_preview": preview,
            "output_truncated": truncated,
            "artifact_id": artifact["id"],
            "native_request_id": result.native_request_id,
            "finish_reason": result.finish_reason,
            "usage": result.usage,
            "metadata": result.metadata,
        }

        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE executions
                SET state = ?, result_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (state, dumps(redact(result_payload)), now, execution_id),
            )
            conn.execute(
                """
                UPDATE attempts
                SET state = ?, finished_at = ?, usage_json = ?,
                    provider_native_id = ?
                WHERE id = ?
                """,
                (state, now, dumps(result.usage), result.native_request_id, attempt_id),
            )
            for check_name, status, evidence in checks:
                conn.execute(
                    "INSERT INTO verification_results "
                    "(id, execution_id, check_name, status, evidence_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (new_id("ver"), execution_id, check_name, status, dumps(evidence), now),
                )
            conn.execute(
                "UPDATE outbox SET state = ?, lease_owner = NULL, lease_until = NULL, "
                "updated_at = ? WHERE execution_id = ?",
                (state, now, execution_id),
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                "artifact.created",
                {"artifact_id": artifact["id"], "bytes": artifact["bytes"], "kind": "provider_output"},
                provider_instance_id=instance_id,
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                "verification.completed",
                {"checks": [{"check": name, "status": status} for name, status, _ in checks]},
                provider_instance_id=instance_id,
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                f"execution.{'completed' if state == 'succeeded' else 'needs_review'}",
                {"state": state},
                provider_instance_id=instance_id,
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO receipts
                (idempotency_key, operation, request_hash, response_json, created_at)
                VALUES (?, 'execute', ?, ?, ?)
                """,
                (
                    self._execution_key(conn, execution_id),
                    self._execution_hash(conn, execution_id),
                    dumps({"execution_id": execution_id, "state": state}),
                    now,
                ),
            )
        self.registry.record_usage(instance_id, result.usage)
        if state == "succeeded":
            self.registry.record_success(instance_id)

    def _finalize_failure(
        self,
        execution_id: str,
        exc: OrchestratorError,
        *,
        attempt_id: str | None = None,
        instance_id: str | None = None,
        state: str = "failed",
    ) -> None:
        """Close a failed execution without re-applying the per-attempt health policy."""
        error_class = getattr(exc, "error_class", "internal")
        payload = exc.to_dict() if hasattr(exc, "to_dict") else {"message": str(exc)}
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE executions SET state = ?, error_json = ?, updated_at = ? WHERE id = ?",
                (state, dumps(payload), now, execution_id),
            )
            if attempt_id is not None:
                conn.execute(
                    "UPDATE attempts SET state = 'failed', finished_at = ?, error_json = ? "
                    "WHERE id = ?",
                    (now, dumps(payload), attempt_id),
                )
            conn.execute(
                "UPDATE outbox SET state = ?, last_error = ?, updated_at = ? "
                "WHERE execution_id = ?",
                (state, str(exc), now, execution_id),
            )
            self._append_event(
                conn,
                execution_id,
                attempt_id,
                "execution.failed",
                {"error_class": error_class, "message": str(exc)},
                provider_instance_id=instance_id,
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO receipts
                (idempotency_key, operation, request_hash, response_json, created_at)
                VALUES (?, 'execute', ?, ?, ?)
                """,
                (
                    self._execution_key(conn, execution_id),
                    self._execution_hash(conn, execution_id),
                    dumps({"execution_id": execution_id, "state": state, "error_class": error_class}),
                    now,
                ),
            )

    # -- helpers ---------------------------------------------------------------

    def _current_attempt(self, execution_id: str) -> str | None:
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT id FROM attempts WHERE execution_id = ? ORDER BY attempt_number DESC LIMIT 1",
                (execution_id,),
            ).fetchone()
        return row["id"] if row else None

    def _execution_key(self, conn: sqlite3.Connection, execution_id: str) -> str:
        row = conn.execute(
            "SELECT idempotency_key FROM executions WHERE id = ?", (execution_id,)
        ).fetchone()
        return row["idempotency_key"]

    def _execution_hash(self, conn: sqlite3.Connection, execution_id: str) -> str:
        row = conn.execute(
            "SELECT request_hash FROM executions WHERE id = ?", (execution_id,)
        ).fetchone()
        return row["request_hash"]

    def _append_event(
        self,
        conn: sqlite3.Connection | None,
        execution_id: str,
        attempt_id: str | None,
        event_type: str,
        payload: dict[str, Any],
        *,
        provider_instance_id: str | None = None,
    ) -> None:
        if conn is None:
            with self.db.transaction() as tx:
                self._append_event(
                    tx,
                    execution_id,
                    attempt_id,
                    event_type,
                    payload,
                    provider_instance_id=provider_instance_id,
                )
            return
        cleaned, _ = bound_text(dumps(redact(payload)), self.config.max_event_bytes)
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS seq FROM events WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO events (
                execution_id, attempt_id, seq, ts, provider_instance_id, type, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_id,
                attempt_id,
                int(row["seq"]) + 1,
                utc_now(),
                provider_instance_id,
                event_type,
                cleaned,
            ),
        )

    def _write_artifact(
        self, execution_id: str, kind: str, content: str, extension: str
    ) -> dict[str, Any]:
        artifact_id = new_id("art")
        bounded, truncated = bound_text(content, self.config.max_artifact_bytes)
        directory = Path(self.config.artifact_dir) / execution_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{artifact_id}.{extension}"
        data = bounded.encode("utf-8")
        path.write_bytes(data)
        record = {
            "id": artifact_id,
            "kind": kind,
            "path": str(path),
            "bytes": len(data),
            "sha256": sha256_text(bounded),
            "truncated": truncated,
        }
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (id, execution_id, kind, path, bytes, sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    execution_id,
                    kind,
                    str(path),
                    len(data),
                    record["sha256"],
                    utc_now(),
                ),
            )
        return record

    @staticmethod
    def _plan_view(row) -> dict[str, Any] | None:
        if row is None:
            return None
        plan = loads(row["plan_json"], {})
        plan["id"] = row["id"]
        plan["idempotency_key"] = row["idempotency_key"]
        plan["approval_required"] = bool(row["approval_required"])
        return plan
