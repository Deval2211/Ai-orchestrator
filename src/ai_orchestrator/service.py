"""Thin service facade used by CLI and future surfaces."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .adapters import AdapterFactory, build_adapter
from .config.schema import OrchestratorConfig, load_config
from .discussion.table import DiscussionTable
from .errors import (
    AdapterError,
    ConfigError,
    ConflictError,
    NotFoundError,
    SecretResolutionError,
)
from .execution.engine import Executor
from .registry.accounts import Registry
from .routing.filters import Requirements
from .routing.rank import Router
from .store.db import Database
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
        self.discussion = DiscussionTable(self.db, config, self.registry, adapter_factory)

    def reload_config(self, config: OrchestratorConfig | None = None) -> OrchestratorConfig:
        """Replace the running configuration after a validated save on disk."""
        loaded = config or load_config(self.config.source_path)
        if loaded.db_path != self.config.db_path:
            self.db = Database(loaded.db_path)
            self.db.initialize()
        self.config = loaded
        self.registry = Registry(self.db, loaded)
        self.registry.sync_declared()
        self.router = Router(self.registry, loaded)
        self.executor = Executor(self.db, self.registry, loaded, self.adapter_factory)
        self.discussion = DiscussionTable(
            self.db, loaded, self.registry, self.adapter_factory
        )
        return loaded

    @classmethod
    def from_config(
        cls, path: str | Path | None = None, adapter_factory: AdapterFactory | None = None
    ) -> "Service":
        return cls(load_config(path), adapter_factory=adapter_factory)

    def plan_task(
        self,
        goal: str,
        requirements: dict | None = None,
        idempotency_key: str | None = None,
        agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        if not goal or not goal.strip():
            raise ConfigError("goal must be a non-empty string")
        key = idempotency_key or new_id("planidem")
        digest = request_hash({"goal": goal, "requirements": requirements or {}})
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
            conn.execute(
                """
                INSERT INTO plans (
                    id, idempotency_key, request_hash, goal, requirements_json,
                    selected_provider_instance_id, plan_json, approval_required,
                    agent_spec_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    agent_spec_id,
                    utc_now(),
                ),
            )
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

    def execute_task(
        self,
        plan_id: str,
        idempotency_key: str,
        approval_evidence: dict | None = None,
    ) -> dict[str, Any]:
        return self.executor.execute(plan_id, idempotency_key, approval_evidence)

    def get_execution(self, execution_id: str, *, event_limit: int = 200) -> dict[str, Any]:
        return self.executor.get_execution(execution_id, event_limit=event_limit)

    def list_resources(self) -> list[dict[str, Any]]:
        return self.registry.list_resources()

    def health_check(self, instance_id: str | None = None) -> list[dict[str, Any]]:
        candidates = [
            c
            for c in self.registry.candidates()
            if c["resource"].get("enabled") and c["instance"].get("enabled")
        ]
        if instance_id:
            candidates = [c for c in candidates if c["instance"]["id"] == instance_id]
            if not candidates:
                raise NotFoundError(f"provider instance {instance_id!r} not found or disabled")
        results: list[dict[str, Any]] = []
        for candidate in candidates:
            target = candidate["instance"]["id"]
            catalog_version = None
            try:
                adapter = build_adapter(
                    candidate["resource"], candidate["instance"], self.adapter_factory
                )
                health = adapter.health()
                status = health.status
                detail = health.detail
                if health.catalog:
                    catalog_version = sha256_text(dumps(health.catalog))[:16]
                    self.registry.save_catalog_snapshot(
                        target, version=catalog_version, source="adapter_health", payload=health.catalog
                    )
                self.registry.record_health(target, status, catalog_version=catalog_version)
            except SecretResolutionError as exc:
                status = "authentication_required"
                detail = str(exc)
                self.registry.record_health(target, status, error_class="authentication")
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

    # -- compat / surface helpers --------------------------------------------

    def list_executions(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.executor.list_executions(limit=limit)

    def get_events(self, execution_id: str, since_seq: int = 0, limit: int = 500):
        return self.executor.get_events(execution_id, since_seq=since_seq, limit=limit)

    def cancel_execution(self, execution_id: str) -> dict[str, Any]:
        return self.executor.cancel_execution(execution_id)

    def get_execution_tree(self, execution_id: str) -> dict[str, Any]:
        return self.executor.get_execution_tree(execution_id)

    def list_agent_specs(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        where = "" if include_disabled else "WHERE h.enabled = 1 "
        with self.db.reader() as conn:
            rows = conn.execute(
                "SELECT s.*, COALESCE(h.enabled, 0) AS enabled "
                "FROM agent_specs s "
                "LEFT JOIN agent_spec_heads h "
                "ON h.name = s.name AND h.agent_spec_id = s.id "
                f"{where}ORDER BY s.name, s.version DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_agent_spec(
        self,
        name: str,
        role: str | None = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ConfigError("agent spec name is required")
        clean_role = str(role or "assistant").strip()
        if not clean_role:
            raise ConfigError("agent spec role is required")
        instructions = kwargs.get("instructions")
        if instructions is None:
            instructions = system_prompt
        if instructions is None:
            instructions = ""
        privacy_class = str(kwargs.get("privacy_class") or "public")
        spec_id = new_id("spec")
        now = utc_now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM agent_specs WHERE name = ?",
                (clean_name,),
            ).fetchone()
            version = int(row["version"]) + 1 if row else 1
            conn.execute(
                """INSERT INTO agent_specs (id, name, version, role, instructions, template,
                       resource_selector_json, tools_json, permissions_json, budget_json,
                       privacy_class, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    spec_id,
                    clean_name,
                    version,
                    clean_role,
                    str(instructions),
                    kwargs.get("template"),
                    dumps(kwargs.get("resource_selector") or {}),
                    dumps(kwargs.get("tools") or []),
                    dumps(kwargs.get("permissions") or {}),
                    dumps(kwargs.get("budget") or kwargs.get("budget_policy") or {}),
                    privacy_class,
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO agent_spec_heads (name, agent_spec_id, enabled, updated_at)
                   VALUES (?, ?, 1, ?)
                   ON CONFLICT(name) DO UPDATE SET
                       agent_spec_id = excluded.agent_spec_id,
                       enabled = 1,
                       updated_at = excluded.updated_at""",
                (clean_name, spec_id, now),
            )
        return {
            "id": spec_id,
            "name": clean_name,
            "version": version,
            "role": clean_role,
            "instructions": str(instructions),
            "privacy_class": privacy_class,
            "enabled": True,
            "created_at": now,
        }

    def disable_agent_spec(self, spec_or_name: str) -> dict[str, Any]:
        key = str(spec_or_name)
        now = utc_now()
        with self.db.transaction() as conn:
            cursor = conn.execute(
                """UPDATE agent_spec_heads SET enabled = 0, updated_at = ?
                   WHERE name = ? OR agent_spec_id = ?""",
                (now, key, key),
            )
            if cursor.rowcount == 0:
                row = conn.execute(
                    "SELECT id FROM agent_specs WHERE id = ?", (key,)
                ).fetchone()
                if row is None:
                    raise NotFoundError(f"agent spec {key!r} not found")
        return {"name": key, "disabled": bool(cursor.rowcount)}

    def list_approvals(
        self,
        scope_type: str | None = None,
        scope_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope_type:
            clauses.append("scope_type = ?")
            params.append(scope_type)
        if scope_id:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        params.append(max(1, min(int(limit), 100)))
        with self.db.reader() as conn:
            rows = conn.execute(
                f"SELECT * FROM approvals {where}ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def approve(
        self,
        plan_id: str = "",
        decision: str = "approved",
        actor: str = "operator",
        reason: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        scope_type = str(kwargs.get("scope_type") or "plan")
        scope_id = str(kwargs.get("scope_id") or plan_id or "")
        if not scope_id:
            raise ConfigError("approval requires a scope_id")
        if decision not in {"approved", "rejected"}:
            raise ConfigError("approval decision must be approved or rejected")
        reasons = kwargs.get("reasons")
        if reasons is None:
            reasons = [reason] if reason else []
        reasons = [str(item) for item in reasons]
        expires_at = kwargs.get("expires_at") or None
        payload = {
            "scope_type": scope_type,
            "scope_id": scope_id,
            "actor": actor,
            "decision": decision,
            "reasons": reasons,
            "expires_at": expires_at,
        }
        digest = request_hash(payload)
        idempotency_key = str(kwargs.get("idempotency_key") or digest)
        approval_id = new_id("apr")
        now = utc_now()
        with self.db.transaction() as conn:
            if scope_type == "plan":
                plan = conn.execute(
                    "SELECT id FROM plans WHERE id = ?", (scope_id,)
                ).fetchone()
                if plan is None:
                    raise NotFoundError(f"plan {scope_id!r} not found")
            existing = conn.execute(
                "SELECT * FROM approvals WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise ConflictError(
                        "approval idempotency key was already used with different input",
                        detail={"approval_id": existing["id"]},
                    )
                return dict(existing)
            conn.execute(
                """
                INSERT INTO approvals (
                    id, scope_type, scope_id, actor, decision, idempotency_key,
                    request_hash, reasons_json, evidence_json, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval_id,
                    scope_type,
                    scope_id,
                    actor,
                    decision,
                    idempotency_key,
                    digest,
                    dumps(reasons),
                    dumps({"actor": actor, "reasons": reasons}),
                    expires_at,
                    now,
                ),
            )
        return {
            "id": approval_id,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "actor": actor,
            "decision": decision,
            "idempotency_key": idempotency_key,
            "reasons": reasons,
            "expires_at": expires_at,
            "created_at": now,
        }

    def create_approval(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self.approve(*args, **kwargs)

    # -- discussions -----------------------------------------------------------

    def list_discussions(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.discussion.list(limit)

    def get_discussion(self, discussion_id: str) -> dict[str, Any]:
        return self.discussion.get(discussion_id)

    def create_discussion(
        self,
        topic: str,
        seats: list[dict[str, Any]],
        phase: str | None = None,
        chair_agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        return self.discussion.create(
            topic, seats, phase=phase, chair_agent_spec_id=chair_agent_spec_id
        )

    def run_discussion(self, discussion_id: str) -> dict[str, Any]:
        return self.discussion.run(discussion_id)

    def discuss(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Create then run a discussion, kept for older CLI/dashboard callers."""
        created = self.create_discussion(*args, **kwargs)
        return self.run_discussion(created["id"])

    def show_discussion(self, discussion_id: str) -> dict[str, Any]:
        return self.get_discussion(discussion_id)

