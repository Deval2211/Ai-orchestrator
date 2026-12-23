"""Local command transport."""

from __future__ import annotations

import subprocess
from typing import Any


class LocalTransport:
    def run(
        self,
        cmd: Any,
        cwd: Any = None,
        env: dict[str, str] | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
