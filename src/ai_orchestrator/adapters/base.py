"""Adapter contract shared by every resource integration."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

from ..privacy.redact import redact

Emit = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class AdapterRequest:
    prompt: str
    model: str | None = None
    workspace: str | None = None
    timeout_seconds: float = 60.0


@dataclass(frozen=True)
class ExecutionResult:
    output: str
    usage: dict[str, Any] = field(default_factory=dict)
    native_request_id: str | None = None
    finish_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def provider_request_id(self) -> str | None:
        return self.native_request_id

    @property
    def raw_ref(self) -> str | None:
        return self.metadata.get("raw_ref")


AdapterResponse = ExecutionResult


@dataclass(frozen=True)
class HealthResult:
    status: str
    detail: str = ""
    catalog: dict[str, Any] = field(default_factory=dict)


AdapterHealth = HealthResult


class Adapter(ABC):
    """Operations an adapter actually supports; unsupported ones are declared."""

    name: str = "adapter"

    def __init__(self, resource: dict[str, Any], instance: dict[str, Any]) -> None:
        self.resource = resource
        self.instance = instance
        self.endpoint: dict[str, Any] = instance.get("endpoint") or {}
        self.auth: dict[str, Any] = instance.get("auth") or {}
        self.environment: dict[str, Any] = instance.get("environment") or {}
        self.process: dict[str, Any] = instance.get("process") or {}
        self.limits: dict[str, Any] = instance.get("limits") or {}

    def describe(self) -> dict[str, Any]:
        return {
            "adapter": self.name,
            "provider_instance_id": self.instance.get("id"),
            "resource_id": self.resource.get("id"),
            "capabilities": self.resource.get("capabilities") or {},
            "operations": ["describe", "health", "execute"],
        }

    @abstractmethod
    def health(self) -> HealthResult:
        """Side-effect-free health check: no generation, login, billing or writes."""

    @abstractmethod
    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        """Run one bounded operation and emit normalized events."""

    def safe_event(
        self, event_type: str, payload: dict[str, Any], max_bytes: int
    ) -> tuple[str, str]:
        """Redact and bound an event payload for persistence."""
        from ..util import dumps

        cleaned = redact(payload)
        encoded = dumps(cleaned)
        if len(encoded.encode("utf-8")) <= max_bytes:
            return event_type, encoded

        low, high = 0, len(encoded)
        best = dumps({"truncated": True, "preview": ""})
        while low <= high:
            middle = (low + high) // 2
            candidate = dumps({"truncated": True, "preview": encoded[:middle]})
            if len(candidate.encode("utf-8")) <= max_bytes:
                best = candidate
                low = middle + 1
            else:
                high = middle - 1
        return event_type, best
