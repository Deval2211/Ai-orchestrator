"""Tests for the OpenAI-compatible chat.completions adapter (offline httpx transport)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from ai_orchestrator.adapters import openai_compatible as oa
from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.errors import (
    AuthenticationError,
    QuotaExhaustedError,
    RateLimitedError,
)
from ai_orchestrator.privacy.redact import REDACTED


def make_adapter(monkeypatch, handler, *, base_url="https://api.example.test/v1", refs=None):
    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        oa,
        "httpx",
        SimpleNamespace(
            Client=lambda **kwargs: real_client(transport=transport, **kwargs),
            HTTPError=httpx.HTTPError,
            TimeoutException=httpx.TimeoutException,
        ),
    )
    if refs is None:
        refs = ["env:TEST_ADAPTER_KEY"]
    monkeypatch.setenv("TEST_ADAPTER_KEY", "sk-testsecret0123456789abcdef")
    instance = {
        "id": "openai:1",
        "auth": {"secret_refs": refs},
        "endpoint": {"base_url": base_url, "model": "test-model"},
    }
    return oa.OpenAICompatibleAdapter({"id": "openai"}, instance)


def test_success_returns_bounded_redacted_response(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        seen["json"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"x-request-id": "native-42"},
            json={
                "id": "chatcmpl-42",
                "choices": [
                    {"message": {"role": "assistant", "content": "hello sk-abcdef0123456789abcd"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 5},
            },
        )

    adapter = make_adapter(monkeypatch, handler)
    events = []
    result = adapter.execute(AdapterRequest("say hi"), lambda t, p: events.append((t, p)))

    assert seen["auth"] == "Bearer sk-testsecret0123456789abcdef"
    assert seen["url"] == "https://api.example.test/v1/chat/completions"
    assert seen["json"] == {
        "model": "test-model",
        "messages": [{"role": "user", "content": "say hi"}],
    }
    assert REDACTED in result.output
    assert "sk-abcdef0123456789abcd" not in result.output
    assert result.finish_reason == "stop"
    assert result.usage == {"prompt_tokens": 3, "completion_tokens": 5}
    assert result.native_request_id == result.provider_request_id == "native-42"
    assert result.raw_ref and "chatcmpl-42" in result.raw_ref
    assert "sk-testsecret0123456789abcdef" not in result.raw_ref
    assert events and events[0][0] == "message.completed"


def test_429_maps_rate_limited_with_retry_after(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"retry-after": "7"},
            json={"error": {"message": "slow down", "retry_after": 7}},
        )

    adapter = make_adapter(monkeypatch, handler)
    with pytest.raises(RateLimitedError) as exc:
        adapter.execute(AdapterRequest("say hi"), lambda *_: None)
    assert exc.value.error_class == "rate_limited"
    assert exc.value.detail["retry_after"] == "7"


def test_402_maps_quota_exhausted_with_reset_at(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            402,
            json={"error": {"message": "quota reached", "reset_at": "2026-12-23T00:00:00Z"}},
        )

    adapter = make_adapter(monkeypatch, handler)
    with pytest.raises(QuotaExhaustedError) as exc:
        adapter.execute(AdapterRequest("say hi"), lambda *_: None)
    assert exc.value.error_class == "quota_exhausted"
    assert exc.value.detail["reset_at"] == "2026-12-23T00:00:00Z"


@pytest.mark.parametrize("status", [401, 403])
def test_401_403_map_authentication(monkeypatch, status):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "bad key"}})

    adapter = make_adapter(monkeypatch, handler)
    with pytest.raises(AuthenticationError) as exc:
        adapter.execute(AdapterRequest("say hi"), lambda *_: None)
    assert exc.value.error_class == "authentication"


def test_other_http_error_maps_provider_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    adapter = make_adapter(monkeypatch, handler)
    with pytest.raises(oa.errors.AdapterError) as exc:
        adapter.execute(AdapterRequest("say hi"), lambda *_: None)
    assert exc.value.error_class == "provider_error"


def test_health_uses_models_endpoint_and_falls_back_to_unknown(monkeypatch):
    def ok(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.example.test/v1/models"
        return httpx.Response(200, json={"data": [{"id": "test-model"}]})

    adapter = make_adapter(monkeypatch, ok)
    health = adapter.health()
    assert health.status == "healthy"
    assert health.catalog == {"models": ["test-model"]}

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    adapter = make_adapter(monkeypatch, failing)
    assert adapter.health().status == "unknown"
