"""Honest browser adapter scaffold: no real browsing, login or cookie automation."""

from __future__ import annotations

from .. import errors
from ..privacy.redact import bound_text, redact
from ..util import new_id
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult

MAX_OUTPUT_BYTES = 65_536


class NotImplementedAdapterError(errors.AdapterError):
    error_class = "not_implemented"


class BrowserAdapter(Adapter):
    name = "browser"

    def start(self) -> HealthResult:
        if self.endpoint.get("manual_auth"):
            return HealthResult(
                "manual_auth_required", "manual authentication required; no automated login"
            )
        return HealthResult("unknown", "browser browsing is not implemented")

    def health(self) -> HealthResult:
        return self.start()

    def invoke(self, request: AdapterRequest) -> ExecutionResult:
        if self.endpoint.get("mode") != "echo":
            raise NotImplementedAdapterError("browser invoke is not implemented")
        output, _ = bound_text(redact(request.prompt), MAX_OUTPUT_BYTES)
        native_id = new_id("browser")
        return ExecutionResult(
            output=output,
            usage={},
            native_request_id=native_id,
            finish_reason="stop",
            metadata={"mode": "echo", "raw_ref": f"{native_id}:echo"},
        )

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        result = self.invoke(request)
        emit("message.completed", {"characters": len(result.output), "preview": result.output[:200]})
        return result
