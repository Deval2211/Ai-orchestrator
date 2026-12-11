from __future__ import annotations

import httpx
import pytest

from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.adapters.openai_compatible import OpenAICompatibleAdapter
from ai_orchestrator.errors import AuthenticationError, RateLimitedError


class StubResponse:
    def __init__(self, status_code: int, payload: dict | None = None, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


class StubClient:
    response: StubResponse
    requests: list[tuple[str, str]] = []

    def __init__(self, timeout=None):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, headers=None):
        StubClient.requests.append(("GET", url))
        return StubClient.response

    def post(self, url, headers=None, json=None):
        StubClient.requests.append(("POST", url))
        return StubClient.response


def _adapter() -> OpenAICompatibleAdapter:
    return OpenAICompatibleAdapter(
        {"id": "api", "adapter": "openai_compatible"},
        {
            "id": "api:default",
            "auth": {"secret_refs": []},
            "endpoint": {"base_url": "https://example.test/v1", "model": "test-model"},
        },
    )


def test_health_uses_models_endpoint_only(monkeypatch: pytest.MonkeyPatch) -> None:
    StubClient.requests = []
    StubClient.response = StubResponse(200, {"data": [{"id": "test-model"}]})
    monkeypatch.setattr(httpx, "Client", StubClient)

    result = _adapter().health()
    assert result.status == "healthy"
    assert result.catalog["models"] == ["test-model"]
    assert StubClient.requests == [("GET", "https://example.test/v1/models")]


def test_health_maps_auth_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    StubClient.response = StubResponse(401)
    monkeypatch.setattr(httpx, "Client", StubClient)
    assert _adapter().health().status == "authentication_required"


def test_execute_parses_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    StubClient.response = StubResponse(
        200,
        {
            "id": "req-1",
            "model": "test-model",
            "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        },
    )
    monkeypatch.setattr(httpx, "Client", StubClient)
    events: list[str] = []
    result = _adapter().execute(
        AdapterRequest("say hello", timeout_seconds=5), lambda name, payload: events.append(name)
    )
    assert result.output == "hello"
    assert result.usage["completion_tokens"] == 2
    assert events == ["attempt.started", "message.completed"]


def test_execute_maps_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    StubClient.response = StubResponse(429, headers={"retry-after": "30"})
    monkeypatch.setattr(httpx, "Client", StubClient)
    with pytest.raises(RateLimitedError) as excinfo:
        _adapter().execute(AdapterRequest("hello", timeout_seconds=5), lambda *_: None)
    assert excinfo.value.detail["retry_after"] == "30"


def test_execute_maps_auth_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    StubClient.response = StubResponse(401)
    monkeypatch.setattr(httpx, "Client", StubClient)
    with pytest.raises(AuthenticationError):
        _adapter().execute(AdapterRequest("hello", timeout_seconds=5), lambda *_: None)
