"""S4.4 integration tests — real primary process, real orb window.

Spawns the actual ``python -m pc_agent --orb``: the primary must create
exactly one OrbWindow, restore its saved position *before* the first
display, show it at startup, and answer every ``show_orb`` IPC request
by raising that same window (never a new one). A secondary probe
process asserts it stays GUI-free — no QApplication, and the orb
modules are never even imported. Everything runs in subprocesses; the
shared pytest process never creates a QApplication here.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from pc_agent.config import config_file_path

START_TIMEOUT = 15.0
RECEIPT_TIMEOUT = 10.0
SECONDARY_WALL_BUDGET = 5.0

# Secondary probe: run the real secondary path, then report what the
# process is allowed to have created/imported (GUI-free contract).
_SECONDARY_PROBE = textwrap.dedent(
    """
    import sys

    from pc_agent.ui.application import run_orb_application

    rc = run_orb_application()
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication

    instance = QCoreApplication.instance()
    print(
        f"RESULT rc={rc} "
        f"widget_app={isinstance(instance, QApplication)} "
        f"orb_window_mod={'pc_agent.ui.orb_window' in sys.modules} "
        f"orb_positioning_mod={'pc_agent.ui.orb_positioning' in sys.modules}",
        flush=True,
    )
    """
)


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


def _orb_summary(limit: int = 40) -> str:
    """Last *limit* orb_* events, one per line, for failure messages.

    The log is shared across runs, so the tail holds the failing run.
    Diagnostics only: this never changes what the test asserts.
    """
    orb = [r for r in _events() if str(r.get("event", "")).startswith("orb_")]
    skip = {"event", "timestamp", "level", "logger"}
    lines = []
    for r in orb[-limit:]:
        fields = " ".join(f"{k}={v}" for k, v in r.items() if k not in skip)
        lines.append(f"  {r.get('timestamp', '?')} {r.get('event')} {fields}")
    return "orb events (tail):\n" + "\n".join(lines)


def _primary_diag(primary: subprocess.Popen[str]) -> str:
    """Stop the primary (if still running) and report its exit state and stderr.

    Runs only on failure. A Python traceback from the show handler, if one was
    raised, lands in the primary's stderr, which is otherwise never read.
    """
    if primary.poll() is None:
        primary.kill()
    try:
        _out, err = primary.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        return "primary stderr: <unavailable: communicate timed out>"
    return f"primary returncode={primary.returncode}\nprimary stderr (tail):\n{(err or '')[-2000:]}"


def _raw_log_report(limit: int = 60) -> str:
    """Raw tail of the test's log file, with unparseable lines marked.

    _events() silently skips lines that are not valid JSON. If two processes
    append at the same moment, a line can be overwritten or merged, and the
    event then vanishes from the parsed view. This shows the raw lines so
    such damage is visible. Diagnostics only.
    """
    path = _log_path()
    if not path.exists():
        return f"log file: {path} (missing)"
    raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for line in raw[-limit:]:
        if not line.strip():
            continue
        try:
            json.loads(line)
            out.append("  ok  " + line[:300])
        except json.JSONDecodeError:
            out.append("  BAD " + repr(line[:300]))
    return f"log file: {path} ({len(raw)} lines)\n" + "\n".join(out)


def _wait_for(predicate, timeout: float) -> list[dict[str, object]]:
    """Poll until *predicate(records)* is non-empty; return the match."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        matched = predicate(_events())
        if matched:
            return matched
        time.sleep(0.1)
    return []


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


def _run_secondary(
    args: list[str], timeout: float = START_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.run(
        args,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_primary_shows_orb_and_ipc_reuses_it() -> None:
    """Startup: one window, restore-before-show; IPC: show+raise, no duplicates."""
    primary = _spawn_orb()
    try:
        started = _wait_for(
            lambda rs: [r for r in rs if r.get("event") == "orb_app_started"],
            START_TIMEOUT,
        )
        assert started, (
            "primary never started; stderr="
            + (primary.stderr.read()[-800:] if primary.poll() is not None else "n/a")
        )

        # AC1: exactly one window created.
        created = _wait_for(
            lambda rs: [r for r in rs if r.get("event") == "orb_window_created"],
            START_TIMEOUT,
        )
        assert created, "orb_window_created never logged"
        assert len(created) == 1, f"expected one created window: {created}"

        # AC2+AC3: restored before first display, then shown.
        restored = _wait_for(
            lambda rs: [r for r in rs if r.get("event") == "orb_window_restored"],
            START_TIMEOUT,
        )
        assert restored, "orb_window_restored never logged"
        assert isinstance(restored[0].get("x"), int) and isinstance(
            restored[0].get("y"), int
        ), f"restored coordinates must be integers: {restored[0]}"
        shown = _wait_for(
            lambda rs: [
                r
                for r in rs
                if r.get("event") == "orb_window_shown" and r.get("source") == "startup"
            ],
            START_TIMEOUT,
        )
        assert shown, "startup orb_window_shown never logged"

        records = _events()
        restored_idx = next(
            i for i, r in enumerate(records) if r.get("event") == "orb_window_restored"
        )
        shown_idx = next(
            i
            for i, r in enumerate(records)
            if r.get("event") == "orb_window_shown" and r.get("source") == "startup"
        )
        assert restored_idx < shown_idx, (
            "position restoration must happen before the first display"
        )

        # AC4+AC6 (part 1): secondary probe — GUI-free contract — and its
        # show_orb request is answered by raising the existing window.
        probe = _run_secondary([sys.executable, "-c", _SECONDARY_PROBE])
        assert probe.returncode == 0, (
            f"secondary probe rc={probe.returncode} stderr={probe.stderr[-800:]}\n"
            + _orb_summary()
        )
        result_line = next(
            (ln for ln in probe.stdout.splitlines() if ln.startswith("RESULT ")), None
        )
        assert result_line is not None, f"probe output: {probe.stdout!r}"
        assert "rc=0" in result_line, f"{result_line}\n" + _orb_summary()
        assert "widget_app=False" in result_line, (
            f"secondary must not create a QApplication: {result_line}"
        )
        assert "orb_window_mod=False" in result_line, (
            f"secondary must not import the orb window: {result_line}"
        )
        assert "orb_positioning_mod=False" in result_line, (
            f"secondary must not import position restore: {result_line}"
        )

        ipc_first = _wait_for(
            lambda rs: [
                r
                for r in rs
                if r.get("event") == "orb_window_shown" and r.get("source") == "ipc"
            ],
            RECEIPT_TIMEOUT,
        )
        assert ipc_first, "ipc orb_window_shown never logged for the probe"

        # AC5: a repeated show_orb request must not create another window.
        try:
            second = _run_secondary(
                [sys.executable, "-m", "pc_agent", "--orb"], timeout=START_TIMEOUT
            )
        except subprocess.TimeoutExpired as exc:
            err = AssertionError(
                f"second secondary did not exit within {START_TIMEOUT}s "
                f"(stderr={str(exc.stderr)[-800:]!r})\n" + _orb_summary()
            )
            raise err from exc
        assert second.returncode == 0, (
            f"second secondary rc={second.returncode} err={second.stderr[-800:]}\n"
            + _orb_summary()
        )
        ipc_second = _wait_for(
            lambda rs: [
                r
                for r in rs
                if r.get("event") == "orb_window_shown" and r.get("source") == "ipc"
            ],
            RECEIPT_TIMEOUT,
        )
        # first wait returned >=1; poll until both requests were served.
        deadline = time.monotonic() + RECEIPT_TIMEOUT
        while len(ipc_second) < 2 and time.monotonic() < deadline:
            ipc_second = [
                r
                for r in _events()
                if r.get("event") == "orb_window_shown" and r.get("source") == "ipc"
            ]
            time.sleep(0.1)
        if len(ipc_second) < 2:
            raise AssertionError(
                f"both show requests must be served: {ipc_second}\n"
                + _orb_summary()
                + "\n"
                + _primary_diag(primary)
                + "\n"
                + _raw_log_report()
            )

        # Still exactly one window after repeated IPC.
        all_created = [
            r for r in _events() if r.get("event") == "orb_window_created"
        ]
        assert len(all_created) == 1, f"duplicate window created: {all_created}"

        if sys.platform == "win32":
            # No graceful SIGTERM semantics for the harness on Windows;
            # clean shutdown verification stays a manual item (as in S2).
            return

        # AC7 (process level): production signal shutdown closes the
        # window with the rest of the lifecycle (orb_app_quit + endpoint).
        primary.terminate()
        try:
            returncode = primary.wait(timeout=10)
        except subprocess.TimeoutExpired:
            primary.kill()
            raise AssertionError("primary did not exit within 10s of SIGTERM") from None
        assert returncode == 0, f"primary exit code {returncode} after SIGTERM"
        quit_events = _wait_for(
            lambda rs: [r for r in rs if r.get("event") == "orb_app_quit"], 2.0
        )
        assert quit_events, "orb_app_quit missing after SIGTERM"
        name = os.environ["PC_AGENT_ORB_SOCKET"]
        endpoint = Path(name) if os.path.isabs(name) else Path("/tmp") / name
        assert not endpoint.exists(), "endpoint left behind after clean quit"
    finally:
        if primary.poll() is None:
            primary.kill()
            primary.wait(timeout=5)
