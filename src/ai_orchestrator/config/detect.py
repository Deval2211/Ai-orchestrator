"""Detect local CLI tools and help configure provider instances.

This module never captures or stores secret values. It only records secret
references (env:NAME) in config and tells the user to export the variable.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

KNOWN_CLIS: tuple[dict[str, object], ...] = (
    {"name": "opencode", "commands": ("opencode",), "version_args": ("--version",)},
    {"name": "kiro", "commands": ("kiro-cli", "kiro"), "version_args": ("--version",)},
    {"name": "claude", "commands": ("claude",), "version_args": ("--version",)},
    {"name": "codex", "commands": ("codex",), "version_args": ("--version",)},
    {"name": "gemini", "commands": ("gemini",), "version_args": ("--version",)},
    {"name": "aider", "commands": ("aider",), "version_args": ("--version",)},
    {"name": "pi", "commands": ("pi",), "version_args": ("--version",)},
    {"name": "qwen", "commands": ("qwen",), "version_args": ("--version",)},
)

_VERSION_TIMEOUT = 2.0
_EXTRA_KEYWORDS = (
    "opencode", "kiro", "claude", "codex", "gemini", "aider", "qwen",
    "copilot", "cursor", "windsurf", "cline", "continue", "hermes",
    "ollama", "llama", "lmstudio", "lm-studio", "aichat", "chatgpt",
    "groq", "openrouter",
)
_KNOWN_COMMANDS = {str(cmd) for spec in KNOWN_CLIS for cmd in tuple(spec.get("commands") or ())}


@dataclass(frozen=True)
class CliDetection:
    name: str
    command: str
    found: bool
    path: str | None = None
    version: str | None = None
    error: str | None = None


def _probe_version(command: str, version_args: tuple[str, ...]) -> tuple[str | None, str | None]:
    try:
        proc = subprocess.run(
            [command, *version_args],
            capture_output=True,
            text=True,
            timeout=_VERSION_TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        return None, "not found"
    except subprocess.TimeoutExpired:
        return None, "version probe timed out"
    except OSError as exc:
        return None, f"version probe failed: {exc.__class__.__name__}"
    text = (proc.stdout or proc.stderr or "").strip()
    line = text.splitlines()[0].strip() if text else None
    if proc.returncode != 0 and not line:
        return None, f"exit {proc.returncode}"
    return line, None


def detect_clis(names: list[str] | None = None) -> list[CliDetection]:
    wanted = {n.lower() for n in names} if names else None
    results: list[CliDetection] = []
    for spec in KNOWN_CLIS:
        name = str(spec["name"])
        if wanted and name not in wanted:
            continue
        commands = tuple(spec.get("commands") or ())
        version_args = tuple(spec.get("version_args") or ("--version",))
        found_cmd = None
        found_path = None
        for cmd in commands:
            path = shutil.which(cmd)
            if path:
                found_cmd = cmd
                found_path = path
                break
        if not found_cmd:
            results.append(CliDetection(name=name, command=commands[0], found=False))
            continue
        version, error = _probe_version(found_cmd, version_args)
        results.append(
            CliDetection(
                name=name,
                command=found_cmd,
                found=True,
                path=found_path,
                version=version,
                error=error,
            )
        )
    return results


def scan_path_extra(names: list[str] | None = None) -> list[str]:
    """Find additional PATH executables whose name looks AI/CLI-related."""
    keywords = tuple(n.lower() for n in names) if names else _EXTRA_KEYWORDS
    seen: set[str] = set()
    extra: list[str] = []
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        try:
            entries = Path(directory).iterdir()
        except OSError:
            continue
        for entry in entries:
            name = entry.name.lower()
            if name in _KNOWN_COMMANDS or name in seen:
                continue
            parts = [part for part in re.split(r"[^a-z0-9]+", name) if part]
            def matches(keyword: str) -> bool:
                norm = keyword.replace("-", "")
                return any(
                    part == keyword
                    or part.replace("-", "") == norm
                    or re.fullmatch(re.escape(norm) + r"\d*", part)
                    or part.startswith(keyword + "-")
                    or part.endswith("-" + keyword)
                    for part in parts
                )
            if not any(matches(k) for k in keywords):
                continue
            if not entry.is_file() or not os.access(entry, os.X_OK):
                continue
            seen.add(name)
            extra.append(str(entry))
    return sorted(extra)


def format_detection_table(results: list[CliDetection]) -> str:
    rows = []
    for item in results:
        status = "yes" if item.found else "no"
        location = item.path or "-"
        detail = item.version or item.error or ("installed" if item.found else "missing")
        rows.append((item.name, status, item.command, location, detail))
    headers = ("name", "found", "command", "path", "version/detail")
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = min(max(widths[i], len(cell)), 72)
    def fmt(row):
        return "  ".join(cell.ljust(widths[i])[: widths[i]] for i, cell in enumerate(row))
    lines = [fmt(headers), fmt(tuple("-" * w for w in widths))]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def detection_to_json(results: list[CliDetection]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False)


def _toml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def openai_compatible_resource_block(
    *,
    resource_id: str,
    instance_id: str,
    base_url: str,
    model: str,
    secret_env: str,
    domains: list[str] | None = None,
    strength_tier: int = 2,
    cost_tier: str = "low",
) -> str:
    domains = domains or ["general"]
    dom = ", ".join(_toml_quote(d) for d in domains)
    return f"""
[[resources]]
id = {_toml_quote(resource_id)}
type = "llm_api"
adapter = "openai_compatible"
enabled = true

[resources.capabilities]
domains = [{dom}]

[resources.privacy]
confidentiality = "public_ok"

[resources.selection]
strength_tier = {int(strength_tier)}
cost_tier = {_toml_quote(cost_tier)}

[[provider_instances]]
id = {_toml_quote(instance_id)}
resource_id = {_toml_quote(resource_id)}
enabled = true

[provider_instances.auth]
method = "bearer"
secret_refs = ["env:{secret_env}"]

[provider_instances.endpoint]
base_url = {_toml_quote(base_url)}
model = {_toml_quote(model)}
"""


def cli_resource_block(
    *,
    resource_id: str,
    instance_id: str,
    command: list[str],
    domains: list[str] | None = None,
    strength_tier: int = 3,
) -> str:
    domains = domains or ["coding"]
    dom = ", ".join(_toml_quote(d) for d in domains)
    cmd = ", ".join(_toml_quote(c) for c in command)
    return f"""
[[resources]]
id = {_toml_quote(resource_id)}
type = "coding_cli"
adapter = "cli_subprocess"
enabled = true

[resources.capabilities]
domains = [{dom}]

[resources.privacy]
confidentiality = "public_ok"

[resources.selection]
strength_tier = {int(strength_tier)}
cost_tier = "subscription"

[[provider_instances]]
id = {_toml_quote(instance_id)}
resource_id = {_toml_quote(resource_id)}
enabled = true

[provider_instances.auth]
method = "none"
secret_refs = []

[provider_instances.process]
input_mode = "arg"
command = [{cmd}]
"""


def append_block_to_config(config_path: Path, block: str) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    existing = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    config_path.write_text(existing + block.lstrip("\n"), encoding="utf-8")


def masked_secret_status(env_name: str) -> str:
    value = os.environ.get(env_name)
    if not value:
        return f"{env_name}: not set"
    return f"{env_name}: set ({len(value)} chars, value hidden)"
