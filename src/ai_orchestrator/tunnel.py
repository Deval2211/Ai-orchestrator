"""Reverse-SSH tunnel supervisor (v2 §8, ruling 4C).

Owns the app's tunnel child process: spawn, monitor, restart with capped
exponential backoff, optional heartbeat, and clean shutdown. It never raises
from the monitor thread; failures are recorded in ``status()``.
"""

from __future__ import annotations

import subprocess
import threading
import time
from typing import Any, Callable, Sequence

PopenFactory = Callable[[Sequence[str]], Any]
Heartbeat = Callable[[], Any]


def _default_popen(command: Sequence[str]) -> Any:
    """Spawn the tunnel quietly; its stderr is not part of the app log."""
    return subprocess.Popen(
        list(command),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class TunnelSupervisor:
    """Keep a tunnel child process alive, restarting it with backoff."""

    def __init__(
        self,
        command: list[str],
        *,
        restart_delay: float = 1.0,
        max_delay: float = 30.0,
        heartbeat_interval: float | None = None,
        popen_factory: PopenFactory | None = None,
        clock: Callable[[], float] | None = None,
        heartbeat: Heartbeat | None = None,
    ) -> None:
        if not command:
            raise ValueError("tunnel command must not be empty")
        if restart_delay <= 0:
            raise ValueError("restart_delay must be positive")
        if max_delay < restart_delay:
            raise ValueError("max_delay must be greater than or equal to restart_delay")
        if heartbeat_interval is not None and heartbeat_interval <= 0:
            raise ValueError("heartbeat_interval must be positive when set")

        self.command = list(command)
        self.restart_delay = float(restart_delay)
        self.max_delay = float(max_delay)
        self.heartbeat_interval = heartbeat_interval
        self._popen_factory: PopenFactory = popen_factory or _default_popen
        self._clock: Callable[[], float] = clock or time.monotonic
        self._heartbeat: Heartbeat = heartbeat or (lambda: None)

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None
        self._proc: Any | None = None
        self._pid: int | None = None
        self._restarts = 0
        self._last_exit_code: int | None = None
        self._last_error: str | None = None
        self._started_at: float | None = None

    # -- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        """Start supervising; a second call while running is a no-op."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._started_at = self._clock()
            self._thread = threading.Thread(
                target=self._supervise, name="tunnel-supervisor", daemon=True
            )
            self._thread.start()
            if self.heartbeat_interval is not None:
                self._heartbeat_thread = threading.Thread(
                    target=self._beat, name="tunnel-heartbeat", daemon=True
                )
                self._heartbeat_thread.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Terminate the child, stop the monitor, and stay stopped. Idempotent."""
        self._stop_event.set()
        with self._lock:
            proc = self._proc
            thread = self._thread
            beat = self._heartbeat_thread
            self._thread = None
            self._heartbeat_thread = None
        if proc is not None:
            self._terminate(proc, timeout)
        for worker in (thread, beat):
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=timeout)
        with self._lock:
            self._proc = None
            self._pid = None

    def status(self) -> dict[str, Any]:
        """Observed status of the child and its supervisor."""
        with self._lock:
            proc = self._proc
            running = proc is not None and getattr(proc, "poll", lambda: 0)() is None
            return {
                "running": bool(running),
                "pid": self._pid if running else None,
                "restarts": self._restarts,
                "last_exit_code": self._last_exit_code,
                "last_error": self._last_error,
            }

    # -- monitor loop ----------------------------------------------------------

    def _supervise(self) -> None:
        delay = self.restart_delay
        while not self._stop_event.is_set():
            try:
                proc = self._popen_factory(self.command)
            except Exception as exc:  # noqa: BLE001 - recorded, never fatal
                with self._lock:
                    self._last_error = f"spawn failed: {exc}"
                    self._proc = None
                    self._pid = None
                if self._stop_event.wait(delay):
                    return
                delay = min(delay * 2, self.max_delay)
                self._count_restart()
                continue

            pid = getattr(proc, "pid", None)
            with self._lock:
                self._proc = proc
                self._pid = pid if isinstance(pid, int) else None
                self._last_error = None

            if self._stop_event.is_set():
                self._terminate(proc, 1.0)
                return

            exit_code = self._await_exit(proc)
            with self._lock:
                self._proc = None
                self._pid = None
                self._last_exit_code = exit_code
            if self._stop_event.is_set():
                return
            self._count_restart()
            if self._stop_event.wait(delay):
                return
            delay = min(delay * 2, self.max_delay)

    def _await_exit(self, proc: Any) -> int | None:
        try:
            code = proc.wait()
        except Exception as exc:  # noqa: BLE001 - a broken child is still an exit
            with self._lock:
                self._last_error = f"wait failed: {exc}"
            return None
        return code if isinstance(code, int) else None

    def _count_restart(self) -> None:
        with self._lock:
            self._restarts += 1

    def _terminate(self, proc: Any, timeout: float) -> None:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001 - already gone
            pass
        try:
            proc.wait(timeout=timeout)
            return
        except Exception:  # noqa: BLE001 - escalate to kill below
            pass
        try:
            proc.kill()
        except Exception:  # noqa: BLE001 - best effort
            pass
        try:
            proc.wait(timeout=timeout)
        except Exception:  # noqa: BLE001 - nothing further to do
            pass

    # -- heartbeat -------------------------------------------------------------

    def _beat(self) -> None:
        interval = self.heartbeat_interval
        assert interval is not None
        while not self._stop_event.is_set():
            try:
                self._heartbeat()
            except Exception as exc:  # noqa: BLE001 - heartbeat is advisory
                with self._lock:
                    self._last_error = f"heartbeat failed: {exc}"
            if self._stop_event.wait(interval):
                return
