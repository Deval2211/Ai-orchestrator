from __future__ import annotations

import sys
import time
from typing import Any

import pytest

from ai_orchestrator.tunnel import TunnelSupervisor

#: A child that stays alive long enough to observe "running".
LIVE = [sys.executable, "-c", "import time; time.sleep(30)"]
#: A child that exits immediately, forcing the supervisor to restart it.
CRASH = [sys.executable, "-c", "import sys; sys.exit(7)"]


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.01) -> bool:
    """Poll ``predicate`` until true or ``timeout`` elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_start_runs_child_and_stop_is_idempotent() -> None:
    supervisor = TunnelSupervisor(LIVE, restart_delay=0.05)
    try:
        supervisor.start()
        assert wait_for(lambda: supervisor.status()["running"])
        status = supervisor.status()
        assert isinstance(status["pid"], int)
        assert status["last_exit_code"] is None
        assert status["last_error"] is None
    finally:
        supervisor.stop()

    stopped = supervisor.status()
    assert stopped["running"] is False
    assert stopped["pid"] is None
    assert stopped["restarts"] == 0
    assert stopped["last_error"] is None
    supervisor.stop()  # idempotent
    supervisor.stop()


def test_double_start_does_not_spawn_a_second_child() -> None:
    spawned: list[int] = []

    def factory(command: list[str]) -> Any:
        import subprocess

        proc = subprocess.Popen(command)
        spawned.append(proc.pid)
        return proc

    supervisor = TunnelSupervisor(LIVE, restart_delay=0.05, popen_factory=factory)
    try:
        supervisor.start()
        assert wait_for(lambda: len(spawned) == 1)
        first_pid = supervisor.status()["pid"]
        supervisor.start()
        time.sleep(0.2)
        assert len(spawned) == 1
        assert supervisor.status()["pid"] == first_pid
    finally:
        supervisor.stop()

    assert supervisor.status()["running"] is False


def test_restart_counter_increments_for_immediately_exiting_child() -> None:
    supervisor = TunnelSupervisor(CRASH, restart_delay=0.02, max_delay=0.05)
    try:
        supervisor.start()
        assert wait_for(lambda: supervisor.status()["restarts"] >= 2)
        status = supervisor.status()
        assert status["last_exit_code"] == 7
        assert status["running"] is False
        assert status["last_error"] is None
    finally:
        supervisor.stop()

    restarts_after_stop = supervisor.status()["restarts"]
    time.sleep(0.2)
    assert supervisor.status()["restarts"] == restarts_after_stop


def test_spawn_failure_is_recorded_and_backed_off() -> None:
    attempts: list[int] = []

    def failing_factory(command: list[str]) -> Any:
        attempts.append(1)
        raise OSError("ssh binary missing")

    supervisor = TunnelSupervisor(
        ["ssh", "-N", "-R", "8766:127.0.0.1:8766", "agent-host"],
        restart_delay=0.01,
        max_delay=0.02,
        popen_factory=failing_factory,
    )
    try:
        supervisor.start()
        assert wait_for(lambda: len(attempts) >= 2)
        status = supervisor.status()
        assert status["running"] is False
        assert status["pid"] is None
        assert status["restarts"] >= 1
        assert status["last_error"] is not None
        assert "ssh binary missing" in status["last_error"]
    finally:
        supervisor.stop()

    supervisor.stop()


def test_heartbeat_is_called_while_running() -> None:
    beats: list[int] = []

    supervisor = TunnelSupervisor(
        LIVE,
        restart_delay=0.05,
        heartbeat_interval=0.01,
        heartbeat=lambda: beats.append(1),
    )
    try:
        supervisor.start()
        assert wait_for(lambda: len(beats) >= 3)
    finally:
        supervisor.stop()

    count_after_stop = len(beats)
    time.sleep(0.1)
    assert len(beats) == count_after_stop


def test_invalid_arguments_are_rejected() -> None:
    with pytest.raises(ValueError):
        TunnelSupervisor([])
    with pytest.raises(ValueError):
        TunnelSupervisor(LIVE, restart_delay=0)
    with pytest.raises(ValueError):
        TunnelSupervisor(LIVE, restart_delay=2.0, max_delay=1.0)
    with pytest.raises(ValueError):
        TunnelSupervisor(LIVE, heartbeat_interval=0)
