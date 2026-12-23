"""Declarative configuration loading and validation.

Configuration is the declared side of the registry: resources, provider
instances and local storage paths. Observed runtime state lives in SQLite.
Raw credentials are never accepted here -- only secret references such as
``env:OPENAI_API_KEY`` or ``file:/run/secrets/provider-key``.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..errors import ConfigError, SecretResolutionError
from ..privacy.redact import find_secret_patterns

_SECRET_REF = re.compile(r"^(env|file):[^\s]+$")

KNOWN_RESOURCE_TYPES = {
    "llm_api",
    "llm_gateway",
    "local_model_server",
    "coding_cli",
    "browser_profile",
    "browser_ai",
    "mcp_service",
}

KNOWN_ADAPTERS = {
    "fake",
    "openai_compatible",
    "openai",
    "cli_subprocess",
    "cli",
    "browser",
}

DEFAULT_TIMEOUT_SECONDS = 60.0

#: Documented, overridable defaults (v2 §11: defaults are config values, not hidden constants).
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_HARD_CEILING = 5
DEFAULT_COOLDOWN_SECONDS = (60.0, 300.0, 1800.0)
DEFAULT_JITTER_MAX = 0.2
DEFAULT_RANKING_SOURCE = "deterministic"
KNOWN_RANKING_SOURCES = {"deterministic", "julia"}



def default_config_path() -> Path:
    configured = os.environ.get("AI_ORCHESTRATOR_CONFIG")
    if configured:
        return Path(os.path.expanduser(os.path.expandvars(configured)))
    return Path.home() / ".config" / "ai-orchestrator" / "config.toml"


def _expand(value: str | None) -> str | None:
    if value is None:
        return None
    return os.path.expandvars(os.path.expanduser(str(value)))


def _as_bool(value, default: bool) -> bool:
    if value is None:
        return default
    return bool(value)


@dataclass(frozen=True)
class ResourceConfig:
    id: str
    type: str
    adapter: str
    enabled: bool = True
    capabilities: dict = field(default_factory=dict)
    privacy: dict = field(default_factory=dict)
    selection: dict = field(default_factory=dict)
    catalog: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict) -> "ResourceConfig":
        missing = [key for key in ("id", "type", "adapter") if not raw.get(key)]
        if missing:
            raise ConfigError(f"resource entry missing required field(s): {', '.join(missing)}")
        if raw["type"] not in KNOWN_RESOURCE_TYPES:
            raise ConfigError(
                f"resource {raw['id']!r} has unknown type {raw['type']!r}; "
                f"expected one of {sorted(KNOWN_RESOURCE_TYPES)}"
            )
        if str(raw["adapter"]) not in KNOWN_ADAPTERS:
            raise ConfigError(
                f"resource {raw['id']!r} has unknown adapter {raw['adapter']!r}; "
                f"expected one of {sorted(KNOWN_ADAPTERS)}"
            )
        return cls(
            id=str(raw["id"]),
            type=str(raw["type"]),
            adapter=str(raw["adapter"]),
            enabled=_as_bool(raw.get("enabled"), True),
            capabilities=dict(raw.get("capabilities") or {}),
            privacy=dict(raw.get("privacy") or {}),
            selection=dict(raw.get("selection") or {}),
            catalog=dict(raw.get("catalog") or {}),
        )


@dataclass(frozen=True)
class ProviderInstanceConfig:
    id: str
    resource_id: str
    enabled: bool = True
    auth: dict = field(default_factory=dict)
    environment: dict = field(default_factory=dict)
    process: dict = field(default_factory=dict)
    privacy_overrides: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)
    endpoint: dict = field(default_factory=dict)

    @property
    def secret_refs(self) -> list[str]:
        refs = self.auth.get("secret_refs") or []
        return [str(ref) for ref in refs]

    @classmethod
    def from_dict(cls, raw: dict) -> "ProviderInstanceConfig":
        missing = [key for key in ("id", "resource_id") if not raw.get(key)]
        if missing:
            raise ConfigError(
                f"provider instance entry missing required field(s): {', '.join(missing)}"
            )
        auth = dict(raw.get("auth") or {})
        refs = auth.get("secret_refs") or []
        if not isinstance(refs, list):
            raise ConfigError(f"provider instance {raw['id']!r}: auth.secret_refs must be a list")
        for ref in refs:
            if not isinstance(ref, str) or not _SECRET_REF.match(ref):
                raise ConfigError(
                    f"provider instance {raw['id']!r}: invalid secret reference {ref!r}; "
                    "expected env:NAME or file:PATH (never a raw credential)"
                )
        return cls(
            id=str(raw["id"]),
            resource_id=str(raw["resource_id"]),
            enabled=_as_bool(raw.get("enabled"), True),
            auth=auth,
            environment=dict(raw.get("environment") or {}),
            process=dict(raw.get("process") or {}),
            privacy_overrides=dict(raw.get("privacy_overrides") or {}),
            limits=dict(raw.get("limits") or {}),
            endpoint=dict(raw.get("endpoint") or {}),
        )


@dataclass(frozen=True)
class LimitsConfig:
    """Execution attempt bounds shared by planning and dispatch (v2 §6)."""

    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    hard_ceiling: int = DEFAULT_HARD_CEILING
    slot_reclaim_seconds: float = 900.0


@dataclass(frozen=True)
class FailurePolicyConfig:
    """Observed-state policy applied after a failed attempt (v2 §6, §11)."""

    cooldown_seconds: tuple[float, ...] = DEFAULT_COOLDOWN_SECONDS
    jitter_max: float = DEFAULT_JITTER_MAX
    quota_disables_account: bool = True


@dataclass(frozen=True)
class RoutingConfig:
    """Ranking source selection; deterministic is always available (v2 §1.8)."""

    ranking_source: str = DEFAULT_RANKING_SOURCE


@dataclass(frozen=True)
class FeaturesConfig:
    """Optional product surfaces; defaults keep the zero-install path complete."""

    system_one_ranker: bool = False
    discussion_table: bool = True
    web_dashboard: bool = True
    browser_resources: bool = False
    tunnel: bool = False


@dataclass(frozen=True)
class WebConfig:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass(frozen=True)
class TunnelConfig:
    enabled: bool = False
    command: tuple[str, ...] = ()
    restart_delay: float = 1.0
    max_delay: float = 30.0
    agent_port: int = 8766


@dataclass(frozen=True)
class OrchestratorConfig:
    db_path: Path
    artifact_dir: Path
    max_event_bytes: int = 65_536
    max_artifact_bytes: int = 1_048_576
    adapter_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    failure_policy: FailurePolicyConfig = field(default_factory=FailurePolicyConfig)
    routing: RoutingConfig = field(default_factory=RoutingConfig)
    features: FeaturesConfig = field(default_factory=FeaturesConfig)
    web: WebConfig = field(default_factory=WebConfig)
    tunnel: TunnelConfig = field(default_factory=TunnelConfig)
    resources: tuple[ResourceConfig, ...] = ()
    provider_instances: tuple[ProviderInstanceConfig, ...] = ()
    source_path: Path | None = None

    def resource(self, resource_id: str) -> ResourceConfig | None:
        return next((r for r in self.resources if r.id == resource_id), None)

    def instance(self, instance_id: str) -> ProviderInstanceConfig | None:
        return next((i for i in self.provider_instances if i.id == instance_id), None)


def _validate_no_raw_secrets(raw: dict, where: str) -> None:
    """Reject credential-looking values outside secret reference fields."""

    def walk(value, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"secret_refs", "secret_ref"}:
                    continue
                walk(item, f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        elif isinstance(value, str):
            patterns = find_secret_patterns(value)
            if patterns:
                raise ConfigError(
                    f"{where}: {path} looks like a raw secret ({', '.join(patterns)}). "
                    "Use auth.secret_refs with env:NAME or file:PATH instead."
                )

    walk(raw, "")


def _parse_limits(raw: dict | None) -> LimitsConfig:
    section = raw or {}
    try:
        max_attempts = int(section.get("max_attempts", DEFAULT_MAX_ATTEMPTS))
        hard_ceiling = int(section.get("hard_ceiling", DEFAULT_HARD_CEILING))
        slot_reclaim_seconds = float(section.get("slot_reclaim_seconds", 900.0))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid [limits] value: {exc}") from exc
    if max_attempts < 1:
        raise ConfigError("[limits].max_attempts must be at least 1")
    if hard_ceiling < max_attempts:
        raise ConfigError("[limits].hard_ceiling must be greater than or equal to max_attempts")
    if slot_reclaim_seconds <= 0:
        raise ConfigError("[limits].slot_reclaim_seconds must be positive")
    return LimitsConfig(
        max_attempts=max_attempts,
        hard_ceiling=hard_ceiling,
        slot_reclaim_seconds=slot_reclaim_seconds,
    )


def _parse_features(raw: dict | None) -> FeaturesConfig:
    section = raw or {}

    def flag(name: str, default: bool) -> bool:
        value = section.get(name, default)
        if not isinstance(value, bool):
            raise ConfigError(f"[features].{name} must be true or false")
        return value

    return FeaturesConfig(
        system_one_ranker=flag("system_one_ranker", False),
        discussion_table=flag("discussion_table", True),
        web_dashboard=flag("web_dashboard", True),
        browser_resources=flag("browser_resources", False),
        tunnel=flag("tunnel", False),
    )


def _parse_web(raw: dict | None) -> WebConfig:
    section = raw or {}
    host = str(section.get("host", "127.0.0.1"))
    try:
        port = int(section.get("port", 8765))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid [web].port: {exc}") from exc
    if not 1 <= port <= 65_535:
        raise ConfigError("[web].port must be between 1 and 65535")
    return WebConfig(host=host, port=port)


def _parse_tunnel(raw: dict | None) -> TunnelConfig:
    section = raw or {}
    raw_command = section.get("command", [])
    if not isinstance(raw_command, list) or any(not isinstance(item, str) for item in raw_command):
        raise ConfigError("[tunnel].command must be a list of strings")
    try:
        restart_delay = float(section.get("restart_delay", 1.0))
        max_delay = float(section.get("max_delay", 30.0))
        agent_port = int(section.get("agent_port", 8766))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid [tunnel] value: {exc}") from exc
    if restart_delay < 0 or max_delay < restart_delay:
        raise ConfigError("[tunnel] requires 0 <= restart_delay <= max_delay")
    if not 1 <= agent_port <= 65_535:
        raise ConfigError("[tunnel].agent_port must be between 1 and 65535")
    return TunnelConfig(
        enabled=_as_bool(section.get("enabled"), False),
        command=tuple(raw_command),
        restart_delay=restart_delay,
        max_delay=max_delay,
        agent_port=agent_port,
    )



def _parse_failure_policy(raw: dict | None) -> FailurePolicyConfig:
    section = raw or {}
    raw_steps = section.get("cooldown_seconds", list(DEFAULT_COOLDOWN_SECONDS))
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ConfigError("[failure_policy].cooldown_seconds must be a non-empty list")
    try:
        steps = tuple(float(step) for step in raw_steps)
        jitter_max = float(section.get("jitter_max", DEFAULT_JITTER_MAX))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid [failure_policy] value: {exc}") from exc
    if any(step <= 0 for step in steps):
        raise ConfigError("[failure_policy].cooldown_seconds values must be positive")
    if not 0.0 <= jitter_max < 1.0:
        raise ConfigError("[failure_policy].jitter_max must be in [0, 1)")
    return FailurePolicyConfig(
        cooldown_seconds=steps,
        jitter_max=jitter_max,
        quota_disables_account=_as_bool(section.get("quota_disables_account"), True),
    )


def _parse_routing(raw: dict | None) -> RoutingConfig:
    section = raw or {}
    source = str(section.get("ranking_source", DEFAULT_RANKING_SOURCE)).lower()
    if source not in KNOWN_RANKING_SOURCES:
        raise ConfigError(
            f"[routing].ranking_source {source!r} is unsupported; "
            f"expected one of {sorted(KNOWN_RANKING_SOURCES)}"
        )
    return RoutingConfig(ranking_source=source)


def load_config(path: str | Path | None = None) -> OrchestratorConfig:
    source = Path(path) if path is not None else default_config_path()
    source = source.expanduser()
    if not source.exists():
        raise ConfigError(
            f"configuration file not found: {source}. "
            "Create one from examples/config.toml or set AI_ORCHESTRATOR_CONFIG."
        )
    try:
        with source.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {source}: {exc}") from exc

    _validate_no_raw_secrets(raw, str(source))

    orchestrator = raw.get("orchestrator") or {}
    base_dir = source.parent
    db_path = Path(_expand(orchestrator.get("db_path")) or base_dir / "orchestrator.db")
    artifact_dir = Path(_expand(orchestrator.get("artifact_dir")) or base_dir / "artifacts")

    resources = tuple(ResourceConfig.from_dict(item) for item in raw.get("resources") or [])
    instances = tuple(
        ProviderInstanceConfig.from_dict(item) for item in raw.get("provider_instances") or []
    )

    if len({r.id for r in resources}) != len(resources):
        raise ConfigError("duplicate resource id in configuration")
    if len({i.id for i in instances}) != len(instances):
        raise ConfigError("duplicate provider instance id in configuration")
    known = {r.id for r in resources}
    for instance in instances:
        if instance.resource_id not in known:
            raise ConfigError(
                f"provider instance {instance.id!r} references unknown resource "
                f"{instance.resource_id!r}"
            )

    try:
        timeout = float(orchestrator.get("adapter_timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
        max_event_bytes = int(orchestrator.get("max_event_bytes", 65_536))
        max_artifact_bytes = int(orchestrator.get("max_artifact_bytes", 1_048_576))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid numeric orchestrator setting: {exc}") from exc

    limits = _parse_limits(raw.get("limits"))
    failure_policy = _parse_failure_policy(raw.get("failure_policy"))
    routing = _parse_routing(raw.get("routing"))
    features = _parse_features(raw.get("features"))
    web = _parse_web(raw.get("web"))
    tunnel = _parse_tunnel(raw.get("tunnel"))

    return OrchestratorConfig(
        db_path=db_path,
        artifact_dir=artifact_dir,
        max_event_bytes=max_event_bytes,
        max_artifact_bytes=max_artifact_bytes,
        adapter_timeout_seconds=timeout,
        limits=limits,
        failure_policy=failure_policy,
        routing=routing,
        features=features,
        web=web,
        tunnel=tunnel,
        resources=resources,
        provider_instances=instances,
        source_path=source,
    )


def resolve_secret(ref: str) -> str:
    """Resolve a secret reference at use time. Never persist the result."""
    scheme, _, target = ref.partition(":")
    if scheme == "env":
        value = os.environ.get(target)
        if not value:
            raise SecretResolutionError(f"environment secret {target!r} is not set")
        return value
    if scheme == "file":
        path = Path(os.path.expanduser(os.path.expandvars(target)))
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SecretResolutionError(f"cannot read secret file {path}: {exc}") from exc
        if not value:
            raise SecretResolutionError(f"secret file {path} is empty")
        return value
    raise SecretResolutionError(f"unsupported secret reference scheme in {ref!r}")


resolve_secret_ref = resolve_secret


# -- writing configuration back to TOML ----------------------------------------


def _toml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_scalar(item) for item in value) + "]"
    if value is None:
        return '""'
    raise ConfigError(f"cannot serialize {type(value).__name__} to TOML")


def _emit_table(lines: list[str], header: str, data: dict) -> None:
    scalars = [(key, value) for key, value in data.items() if not isinstance(value, dict)]
    tables = [(key, value) for key, value in data.items() if isinstance(value, dict)]
    if scalars or not tables:
        lines.append(f"[{header}]")
        for key, value in scalars:
            lines.append(f"{key} = {_toml_scalar(value)}")
        lines.append("")
    for key, value in tables:
        _emit_table(lines, f"{header}.{key}", value)


def _emit_sections(lines: list[str], prefix: str, sections: dict[str, dict]) -> None:
    for name, data in sections.items():
        if data:
            _emit_table(lines, f"{prefix}.{name}", data)


def config_to_toml(config: OrchestratorConfig) -> str:
    """Serialize the validated configuration dataclasses to readable TOML."""
    lines: list[str] = ["# AI Orchestrator configuration (editable from the dashboard Settings page)", ""]
    _emit_table(
        lines,
        "orchestrator",
        {
            "db_path": str(config.db_path),
            "artifact_dir": str(config.artifact_dir),
            "adapter_timeout_seconds": config.adapter_timeout_seconds,
            "max_event_bytes": config.max_event_bytes,
            "max_artifact_bytes": config.max_artifact_bytes,
        },
    )
    _emit_table(
        lines,
        "limits",
        {
            "max_attempts": config.limits.max_attempts,
            "hard_ceiling": config.limits.hard_ceiling,
            "slot_reclaim_seconds": config.limits.slot_reclaim_seconds,
        },
    )
    _emit_table(
        lines,
        "failure_policy",
        {
            "cooldown_seconds": list(config.failure_policy.cooldown_seconds),
            "jitter_max": config.failure_policy.jitter_max,
            "quota_disables_account": config.failure_policy.quota_disables_account,
        },
    )
    _emit_table(lines, "routing", {"ranking_source": config.routing.ranking_source})
    _emit_table(
        lines,
        "features",
        {
            "system_one_ranker": config.features.system_one_ranker,
            "discussion_table": config.features.discussion_table,
            "web_dashboard": config.features.web_dashboard,
            "browser_resources": config.features.browser_resources,
            "tunnel": config.features.tunnel,
        },
    )
    _emit_table(lines, "web", {"host": config.web.host, "port": config.web.port})
    _emit_table(
        lines,
        "tunnel",
        {
            "enabled": config.tunnel.enabled,
            "command": list(config.tunnel.command),
            "restart_delay": config.tunnel.restart_delay,
            "max_delay": config.tunnel.max_delay,
            "agent_port": config.tunnel.agent_port,
        },
    )

    for resource in config.resources:
        lines.append("[[resources]]")
        lines.append(f"id = {_toml_scalar(resource.id)}")
        lines.append(f"type = {_toml_scalar(resource.type)}")
        lines.append(f"adapter = {_toml_scalar(resource.adapter)}")
        lines.append(f"enabled = {_toml_scalar(resource.enabled)}")
        lines.append("")
        _emit_sections(
            lines,
            "resources",
            {
                "capabilities": resource.capabilities,
                "privacy": resource.privacy,
                "selection": resource.selection,
                "catalog": resource.catalog,
            },
        )

    for instance in config.provider_instances:
        lines.append("[[provider_instances]]")
        lines.append(f"id = {_toml_scalar(instance.id)}")
        lines.append(f"resource_id = {_toml_scalar(instance.resource_id)}")
        lines.append(f"enabled = {_toml_scalar(instance.enabled)}")
        lines.append("")
        _emit_sections(
            lines,
            "provider_instances",
            {
                "auth": instance.auth,
                "environment": instance.environment,
                "process": instance.process,
                "privacy_overrides": instance.privacy_overrides,
                "limits": instance.limits,
                "endpoint": instance.endpoint,
            },
        )
    return "\n".join(lines).rstrip() + "\n"


def _atomic_write_validated(path: Path, text: str) -> OrchestratorConfig:
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding="utf-8")
    try:
        loaded = load_config(temp)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    os.replace(temp, path)
    return replace(loaded, source_path=path)


def save_config_file(config: OrchestratorConfig, path: str | Path | None = None) -> OrchestratorConfig:
    """Write ``config`` atomically, validate it by reloading, and return the loaded config."""
    target = Path(path) if path is not None else config.source_path
    if target is None:
        raise ConfigError("configuration has no source path to save to")
    return _atomic_write_validated(target, config_to_toml(config))


def save_config_text(text: str, path: str | Path) -> OrchestratorConfig:
    """Validate and save raw TOML text (dashboard advanced editor)."""
    target = Path(path)
    if not str(text).strip():
        raise ConfigError("configuration text is empty")
    return _atomic_write_validated(target, text)
