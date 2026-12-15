"""Local coding-CLI adapter: one bounded subprocess per attempt.

A zero exit code is the only success signal this adapter can verify itself;
whether the work product is correct remains the execution plane's job.
Configured environment values are literal, injected into the child process
only and never copied into events, results or errors.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any

from ..errors import CapabilityError, ProviderUnavailableError, TimeoutError
from ..redaction import bound_text, redact
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult

DEFAULT_HEALTH_ARGS = ["--version"]
DEFAULT_HEALTH_TIMEOUT_SECONDS = 10.0
DEFAULT_SUCCESS_EXIT_CODES = [0]
INPUT_MODES = {"auto", "stdin", "arg"}
PROMPT_PLACEHOLDER = "{prompt}"
WORKSPACE_PLACEHOLDER = "{workspace}"
STDERR_PREVIEW_BYTES = 2_000
DETAIL_BYTES = 300


def _preview(text: str | None, limit: int = STDERR_PREVIEW_BYTES) -> str:
    """Redact and bound child output for diagnostics."""
    bounded, _ = bound_text(text or "", limit)
    return str(redact(bounded))


def _detail_line(text: str | None) -> str:
    """First meaningful line of child output, redacted and bounded."""
    for line in (text or "").splitlines():
        if line.strip():
            return _preview(line.strip(), DETAIL_BYTES)
    return ""


class CLIAdapter(Adapter):
    name = "cli_subprocess"

    @property
    def process(self) -> dict[str, Any]:
        return self.instance.get("process") or {}

    @property
    def command(self) -> str:
        return str(self.process.get("command") or "").strip()

    @property
    def input_mode(self) -> str:
        configured = str(self.process.get("input_mode") or "auto")
        if configured not in INPUT_MODES:
            raise CapabilityError(
                f"process.input_mode must be one of {sorted(INPUT_MODES)}, got {configured!r}"
            )
        return configured

    def _success_exit_codes(self) -> set[int]:
        codes = self.process.get("success_exit_codes")
        if not codes:
            return set(DEFAULT_SUCCESS_EXIT_CODES)
        try:
            return {int(code) for code in codes}
        except (TypeError, ValueError) as exc:
            raise CapabilityError("process.success_exit_codes must be a list of integers") from exc

    def _workspace(self, request: AdapterRequest | None = None) -> str | None:
        candidate = (request.workspace if request else None) or self.process.get("cwd")
        if not candidate:
            return None
        return os.path.expandvars(os.path.expanduser(str(candidate)))

    def _timeout_seconds(self, request: AdapterRequest) -> float:
        override = self.process.get("timeout_seconds")
        return float(override) if override is not None else float(request.timeout_seconds)

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key, value in (self.process.get("env") or {}).items():
            env[str(key)] = str(value)
        return env

    def _resolve_command(self) -> str | None:
        command = self.command
        if not command:
            return None
        return shutil.which(command)

    def _build_argv(
        self, request: AdapterRequest, workspace: str | None
    ) -> tuple[list[str], str | None, str]:
        """Return ``(args, stdin_text, resolved_input_mode)``."""
        mode = self.input_mode
        args = [str(item) for item in (self.process.get("args") or [])]
        workspace_value = workspace or os.getcwd()
        has_prompt_placeholder = any(PROMPT_PLACEHOLDER in item for item in args)
        if mode == "auto":
            mode = "arg" if has_prompt_placeholder else "stdin"

        filled = [item.replace(WORKSPACE_PLACEHOLDER, workspace_value) for item in args]
        if mode == "stdin":
            return filled, request.prompt, mode

        filled = [
            item.replace(PROMPT_PLACEHOLDER, request.prompt) for item in filled
        ]
        if not has_prompt_placeholder:
            filled.append(request.prompt)
        return filled, None, mode

    def describe(self) -> dict[str, Any]:
        described = super().describe()
        described["command"] = self.command
        described["input_mode"] = self.input_mode
        return described

    def health(self) -> HealthResult:
        """Probe the CLI version only; no prompt is sent and nothing is written."""
        if not self.command:
            return HealthResult("unavailable", "process.command is required")
        executable = self._resolve_command()
        if executable is None:
            return HealthResult("unavailable", f"command not found: {self.command}")
        health_args = [
            str(item) for item in (self.process.get("health_args") or DEFAULT_HEALTH_ARGS)
        ]
        timeout = float(
            self.process.get("health_timeout_seconds", DEFAULT_HEALTH_TIMEOUT_SECONDS)
        )
        try:
            completed = subprocess.run(
                [executable, *health_args],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=self._workspace(),
                env=self._env(),
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return HealthResult(
                "unavailable", f"health probe timed out after {timeout:g}s"
            )
        except OSError as exc:
            return HealthResult(
                "unavailable", f"health probe failed: {exc.__class__.__name__}"
            )

        if completed.returncode in self._success_exit_codes():
            return HealthResult("healthy", _detail_line(completed.stdout) or "command responded")
        reason = _detail_line(completed.stderr)
        detail = f"exit code {completed.returncode}"
        if reason:
            detail = f"{detail}: {reason}"
        return HealthResult("unavailable", detail)

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        """Run the configured command once in the request workspace."""
        if not self.command:
            raise ProviderUnavailableError(
                "process.command is required for cli_subprocess",
                detail={"command": ""},
            )
        executable = self._resolve_command()
        if executable is None:
            raise ProviderUnavailableError(
                f"command not found: {self.command}", detail={"command": self.command}
            )

        workspace = self._workspace(request)
        timeout = self._timeout_seconds(request)
        args, stdin_text, resolved_mode = self._build_argv(request, workspace)

        emit(
            "attempt.started",
            {
                "command": redact(self.command),
                "input_mode": resolved_mode,
                "workspace": workspace,
                "prompt_preview": redact(request.prompt[:200]),
                "timeout_seconds": timeout,
            },
        )
        emit(
            "process.started",
            {
                "command": redact(self.command),
                "args": redact(args),
                "input_mode": resolved_mode,
                "workspace": workspace,
            },
        )

        run_kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": timeout,
            "cwd": workspace,
            "env": self._env(),
        }
        if stdin_text is None:
            run_kwargs["stdin"] = subprocess.DEVNULL
        else:
            run_kwargs["input"] = stdin_text

        try:
            completed = subprocess.run([executable, *args], **run_kwargs)
        except subprocess.TimeoutExpired as exc:
            emit(
                "process.failed",
                {"reason": "timeout", "timeout_seconds": timeout, "command": redact(self.command)},
            )
            raise TimeoutError(
                f"command timed out after {timeout:g}s",
                detail={"timeout_seconds": timeout, "command": self.command},
            ) from exc
        except OSError as exc:
            emit(
                "process.failed",
                {
                    "reason": "spawn_failed",
                    "error": exc.__class__.__name__,
                    "command": redact(self.command),
                },
            )
            raise ProviderUnavailableError(
                f"could not start command: {exc.__class__.__name__}",
                detail={"command": self.command},
            ) from exc

        stderr_preview = _preview(completed.stderr)
        if completed.returncode not in self._success_exit_codes():
            emit(
                "process.failed",
                {"exit_code": completed.returncode, "stderr_preview": stderr_preview},
            )
            raise ProviderUnavailableError(
                f"command exited with code {completed.returncode}",
                detail={
                    "exit_code": completed.returncode,
                    "stderr_preview": stderr_preview,
                },
            )

        emit(
            "process.completed",
            {
                "exit_code": completed.returncode,
                "characters": len(completed.stdout),
                "stderr_preview": stderr_preview,
            },
        )
        return ExecutionResult(
            output=completed.stdout,
            usage={},
            native_request_id=None,
            finish_reason="stop",
            metadata={
                "exit_code": completed.returncode,
                "stderr_preview": stderr_preview,
                "command": str(redact(self.command)),
            },
        )
