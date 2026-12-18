"""Service facade used by the MCP surface and the CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sqlite3
from datetime import datetime

from .adapters import AdapterFactory, build_adapter
from .config import OrchestratorConfig, load_config
from .db import Database
from .errors import (
    AdapterError,
    ConfigError,
    ConflictError,
    NotFoundError,
    SecretResolutionError,
)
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

    def reload_config(self, config: OrchestratorConfig | None = None) -> OrchestratorConfig:
        """Apply a validated config to new plans without restarting the process."""
        new_config = config if config is not None else load_config(self.config.source_path)
        if new_config.db_path != self.config.db_path:
            self.db = Database(new_config.db_path)
            self.db.initialize()
        self.config = new_config
        self.registry = Registry(self.db, new_config)
        self.registry.sync_declared()
        self.router = Router(self.registry, new_config)
        self.executor = Executor(
            self.db, self.registry, new_config, self.adapter_factory
        )
        if hasattr(self, "_discussions"):
            del self._discussions
        return new_config

    # -- planning --------------------------------------------------------------

    def plan_task(
        self,
        goal: str,
        requirements: dict | None = None,
        idempotency_key: str | None = None,
        correlation: dict | None = None,
        agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        if not goal or not goal.strip():
            raise ValueError("goal must be a non-empty string")
        if agent_spec_id:
            spec = self.get_agent_spec(agent_spec_id)
            if not spec["enabled"]:
                raise ConflictError(f"agent spec {spec['name']!r} is disabled")
            agent_spec_id = spec["id"]
        key = idempotency_key or new_id("planidem")
        digest = request_hash(
            {
                "goal": goal,
                "requirements": requirements or {},
                "correlation": correlation or {},
                "agent_spec_id": agent_spec_id,
            }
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
            payload["agent_spec_id"] = agent_spec_id
            try:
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
        if row["agent_spec_id"]:
            plan["agent_spec_id"] = row["agent_spec_id"]
        return plan

    # -- execution -------------------------------------------------------------

    def execute_task(
        self,
        plan_id: str,
        idempotency_key: str,
        approval_evidence: dict | None = None,
        parent_execution_id: str | None = None,
    ) -> dict[str, Any]:
        return self.executor.execute(
            plan_id,
            idempotency_key,
            approval_evidence,
            parent_execution_id=parent_execution_id,
        )

    def get_events(
        self, execution_id: str, since_seq: int = 0, limit: int = 500
    ) -> list[dict[str, Any]]:
        return self.executor.get_events(execution_id, since_seq=since_seq, limit=limit)

    def get_execution_tree(self, execution_id: str) -> dict[str, Any]:
        return self.executor.get_execution_tree(execution_id)

    def cancel_execution(self, execution_id: str) -> dict[str, Any]:
        return self.executor.cancel_execution(execution_id)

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

    # -- agent specs -----------------------------------------------------------

    _AGENT_SPEC_FIELDS = (
        "role",
        "instructions",
        "template",
        "resource_selector",
        "tools",
        "permissions",
        "budget",
        "privacy_class",
    )
    _PRIVACY_CLASSES = {"public", "confidential"}

    @staticmethod
    def _agent_spec_view(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "version": row["version"],
            "role": row["role"],
            "instructions": row["instructions"],
            "template": row["template"],
            "resource_selector": loads(row["resource_selector_json"], {}),
            "tools": loads(row["tools_json"], []),
            "permissions": loads(row["permissions_json"], {}),
            "budget": loads(row["budget_json"], {}),
            "privacy_class": row["privacy_class"],
            "enabled": bool(row["enabled"]) if "enabled" in row.keys() else True,
            "created_at": row["created_at"],
        }

    def create_agent_spec(
        self,
        name: str,
        role: str,
        instructions: str = "",
        template: str | None = None,
        resource_selector: dict | None = None,
        tools: list | None = None,
        permissions: dict | None = None,
        budget: dict | None = None,
        privacy_class: str = "public",
    ) -> dict[str, Any]:
        name = str(name).strip()
        role = str(role).strip()
        privacy = str(privacy_class).lower()
        if not name or not role:
            raise ConfigError("agent spec name and role are required")
        if privacy not in self._PRIVACY_CLASSES:
            raise ConfigError(
                f"unknown agent privacy class {privacy!r}; "
                f"expected one of {sorted(self._PRIVACY_CLASSES)}"
            )
        now = utc_now()
        spec_id = new_id("agent")
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM agent_specs WHERE name = ?",
                (name,),
            ).fetchone()
            version = int(row["version"]) + 1
            conn.execute(
                """
                INSERT INTO agent_specs (
                    id, name, version, role, instructions, template,
                    resource_selector_json, tools_json, permissions_json,
                    budget_json, privacy_class, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    spec_id,
                    name,
                    version,
                    role,
                    instructions,
                    template,
                    dumps(resource_selector or {"mode": "auto"}),
                    dumps(tools or []),
                    dumps(permissions or {}),
                    dumps(budget or {}),
                    privacy,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO agent_spec_heads (name, agent_spec_id, enabled, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(name) DO UPDATE SET
                    agent_spec_id = excluded.agent_spec_id,
                    enabled = 1,
                    updated_at = excluded.updated_at
                """,
                (name, spec_id, now),
            )
        return self.get_agent_spec(spec_id)

    def update_agent_spec(self, name: str, **changes: Any) -> dict[str, Any]:
        current = self.get_agent_spec(name)
        unknown = set(changes) - set(self._AGENT_SPEC_FIELDS)
        if unknown:
            raise ConfigError(f"unknown agent spec field(s): {sorted(unknown)}")
        merged = {field: current[field] for field in self._AGENT_SPEC_FIELDS}
        merged.update(changes)
        return self.create_agent_spec(
            name=current["name"],
            role=merged["role"],
            instructions=merged["instructions"] or "",
            template=merged["template"],
            resource_selector=merged["resource_selector"],
            tools=merged["tools"],
            permissions=merged["permissions"],
            budget=merged["budget"],
            privacy_class=merged["privacy_class"],
        )

    def get_agent_spec(self, name_or_id: str) -> dict[str, Any]:
        with self.db.reader() as conn:
            row = conn.execute(
                """
                SELECT s.*, COALESCE(h.enabled, 0) AS enabled
                FROM agent_specs s
                LEFT JOIN agent_spec_heads h ON h.agent_spec_id = s.id
                WHERE s.id = ?
                """,
                (name_or_id,),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    """
                    SELECT s.*, h.enabled AS enabled
                    FROM agent_spec_heads h
                    JOIN agent_specs s ON s.id = h.agent_spec_id
                    WHERE h.name = ?
                    """,
                    (name_or_id,),
                ).fetchone()
        if row is None:
            raise NotFoundError(f"agent spec {name_or_id!r} not found")
        return self._agent_spec_view(row)

    def list_agent_specs(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        with self.db.reader() as conn:
            rows = conn.execute(
                """
                SELECT s.*, h.enabled AS enabled
                FROM agent_spec_heads h
                JOIN agent_specs s ON s.id = h.agent_spec_id
                WHERE ? OR h.enabled = 1
                ORDER BY h.name
                """,
                (1 if include_disabled else 0,),
            ).fetchall()
        return [self._agent_spec_view(row) for row in rows]

    def disable_agent_spec(self, name: str) -> dict[str, Any]:
        spec = self.get_agent_spec(name)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE agent_spec_heads SET enabled = 0, updated_at = ? WHERE name = ?",
                (utc_now(), spec["name"]),
            )
        return self.get_agent_spec(spec["name"])

    # -- approvals -------------------------------------------------------------

    _APPROVAL_SCOPES = {"plan", "part", "phase", "execution"}
    _APPROVAL_DECISIONS = {"approved", "rejected"}

    def create_approval(
        self,
        scope_type: str,
        scope_id: str,
        actor: str,
        decision: str,
        idempotency_key: str | None = None,
        reasons: list | None = None,
        evidence: dict | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        scope_type = str(scope_type).lower()
        decision = str(decision).lower()
        if scope_type not in self._APPROVAL_SCOPES:
            raise ConfigError(f"unknown approval scope {scope_type!r}")
        if decision not in self._APPROVAL_DECISIONS:
            raise ConfigError(f"unknown approval decision {decision!r}")
        if not str(actor).strip() or not str(scope_id).strip():
            raise ConfigError("approval actor and scope_id are required")
        if expires_at:
            try:
                datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ConfigError(f"invalid approval expiry: {expires_at!r}") from exc
        key = idempotency_key or new_id("approval")
        digest = request_hash(
            {
                "scope_type": scope_type,
                "scope_id": scope_id,
                "actor": actor,
                "decision": decision,
                "reasons": reasons or [],
                "evidence": evidence or {},
                "expires_at": expires_at,
            }
        )
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM approvals WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest:
                    raise ConflictError(
                        "approval idempotency key was already used with different input",
                        detail={"approval_id": existing["id"]},
                    )
                return self._approval_view(existing)
            approval_id = new_id("appr")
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
                    key,
                    digest,
                    dumps(reasons or []),
                    dumps(evidence or {}),
                    expires_at,
                    now,
                ),
            )
        return self.get_approval(approval_id)

    @staticmethod
    def _approval_view(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "scope_type": row["scope_type"],
            "scope_id": row["scope_id"],
            "actor": row["actor"],
            "decision": row["decision"],
            "idempotency_key": row["idempotency_key"],
            "reasons": loads(row["reasons_json"], []),
            "evidence": loads(row["evidence_json"], {}),
            "expires_at": row["expires_at"],
            "created_at": row["created_at"],
        }

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self.db.reader() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"approval {approval_id!r} not found")
        return self._approval_view(row)

    def list_approvals(
        self,
        scope_type: str | None = None,
        scope_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope_type:
            clauses.append("scope_type = ?")
            params.append(scope_type)
        if scope_id:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 200)))
        with self.db.reader() as conn:
            rows = conn.execute(
                f"SELECT * FROM approvals {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._approval_view(row) for row in rows]

    # -- discussion table ------------------------------------------------------

    def _discussion_table(self):
        from .discussion import DiscussionTable

        if not hasattr(self, "_discussions"):
            self._discussions = DiscussionTable(
                self.db, self.config, self.registry, self.adapter_factory
            )
        return self._discussions

    def create_discussion(
        self,
        topic: str,
        seats: list[dict] | None = None,
        phase: str | None = None,
        chair_agent_spec_id: str | None = None,
    ) -> dict[str, Any]:
        if not topic or not topic.strip():
            raise ConfigError("discussion topic is required")
        if not seats:
            instances = [
                candidate["instance"]["id"]
                for candidate in self.registry.candidates()
                if candidate["resource"].get("enabled") and candidate["instance"].get("enabled")
            ]
            roles = ("architect", "verifier", "cost-routing")
            seats = [
                {"role": roles[index % len(roles)], "provider_instance_id": instance_id}
                for index, instance_id in enumerate(instances[:3])
            ]
        if not seats:
            raise ConfigError("no enabled provider instance is available for a discussion seat")
        return self._discussion_table().create(
            topic, seats, phase=phase, chair_agent_spec_id=chair_agent_spec_id
        )

    def run_discussion(self, discussion_id: str) -> dict[str, Any]:
        return self._discussion_table().run(discussion_id)

    def get_discussion(self, discussion_id: str) -> dict[str, Any]:
        return self._discussion_table().get(discussion_id)

    def list_discussions(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._discussion_table().list(limit)

