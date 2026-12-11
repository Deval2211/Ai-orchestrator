from __future__ import annotations

from pathlib import Path

import pytest

from ai_orchestrator.config import load_config
from ai_orchestrator.errors import NoEligibleResourceError
from ai_orchestrator.router import Requirements

from .helpers import build_service, fake_instance, fake_resource, write_config


def test_chooses_smallest_capable_resource(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("large", tier=8), fake_resource("small", tier=2)],
        [fake_instance("large"), fake_instance("small")],
    )
    plan = service.plan_task("Summarize the README")
    assert plan["chosen"]["provider_instance_id"] == "small:default"
    assert plan["approval_required"] is False


def test_disabled_resource_is_ineligible_with_reason(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("off", enabled=False)],
        [fake_instance("off")],
    )
    with pytest.raises(NoEligibleResourceError) as excinfo:
        service.plan_task("Summarize the README")
    reasons = excinfo.value.detail["candidates"][0]["reasons"]
    assert any("disabled" in reason for reason in reasons)


def test_confidential_input_requires_suitable_privacy(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("unknown-privacy", privacy="unknown")],
        [fake_instance("unknown-privacy")],
    )
    with pytest.raises(NoEligibleResourceError) as excinfo:
        service.plan_task(
            "Summarize a confidential document",
            requirements={"confidentiality": "confidential"},
        )
    reasons = excinfo.value.detail["candidates"][0]["reasons"]
    assert any("confidential" in reason for reason in reasons)


def test_missing_verified_capability_is_ineligible(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("no-vision", features={"streaming": True})],
        [fake_instance("no-vision")],
    )
    with pytest.raises(NoEligibleResourceError) as excinfo:
        service.plan_task("Read this image", requirements={"features": {"vision": True}})
    reasons = excinfo.value.detail["candidates"][0]["reasons"]
    assert any("vision" in reason for reason in reasons)


def test_external_write_requires_approval(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    plan = service.plan_task(
        "Publish the release notes", requirements={"external_write": True}
    )
    assert plan["approval_required"] is True
    assert plan["approval_reasons"]


def test_preferred_instance_is_respected(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("a", tier=1), fake_resource("b", tier=2)],
        [fake_instance("a"), fake_instance("b")],
    )
    plan = service.plan_task(
        "Summarize the README", requirements={"preferred_instance": "b:default"}
    )
    assert plan["chosen"]["provider_instance_id"] == "b:default"


def test_inference_uses_explicit_requirements_when_present() -> None:
    requirements = Requirements.from_dict(
        {"domains": ["code"], "confidentiality": "confidential"}, "anything"
    )
    assert requirements.domains == ("code",)
    assert requirements.confidentiality == "confidential"


def test_removed_resource_is_tombstoned_not_deleted(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource("old")], [fake_instance("old")])
    assert service.list_resources()[0]["enabled"] is True

    config_path = write_config(
        tmp_path / "config.toml", [fake_resource("new")], [fake_instance("new")]
    )

    rebuilt = type(service)(load_config(config_path))
    resources = {resource["id"]: resource for resource in rebuilt.list_resources()}
    assert resources["old"]["enabled"] is False
    assert resources["new"]["enabled"] is True
    assert rebuilt.plan_task("Summarize the README")["chosen"]["provider_instance_id"] == "new:default"
