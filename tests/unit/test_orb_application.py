"""S2 unit tests — orb application lifecycle (Revision 4 sequence).

The event loop is stubbed by the conftest seam, so these tests exercise
election → QApplication ownership → wiring → teardown without blocking.
Real event-loop behavior is covered by tests/integration/.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket

import pc_agent.ui.single_instance as si_module
from pc_agent.config import config_file_path
from pc_agent.logging_setup import setup_logging
from pc_agent.ui import application
from pc_agent.ui.application import run_orb_application
from pc_agent.ui.single_instance import (
    CMD_SHOW_ORB,
    ElectionResult,
    Role,
    encode_frame,
)


@pytest.fixture(autouse=True)
def _logging_to_file() -> None:
    """Route structlog events to the isolated per-test log file.

    These tests call run_orb_application() directly (bypassing main(),
    which normally configures logging), so set it up here.
    """
    setup_logging()


def _log_records() -> list[dict[str, object]]:
    log_file = config_file_path().parent / "logs" / "pc-agent.log"
    if not log_file.exists():
        return []
    return [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _has_event(name: str) -> bool:
    return any(r.get("event") == name for r in _log_records())


# ---------------------------------------------------------------------------
# Primary lifecycle (own QApplication, wiring, teardown)
# ---------------------------------------------------------------------------


def test_primary_lifecycle_runs_and_tears_down() -> None:
    sigterm_before = signal.getsignal(signal.SIGTERM)
    sigint_before = signal.getsignal(signal.SIGINT)

    code = run_orb_application()

    assert code == 0
    records = _log_records()
    started = [r for r in records if r.get("event") == "orb_app_started"]
    assert started, "orb_app_started missing"
    assert started[-1].get("mode") in ("primary", "recovered")
    assert started[-1].get("socket")  # endpoint recorded
    assert _has_event("orb_app_quit")
    # Own-instance teardown: endpoint removed after the run.
    name = __import__("os").environ["PC_AGENT_ORB_SOCKET"]
    import os
    import tempfile
    from pathlib import Path as _P

    if sys.platform == "win32":
        # Pipe, not a file: teardown must release every handle so the
        # pipe name disappears (regression for run-2 probe failures).
        outcome, _, _ = si_module._probe(name)
        assert outcome is si_module.ProbeOutcome.STALE, (
            "own pipe still present after teardown"
        )
    else:
        path = _P(name) if os.path.isabs(name) else _P(tempfile.gettempdir()) / name
        assert not path.exists(), "own endpoint must be removed at teardown"
    # Signal handlers restored (rule: no handler leakage from S2).
    assert signal.getsignal(signal.SIGTERM) == sigterm_before
    assert signal.getsignal(signal.SIGINT) == sigint_before


def test_primary_run_is_repeatable_in_process() -> None:
    # QApplication singleton is reused; each run elects and tears down cleanly.
    assert run_orb_application() == 0
    assert run_orb_application() == 0


def test_elect_failure_returns_exit_1(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_elect(name: str) -> ElectionResult:
        return ElectionResult(Role.FAILED, mode="failed", reason="test_failure")

    monkeypatch.setattr(si_module, "elect", fake_elect)
    assert run_orb_application() == 1


def test_secondary_signal_failure_returns_exit_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_elect(name: str) -> ElectionResult:
        return ElectionResult(
            Role.SECONDARY, mode="secondary", signal_ok=False, reason="send_failed"
        )

    monkeypatch.setattr(si_module, "elect", fake_elect)
    assert run_orb_application() == 1


# ---------------------------------------------------------------------------
# Frame dispatch (allowlist-only, no-op hook until S4)
# ---------------------------------------------------------------------------


def test_handle_frame_dispatches_show_orb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(application, "_on_show_orb", lambda: calls.append(1))
    application._handle_frame(b'{"v":1,"cmd":"show_orb"}')
    assert calls == [1]
    assert _has_event("orb_show_orb_received")


def test_handle_frame_rejects_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(application, "_on_show_orb", lambda: calls.append(1))
    application._handle_frame(b"not json at all")
    application._handle_frame(b'{"v":1,"cmd":"shutdown"}')  # D2: no shutdown cmd
    application._handle_frame(b'{"v":9,"cmd":"show_orb"}')
    assert calls == []  # hook never invoked for invalid/unknown frames
    records = _log_records()
    invalid = [r for r in records if r.get("event") == "orb_message_invalid"]
    assert len(invalid) >= 3
    assert not any(r.get("event") == "orb_show_orb_received" for r in records[-3:])


def test_server_wiring_serves_connections_accepted_before_wiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wiring init-drain must serve pre-wiring accepts (round 10).

    A connection accepted before ``_ServerWiring`` exists fires
    ``newConnection`` with no slot connected; without the init drain
    its in-flight show_orb frame is never read (the intermittent-flake
    product cause together with the old confirm's blind disconnect).
    """
    name = f"pc-agent-orb-t-wiringdrain-{os.getpid()}"
    server = si_module._make_server()
    client = QLocalSocket()
    try:
        assert server.listen(name)
        client.connectToServer(name)
        assert client.waitForConnected(500), client.errorString()
        # Accept with NO wiring connected (as during startup confirm).
        raw = server.waitForNewConnection(500)
        assert raw[0] if isinstance(raw, tuple) else raw
        # The frame arrives after the accept, before the wiring exists.
        assert client.write(encode_frame(CMD_SHOW_ORB)) != -1
        client.flush()
        if client.bytesToWrite() > 0:  # small writes often flush inline
            client.waitForBytesWritten(500)
        caught: list[bytes] = []
        monkeypatch.setattr(application, "_handle_frame", caught.append)
        wiring = application._ServerWiring(server)  # init drain pops + wires
        assert len(wiring._buffers) == 1
        conn = next(iter(wiring._buffers))
        assert conn.waitForReadyRead(500)
        assert caught == [encode_frame(CMD_SHOW_ORB).rstrip(b"\n")]
    finally:
        with contextlib.suppress(Exception):
            client.disconnectFromServer()
        with contextlib.suppress(Exception):
            server.close()
        # Flush async socket events while the C++ objects are still
        # alive: pytest-qt runs app.processEvents() in its teardown hook
        # AFTER this frame's locals are gone — pending events for freed
        # objects would segfault it.
        app = QCoreApplication.instance()
        if app is not None:
            for _ in range(3):
                app.processEvents()


def test_show_orb_frame_with_allowlisted_cmd_only() -> None:
    # Sanity: the only allowlisted production command is show_orb.
    assert single_instance_allowlist() == frozenset({CMD_SHOW_ORB})


def single_instance_allowlist() -> frozenset[str]:
    from pc_agent.ui.single_instance import ALLOWED_COMMANDS

    return ALLOWED_COMMANDS


# ---------------------------------------------------------------------------
# G9 — lazy Qt import: non-orb CLI paths never load Qt (spike/plan AC6)
# ---------------------------------------------------------------------------

_LAZY_IMPORT_SCRIPT = """
import sys
from pc_agent.__main__ import main

rc = main(["--version"])
print(
    f"RESULT rc={rc} "
    f"pyside={'PySide6' in sys.modules} "
    f"appmod={'pc_agent.ui.application' in sys.modules}"
)
"""


def test_version_flag_never_imports_qt() -> None:
    child = subprocess.run(
        [sys.executable, "-c", _LAZY_IMPORT_SCRIPT],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert child.returncode == 0, child.stderr
    line = next(ln for ln in child.stdout.splitlines() if ln.startswith("RESULT"))
    assert "rc=0" in line
    assert "pyside=False" in line, line
    assert "appmod=False" in line, line


# ---------------------------------------------------------------------------
# Review fix 2: positive ownership proof before close()/destructor
# ---------------------------------------------------------------------------


class _Flushed(Exception):
    """Sentinel: _flush_and_exit was called (process exit in production)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"flush_and_exit({code})")
        self.code = code


def _stub_flush(monkeypatch: pytest.MonkeyPatch, caught: dict[str, int]) -> None:
    def fake_flush(code: int) -> None:
        caught["code"] = code
        raise _Flushed(code)

    monkeypatch.setattr(application, "_flush_and_exit", fake_flush)


def _failed_reasons() -> list[object]:
    return [
        r.get("reason")
        for r in _log_records()
        if r.get("event") == "orb_single_instance_failed"
    ]


def test_run_primary_fails_closed_when_ownership_unverifiable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review finding 2: peer-PID proof unverifiable -> no close(), no unlink.

    The proof dispatcher (``endpoint_peer_pid``: SO_PEERCRED on Linux,
    GetNamedPipeServerProcessId on Windows) returning None must fail
    closed on every platform; the endpoint must remain untouched, which
    is asserted via file presence on POSIX and pipe liveness on Windows.
    """
    name = f"pc-agent-orb-t-unverif-{os.getpid()}"
    server = si_module._make_server()
    assert server.listen(name)
    path = Path(tempfile.gettempdir()) / name
    caught: dict[str, int] = {}
    _stub_flush(monkeypatch, caught)
    monkeypatch.setattr(si_module, "endpoint_peer_pid", lambda sock: None)
    try:
        with pytest.raises(_Flushed):
            application._run_primary(server, name, "primary")
        assert caught["code"] == 1
        assert server.isListening(), "server was closed without ownership proof"
        if sys.platform == "win32":
            # Named pipe, not a file: liveness is the equivalent property.
            outcome, _, _ = si_module._probe(name)
            assert outcome is si_module.ProbeOutcome.CONNECTED, (
                "endpoint destroyed without ownership proof"
            )
        else:
            assert path.exists(), "endpoint was unlinked without ownership proof"
        assert "ownership_unverifiable" in _failed_reasons()
    finally:
        if server.isListening():  # we own it - normal close is safe
            server.close()
        si_module.QLocalServer.removeServer(name)


def test_run_primary_fails_closed_when_endpoint_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review finding 2: cannot connect -> no close(), no unlink."""
    unreachable = f"pc-agent-orb-t-nosock-{os.getpid()}"  # no endpoint here
    held = f"pc-agent-orb-t-held-{os.getpid()}"
    server = si_module._make_server()
    assert server.listen(held)
    caught: dict[str, int] = {}
    _stub_flush(monkeypatch, caught)
    try:
        with pytest.raises(_Flushed):
            application._run_primary(server, unreachable, "primary")
        assert caught["code"] == 1
        assert server.isListening(), "server was closed despite unproven ownership"
        assert "ownership_check_connect_failed" in _failed_reasons()
    finally:
        if server.isListening():  # we own it - normal close is safe
            server.close()
        si_module.QLocalServer.removeServer(held)
