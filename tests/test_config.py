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
