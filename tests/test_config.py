"""Regression tests for the relocated configuration schema."""

from __future__ import annotations

import pytest

from ai_orchestrator.config.schema import (
    OrchestratorConfig,
    ProviderInstanceConfig,
    ResourceConfig,
    load_config,
    save_config_file,
    save_config_text,
)
from ai_orchestrator.errors import ConfigError

MINIMAL_TOML = """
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


def write_config(tmp_path, text: str):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_are_loaded(tmp_path):
    path = write_config(
        tmp_path,
        MINIMAL_TOML.format(db_path=tmp_path / "db.sqlite", artifact_dir=tmp_path / "art"),
    )
    config = load_config(path)
    assert config.limits.max_attempts == 3
    assert config.limits.hard_ceiling == 5
    assert config.failure_policy.cooldown_seconds == (60.0, 300.0, 1800.0)
    assert config.failure_policy.jitter_max == 0.2
    assert config.routing.ranking_source == "deterministic"
    assert config.resource("fake-api").adapter == "fake"
    assert config.provider_instances[0].secret_refs == []


def test_config_overrides_and_roundtrip(tmp_path):
    db = tmp_path / "db.sqlite"
    text = (
        MINIMAL_TOML.format(db_path=db, artifact_dir=tmp_path / "art")
        + """
[limits]
max_attempts = 2
hard_ceiling = 4

[failure_policy]
cooldown_seconds = [1, 2]
jitter_max = 0.0
quota_disables_account = false

[routing]
ranking_source = "julia"
"""
    )
    path = write_config(tmp_path, text)
    config = load_config(path)
    assert config.limits.max_attempts == 2
    assert config.limits.hard_ceiling == 4
    assert config.failure_policy.cooldown_seconds == (1.0, 2.0)
    assert config.routing.ranking_source == "julia"

    saved = save_config_file(config)
    reloaded = load_config(saved.source_path)
    assert reloaded.limits == config.limits
    assert reloaded.failure_policy == config.failure_policy
    assert reloaded.routing == config.routing
    assert reloaded.resource("fake-api") == config.resource("fake-api")


def test_raw_secret_is_rejected(tmp_path):
    path = write_config(
        tmp_path,
        MINIMAL_TOML.format(db_path=tmp_path / "db.sqlite", artifact_dir=tmp_path / "art")
        + '\n[provider_instances.endpoint]\nbase_url = "https://example.test/sk-abcdefghijklmnopqrstuv"\n',
    )
    with pytest.raises(ConfigError, match="raw secret"):
        load_config(path)


def test_invalid_secret_reference_is_rejected():
    with pytest.raises(ConfigError, match="invalid secret reference"):
        ProviderInstanceConfig.from_dict(
            {"id": "inst", "resource_id": "res", "auth": {"secret_refs": ["plain-text-key"]}}
        )


def test_invalid_limits_rejected(tmp_path):
    path = write_config(
        tmp_path,
        MINIMAL_TOML.format(db_path=tmp_path / "db.sqlite", artifact_dir=tmp_path / "art")
        + "\n[limits]\nmax_attempts = 6\nhard_ceiling = 5\n",
    )
    with pytest.raises(ConfigError, match="hard_ceiling"):
        load_config(path)


def test_save_config_text_keeps_previous_file_on_invalid_input(tmp_path):
    path = write_config(
        tmp_path,
        MINIMAL_TOML.format(db_path=tmp_path / "db.sqlite", artifact_dir=tmp_path / "art"),
    )
    original = path.read_text(encoding="utf-8")
    with pytest.raises(ConfigError):
        save_config_text("not = [valid toml", path)
    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob(".config.toml.tmp"))


def test_resource_config_validation():
    with pytest.raises(ConfigError, match="unknown type"):
        ResourceConfig.from_dict({"id": "x", "type": "bogus", "adapter": "fake"})
    with pytest.raises(ConfigError, match="unknown adapter"):
        ResourceConfig.from_dict({"id": "x", "type": "llm_api", "adapter": "bogus"})
