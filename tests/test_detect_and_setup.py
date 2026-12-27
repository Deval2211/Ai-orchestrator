"""CLI detection and secret-free setup helper tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from ai_orchestrator.__main__ import main
from ai_orchestrator.config.detect import (
    CliDetection,
    detection_to_json,
    format_detection_table,
)
from ai_orchestrator.config.schema import load_config


def _make_starter_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
[orchestrator]
db_path = "{tmp_path / 'db.sqlite'}"
artifact_dir = "{tmp_path / 'artifacts'}"

[[resources]]
id = "fake-api"
type = "llm_api"
adapter = "fake"

[[provider_instances]]
id = "fake-api:default"
resource_id = "fake-api"

[provider_instances.auth]
secret_refs = []
""",
        encoding="utf-8",
    )
    return path


def test_detect_json_and_table(tmp_path, capsys):
    assert main(["--config", str(_make_starter_config(tmp_path)), "detect", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    names = {item["name"] for item in data["clis"]}
    assert {"opencode", "kiro", "claude", "codex", "gemini", "aider", "pi", "qwen"} <= names
    assert all("found" in item for item in data["clis"])
    assert isinstance(data["extra_path_executables"], list)

    assert main(["--config", str(_make_starter_config(tmp_path)), "detect", "--name", "opencode"]) == 0
    out = capsys.readouterr().out
    assert "opencode" in out
    assert format_detection_table([CliDetection(name="x", command="x", found=False)])


def test_setup_openai_stores_only_secret_ref(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("MY_TEST_API_KEY", "super-secret-value-123")
    path = _make_starter_config(tmp_path)
    assert (
        main(
            [
                "--config",
                str(path),
                "setup",
                "--add-openai",
                "--non-interactive",
                "--resource-id",
                "groq-api",
                "--instance-id",
                "groq-api:default",
                "--base-url",
                "https://api.groq.com/openai/v1",
                "--model",
                "llama-3.3-70b-versatile",
                "--secret-env",
                "MY_TEST_API_KEY",
                "--domains",
                "general, coding",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "env:MY_TEST_API_KEY" in out
    assert "super-secret-value-123" not in out
    text = path.read_text(encoding="utf-8")
    assert "super-secret-value-123" not in text
    assert 'secret_refs = ["env:MY_TEST_API_KEY"]' in text

    config = load_config(path)
    instance = config.instance("groq-api:default")
    assert instance is not None
    assert instance.secret_refs == ["env:MY_TEST_API_KEY"]
    assert instance.endpoint["base_url"] == "https://api.groq.com/openai/v1"


def test_setup_rejects_duplicate_ids(tmp_path):
    path = _make_starter_config(tmp_path)
    args = [
        "--config", str(path), "setup", "--add-openai", "--non-interactive",
        "--resource-id", "fake-api", "--instance-id", "fake-api:default",
        "--base-url", "https://api.example.com/v1", "--model", "m",
        "--secret-env", "API_KEY",
    ]
    result = subprocess.run(
        [sys.executable, "-m", "ai_orchestrator", *args],
        capture_output=True,
        text=True,
        env={**os.environ, "AI_ORCHESTRATOR_CONFIG": str(path)},
        check=False,
    )
    assert result.returncode != 0
    assert "already exists" in result.stderr


def test_setup_cli_and_config_validates(tmp_path, capsys):
    path = _make_starter_config(tmp_path)
    assert (
        main(
            [
                "--config",
                str(path),
                "setup",
                "--add-cli",
                "--non-interactive",
                "--resource-id",
                "opencode-cli",
                "--instance-id",
                "opencode-cli:default",
                "--cli-command",
                "opencode run --format json",
            ]
        )
        == 0
    )
    capsys.readouterr()
    config = load_config(path)
    instance = config.instance("opencode-cli:default")
    assert instance is not None
    assert instance.process["command"] == ["opencode", "run", "--format", "json"]
    assert instance.process["input_mode"] == "arg"
    assert config.resource("opencode-cli") is not None


def test_scan_path_extra_uses_token_boundaries(tmp_path, monkeypatch):
    from ai_orchestrator.config.detect import scan_path_extra

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("copilot", "xcursorgen", "my-opencode-cli", "ping"):
        (bin_dir / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    found = {Path(p).name for p in scan_path_extra()}
    assert "copilot" in found
    assert "my-opencode-cli" in found
    assert "xcursorgen" not in found
    assert "ping" not in found
