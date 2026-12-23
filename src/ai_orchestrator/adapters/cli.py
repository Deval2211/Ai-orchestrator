"""Subprocess CLI adapter scaffold (no CLI-specific protocol assumptions)."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess

from .. import errors
from ..config.schema import resolve_secret_ref
from ..credentials.env import build_instance_env
from ..privacy.redact import bound_text, redact
from ..util import new_id
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult

MAX_OUTPUT_BYTES = 65_536


class CLIAdapter(Adapter):
    name = "cli_subprocess"

    def _argv_prefix(self) -> list[str]:
        raw = self.process.get("command") or self.endpoint.get("command")
        if isinstance(raw, str):
            argv = shlex.split(raw) if raw.strip() else []
        elif isinstance(raw, list):
            argv = [str(part) for part in raw]
        else:
            argv = []
        args = self.process.get("args")
        if isinstance(args, list):
            argv.extend(str(part) for part in args)
        return argv

    def health(self) -> HealthResult:
        if not self._argv_prefix():
            return HealthResult("unknown", "no CLI command configured")
        return HealthResult("healthy", "command configured")

    def _isolated_env(self) -> tuple[dict[str, str], dict[str, str]]:
        secrets: dict[str, str] = {}
        for ref in self.auth.get("secret_refs") or []:
            if str(ref).startswith("env:"):
                secrets[str(ref)] = resolve_secret_ref(str(ref))
        env = build_instance_env(
            {key: str(value) for key, value in os.environ.items()},
            self.instance,
            secrets,
        )
        return env, secrets

    @staticmethod
    def _scrub(text: str, secrets: dict[str, str]) -> str:
        for value in sorted(secrets.values(), key=len, reverse=True):
            if value:
                text = text.replace(value, "[redacted]")
        return text

    @staticmethod
    def _kill_group(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        argv = self._argv_prefix()
        if not argv:
            raise errors.AdapterError("cli process.command must be a non-empty command")
        input_mode = str(self.process.get("input_mode") or "stdin").lower()
        stdin_bytes = request.prompt.encode("utf-8")
        if input_mode == "arg":
            argv.append(request.prompt)
            stdin_bytes = b""
        timeout = request.timeout_seconds
        raw_timeout = self.process.get("timeout_seconds")
        if raw_timeout:
            try:
                timeout = float(raw_timeout)
            except (TypeError, ValueError):
                raise errors.AdapterError("cli process.timeout_seconds must be numeric") from None
        env, secrets = self._isolated_env()
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=request.workspace,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise errors.AdapterError(f"cli failed to start: {exc}") from exc
        try:
            stdout, stderr = proc.communicate(stdin_bytes, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            raise errors.TimeoutError(f"cli timed out after {timeout}s") from None

        out, _ = bound_text(
            redact(self._scrub(stdout.decode("utf-8", errors="replace"), secrets)),
            MAX_OUTPUT_BYTES,
        )
        err, _ = bound_text(
            redact(self._scrub(stderr.decode("utf-8", errors="replace"), secrets)),
            MAX_OUTPUT_BYTES,
        )
        native_id = new_id("cli")
        metadata = {
            "stdout": out,
            "stderr": err,
            "exit_code": proc.returncode,
            "raw_ref": f"{native_id}:stdout={out[:1024]}",
        }
        if proc.returncode != 0:
            raise errors.AdapterError(
                f"cli exited with code {proc.returncode}: {err[:300]}", detail=metadata
            )
        output = out or err or "[cli] no output"
        emit("message.completed", {"characters": len(output), "preview": output[:200]})
        return ExecutionResult(
            output=output,
            usage={},
            native_request_id=native_id,
            finish_reason="stop",
            metadata=metadata,
        )
