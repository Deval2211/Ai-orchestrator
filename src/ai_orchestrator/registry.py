"""Resource registry: declared configuration plus observed runtime state."""

from __future__ import annotations

import zlib
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import OrchestratorConfig, ProviderInstanceConfig, ResourceConfig
from .db import Database
from .redaction import redact
from .util import dumps, loads, new_id, utc_now

HEALTHY_STATUSES = {"registered", "healthy", "degraded"}


def _jitter(instance_id: str, failures: int, max_ratio: float) -> float:
    """Deterministic 0..max_ratio jitter, stable per instance/failure count for testability."""
    if max_ratio <= 0:
        return 0.0
    bucket = zlib.crc32(f"{instance_id}:{failures}".encode("utf-8")) % 1000
    return (bucket / 1000.0) * max_ratio


class Registry:
    def __init__(self, db: Database, config: OrchestratorConfig) -> None:
        self.db = db
        self.config = config

    # -- declared configuration ------------------------------------------------

    def sync_declared(self) -> None:
        """Upsert declarative records and tombstone anything removed.

        Observed state is never deleted by a config change; a removed account
        simply becomes ineligible for new plans.
        """
        now = utc_now()
        declared_resources = {resource.id for resource in self.config.resources}
        declared_instances = {instance.id for instance in self.config.provider_instances}
        with self.db.transaction() as conn:
            for resource in self.config.resources:
                conn.execute(
                    """
                    INSERT INTO resources (
                        id, type, adapter, enabled, capabilities_json, privacy_json,
                        selection_json, catalog_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        type = excluded.type,
                        adapter = excluded.adapter,
                        enabled = excluded.enabled,
                        capabilities_json = excluded.capabilities_json,
                        privacy_json = excluded.privacy_json,
                        selection_json = excluded.selection_json,
                        catalog_json = excluded.catalog_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        resource.id,
                        resource.type,
                        resource.adapter,
                        int(resource.enabled),
                        dumps(resource.capabilities),
                        dumps(resource.privacy),
                        dumps(resource.selection),
                        dumps(resource.catalog),
                        now,
                    ),
                )
            for instance in self.config.provider_instances:
                conn.execute(
                    """
                    INSERT INTO provider_instances (
                        id, resource_id, enabled, auth_json, environment_json,
                        process_json, privacy_overrides_json, limits_json,
                        endpoint_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        resource_id = excluded.resource_id,
                        enabled = excluded.enabled,
                        auth_json = excluded.auth_json,
                        environment_json = excluded.environment_json,
                        process_json = excluded.process_json,
                        privacy_overrides_json = excluded.privacy_overrides_json,
                        limits_json = excluded.limits_json,
                        endpoint_json = excluded.endpoint_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        instance.id,
                        instance.resource_id,
                        int(instance.enabled),
                        dumps(instance.auth),
                        dumps(instance.environment),
                        dumps(instance.process),
                        dumps(instance.privacy_overrides),
                        dumps(instance.limits),
                        dumps(instance.endpoint),
                        now,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO provider_state (provider_instance_id, status) "
                    "VALUES (?, 'registered')",
                    (instance.id,),
                )

            for row in conn.execute("SELECT id, enabled FROM resources").fetchall():
                if row["id"] not in declared_resources and row["enabled"]:
                    conn.execute("UPDATE resources SET enabled = 0 WHERE id = ?", (row["id"],))
            for row in conn.execute("SELECT id, enabled FROM provider_instances").fetchall():
                if row["id"] not in declared_instances and row["enabled"]:
                    conn.execute(
                        "UPDATE provider_instances SET enabled = 0 WHERE id = ?", (row["id"],)
                    )

    # -- reads -----------------------------------------------------------------

    def _resource_rows(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute("SELECT * FROM resources ORDER BY id").fetchall()
        return [self._resource_dict(row) for row in rows]

    @staticmethod
    def _resource_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "type": row["type"],
            "adapter": row["adapter"],
            "enabled": bool(row["enabled"]),
            "capabilities": loads(row["capabilities_json"], {}),
            "privacy": loads(row["privacy_json"], {}),
            "selection": loads(row["selection_json"], {}),
            "catalog": loads(row["catalog_json"], {}),
            "updated_at": row["updated_at"],
        }

    def _instance_view(self, conn, instance_row) -> dict[str, Any]:
        state = conn.execute(
            "SELECT * FROM provider_state WHERE provider_instance_id = ?",
            (instance_row["id"],),
        ).fetchone()
        endpoint = loads(instance_row["endpoint_json"], {})
        auth = loads(instance_row["auth_json"], {})
        return {
            "id": instance_row["id"],
            "resource_id": instance_row["resource_id"],
            "enabled": bool(instance_row["enabled"]),
            "auth": {
                "method": auth.get("method"),
                "secret_ref_count": len(auth.get("secret_refs") or []),
            },
            "environment_keys": sorted((loads(instance_row["environment_json"], {})).keys()),
            "limits": loads(instance_row["limits_json"], {}),
            "endpoint": redact(
                {
                    key: value
                    for key, value in endpoint.items()
                    if key not in {"api_key", "token", "password", "authorization"}
                }
            ),
            "state": {
                "status": state["status"] if state else "registered",
                "available": bool(state["available"]) if state and state["available"] is not None else None,
                "cooldown_until": state["cooldown_until"] if state else None,
                "quota_remaining": state["quota_remaining"] if state else None,
                "last_error_class": state["last_error_class"] if state else None,
                "consecutive_failures": state["consecutive_failures"] if state else 0,
                "active_executions": state["active_executions"] if state else 0,
                "last_used_at": state["last_used_at"] if state else None,
                "last_verified_at": state["last_verified_at"] if state else None,
                "catalog_version": state["catalog_version"] if state else None,
            },
        }

    def list_resources(self) -> list[dict[str, Any]]:
        with self.db.reader() as conn:
            resources = self._resource_rows(conn)
            instance_rows = conn.execute("SELECT * FROM provider_instances ORDER BY id").fetchall()
            by_id = {resource["id"]: resource for resource in resources}
            for row in instance_rows:
                resource = by_id.get(row["resource_id"])
                if resource is None:
                    continue
                resource.setdefault("instances", []).append(self._instance_view(conn, row))
            for resource in resources:
                resource.setdefault("instances", [])
            return resources

    def candidates(self) -> list[dict[str, Any]]:
        """Enabled resources/instances with declared capabilities and observed state."""
        with self.db.reader() as conn:
            rows = conn.execute(
                """
                SELECT r.*, i.id AS instance_id, i.enabled AS instance_enabled,
                       i.auth_json, i.environment_json, i.process_json,
                       i.privacy_overrides_json, i.limits_json, i.endpoint_json,
                       s.status, s.available, s.cooldown_until, s.quota_remaining,
                       s.last_error_class, s.consecutive_failures, s.last_used_at,
                       s.last_verified_at, s.active_executions, s.catalog_version
                FROM resources r
                JOIN provider_instances i ON i.resource_id = r.id
                LEFT JOIN provider_state s ON s.provider_instance_id = i.id
                ORDER BY i.id
                """
            ).fetchall()
        candidates: list[dict[str, Any]] = []
        for row in rows:
            resource = self._resource_dict(row)
            privacy = dict(resource["privacy"])
            privacy.update(loads(row["privacy_overrides_json"], {}))
            candidates.append(
                {
                    "resource": resource,
                    "instance": {
                        "id": row["instance_id"],
                        "enabled": bool(row["instance_enabled"]),
                        "auth": loads(row["auth_json"], {}),
                        "environment": loads(row["environment_json"], {}),
                        "process": loads(row["process_json"], {}),
                        "limits": loads(row["limits_json"], {}),
                        "endpoint": loads(row["endpoint_json"], {}),
                    },
                    "privacy": privacy,
                    "state": {
                        "status": row["status"] or "registered",
                        "available": (
                            bool(row["available"]) if row["available"] is not None else None
                        ),
                        "cooldown_until": row["cooldown_until"],
                        "quota_remaining": row["quota_remaining"],
                        "last_error_class": row["last_error_class"],
                        "consecutive_failures": row["consecutive_failures"] or 0,
                        "active_executions": row["active_executions"] or 0,
                        "catalog_version": row["catalog_version"],
                    },
                }
            )
        return candidates

    def get_instance(self, instance_id: str) -> ProviderInstanceConfig | None:
        return self.config.instance(instance_id)

    def get_resource(self, resource_id: str) -> ResourceConfig | None:
        return self.config.resource(resource_id)

    # -- observed state --------------------------------------------------------

    def record_health(
        self,
        instance_id: str,
        status: str,
        *,
        error_class: str | None = None,
        catalog_version: str | None = None,
        cooldown_until: str | None = None,
        quota_remaining: int | None = None,
    ) -> None:
        now = utc_now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT consecutive_failures FROM provider_state WHERE provider_instance_id = ?",
                (instance_id,),
            ).fetchone()
            failures = (row["consecutive_failures"] if row else 0) or 0
            failures = 0 if status in {"healthy", "registered"} else failures + 1
            conn.execute(
                """
                INSERT INTO provider_state (
                    provider_instance_id, status, available, cooldown_until,
                    quota_remaining, last_error_class, consecutive_failures,
                    last_verified_at, catalog_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_instance_id) DO UPDATE SET
                    status = excluded.status,
                    available = excluded.available,
                    cooldown_until = excluded.cooldown_until,
                    quota_remaining = COALESCE(excluded.quota_remaining, provider_state.quota_remaining),
                    last_error_class = excluded.last_error_class,
                    consecutive_failures = excluded.consecutive_failures,
                    last_verified_at = excluded.last_verified_at,
                    catalog_version = COALESCE(excluded.catalog_version, provider_state.catalog_version)
                """,
                (
                    instance_id,
                    status,
                    1 if status == "healthy" else 0,
                    cooldown_until,
                    quota_remaining,
                    error_class,
                    failures,
                    now,
                    catalog_version,
                ),
            )

    def failure_policy(
        self, instance_id: str, error_class: str, detail: dict[str, Any] | None = None
    ) -> tuple[str, str | None]:
        """Map a provider failure to observed state, without writing it.

        Returns ``(status, cooldown_until)``. ``record_health`` applies the write and
        increments the consecutive-failure counter; this function reads that counter
        to choose the next exponential backoff step.
        """
        detail = detail or {}
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT consecutive_failures FROM provider_state WHERE provider_instance_id = ?",
                (instance_id,),
            ).fetchone()
        failures = ((row["consecutive_failures"] if row else 0) or 0) + 1
        policy = self.config.failure_policy

        if error_class == "quota_exhausted":
            if not policy.quota_disables_account:
                return "degraded", None
            # Not a transient backoff: disable until a verified reset window, if one is known.
            reset = detail.get("reset_at") or detail.get("quota_reset_at")
            return "disabled", str(reset) if reset else None
        if error_class == "authentication":
            return "authentication_required", None
        if error_class != "rate_limited":
            return "degraded", None

        seconds: float | None = None
        retry_after = detail.get("retry_after")
        if retry_after is not None:
            try:
                seconds = max(0.0, float(retry_after))
            except (TypeError, ValueError):
                seconds = None
        if seconds is None:
            steps = policy.cooldown_seconds
            base = steps[min(failures - 1, len(steps) - 1)]
            seconds = base * (1.0 + _jitter(instance_id, failures, policy.jitter_max))
        until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        return "cooldown", until.isoformat(timespec="milliseconds")

    def record_usage(self, instance_id: str, usage: dict[str, Any] | None) -> None:
        now = utc_now()
        quota = None
        if isinstance(usage, dict):
            raw_quota = usage.get("quota_remaining")
            if isinstance(raw_quota, int):
                quota = raw_quota
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE provider_state
                SET last_used_at = ?,
                    quota_remaining = COALESCE(?, quota_remaining)
                WHERE provider_instance_id = ?
                """,
                (now, quota, instance_id),
            )

    def record_success(self, instance_id: str) -> None:
        """A successful attempt clears the account's failure/cooldown state."""
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE provider_state
                SET status = 'healthy',
                    available = 1,
                    cooldown_until = NULL,
                    consecutive_failures = 0,
                    last_error_class = NULL,
                    last_used_at = ?
                WHERE provider_instance_id = ?
                """,
                (utc_now(), instance_id),
            )

    # -- concurrency slots -----------------------------------------------------

    def concurrency_limit(self, instance_id: str) -> int:
        """Per-instance concurrency; unknown is treated as one, never unlimited."""
        instance = self.config.instance(instance_id)
        raw = (instance.limits or {}).get("concurrency", 1) if instance else 1
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            return 1
        return max(1, limit)

    def reserve_slot(self, execution_id: str, instance_id: str) -> bool:
        """Atomically reserve one concurrency slot; never blocks the worker."""
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT released_at FROM execution_slots WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            if existing is not None and existing["released_at"] is None:
                return True
            limit = self.concurrency_limit(instance_id)
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM execution_slots "
                "WHERE provider_instance_id = ? AND released_at IS NULL",
                (instance_id,),
            ).fetchone()["n"]
            if active >= limit:
                return False
            now = utc_now()
            conn.execute(
                """
                INSERT INTO execution_slots
                    (execution_id, provider_instance_id, acquired_at, released_at)
                VALUES (?, ?, ?, NULL)
                ON CONFLICT(execution_id) DO UPDATE SET
                    provider_instance_id = excluded.provider_instance_id,
                    acquired_at = excluded.acquired_at,
                    released_at = NULL
                """,
                (execution_id, instance_id, now),
            )
            conn.execute(
                "UPDATE provider_state SET active_executions = ? "
                "WHERE provider_instance_id = ?",
                (active + 1, instance_id),
            )
            return True

    def release_slot(self, execution_id: str) -> None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT provider_instance_id, released_at FROM execution_slots "
                "WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            if row is None or row["released_at"] is not None:
                return
            instance_id = row["provider_instance_id"]
            conn.execute(
                "UPDATE execution_slots SET released_at = ? WHERE execution_id = ?",
                (utc_now(), execution_id),
            )
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM execution_slots "
                "WHERE provider_instance_id = ? AND released_at IS NULL",
                (instance_id,),
            ).fetchone()["n"]
            conn.execute(
                "UPDATE provider_state SET active_executions = ? "
                "WHERE provider_instance_id = ?",
                (active, instance_id),
            )

    def reclaim_slots(self, older_than_seconds: float | None = None) -> int:
        """Release slots held by terminal executions or past the stale timeout."""
        timeout = (
            self.config.limits.slot_reclaim_seconds
            if older_than_seconds is None
            else older_than_seconds
        )
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=timeout)
        ).isoformat(timespec="milliseconds")
        terminal_states = {"succeeded", "failed", "cancelled", "needs_review"}
        reclaimed: list[str] = []
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT s.execution_id, s.provider_instance_id, s.acquired_at, e.state
                FROM execution_slots s
                LEFT JOIN executions e ON e.id = s.execution_id
                WHERE s.released_at IS NULL
                """
            ).fetchall()
            for row in rows:
                if row["state"] in terminal_states or str(row["acquired_at"]) < cutoff:
                    conn.execute(
                        "UPDATE execution_slots SET released_at = ? WHERE execution_id = ?",
                        (utc_now(), row["execution_id"]),
                    )
                    reclaimed.append(row["provider_instance_id"])
            for instance_id in set(reclaimed):
                active = conn.execute(
                    "SELECT COUNT(*) AS n FROM execution_slots "
                    "WHERE provider_instance_id = ? AND released_at IS NULL",
                    (instance_id,),
                ).fetchone()["n"]
                conn.execute(
                    "UPDATE provider_state SET active_executions = ? "
                    "WHERE provider_instance_id = ?",
                    (active, instance_id),
                )
        return len(reclaimed)


    def save_catalog_snapshot(
        self,
        instance_id: str | None,
        *,
        version: str,
        source: str,
        payload: Any,
    ) -> str:
        snapshot_id = new_id("cat")
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO catalog_snapshots (
                    id, provider_instance_id, version, fetched_at, source, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, instance_id, version, utc_now(), source, dumps(redact(payload))),
            )
            if instance_id:
                conn.execute(
                    "UPDATE provider_state SET catalog_version = ? WHERE provider_instance_id = ?",
                    (version, instance_id),
                )
        return snapshot_id
