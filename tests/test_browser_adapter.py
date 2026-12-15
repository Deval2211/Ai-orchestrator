from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ai_orchestrator.adapters import browser as browser_module
from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.adapters.browser import BrowserAdapter
from ai_orchestrator.errors import CapabilityError


def _adapter(process: dict[str, Any]) -> BrowserAdapter:
    return BrowserAdapter(
        {"id": "browser", "type": "browser_ai", "adapter": "browser"},
        {"id": "browser:default", "process": process},
    )


def _with_playwright(monkeypatch: pytest.MonkeyPatch, available: bool) -> None:
    monkeypatch.setattr(browser_module, "_playwright_available", lambda: available)


def test_health_unavailable_without_playwright(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, False)

    result = _adapter({"profile_dir": str(tmp_path)}).health()

    assert result.status == "unavailable"
    assert result.detail == "playwright is not installed"


def test_health_requires_profile_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_playwright(monkeypatch, True)

    result = _adapter({}).health()

    assert result.status == "unavailable"
    assert "profile_dir" in result.detail


def test_health_unavailable_when_profile_dir_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, True)

    result = _adapter({"profile_dir": str(tmp_path / "missing")}).health()

    assert result.status == "unavailable"
    assert "not found" in result.detail


def test_health_unavailable_when_profile_is_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, True)
    profile = tmp_path / "profile"
    profile.write_text("not a directory", encoding="utf-8")

    result = _adapter({"profile_dir": str(profile)}).health()

    assert result.status == "unavailable"
    assert "not a directory" in result.detail


def test_health_healthy_with_existing_profile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, True)

    result = _adapter({"profile_dir": str(tmp_path)}).health()

    assert result.status == "healthy"
    assert result.detail == "profile directory present"


def test_execute_requires_playwright(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, False)
    events: list[str] = []

    with pytest.raises(CapabilityError, match="playwright is not installed"):
        _adapter({"profile_dir": str(tmp_path)}).execute(
            AdapterRequest("hello"), lambda name, payload: events.append(name)
        )
    assert events == []


def test_execute_manual_auth_requires_visible_browser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, True)

    with pytest.raises(CapabilityError, match="manual auth requires a visible browser"):
        _adapter(
            {"profile_dir": str(tmp_path), "manual_auth": True, "headless": True}
        ).execute(AdapterRequest("hello"), lambda *_: None)


def test_execute_requires_profile_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    _with_playwright(monkeypatch, True)

    with pytest.raises(CapabilityError, match="profile_dir"):
        _adapter({"headless": False}).execute(AdapterRequest("hello"), lambda *_: None)


def test_execute_refuses_unimplemented_automation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_playwright(monkeypatch, True)
    events: list[str] = []

    with pytest.raises(
        CapabilityError, match="browser automation is not implemented in this build"
    ):
        _adapter({"profile_dir": str(tmp_path), "headless": False}).execute(
            AdapterRequest("hello"), lambda name, payload: events.append(name)
        )
    assert events == []


def test_describe_reports_profile_settings(tmp_path: Path) -> None:
    described = _adapter(
        {"profile_dir": str(tmp_path), "headless": False, "manual_auth": True}
    ).describe()

    assert described["adapter"] == "browser"
    assert described["profile_dir"] == str(tmp_path)
    assert described["headless"] is False
    assert described["manual_auth"] is True
