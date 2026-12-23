"""OpenAI-compatible chat.completions adapter over httpx."""

from __future__ import annotations

from typing import Any

import httpx

from .. import errors
from ..config.schema import resolve_secret_ref
from ..privacy.redact import bound_text, redact
from ..util import dumps, new_id
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult

MAX_OUTPUT_BYTES = 65_536
MAX_RAW_BYTES = 4_096


class OpenAICompatibleAdapter(Adapter):
    name = "openai_compatible"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        auth = self.instance.get("auth") or {}
        refs = auth.get("secret_refs") or []
        key = resolve_secret_ref(str(refs[0])) if refs else auth.get("authorization")
        if key:
            value = str(key)
            headers["Authorization"] = (
                value if value.lower().startswith("bearer ") else f"Bearer {value}"
            )
        return headers

    def _base_url(self) -> str:
        return str(self.endpoint.get("base_url") or "").rstrip("/")

    @staticmethod
    def _error_detail(response: httpx.Response) -> dict[str, Any]:
        detail: dict[str, Any] = {}
        headers = response.headers
        retry_after = headers.get("retry-after") or headers.get("x-ratelimit-reset-after")
        reset_at = headers.get("x-quota-reset-at") or headers.get("x-ratelimit-reset")
        try:
            body = response.json()
        except ValueError:
            body = {}
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            retry_after = retry_after or err.get("retry_after")
            reset_at = reset_at or err.get("reset_at") or err.get("quota_reset_at")
            if err.get("message"):
                detail["message"] = redact(str(err["message"]))[:500]
        if retry_after is not None:
            detail["retry_after"] = retry_after
        if reset_at is not None:
            detail["reset_at"] = reset_at
        return detail

    @classmethod
    def _raise_error(cls, response: httpx.Response) -> None:
        status = response.status_code
        detail = cls._error_detail(response)
        error_cls = {
            401: errors.AuthenticationError,
            402: errors.QuotaExhaustedError,
            403: errors.AuthenticationError,
            429: errors.RateLimitedError,
        }.get(status, errors.AdapterError)
        excerpt, _ = bound_text(redact(response.text), 500)
        message = detail.get("message") or excerpt or "request failed"
        raise error_cls(f"openai_compatible HTTP {status}: {message}", detail=detail)

    def health(self) -> HealthResult:
        base_url = self._base_url()
        if not base_url:
            return HealthResult("unknown", "missing endpoint.base_url")
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(f"{base_url}/models", headers=self._headers())
        except httpx.HTTPError as exc:
            return HealthResult("unknown", redact(str(exc))[:200])
        if response.status_code >= 400:
            return HealthResult("unknown", f"models endpoint HTTP {response.status_code}")
        try:
            body = response.json()
            models = [
                str(item["id"])
                for item in (body.get("data") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            catalog = {"models": models}
        except ValueError:
            catalog = {}
        return HealthResult("healthy", "models reachable", catalog=catalog)

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        base_url = self._base_url()
        if not base_url:
            raise errors.AdapterError("openai_compatible endpoint missing base_url")
        model = request.model or self.endpoint.get("model")
        if not model:
            raise errors.AdapterError("openai_compatible endpoint missing model")
        payload = {
            "model": str(model),
            "messages": [{"role": "user", "content": request.prompt}],
        }
        try:
            with httpx.Client(timeout=request.timeout_seconds) as client:
                response = client.post(
                    f"{base_url}/chat/completions", json=payload, headers=self._headers()
                )
        except httpx.TimeoutException as exc:
            raise errors.TimeoutError(f"openai_compatible timeout: {exc}") from exc
        except httpx.HTTPError as exc:
            raise errors.ProviderUnavailableError(f"openai_compatible transport error: {exc}") from exc
        if response.status_code >= 400:
            self._raise_error(response)
        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise errors.AdapterError("openai_compatible response missing chat completion") from exc

        output, truncated = bound_text(redact(str(content)), MAX_OUTPUT_BYTES)
        provider_id = str(
            response.headers.get("x-request-id")
            or body.get("id")
            or new_id("req")
        )
        raw_ref, _ = bound_text(redact(dumps(body)), MAX_RAW_BYTES)
        usage = body.get("usage") or {}
        emit(
            "message.completed",
            {"characters": len(output), "preview": output[:200], "truncated": truncated},
        )
        return ExecutionResult(
            output=output,
            usage=usage if isinstance(usage, dict) else {},
            native_request_id=provider_id,
            finish_reason=choice.get("finish_reason"),
            metadata={"raw_ref": raw_ref, "provider_request_id": provider_id},
        )
