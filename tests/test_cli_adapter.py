from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.adapters.cli_subprocess import CLIAdapter
from ai_orchestrator.adapters.fake import FakeAdapter
from ai_orchestrator.config import load_config
from ai_orchestrator.errors import CapabilityError, ProviderUnavailableError, TimeoutError

from .helpers import write_config


class Recorder:
    """Collect emitted event names and payloads for assertions."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, event_type: str, payload: dict[str, Any]) -> None:
        self.events.append((event_type, payload))

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.events]


def _adapter(process: dict[str, Any], *, instance_id: str = "cli:default") -> CLIAdapter:
    return CLIAdapter(
        {"id": "cli", "type": "coding_cli", "adapter": "cli_subprocess"},
        {"id": instance_id, "process": process},
    )


def _python(script: str, *args: str, **process: Any) -> dict[str, Any]:
    return {"command": sys.executable, "args": ["-c", script, *args], **process}


def test_execute_sends_prompt_on_stdin_by_default() -> None:
    adapter = _adapter(_python("import sys; print('stdin:' + sys.stdin.read().strip())"))
    recorder = Recorder()

    result = adapter.execute(AdapterRequest("hello stdin"), recorder)

    assert result.output.strip() == "stdin:hello stdin"
    assert result.finish_reason == "stop"
    assert result.usage == {}
    assert result.native_request_id is None
    assert result.metadata["exit_code"] == 0
    assert recorder.names == ["attempt.started", "process.started", "process.completed"]
    assert recorder.events[0][1]["input_mode"] == "stdin"


def test_execute_substitutes_prompt_placeholder_in_args() -> None:
    adapter = _adapter(
        _python("import sys; print(sys.argv[1])", "{prompt}")
    )
    recorder = Recorder()

    result = adapter.execute(AdapterRequest("hello arg"), recorder)

    assert result.output.strip() == "hello arg"
    assert recorder.events[0][1]["input_mode"] == "arg"
    assert recorder.events[1][1]["args"][-1] == "hello arg"


def test_execute_appends_prompt_when_arg_mode_has_no_placeholder() -> None:
    adapter = _adapter(_python("import sys; print(sys.argv[1])", input_mode="arg"))
    recorder = Recorder()

    result = adapter.execute(AdapterRequest("appended"), recorder)

    assert result.output.strip() == "appended"
    assert recorder.events[1][1]["args"][-1] == "appended"


def test_execute_runs_in_request_workspace() -> None:
    adapter = _adapter(_python("import os; print(os.getcwd())"))

    result = adapter.execute(AdapterRequest("where", workspace=str(Path.cwd())), Recorder())

    assert Path(result.output.strip()).resolve() == Path.cwd().resolve()


def test_execute_falls_back_to_process_cwd(tmp_path: Path) -> None:
    adapter = _adapter(_python("import os; print(os.getcwd())", cwd=str(tmp_path)))

    result = adapter.execute(AdapterRequest("where"), Recorder())

    assert Path(result.output.strip()).resolve() == tmp_path.resolve()


def test_execute_captures_stdout_separately_from_stderr() -> None:
    adapter = _adapter(
        _python("import sys; print('out'); sys.stderr.write('diagnostic')")
    )

    result = adapter.execute(AdapterRequest("split"), Recorder())

    assert result.output.strip() == "out"
    assert result.metadata["stderr_preview"] == "diagnostic"


def test_execute_nonzero_exit_raises_provider_unavailable() -> None:
    adapter = _adapter(
        _python("import sys; sys.stderr.write('boom'); sys.exit(3)")
    )
    recorder = Recorder()

    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.execute(AdapterRequest("fail"), recorder)

    assert excinfo.value.detail["exit_code"] == 3
    assert "boom" in excinfo.value.detail["stderr_preview"]
    assert recorder.names[-1] == "process.failed"


def test_execute_timeout_uses_process_override() -> None:
    adapter = _adapter(_python("import time; time.sleep(10)", timeout_seconds=0.2))
    recorder = Recorder()

    with pytest.raises(TimeoutError) as excinfo:
        adapter.execute(AdapterRequest("slow"), recorder)

    assert excinfo.value.detail["timeout_seconds"] == 0.2
    assert recorder.names == ["attempt.started", "process.started", "process.failed"]
    assert recorder.events[-1][1]["reason"] == "timeout"


def test_execute_missing_command_raises_provider_unavailable() -> None:
    adapter = _adapter({"command": "definitely-not-installed-cli-xyz"})
    recorder = Recorder()

    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.execute(AdapterRequest("hello"), recorder)

    assert excinfo.value.detail["command"] == "definitely-not-installed-cli-xyz"
    assert recorder.names == []


def test_execute_honours_success_exit_codes() -> None:
    adapter = _adapter(
        _python("print('ok'); raise SystemExit(4)", success_exit_codes=[0, 4])
    )

    result = adapter.execute(AdapterRequest("custom"), Recorder())

    assert result.output.strip() == "ok"
    assert result.metadata["exit_code"] == 4
    assert result.finish_reason == "stop"


def test_execute_rejects_unknown_input_mode() -> None:
    adapter = _adapter(_python("print('x')", input_mode="telepathy"))

    with pytest.raises(CapabilityError):
        adapter.execute(AdapterRequest("hello"), Recorder())


def test_health_probes_version_and_reports_healthy() -> None:
    adapter = _adapter({"command": sys.executable})

    result = adapter.health()

    assert result.status == "healthy"
    assert result.detail


def test_health_reports_unavailable_on_nonzero_probe() -> None:
    adapter = _adapter(
        {
            "command": sys.executable,
            "health_args": ["-c", "import sys; sys.stderr.write('nope'); sys.exit(2)"],
        }
    )

    result = adapter.health()

    assert result.status == "unavailable"
    assert "exit code 2" in result.detail
    assert "nope" in result.detail


def test_health_reports_unavailable_when_command_missing() -> None:
    adapter = _adapter({"command": "definitely-not-installed-cli-xyz"})

    result = adapter.health()

    assert result.status == "unavailable"
    assert "not found" in result.detail


def test_health_reports_unavailable_when_command_unset() -> None:
    assert _adapter({}).health().status == "unavailable"


def test_env_values_never_appear_in_events_or_errors() -> None:
    secret = "literal-env-secret-value-123"
    adapter = _adapter(
        _python(
            "import os, sys; assert os.environ['CLI_SESSION_TOKEN']; "
            "sys.stderr.write('auth failed'); sys.exit(2)",
            env={"CLI_SESSION_TOKEN": secret},
        )
    )
    recorder = Recorder()

    with pytest.raises(ProviderUnavailableError) as excinfo:
        adapter.execute(AdapterRequest("leak check"), recorder)

    rendered = repr(recorder.events) + repr(excinfo.value.detail) + str(excinfo.value)
    assert secret not in rendered


def test_env_values_never_appear_in_health_detail() -> None:
    secret = "literal-env-secret-value-123"
    adapter = _adapter(
        {
            "command": sys.executable,
            "health_args": ["-c", "import sys; sys.exit(1)"],
            "env": {"CLI_SESSION_TOKEN": secret},
        }
    )

    assert secret not in adapter.health().detail


def test_adapter_contract_matches_fake() -> None:
    cli = _adapter(_python("print('x')"))
    fake = FakeAdapter({"id": "fake"}, {"id": "fake:default"})

    assert cli.name == "cli_subprocess"
    assert cli.describe()["operations"] == fake.describe()["operations"]
    assert cli.describe()["adapter"] == "cli_subprocess"


def test_process_section_loads_from_toml(tmp_path: Path) -> None:
    config_path = write_config(
        tmp_path / "config.toml",
        [{"id": "cli", "type": "coding_cli", "adapter": "cli_subprocess", "enabled": True}],
        [
            {
                "id": "cli:default",
                "resource_id": "cli",
                "enabled": True,
                "process": {
                    "command": sys.executable,
                    "args": ["-c", "print('from-config')"],
                    "timeout_seconds": 5,
                },
            }
        ],
    )
    config = load_config(config_path)
    resource = config.resource("cli")
    instance = config.instance("cli:default")
    assert resource is not None and instance is not None

    adapter = CLIAdapter(
        {"id": resource.id, "type": resource.type, "adapter": resource.adapter},
        {"id": instance.id, "process": instance.process},
    )

    result = adapter.execute(AdapterRequest("hello"), Recorder())

    assert result.output.strip() == "from-config"
    assert adapter.health().status == "healthy"
