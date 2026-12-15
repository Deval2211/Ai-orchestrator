from __future__ import annotations

from pathlib import Path

import pytest

from ai_orchestrator.config import load_config
from ai_orchestrator.errors import ConfigError

from .helpers import fake_instance, fake_resource, write_config


def test_missing_config_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="configuration file not found"):
        load_config(tmp_path / "missing.toml")


def test_raw_secret_value_is_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path / "config.toml",
        [fake_resource()],
        [fake_instance(endpoint={"base_url": "https://example.test/v1", "api_key": "sk-" + "a" * 32})],
    )
    with pytest.raises(ConfigError, match="looks like a raw secret"):
        load_config(path)


def test_invalid_secret_reference_is_rejected(tmp_path: Path) -> None:
    instance = fake_instance()
    instance["auth"] = {"method": "api_key", "secret_refs": ["not-a-reference"]}
    path = write_config(tmp_path / "config.toml", [fake_resource()], [instance])
    with pytest.raises(ConfigError, match="invalid secret reference"):
        load_config(path)


def test_valid_config_loads(tmp_path: Path) -> None:
    path = write_config(tmp_path / "config.toml", [fake_resource()], [fake_instance()])
    config = load_config(path)
    assert config.resources[0].id == "fake-api"
    assert config.provider_instances[0].id == "fake-api:default"
    assert config.db_path == tmp_path / "orchestrator.db"


def test_unknown_resource_type_is_rejected(tmp_path: Path) -> None:
    resource = fake_resource()
    resource["type"] = "made_up"
    path = write_config(tmp_path / "config.toml", [resource], [fake_instance()])
    with pytest.raises(ConfigError, match="unknown type"):
        load_config(path)


def test_instance_requires_declared_resource(tmp_path: Path) -> None:
    path = write_config(
        tmp_path / "config.toml", [fake_resource()], [fake_instance(resource_id="other")]
    )
    with pytest.raises(ConfigError, match="unknown resource"):
        load_config(path)


def test_documented_defaults_are_loadable_config_values(tmp_path: Path) -> None:
    path = write_config(tmp_path / "config.toml", [fake_resource()], [fake_instance()])
    config = load_config(path)

    assert config.limits.max_attempts == 3
    assert config.limits.hard_ceiling == 5
    assert config.failure_policy.cooldown_seconds == (60.0, 300.0, 1800.0)
    assert config.failure_policy.jitter_max == 0.2
    assert config.failure_policy.quota_disables_account is True
    assert config.routing.ranking_source == "deterministic"


def test_config_overrides_limits_failure_policy_and_routing(tmp_path: Path) -> None:
    path = write_config(
        tmp_path / "config.toml",
        [fake_resource()],
        [fake_instance()],
        extra="""[limits]
max_attempts = 2
hard_ceiling = 4

[failure_policy]
cooldown_seconds = [5, 10, 20]
jitter_max = 0.0
quota_disables_account = false

[routing]
ranking_source = "julia"
""",
    )
    config = load_config(path)

    assert (config.limits.max_attempts, config.limits.hard_ceiling) == (2, 4)
    assert config.failure_policy.cooldown_seconds == (5.0, 10.0, 20.0)
    assert config.failure_policy.jitter_max == 0.0
    assert config.failure_policy.quota_disables_account is False
    assert config.routing.ranking_source == "julia"


@pytest.mark.parametrize(
    "extra, message",
    [
        ("[limits]\nmax_attempts = 0\n", "max_attempts must be at least 1"),
        ("[limits]\nmax_attempts = 6\nhard_ceiling = 5\n", "hard_ceiling must be greater"),
        ("[failure_policy]\ncooldown_seconds = []\n", "non-empty list"),
        ("[failure_policy]\ncooldown_seconds = [0]\n", "must be positive"),
        ("[failure_policy]\njitter_max = 1.0\n", "jitter_max must be in"),
        ("[routing]\nranking_source = \"magic\"\n", "ranking_source 'magic' is unsupported"),
    ],
)
def test_invalid_config_values_are_rejected(tmp_path: Path, extra: str, message: str) -> None:
    path = write_config(
        tmp_path / "config.toml", [fake_resource()], [fake_instance()], extra=extra
    )
    with pytest.raises(ConfigError, match=message):
        load_config(path)

