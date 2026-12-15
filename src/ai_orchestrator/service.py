"""Service facade used by the MCP surface and the CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sqlite3

from .adapters import AdapterFactory, build_adapter
from .config import OrchestratorConfig, load_config
from .db import Database
from .errors import AdapterError, ConflictError, NotFoundError, SecretResolutionError
from .execution import Executor
from .registry import Registry
from .router import Requirements, Router
from .util import dumps, loads, new_id, request_hash, sha256_text, utc_now


class Service:
    def __init__(self, config: OrchestratorConfig, adapter_factory: AdapterFactory | None = None) -> None:
        self.config = config
        self.adapter_factory = adapter_factory
        self.db = Database(config.db_path)
        self.db.initialize()
        self.registry = Registry(self.db, config)
        self.registry.sync_declared()
        self.router = Router(self.registry, config)
        self.executor = Executor(self.db, self.registry, config, adapter_factory)

    @classmethod
    def from_config(
        cls, path: str | Path | None = None, adapter_factory: AdapterFactory | None = None
    ) -> "Service":
        return cls(load_config(path), adapter_factory=adapter_factory)

    # -- planning --------------------------------------------------------------

    def plan_task(
        self,
        goal: str,
        requirements: dict | None = None,
        idempotency_key: str | None = None,
        correlation: dict | None = None,
    ) -> dict[str, Any]:
        if not goal or not goal.strip():
            raise ValueError("goal must be a non-empty string")
        key = idempotency_key or new_id("planidem")
        digest = request_hash(
            {"goal": goal, "requirements": requirements or {}, "correlation": correlation or {}}
        )

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM plans WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise ConflictError(
                        "plan idempotency key was already used with different input",
                        detail={"plan_id": existing["id"]},
                    )
                plan = loads(existing["plan_json"], {})
                plan["id"] = existing["id"]
                plan["idempotency_key"] = existing["idempotency_key"]
                return plan

            result = self.router.plan(goal, Requirements.from_dict(requirements, goal))
            plan_id = new_id("plan")
            payload = dict(result.payload)
            payload["id"] = plan_id
            payload["idempotency_key"] = key
            payload["correlation"] = correlation or {}
            try:
                conn.execute(
                    """
                    INSERT INTO plans (
                        id, idempotency_key, request_hash, goal, requirements_json,
                        selected_provider_instance_id, plan_json, approval_required, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plan_id,
                        key,
                        digest,
                        goal,
                        dumps(payload.get("requirements") or {}),
                        result.selected_provider_instance_id,
                        dumps(payload),
                        int(result.approval_required),
                        utc_now(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    "plan idempotency key was already used concurrently",
                    detail={"idempotency_key": key},
                ) from exc
        return payload

    def get_plan(self, plan_id: str) -> dict[str, Any]:
        with self.db.reader() as conn:
            row = conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"plan {plan_id!r} not found")
        plan = loads(row["plan_json"], {})
        plan["id"] = row["id"]
        plan["idempotency_key"] = row["idempotency_key"]
        plan["approval_required"] = bool(row["approval_required"])
        plan["created_at"] = row["created_at"]
        return plan

    # -- execution -------------------------------------------------------------

    def execute_task(
        self,
        plan_id: str,
        idempotency_key: str,
        approval_evidence: dict | None = None,
    ) -> dict[str, Any]:
        return self.executor.execute(plan_id, idempotency_key, approval_evidence)

    def get_execution(self, execution_id: str, *, event_limit: int = 200) -> dict[str, Any]:
        return self.executor.get_execution(execution_id, event_limit=event_limit)

    def list_executions(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.executor.list_executions(limit)

    # -- registry and health ---------------------------------------------------

    def list_resources(self) -> list[dict[str, Any]]:
        return self.registry.list_resources()

    def health_check(self, instance_id: str | None = None) -> list[dict[str, Any]]:
        candidates = [
            candidate
            for candidate in self.registry.candidates()
            if candidate["resource"].get("enabled") and candidate["instance"].get("enabled")
        ]
        if instance_id:
            candidates = [c for c in candidates if c["instance"]["id"] == instance_id]
            if not candidates:
                raise NotFoundError(f"provider instance {instance_id!r} not found or disabled")

        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for candidate in candidates:
            target = candidate["instance"]["id"]
            if target in seen:
                continue
            seen.add(target)
            catalog_version: str | None = None
            try:
                adapter = build_adapter(
                    candidate["resource"], candidate["instance"], self.adapter_factory
                )
                health = adapter.health()
                status = health.status
                detail = health.detail
                catalog_version = None
                if health.catalog:
                    catalog_version = sha256_text(dumps(health.catalog))[:16]
                    self.registry.save_catalog_snapshot(
                        target,
                        version=catalog_version,
                        source="adapter_health",
                        payload=health.catalog,
                    )
                self.registry.record_health(
                    target, status, catalog_version=catalog_version
                )
            except SecretResolutionError as exc:
                status = "authentication_required"
                detail = str(exc)
                self.registry.record_health(
                    target, status, error_class="authentication"
                )
            except AdapterError as exc:
                status = "degraded"
                detail = str(exc)
                self.registry.record_health(target, status, error_class=exc.error_class)
            results.append(
                {
                    "provider_instance_id": target,
                    "status": status,
                    "detail": detail,
                    "catalog_version": catalog_version,
                }
            )
        return results
