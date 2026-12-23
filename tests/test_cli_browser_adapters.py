"""Tests for the CLI subprocess and browser scaffold adapters."""

from __future__ import annotations

import os
import sys

import pytest

from ai_orchestrator.adapters import build_adapter
from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.errors import AdapterError, TimeoutError
from ai_orchestrator.privacy.redact import REDACTED


def make_cli(command):
    return build_adapter(
        {"id": "cli-res", "adapter": "cli_subprocess"},
        {"id": "cli:1", "endpoint": {"command": command}},
    )


def test_cli_captures_stdout_and_stderr_as_bounded_text():
    adapter = make_cli(
        [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper()); sys.stderr.write('note sk-abcdef0123456789abcd')"]
    )
    events = []
    result = adapter.execute(AdapterRequest("hello"), lambda t, p: events.append((t, p)))
    assert result.output == "HELLO"
    assert result.finish_reason == "stop"
    assert REDACTED in result.metadata["stderr"]
    assert result.raw_ref and result.provider_request_id == result.native_request_id
    assert events and events[0][0] == "message.completed"
    assert adapter.health().status == "healthy"


def test_cli_nonzero_exit_maps_provider_error():
    adapter = make_cli([sys.executable, "-c", "import sys; sys.stderr.write('oops'); sys.exit(3)"])
    with pytest.raises(AdapterError) as exc:
        adapter.execute(AdapterRequest("hello"), lambda *_: None)
    assert exc.value.error_class == "provider_error"
    assert exc.value.detail["exit_code"] == 3
    assert "oops" in exc.value.detail["stderr"]


def test_cli_timeout_terminates_owned_process_group(tmp_path, monkeypatch):
    pid_file = tmp_path / "pids.txt"
    script = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(sys.argv[1], 'w').write(f'{os.getpid()} {child.pid}')\n"
        "time.sleep(60)\n"
    )
    adapter = make_cli([sys.executable, "-c", script, str(pid_file)])
    import ai_orchestrator.adapters.cli as cli_module

    spawned = []
    real_popen = cli_module.subprocess.Popen
    monkeypatch.setattr(
        cli_module.subprocess,
        "Popen",
        lambda *args, **kwargs: spawned.append(real_popen(*args, **kwargs)) or spawned[-1],
    )
    with pytest.raises(TimeoutError):
        adapter.execute(AdapterRequest("hi", timeout_seconds=0.3), lambda *_: None)

    assert spawned and spawned[0].returncode is not None
    parent_pid, child_pid = map(int, pid_file.read_text().split())
    for pid in (parent_pid, child_pid):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_browser_scaffold_declares_manual_auth_and_unimplemented():
    adapter = build_adapter(
        {"id": "browser-res", "adapter": "browser"},
        {"id": "browser:1", "endpoint": {"manual_auth": True}},
    )
    assert adapter.start().status == "manual_auth_required"
    assert adapter.health().status == "manual_auth_required"
    with pytest.raises(AdapterError) as exc:
        adapter.invoke(AdapterRequest("browse"))
    assert exc.value.error_class == "not_implemented"

    echo = build_adapter(
        {"id": "browser-res", "adapter": "browser"},
        {"id": "browser:2", "endpoint": {"mode": "echo"}},
    )
    assert echo.health().status == "unknown"
    result = echo.execute(AdapterRequest("echo me"), lambda *_: None)
    assert result.output == "echo me"
    assert result.finish_reason == "stop"
