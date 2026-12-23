"""CLI entry smoke tests against the relocated config and store closure."""

from __future__ import annotations

import subprocess
import sys

from ai_orchestrator.__main__ import main

CONFIG = """
[orchestrator]
db_path = "{db_path}"
artifact_dir = "{artifact_dir}"

[[resources]]
id = "fake-api"
type = "llm_api"
adapter = "fake"

[[provider_instances]]
id = "fake-api:default"
resource_id = "fake-api"

[provider_instances.auth]
secret_refs = []
"""


def make_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        CONFIG.format(db_path=tmp_path / "db.sqlite", artifact_dir=tmp_path / "artifacts"),
        encoding="utf-8",
    )
    return path


def test_health_before_init_fails_without_creating_db(tmp_path, capsys):
    path = make_config(tmp_path)
    assert main(["--config", str(path), "health"]) == 1
    assert not (tmp_path / "db.sqlite").exists()
    assert "not initialized" in capsys.readouterr().err


def test_init_then_health_ok(tmp_path, capsys):
    path = make_config(tmp_path)
    assert main(["--config", str(path), "init"]) == 0
    assert (tmp_path / "db.sqlite").exists()
    assert (tmp_path / "artifacts").is_dir()
    assert "schema v4" in capsys.readouterr().out

    assert main(["--config", str(path), "health"]) == 0
    out = capsys.readouterr().out
    assert "valid" in out
    assert "schema v4" in out
    assert "1 (1 instances)" in out


def test_missing_config_returns_clean_error(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "missing.toml"), "health"]) == 1
    assert "configuration file not found" in capsys.readouterr().err


def test_module_entrypoint_runs(tmp_path):
    path = make_config(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "ai_orchestrator", "--config", str(path), "init"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "schema v4" in result.stdout
