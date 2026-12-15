"""OpenAI-compatible direct API adapter (HTTPS chat/completions).

This is the first simple vertical-slice adapter. It does not route models or
keys: the selected provider instance owns its endpoint, model and credential.
"""

from __future__ import annotations

import httpx

from ..config import resolve_secret
from ..errors import (
    AdapterError,
    AuthenticationError,
    CapabilityError,
    ProviderUnavailableError,
    QuotaExhaustedError,
    RateLimitedError,
    TimeoutError,
)
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult


def _headers(instance: dict) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    custom = (instance.get("endpoint") or {}).get("headers") or {}
    for key, value in custom.items():
        headers[str(key)] = str(value)
    refs = (instance.get("auth") or {}).get("secret_refs") or []
    if refs:
        token = resolve_secret(str(refs[0]))
        headers["Authorization"] = f"Bearer {token}"
    return headers


class OpenAICompatibleAdapter(Adapter):
    name = "openai_compatible"

    @property
    def base_url(self) -> str:
        value = str(self.endpoint.get("base_url") or "").rstrip("/")
        if not value:
            raise AdapterError("endpoint.base_url is required for openai_compatible")
        return value

    @property
    def model(self) -> str | None:
        return self.endpoint.get("model") or None

    def describe(self) -> dict:
        described = super().describe()
        described["model"] = self.model
        described["base_url"] = self.base_url
        return described

    def health(self) -> HealthResult:
        """Probe /models only; never send a generation request."""
        timeout = float(self.endpoint.get("health_timeout_seconds", 10))
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.get(f"{self.base_url}/models", headers=_headers(self.instance))
        except httpx.TimeoutException:
            return HealthResult("degraded", "health check timed out")
        except httpx.HTTPError as exc:
            return HealthResult("degraded", f"health check failed: {exc.__class__.__name__}")
        if response.status_code in (401, 403):
            return HealthResult("authentication_required", f"HTTP {response.status_code}")
        if response.status_code == 404:
            return HealthResult("degraded", "catalog endpoint unsupported")
        if response.status_code >= 500:
            return HealthResult("degraded", f"provider unavailable: HTTP {response.status_code}")
        if response.status_code >= 400:
            return HealthResult("degraded", f"health check HTTP {response.status_code}")
        catalog: dict = {}
        try:
            payload = response.json()
            if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                catalog = {
                    "models": [
                        item.get("id")
                        for item in payload["data"]
                        if isinstance(item, dict) and item.get("id")
                    ]
                }
        except ValueError:
            pass
        return HealthResult("healthy", "catalog reachable", catalog)

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        model = request.model or self.model
        if not model:
            raise CapabilityError("no model configured for this provider instance")
        body = {
            "model": model,
            "messages": [{"role": "user", "content": request.prompt}],
            "temperature": float(self.endpoint.get("temperature", 0)),
        }
        if self.endpoint.get("max_tokens") is not None:
            body["max_tokens"] = int(self.endpoint["max_tokens"])

        emit("attempt.started", {"model": model, "base_url": self.base_url})
        try:
            with httpx.Client(timeout=request.timeout_seconds) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=_headers(self.instance),
                    json=body,
                )
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"provider timed out after {request.timeout_seconds}s") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                f"provider request failed: {exc.__class__.__name__}"
            ) from exc

        if response.status_code in (401, 403):
            raise AuthenticationError(f"provider rejected credentials: HTTP {response.status_code}")
        if response.status_code == 402:
            reset = response.headers.get("x-quota-reset") or response.headers.get("retry-after")
            raise QuotaExhaustedError(
                "provider quota exhausted: HTTP 402",
                detail={"reset_at": reset} if reset else {},
            )
        if response.status_code == 429:
            retry_after = response.headers.get("retry-after")
            raise RateLimitedError(
                "provider rate limit reached",
                detail={"retry_after": retry_after} if retry_after else {},
            )
        if response.status_code == 404:
            raise CapabilityError("model or endpoint not found: HTTP 404")
        if response.status_code >= 500:
            raise ProviderUnavailableError(f"provider unavailable: HTTP {response.status_code}")
        if response.status_code >= 400:
            raise AdapterError(f"provider rejected request: HTTP {response.status_code}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise AdapterError("provider returned non-JSON response") from exc

        try:
            choice = payload["choices"][0]
            output = choice["message"]["content"] or ""
            finish_reason = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError) as exc:
            raise AdapterError("provider response did not contain a completion") from exc

        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        emit(
            "message.completed",
            {
                "finish_reason": finish_reason,
                "characters": len(output),
                "preview": output[:500],
            },
        )
        return ExecutionResult(
            output=output,
            usage=usage,
            native_request_id=payload.get("id"),
            finish_reason=finish_reason,
            metadata={"model": payload.get("model", model)},
        )
