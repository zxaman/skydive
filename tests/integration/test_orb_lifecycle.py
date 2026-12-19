"""S2 integration tests — real processes, real Qt event loop (G10).

Runs the actual ``python -m pc_agent --orb`` in subprocesses: first
instance becomes primary (blocking event loop), a second instance must
signal it via ``show_orb`` and exit fast. On POSIX the primary is stopped
with SIGTERM to verify the production signal-driven shutdown path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from pc_agent.config import config_file_path

START_TIMEOUT = 15.0
RECEIPT_TIMEOUT = 10.0
SECONDARY_WALL_BUDGET = 5.0  # subprocess wall clock (interpreter + Qt import)


def _log_path() -> Path:
    return config_file_path().parent / "logs" / "pc-agent.log"


def _events() -> list[dict[str, object]]:
    path = _log_path()
    if not path.exists():
        return []
    records: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # concurrent writer may tear a line; skip
    return records


def _wait_for_event(name: str, timeout: float) -> dict[str, object] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for record in _events():
            if record.get("event") == name:
                return record
        time.sleep(0.1)
    return None


def _spawn_orb() -> subprocess.Popen[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.Popen(
        [sys.executable, "-m", "pc_agent", "--orb"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_single_instance_end_to_end() -> None:
    primary = _spawn_orb()
    try:
        started = _wait_for_event("orb_app_started", START_TIMEOUT)
        if started is None:
            stderr_tail = "n/a"
            if primary.poll() is not None and primary.stderr is not None:
                stderr_tail = primary.stderr.read()
            raise AssertionError(f"primary never started; stderr={stderr_tail}")
        assert started.get("mode") in ("primary", "recovered")

        # Second instance: must signal and exit fast (wall clock, generous).
        t0 = time.monotonic()
        secondary = subprocess.run(
            [sys.executable, "-m", "pc_agent", "--orb"],
            env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")},
            capture_output=True,
            text=True,
            timeout=START_TIMEOUT,
        )
        elapsed = time.monotonic() - t0
        assert secondary.returncode == 0, (
            f"secondary rc={secondary.returncode} err={secondary.stderr[-800:]}"
        )
        assert elapsed < SECONDARY_WALL_BUDGET, f"secondary too slow: {elapsed:.2f}s"

        received = _wait_for_event("orb_show_orb_received", RECEIPT_TIMEOUT)
        assert received is not None, "primary never logged show_orb receipt"
        assert received.get("cmd") == "show_orb"

        if sys.platform == "win32":
            # Windows: no graceful SIGTERM semantics for the test harness;
            # clean shutdown verification stays a pending manual item.
            return

        # POSIX: production signal-driven shutdown (D2: OS signals only).
        primary.terminate()
        try:
            returncode = primary.wait(timeout=10)
        except subprocess.TimeoutExpired:
            primary.kill()
            raise AssertionError("primary did not exit within 10s of SIGTERM") from None
        assert returncode == 0, f"primary exit code {returncode} after SIGTERM"
        assert _wait_for_event("orb_app_quit", 2.0) is not None, "orb_app_quit missing"
        # Own-instance teardown removed the endpoint file (POSIX).
        name = os.environ["PC_AGENT_ORB_SOCKET"]
        endpoint = Path(name) if os.path.isabs(name) else Path("/tmp") / name
        assert not endpoint.exists(), "endpoint file left behind after clean quit"
    finally:
        if primary.poll() is None:
            primary.kill()
            primary.wait(timeout=5)


def test_untouched_sockets_do_not_collide() -> None:
    """A primary on a different endpoint starts and stops independently."""
    env = os.environ.copy()
    env["PC_AGENT_ORB_SOCKET"] = f"pc-agent-orb-t-other-{uuid.uuid4().hex[:8]}"
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    proc = subprocess.Popen(
        [sys.executable, "-m", "pc_agent", "--orb"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + START_TIMEOUT
        started: dict[str, object] | None = None
        while time.monotonic() < deadline:
            for record in _events():
                if (
                    record.get("event") == "orb_app_started"
                    and record.get("socket") == env["PC_AGENT_ORB_SOCKET"]
                ):
                    started = record
                    break
            if started:
                break
            time.sleep(0.1)
        assert started is not None, "primary on untouched endpoint never started"
        assert started.get("mode") in ("primary", "recovered")
        if sys.platform != "win32":
            proc.terminate()
            assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_independent_endpoint_becomes_primary() -> None:
    env = os.environ.copy()
    env["PC_AGENT_ORB_SOCKET"] = f"pc-agent-orb-t-ind-{uuid.uuid4().hex[:8]}"
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    child = subprocess.Popen(
        [sys.executable, "-m", "pc_agent", "--orb"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + START_TIMEOUT
        started: dict[str, object] | None = None
        while time.monotonic() < deadline:
            for record in _events():
                if (
                    record.get("event") == "orb_app_started"
                    and record.get("socket") == env["PC_AGENT_ORB_SOCKET"]
                ):
                    started = record
                    break
            if started:
                break
            time.sleep(0.1)
        assert started is not None, "independent endpoint primary never started"
        if sys.platform != "win32":
            child.terminate()
            assert child.wait(timeout=10) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
