"""Deterministic fake adapter for offline tests and local smoke runs."""

from __future__ import annotations

from typing import Any

from .. import errors
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult


class FakeAdapter(Adapter):
    name = "fake"

    _FAILURES = {
        "rate_limited": errors.RateLimitedError,
        "authentication": errors.AuthenticationError,
        "quota_exhausted": errors.QuotaExhaustedError,
        "provider_unavailable": errors.ProviderUnavailableError,
        "timeout": errors.TimeoutError,
        "capability": errors.CapabilityError,
        "provider_error": errors.AdapterError,
    }

    calls: int = 0
    health_calls: int = 0

    def health(self) -> HealthResult:
        self.health_calls += 1
        status = str(self.endpoint.get("health_status", "healthy"))
        return HealthResult(status, str(self.endpoint.get("health_detail", "fake health")))

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        self.calls += 1
        failure = self.endpoint.get("fail_with")
        if failure:
            error_cls = self._FAILURES.get(str(failure))
            if error_cls is None:
                raise errors.AdapterError(f"fake failure: {failure}")
            detail: dict[str, Any] = {}
            if self.endpoint.get("retry_after") is not None:
                detail["retry_after"] = self.endpoint["retry_after"]
            if self.endpoint.get("reset_at") is not None:
                detail["reset_at"] = self.endpoint["reset_at"]
            raise error_cls(f"fake failure: {failure}", detail=detail)

        size = self.endpoint.get("huge_bytes")
        if size:
            output = "x" * int(size)
        else:
            output = str(self.endpoint.get("output", f"[fake] {request.prompt}"))
        if self.endpoint.get("secret_leak"):
            output = f"{output} sk-{'a' * 32}"
        native_id = self.endpoint.get("native_request_id", "fake-request-1")
        usage = self.endpoint.get("usage") or {"prompt_tokens": 3, "completion_tokens": 5}
        finish_reason = (
            None
            if self.endpoint.get("finish_reason_missing")
            else str(self.endpoint.get("finish_reason", "stop"))
        )
        emit("message.completed", {"characters": len(output), "preview": output[:200]})
        return ExecutionResult(
            output=output,
            usage=dict(usage),
            native_request_id=str(native_id),
            finish_reason=finish_reason,
            metadata={"fake": True},
        )


class FakePool:
    """Keep adapter instances and counters stable across calls."""

    def __init__(self) -> None:
        self.adapters: dict[str, FakeAdapter] = {}

    def factory(self, resource: dict[str, Any], instance: dict[str, Any]) -> Adapter:
        instance_id = str(instance["id"])
        if instance_id not in self.adapters:
            self.adapters[instance_id] = FakeAdapter(resource, instance)
        return self.adapters[instance_id]

    def calls(self, instance_id: str) -> int:
        adapter = self.adapters.get(instance_id)
        return adapter.calls if adapter else 0

    def health_calls(self, instance_id: str) -> int:
        adapter = self.adapters.get(instance_id)
        return adapter.health_calls if adapter else 0
