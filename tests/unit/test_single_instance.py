"""S2 unit tests — protocol, socket identity and single-instance election.

Covers the S2 plan Revision 4 rules as adapted to Qt 6.12 semantics
(ADR-006): probe-first election (a live endpoint is never listened on or
removed), Guard-R POSIX stale recovery in the rare AddressInUse branch
(evidence + inode + bounded removal), Windows fail-closed policy, and the
secondary fast path (subprocess: a QCoreApplication must never be created
in the pytest process).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pc_agent.ui import single_instance
from pc_agent.ui.single_instance import (
    CMD_SHOW_ORB,
    MAX_FRAME_BYTES,
    FrameError,
    ProbeOutcome,
    Role,
    SocketError,
    elect,
    encode_frame,
    parse_frame,
    socket_name,
)

# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


def test_encode_frame_roundtrip() -> None:
    frame = parse_frame(encode_frame(CMD_SHOW_ORB))
    assert frame.version == 1
    assert frame.cmd == CMD_SHOW_ORB
    assert encode_frame(CMD_SHOW_ORB).endswith(b"\n")


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"x" * (MAX_FRAME_BYTES + 1), "oversize"),
        (b"{not-json", "malformed_json"),
        (b"[1,2]", "not_object"),
        (b'{"v":2,"cmd":"show_orb"}', "bad_version"),
        (b'{"v":true,"cmd":"show_orb"}', "bad_version"),
        (b"{}", "bad_version"),
        (b'{"v":1,"cmd":"drop_table"}', "unknown_cmd"),
        (b'{"v":1,"cmd":5}', "unknown_cmd"),
    ],
)
def test_parse_frame_rejects(raw: bytes, reason: str) -> None:
    with pytest.raises(FrameError, match=reason):
        parse_frame(raw)


# ---------------------------------------------------------------------------
# Socket identity
# ---------------------------------------------------------------------------


def test_socket_name_default_uses_uid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(single_instance.SOCKET_ENV_VAR, raising=False)
    if sys.platform == "win32":
        pytest.skip("POSIX uid naming verified on POSIX")
    assert socket_name() == f"pc-agent-orb-{os.getuid()}"


def test_socket_name_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(single_instance.SOCKET_ENV_VAR, "pc-agent-orb-custom")
    assert socket_name() == "pc-agent-orb-custom"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _endpoint_path(name: str) -> Path:
    return Path(name) if os.path.isabs(name) else Path(tempfile.gettempdir()) / name


def _install_removal_spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Spy on QLocalServer.removeServer within single_instance (Rev 4 rules)."""
    calls: list[str] = []
    original_remove = single_instance.QLocalServer.removeServer

    class SpyServer(QLocalServer):
        @staticmethod
        def removeServer(name: str) -> bool:
            calls.append(name)
            return original_remove(name)

    monkeypatch.setattr(single_instance, "QLocalServer", SpyServer)
    return calls


def _inject_in_use(
    monkeypatch: pytest.MonkeyPatch,
    failures: int = 1,
    error: object = SocketError.AddressInUseError,
) -> None:
    """Make the next ``failures`` listen() attempts fail with *error*.

    The in-use branch is only reachable via a TOCTOU race on Qt 6.12 POSIX
    (listen() unlinks otherwise), so it is exercised through this seam
    while keeping every other operation real. On Windows, ``listen()`` is
    not name-exclusive at all, so tests inject the failure explicitly to
    exercise the branch policies.
    """
    real_factory = single_instance._make_server
    remaining = {"n": failures}

    class InUseWhenAsked:
        def __init__(self) -> None:
            self._real = real_factory()
            self._forced = False

        def setSocketOptions(self, options: QLocalServer.SocketOption) -> None:
            self._real.setSocketOptions(options)

        def listen(self, name: str) -> bool:
            if remaining["n"] > 0:
                remaining["n"] -= 1
                self._forced = True
                return False
            return self._real.listen(name)

        def serverError(self) -> object:
            if self._forced:
                return error
            return self._real.serverError()

        def close(self) -> None:
            self._real.close()

        def isListening(self) -> bool:
            return self._real.isListening()

        def waitForNewConnection(self, msecs: int) -> object:
            return self._real.waitForNewConnection(msecs)

        def nextPendingConnection(self) -> object:
            return self._real.nextPendingConnection()

    monkeypatch.setattr(single_instance, "_make_server", InUseWhenAsked)


def _listen_existing(name: str) -> QLocalServer:
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    assert server.listen(name), server.serverError()
    return server


# ---------------------------------------------------------------------------
# Election — primary / fail-closed
# ---------------------------------------------------------------------------


def test_elect_primary_binds_fresh_endpoint() -> None:
    name = f"pc-agent-orb-t-primary-{os.getpid()}"
    result = elect(name)
    assert result.role is Role.PRIMARY
    assert result.mode == "primary"
    assert result.server is not None and result.server.isListening()
    result.server.close()
    QLocalServer.removeServer(name)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "POSIX path-based listen failure; Windows counterpart is "
        "test_windows_not_in_use_listen_failure_fails_closed"
    ),
)
def test_elect_non_in_use_listen_error_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    result = elect("/nonexistent-dir-pc-agent-xyz/sock")
    assert result.role is Role.FAILED
    assert result.reason == "not_in_use_no_recovery"
    assert removals == []


def test_elect_inconclusive_probe_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    name = f"pc-agent-orb-t-inconcl-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")
    monkeypatch.setattr(
        single_instance,
        "_probe",
        lambda n: (ProbeOutcome.INCONCLUSIVE, None, "SocketTimeoutError"),
    )
    try:
        result = elect(name)
        assert result.role is Role.FAILED
        assert result.reason == "probe_inconclusive:SocketTimeoutError"
        assert removals == []
        assert path.exists()  # never even listened (would risk a steal)
    finally:
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Election — stale endpoint claimed (probe-first, no own removal)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX endpoint semantics")
def test_elect_stale_endpoint_claimed_without_own_removal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dead/regular-file endpoint is claimed after stale evidence.

    Qt 6.12 performs the physical stale removal inside listen(); our code
    must not call removeServer itself (rules 1-2).
    """
    removals = _install_removal_spy(monkeypatch)
    name = f"pc-agent-orb-t-stale-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")  # regular file -> connect refused (stale evidence)
    try:
        result = elect(name)
        assert result.role is Role.PRIMARY
        assert result.mode == "primary"
        assert result.server is not None and result.server.isListening()
        assert removals == []  # we never called removeServer
        assert stat.S_ISSOCK(path.stat().st_mode)  # now a real socket
        result.server.close()
        QLocalServer.removeServer(name)
    finally:
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Election — Guard-R in-use branch (injected TOCTOU failure)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "POSIX Guard-R (inode identity + removeServer recovery; "
        "Windows policy = windows_stale_recovery_unsupported"
    ),
)
def test_guard_r_recovers_stale_with_single_removal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-guardr-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")  # stale evidence: regular file, connect refused
    try:
        result = elect(name)
        assert result.role is Role.PRIMARY
        assert result.mode == "recovered"
        assert result.server is not None and result.server.isListening()
        assert len(removals) == 1  # bounded: exactly one removal (rule 5)
        result.server.close()
        QLocalServer.removeServer(name)
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "POSIX Guard-R (inode identity + removeServer recovery; "
        "Windows policy = windows_stale_recovery_unsupported"
    ),
)
def test_guard_r_identity_change_aborts_removal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-inode-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")

    calls = {"n": 0}

    def fake_probe(probe_name: str) -> tuple[ProbeOutcome, QLocalSocket | None, str | None]:
        calls["n"] += 1
        if calls["n"] == 3:
            # Probe order: 1 outside, 2 under-lock re-probe, 3 Guard-R's
            # fresh probe - identity must change between the Guard-R pair.
            path.unlink(missing_ok=True)
            path.write_bytes(b"other")
        return (ProbeOutcome.STALE, None, "ServerNotFoundError")

    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    try:
        result = elect(name)
        assert result.role is Role.FAILED
        assert result.reason == "stale_identity_changed"
        assert removals == []  # R3: identity mismatch -> never remove
        assert calls["n"] == 3
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "POSIX Guard-R (inode identity + removeServer recovery; "
        "Windows policy = windows_stale_recovery_unsupported"
    ),
)
def test_guard_r_reprobe_inconclusive_aborts_removal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-reprobe-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")

    calls = {"n": 0}

    def fake_probe(probe_name: str) -> tuple[ProbeOutcome, QLocalSocket | None, str | None]:
        calls["n"] += 1
        # 1 outside probe, 2 under-lock re-probe: both stale so elect
        # reaches Guard-R; 3 is Guard-R's fresh probe -> inconclusive.
        if calls["n"] < 3:
            return (ProbeOutcome.STALE, None, "ConnectionRefusedError")
        return (ProbeOutcome.INCONCLUSIVE, None, "SocketTimeoutError")

    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    try:
        result = elect(name)
        assert result.role is Role.FAILED
        assert result.reason == "probe_inconclusive_after_stale:SocketTimeoutError"
        assert removals == []  # R3: re-probe inconclusive -> fail safe, no removal
    finally:
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Election — Windows fail-closed policy (Rev 4, rule 2)
# ---------------------------------------------------------------------------


def test_elect_windows_never_removes_in_in_use_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    removals = _install_removal_spy(monkeypatch)
    monkeypatch.setattr(single_instance, "_is_windows", lambda: True)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-win-{os.getpid()}"
    path = _endpoint_path(name)
    path.write_bytes(b"")
    monkeypatch.setattr(
        single_instance,
        "_probe",
        lambda n: (ProbeOutcome.STALE, None, "ServerNotFoundError"),
    )
    try:
        result = elect(name)
        assert result.role is Role.FAILED
        assert result.reason == "windows_stale_recovery_unsupported"
        assert removals == []  # Windows: no removeServer in recovery, ever
        assert path.exists()  # endpoint untouched
    finally:
        path.unlink(missing_ok=True)


def test_elect_windows_in_use_race_signals_live_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows in-use contradiction + live winner on re-probe -> secondary.

    The winner is a REAL primary subprocess whose event loop consumes the
    signal concurrently — Qt's Windows named pipes use a zero-byte
    buffer (qlocalserver_win.cpp BUFSIZE 0), so a send only completes
    when the reader reads; an in-process server with no event loop can
    never receive it. Probe calls 1 and 2 are forced stale so the
    Windows branch's own re-probe (call 3) is what must discover the
    winner — that is the exact branch under test (the previous version's
    call-2 fast path returned before the injected in-use listen ever
    ran).
    """
    removals = _install_removal_spy(monkeypatch)
    monkeypatch.setattr(single_instance, "_is_windows", lambda: True)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-winrace-{os.getpid()}"

    env = os.environ.copy()
    env["PC_AGENT_ORB_SOCKET"] = name
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    winner = subprocess.Popen(
        [sys.executable, "-m", "pc_agent", "--orb"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    real_probe = single_instance._probe
    calls = {"n": 0}

    def fake_probe(probe_name: str) -> tuple[ProbeOutcome, QLocalSocket | None, str | None]:
        calls["n"] += 1
        if calls["n"] <= 2:
            # 1 outside probe, 2 under-lock re-probe: both forced stale so
            # elect reaches the injected in-use listen and the Windows
            # branch re-probe (call 3) is the first to see the winner.
            return (ProbeOutcome.STALE, None, "ServerNotFoundError")
        return real_probe(probe_name)

    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    try:
        # Wait until the real winner is FULLY up, without consuming
        # fake-probe call counts. CONNECTED alone only proves the
        # initial listen: the primary then runs confirm -> rebind ->
        # wiring -> exec (ADR-006), and a signal sent into that window
        # dies with the pre-rebind listener or the pre-wiring accept
        # (round-10 flake root cause). orb_app_started logs after the
        # endpoint is stable — the readiness this test's docstring
        # requires ("event loop consumes the signal").
        deadline = time.monotonic() + 30.0
        while True:
            outcome, _, _ = real_probe(name)
            started = _find_log_event("orb_app_started") is not None
            if outcome is ProbeOutcome.CONNECTED and started:
                break
            assert winner.poll() is None, winner.stderr.read()[-600:]
            assert time.monotonic() < deadline, "winner primary never came up"
            time.sleep(0.2)

        result = elect(name)
        assert result.role is Role.SECONDARY
        assert result.signal_ok is True, result.reason
        assert removals == []
        assert calls["n"] >= 3, "Windows branch re-probe never ran"

        # Real delivery: the winner's event loop logged the receipt.
        received = _wait_for_log_event("orb_show_orb_received", 10.0)
        assert received is not None, "winner never received show_orb"
        assert received.get("cmd") == "show_orb"
    finally:
        if winner.poll() is None:
            winner.kill()
            winner.wait(timeout=5)


def _find_log_event(event: str) -> dict[str, object] | None:
    """Single scan of this test's isolated log file for *event*."""
    from pc_agent.config import config_file_path

    log_file = config_file_path().parent / "logs" / "pc-agent.log"
    if not log_file.exists():
        return None
    for line in log_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue  # torn line from a concurrent writer
        if record.get("event") == event:
            return record
    return None


def _wait_for_log_event(event: str, timeout: float) -> dict[str, object] | None:
    """Wait for *event* in this test's isolated log file (fresh per test)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = _find_log_event(event)
        if record is not None:
            return record
        time.sleep(0.1)
    return None


def test_windows_not_in_use_listen_failure_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-in-use listen failure fails closed with zero removals.

    On Windows ``listen()`` is not name-exclusive, so the
    ``not_in_use_no_recovery`` branch is unreachable through natural
    probe-NotFound states; it is exercised through the injected-failure
    seam (same branch the POSIX test covers via a nonexistent
    directory), asserting the rule-1/2 policy on both platforms.
    """
    removals = _install_removal_spy(monkeypatch)
    monkeypatch.setattr(single_instance, "_is_windows", lambda: True)
    _inject_in_use(monkeypatch, failures=1, error=SocketError.SocketAccessError)
    name = f"pc-agent-orb-t-winaccess-{os.getpid()}"
    monkeypatch.setattr(
        single_instance,
        "_probe",
        lambda n: (ProbeOutcome.STALE, None, "ServerNotFoundError"),
    )
    result = elect(name)
    assert result.role is Role.FAILED
    assert result.reason == "not_in_use_no_recovery"
    assert removals == []


# ---------------------------------------------------------------------------
# Secondary fast path — subprocesses (G4b + G7: QCoreApplication, never GUI)
# ---------------------------------------------------------------------------

_CHILD_ELECT_SCRIPT = """
import json
import sys

import pc_agent.ui.single_instance as si

calls = []
original_remove = si.QLocalServer.removeServer


class SpyServer(si.QLocalServer):
    @staticmethod
    def removeServer(name):
        calls.append(name)
        return original_remove(name)


si.QLocalServer = SpyServer
result = si.elect(sys.argv[1])

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

core = QCoreApplication.instance()
print(
    "RESULT:"
    + json.dumps(
        {
            "role": result.role.value,
            "signal_ok": result.signal_ok,
            "removals": len(calls),
            "core_type": type(core).__name__ if core is not None else None,
            "is_qapp": isinstance(core, QApplication),
            "reason": result.reason,
        }
    )
)
"""


def test_secondary_signals_live_primary_and_never_creates_qapplication() -> None:
    """G4b (live endpoint never removed) + G7 (secondary = QCoreApplication)."""
    name = f"pc-agent-orb-t-second-{os.getpid()}"
    server = _listen_existing(name)
    child_result: dict[str, object] = {}
    accepted: dict[str, object] = {"ok": False, "frame": b""}

    def accept_and_read() -> None:
        # MUST run concurrently with the child's send: Qt's Windows
        # named pipes use a zero-byte buffer (qlocalserver_win.cpp
        # BUFSIZE 0), so a write only completes when a reader consumes
        # it. waitForNewConnection polls the listen fd directly (raw
        # poll on Unix, the shared event handle on Windows) — no event
        # loop required. PySide6 holds the GIL for the whole blocking
        # wait, so the child MUST already be running as its own process
        # before this thread starts. Multiple connections may arrive
        # (the Windows signal retry), so read until the frame shows up.
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            raw = server.waitForNewConnection(remaining_ms)  # (connected, timedOut)
            ok = raw[0] if isinstance(raw, tuple) else raw
            if not ok:
                break
            conn = server.nextPendingConnection()
            if conn is None:
                continue
            if conn.waitForReadyRead(5000):
                frame = bytes(conn.readAll())
                if frame == encode_frame(CMD_SHOW_ORB):
                    accepted["frame"] = frame
                    accepted["ok"] = True
                    conn.disconnectFromServer()
                    return
            conn.disconnectFromServer()

    child: subprocess.Popen[str] | None = None
    reader_thread: threading.Thread | None = None
    try:
        # Spawn the child FIRST: it is an independent process, so it can
        # boot and connect while the reader thread below holds the GIL
        # inside waitForNewConnection.
        child = subprocess.Popen(
            [sys.executable, "-c", _CHILD_ELECT_SCRIPT, name],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        reader_thread = threading.Thread(target=accept_and_read, daemon=True)
        reader_thread.start()
        out, err = child.communicate(timeout=40)
        child_result = {"rc": child.returncode, "stdout": out, "stderr": err}
        reader_thread.join(timeout=20)
        assert child_result["rc"] == 0, child_result["stderr"]
        line = next(
            (ln for ln in str(child_result["stdout"]).splitlines()
             if ln.startswith("RESULT:")),
            None,
        )
        assert line is not None, child_result["stdout"]
        payload = json.loads(line.removeprefix("RESULT:"))
        assert payload["role"] == "secondary"
        assert payload["signal_ok"] is True
        assert payload["removals"] == 0  # live endpoint: zero removals
        # G7 (spike amendment): exact type check, never QApplication.
        assert payload["core_type"] == "QCoreApplication"
        assert payload["is_qapp"] is False

        # The parent (live primary) must receive the show_orb frame.
        assert accepted["ok"], "primary never accepted/read the signal"
        assert accepted["frame"] == encode_frame(CMD_SHOW_ORB)
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            with contextlib.suppress(Exception):
                child.wait(timeout=5)
        server.close()
        QLocalServer.removeServer(name)


# ---------------------------------------------------------------------------
# Endpoint lock hardening (review round 4)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_lock_path_is_independent_of_temp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same endpoint name -> same lock file whatever TMPDIR/TEMP/TMP say.

    The lock must not consult temporary-directory environment (or
    tempfile's cache) at all: its directory comes from the passwd DB.
    """
    import pwd

    name = "pc-agent-orb-uid-envtest"
    base = single_instance._lock_file_path(name)
    for var in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(var, f"/tmp/evil-{var}")
    # Poison the cache too: an implementation calling gettempdir() would
    # change the path and fail this test.
    monkeypatch.setattr(tempfile, "gettempdir", lambda: "/tmp/evil-cached")
    assert single_instance._lock_file_path(name) == base
    home = pwd.getpwuid(os.getuid()).pw_dir
    assert base.startswith(os.path.join(home, ".cache", "pc-agent") + os.sep)
    assert "/tmp/evil" not in base
    # Distinct endpoint names resolve to distinct lock files.
    assert single_instance._lock_file_path(name + "-other") != base


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX lock semantics")
def test_endpoint_lock_refuses_symlink(monkeypatch: pytest.MonkeyPatch) -> None:
    """A symlink at the lock path must never be followed (fail closed)."""
    name = f"pc-agent-orb-t-symlink-{os.getpid()}"
    path = Path(single_instance._lock_file_path(name))
    victim = Path(tempfile.gettempdir()) / f"pc-agent-victim-{os.getpid()}"
    victim.write_text("precious", encoding="utf-8")
    path.unlink(missing_ok=True)
    path.symlink_to(victim)
    try:
        with (
            pytest.raises(RuntimeError, match="endpoint_lock_unavailable"),
            single_instance.endpoint_lock(name),
        ):
            pass  # unreachable: open must fail closed
        assert victim.read_text(encoding="utf-8") == "precious"
    finally:
        path.unlink(missing_ok=True)
        victim.unlink(missing_ok=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX lock semantics")
def test_endpoint_lock_refuses_non_regular_file() -> None:
    """A FIFO (or any non-regular object) at the lock path fails closed."""
    name = f"pc-agent-orb-t-fifo-{os.getpid()}"
    path = Path(single_instance._lock_file_path(name))
    path.unlink(missing_ok=True)
    os.mkfifo(path)
    try:
        with (
            pytest.raises(RuntimeError, match="not_regular_file"),
            single_instance.endpoint_lock(name),
        ):
            pass  # unreachable: validation must fail closed
    finally:
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Lock-directory trust chain (review round 5)
# ---------------------------------------------------------------------------


def _fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the passwd-home lookup at a private temp directory."""
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    monkeypatch.setattr(single_instance, "_passwd_home", lambda: str(home))
    return home


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_lock_directory_normal_user_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A safe, ordinary user directory setup keeps working end to end."""
    home = _fake_home(tmp_path, monkeypatch)

    # Fresh home: .cache and the leaf are created private (0700).
    fd = single_instance._lock_directory()
    try:
        assert stat.S_ISDIR(os.fstat(fd).st_mode)
    finally:
        os.close(fd)
    cache = home / ".cache"
    leaf = cache / "pc-agent"
    assert stat.S_IMODE(cache.stat().st_mode) == 0o700
    assert stat.S_IMODE(leaf.stat().st_mode) == 0o700

    # Existing normal .cache (0755, user-owned) is accepted unchanged.
    leaf.rmdir()
    cache.chmod(0o755)
    fd = single_instance._lock_directory()
    os.close(fd)
    assert stat.S_IMODE(cache.stat().st_mode) == 0o755  # never chmod'd

    # Full production path: endpoint_lock works against this home.
    with single_instance.endpoint_lock("pc-agent-orb-normal-setup"):
        pass
    lock_file = cache / "pc-agent" / single_instance._lock_file_name(
        "pc-agent-orb-normal-setup"
    )
    assert lock_file.is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_lock_directory_rejects_cache_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlinked .cache must not be followed (O_NOFOLLOW -> fail closed)."""
    home = _fake_home(tmp_path, monkeypatch)
    evil = tmp_path / "evil-target"
    evil.mkdir()
    (home / ".cache").symlink_to(evil)
    with pytest.raises(RuntimeError, match="endpoint_lock_unavailable"):
        single_instance._lock_directory()
    # The symlink was not followed: nothing was created in the target.
    assert list(evil.iterdir()) == []


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_lock_directory_rejects_unsafe_cache_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group/other-writable .cache is rejected, not trusted."""
    home = _fake_home(tmp_path, monkeypatch)
    cache = home / ".cache"
    cache.mkdir()
    cache.chmod(0o777)
    with pytest.raises(RuntimeError, match="insecure_permissions"):
        single_instance._lock_directory()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX ownership semantics")
def test_lock_directory_rejects_foreign_cache_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A .cache owned by another user is rejected (needs root to stage)."""
    home = _fake_home(tmp_path, monkeypatch)
    cache = home / ".cache"
    cache.mkdir()
    sudo = shutil.which("sudo")
    if sudo is None or subprocess.run([sudo, "-n", "true"], check=False).returncode != 0:
        pytest.skip("passwordless sudo unavailable; cannot stage foreign ownership")
    uid, gid = os.getuid(), os.getgid()
    try:
        subprocess.run([sudo, "-n", "chown", "0:0", str(cache)], check=True)
        with pytest.raises(RuntimeError, match="foreign_owner"):
            single_instance._lock_directory()
    finally:
        subprocess.run([sudo, "-n", "chown", f"{uid}:{gid}", str(cache)], check=True)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_lock_directory_rejects_foreign_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The passwd home itself is validated, not assumed (safe-perm check).

    Ownership staging requires root (covered for .cache above); here the
    home is made group/other-writable, which must also be rejected.
    """
    home = _fake_home(tmp_path, monkeypatch)
    home.chmod(0o777)
    with pytest.raises(RuntimeError, match="insecure_permissions"):
        single_instance._lock_directory()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_endpoint_lock_fails_closed_without_nofollow_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing O_NOFOLLOW must fail closed — never silently substitute 0."""
    monkeypatch.delattr(os, "O_NOFOLLOW")
    with (
        pytest.raises(RuntimeError, match="missing_required_open_flags"),
        single_instance.endpoint_lock("pc-agent-orb-flag-test"),
    ):
        pass  # unreachable: flags check runs before any open


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX lock-directory trust chain (Windows endpoint_lock is a named mutex)",
)
def test_endpoint_lock_fails_closed_without_odirectory_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing O_DIRECTORY must fail closed the same way."""
    monkeypatch.delattr(os, "O_DIRECTORY")
    with (
        pytest.raises(RuntimeError, match="missing_required_open_flags"),
        single_instance.endpoint_lock("pc-agent-orb-flag-test"),
    ):
        pass  # unreachable: flags check runs before any open


def test_posix_lock_paths_fail_closed_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POSIX lock-file helpers must fail closed if ever reached on Windows.

    Round 9: these ``sys.platform == "win32"`` guards also keep ``pwd``
    and ``os.getuid`` out of ``mypy --platform win32``; the raise must
    stay fail-closed — never fall through to POSIX APIs that do not
    exist on Windows. On Windows the helpers are unreachable anyway
    (``endpoint_lock`` takes the Global-mutex branch first).
    """
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="endpoint_lock_unavailable:not_posix"):
        single_instance._passwd_home()
    with pytest.raises(RuntimeError, match="endpoint_lock_unavailable:not_posix"):
        single_instance._validate_dir_fd(0)
    with pytest.raises(RuntimeError, match="endpoint_lock_unavailable:not_posix"):
        single_instance._open_lock_file("pc-agent-orb-guard-test", 0)


def test_confirm_ownership_preserves_early_connection() -> None:
    """Confirm must not pop/disconnect a racing secondary's connection.

    Round 10: the old confirm disconnected whatever arrived first — a
    secondary's in-flight show_orb connection died silently and the
    signal was lost (the intermittent-flake product cause). The
    accepted connection must stay pending for ``_ServerWiring`` to
    serve, with its data intact.
    """
    name = f"pc-agent-orb-t-confirmpreserve-{os.getpid()}"
    server = single_instance._make_server()
    early = QLocalSocket()
    try:
        assert server.listen(name)
        early.connectToServer(name)
        assert early.waitForConnected(500), early.errorString()
        assert early.write(b"x") != -1
        early.flush()
        if early.bytesToWrite() > 0:  # small writes often flush inline
            early.waitForBytesWritten(500)
        status, thief = single_instance._confirm_ownership(server, name)
        assert status == "owned"
        assert thief is None
        assert early.state() == QLocalSocket.LocalSocketState.ConnectedState
        assert server.hasPendingConnections()
        conn = server.nextPendingConnection()
        assert conn is not None
        assert conn.waitForReadyRead(500)
        assert conn.readAll() == b"x"  # data survived the confirm
    finally:
        with contextlib.suppress(Exception):
            early.disconnectFromServer()
        with contextlib.suppress(Exception):
            server.close()
        # Flush async socket events while the C++ objects are still
        # alive (pytest-qt processes events after locals are gone —
        # pending events for freed objects would segfault it).
        app = QCoreApplication.instance()
        if app is not None:
            for _ in range(3):
                app.processEvents()


def test_send_show_orb_fails_on_dead_connection() -> None:
    """A send into a dead connection must not report success (round 10).

    ``bytesToWrite()==0`` also holds when the peer is gone (the write
    queues nothing), which falsely reported ``signal_ok=True`` after
    the primary's startup rebind dropped the connection — and it
    suppressed the retry that would have healed it.
    """
    name = f"pc-agent-orb-t-deadsend-{os.getpid()}"
    server = single_instance._make_server()
    client = QLocalSocket()
    try:
        assert server.listen(name)
        client.connectToServer(name)
        assert client.waitForConnected(500), client.errorString()
        raw = server.waitForNewConnection(500)
        assert raw[0] if isinstance(raw, tuple) else raw
        peer = server.nextPendingConnection()
        assert peer is not None
        peer.disconnectFromServer()  # peer death, no event loop anywhere
        sent, _ms, error = single_instance._send_show_orb(client)
        assert sent is False
        assert error is not None
    finally:
        with contextlib.suppress(Exception):
            client.disconnectFromServer()
        with contextlib.suppress(Exception):
            server.close()
        # Flush async socket events while the C++ objects are still
        # alive (pytest-qt processes events after locals are gone —
        # pending events for freed objects would segfault it).
        app = QCoreApplication.instance()
        if app is not None:
            for _ in range(3):
                app.processEvents()


class _ScriptedSocket:
    """Minimal QLocalSocket stand-in for the win32 delivery loop.

    Models the two shapes the loop must handle: a live connection whose
    queued write completes only after N reader-waits, and a dead
    connection (step-(b) rebind) that must trigger a reconnect.
    """

    def __init__(self, alive: bool, drain_after: int | None = None) -> None:
        self._alive = alive
        self._drain_after = drain_after
        self.waits = 0
        self.disconnected = False

    def state(self) -> object:
        if self._alive:
            return QLocalSocket.LocalSocketState.ConnectedState
        return QLocalSocket.LocalSocketState.UnconnectedState

    def bytesToWrite(self) -> int:
        if self._drain_after is not None and self.waits >= self._drain_after:
            return 0
        return 1024

    def waitForBytesWritten(self, _ms: int) -> bool:
        self.waits += 1
        return self.bytesToWrite() == 0

    def disconnectFromServer(self) -> None:
        self.disconnected = True
        self._alive = False


def _stub_qcoreapplication(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep _complete_secondary from creating a QCoreApplication in-process."""

    class _StubApp:
        @staticmethod
        def instance() -> _StubApp:
            return _StubApp()

    monkeypatch.setattr(single_instance, "QCoreApplication", _StubApp)


def test_win32_delivery_waits_for_slow_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live connection + queued write: wait for the reader, never drop it.

    Round 11 root cause: both fast-path attempts timed out at 100 ms
    while the winner was still constructing its QApplication; the old
    code abandoned a healthy connection whose write would have
    completed the moment the primary read it.
    """
    _stub_qcoreapplication(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")
    sock = _ScriptedSocket(alive=True, drain_after=2)
    sends: list[object] = []

    def fake_send(s: object) -> tuple[bool, float, str | None]:
        sends.append(s)
        return (False, 1.0, "Unknown error")

    def no_probe(_name: str) -> object:
        raise AssertionError("must not reconnect while the connection is live")

    monkeypatch.setattr(single_instance, "_send_show_orb", fake_send)
    monkeypatch.setattr(single_instance, "_probe", no_probe)
    result = single_instance._complete_secondary(
        sock, "pc-agent-orb-t-deliv-wait", time.perf_counter()
    )
    assert result.role is Role.SECONDARY
    assert result.signal_ok is True, result.reason
    assert len(sends) == 1  # no reconnect on the live path
    assert sock.waits == 2  # waited until the reader drained the queue


def test_win32_delivery_reconnects_after_rebind_death(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dead connection (step-(b) rebind): reconnect and deliver (W6)."""
    _stub_qcoreapplication(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")
    dead = _ScriptedSocket(alive=False)
    fresh = _ScriptedSocket(alive=True, drain_after=1)
    sends: list[object] = []

    def fake_send(s: object) -> tuple[bool, float, str | None]:
        sends.append(s)
        return (False, 1.0, "Unknown error")

    probes: list[str] = []

    def fake_probe(name: str) -> tuple[ProbeOutcome, object, str | None]:
        probes.append(name)
        return (ProbeOutcome.CONNECTED, fresh, None)

    monkeypatch.setattr(single_instance, "_send_show_orb", fake_send)
    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    result = single_instance._complete_secondary(
        dead, "pc-agent-orb-t-deliv-rebind", time.perf_counter()
    )
    assert result.signal_ok is True, result.reason
    assert len(probes) == 1
    assert dead.disconnected
    assert len(sends) == 2  # initial + one after reconnect


def test_win32_delivery_fails_closed_when_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unreachable primary: bounded exit with signal_send_failed:<error>."""
    _stub_qcoreapplication(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")
    dead = _ScriptedSocket(alive=False)

    def fake_send(_s: object) -> tuple[bool, float, str | None]:
        return (False, 1.0, "Unknown error")

    def fake_probe(_name: str) -> tuple[ProbeOutcome, object, str | None]:
        return (ProbeOutcome.STALE, None, "ServerNotFoundError")

    monkeypatch.setattr(single_instance, "_send_show_orb", fake_send)
    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    result = single_instance._complete_secondary(
        dead, "pc-agent-orb-t-deliv-gone", time.perf_counter()
    )
    assert result.role is Role.SECONDARY
    assert result.signal_ok is False
    assert result.reason == "signal_send_failed:ServerNotFoundError"


def test_win32_delivery_budget_bounds_slow_reader_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wedged winner must not hang the loser: bounded budget, fail closed."""
    _stub_qcoreapplication(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(single_instance, "SIGNAL_DELIVERY_BUDGET_MS", 50)
    sock = _ScriptedSocket(alive=True, drain_after=None)  # never drains

    def fake_send(_s: object) -> tuple[bool, float, str | None]:
        return (False, 1.0, "Unknown error")

    def no_probe(_name: str) -> object:
        raise AssertionError("live connection must not trigger reconnect")

    monkeypatch.setattr(single_instance, "_send_show_orb", fake_send)
    monkeypatch.setattr(single_instance, "_probe", no_probe)
    result = single_instance._complete_secondary(
        sock, "pc-agent-orb-t-deliv-budget", time.perf_counter()
    )
    assert result.signal_ok is False
    assert result.reason == "signal_send_failed:delivery_timeout"
    assert sock.waits >= 1


def test_mutex_name_is_environment_independent() -> None:
    """The Windows named-mutex identity must not depend on TMPDIR/TEMP/TMP.

    The lock directory comes from the passwd DB on POSIX for the same
    reason a Windows mutex must come from a stable namespace (Global\\ or
    Local\\, never the process's temporary directory): two processes with
    different TEMP values must still contend for the same lock, or the
    mutual exclusion silently evaporates.
    """
    name = "pc-agent-orb-uid-envtest"  # same name as the POSIX test
    base = single_instance._lock_file_name(name)
    saved = {key: os.environ.get(key) for key in ("TMPDIR", "TEMP", "TMP")}
    try:
        os.environ["TMPDIR"] = "/tmp/attacker-controlled"
        os.environ["TEMP"] = r"C:\attacker\temp"
        os.environ["TMP"] = r"C:\attacker\tmp"
        assert single_instance._lock_file_name(name) == base
        expected = "Global\\" + base  # _lock_file_name already has the prefix
        assert single_instance._mutex_name(name) == expected
        assert single_instance._mutex_name("pc-agent-orb-other") != expected
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.mark.skipif(
    sys.platform != "win32", reason="Windows named mutex (kernel32)"
)
def test_windows_mutex_is_exclusive_across_threads() -> None:
    """Two concurrent endpoint_lock sections must serialize (Win32 mutex)."""
    name = f"pc-agent-orb-t-mutex-{os.getpid()}"
    inside: list[int] = []
    overlap = {"flag": False}
    max_seen = {"n": 0}

    def worker() -> None:
        with single_instance.endpoint_lock(name):
            n = len(inside)
            max_seen["n"] = max(max_seen["n"], n + 1)
            if n > 0:
                overlap["flag"] = True
            inside.append(1)
            time.sleep(0.05)
            inside.pop()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not overlap["flag"], "endpoint_lock sections overlapped"
    assert max_seen["n"] == 1


@pytest.mark.skipif(
    sys.platform != "win32", reason="Windows named mutex (kernel32)"
)
def test_windows_endpoint_lock_creates_no_files(tmp_path: Path) -> None:
    """Windows endpoint_lock must not create any file (mutex = kernel object).

    Regression guard for the lock-path trust chain: a file-creating
    Windows lock would reintroduce the TEMP/HOME trust the round-4
    hardening removed.
    """
    before = set(Path(tempfile.gettempdir()).glob("pc-agent-orb-*"))
    with single_instance.endpoint_lock(f"pc-agent-orb-t-nofile-{os.getpid()}"):
        during = set(Path(tempfile.gettempdir()).glob("pc-agent-orb-*"))
    assert not (during - before), (during - before)
    home = Path.home()
    assert not any(home.glob("pc-agent-orb-lock-*")), list(home.glob("pc-agent-orb-*"))


class _FakeWinMutexApi:
    """Stand-in for the ``(k32, ctypes)`` pair from ``_windows_mutex_api``.

    Round 7 test seam: simulates ``CreateMutexW`` outcomes so POSIX CI
    can verify the fail-closed, no-fallback contract of the Windows
    endpoint lock without a Windows runtime.
    """

    def __init__(self, create_result: object, last_error: int = 0) -> None:
        self.create_calls: list[str] = []
        self.wait_calls: list[tuple[int, int]] = []
        self.release_calls: list[int] = []
        self.close_calls: list[int] = []
        self._create_result = create_result
        self._last_error = last_error
        self.k32 = self
        self.ctypes = SimpleNamespace(get_last_error=lambda: self._last_error)

    def CreateMutexW(
        self, _attr: object, _initially_owned: object, name: str
    ) -> object:
        self.create_calls.append(name)
        return self._create_result

    def WaitForSingleObject(self, handle: int, timeout: int) -> int:
        self.wait_calls.append((handle, timeout))
        return 0  # WAIT_OBJECT_0

    def ReleaseMutex(self, handle: int) -> int:
        self.release_calls.append(handle)
        return 1

    def CloseHandle(self, handle: int) -> int:
        self.close_calls.append(handle)
        return 1


def _patch_mutex_api(
    monkeypatch: pytest.MonkeyPatch, fake: _FakeWinMutexApi
) -> None:
    monkeypatch.setattr(
        single_instance, "_windows_mutex_api", lambda: (fake.k32, fake.ctypes)
    )


def test_windows_mutex_global_failure_fails_closed_no_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed Global CreateMutexW must fail closed — never fall back.

    Round 7: the endpoint (``\\\\.\\pipe\\<name>``) lives in the
    machine-wide NPFS namespace, visible from every session, while a
    session-local mutex is a *different object per session* — a
    fallback would let two sessions hold different locks while
    competing for the same endpoint (fail-open). Simulate
    ERROR_ACCESS_DENIED (5) on the Global name and assert:
    ``endpoint_lock_unavailable`` raised, exactly ONE CreateMutexW
    attempt, and that attempt used the Global identity.
    """
    fake = _FakeWinMutexApi(create_result=None, last_error=5)
    _patch_mutex_api(monkeypatch, fake)
    name = f"pc-agent-orb-t-mutfail-{os.getpid()}"
    with pytest.raises(RuntimeError, match="endpoint_lock_unavailable:CreateMutex:5"):
        single_instance._windows_mutex_acquire(name, 0xFFFFFFFF)
    # Exactly one attempt — the Global identity — no session-local retry.
    assert fake.create_calls == [single_instance._mutex_name(name)]
    assert fake.create_calls[0].startswith("Global\\")
    assert fake.wait_calls == []  # never got as far as waiting


def test_windows_lock_global_failure_never_binds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the Global mutex cannot be created, no endpoint bind happens.

    ``endpoint_lock`` must raise *before* yielding, so the body (the
    ``listen()``/bind step in ``_run_primary``/elect/teardown) never
    executes — the application fails closed instead of binding an
    endpoint it cannot protect.
    """
    fake = _FakeWinMutexApi(create_result=None, last_error=5)
    _patch_mutex_api(monkeypatch, fake)
    name = f"pc-agent-orb-t-nobind-{os.getpid()}"
    server = QLocalServer()
    body = {"ran": False}
    with (
        pytest.raises(RuntimeError, match="endpoint_lock_unavailable"),
        single_instance._endpoint_lock_windows(name),
    ):
        body["ran"] = True
        assert server.listen(name)  # unreachable on the fail-closed path
    assert body["ran"] is False
    assert not server.isListening()
    assert fake.create_calls == [single_instance._mutex_name(name)]


def test_windows_mutex_acquire_uses_global_identity_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Success path: one Global CreateMutexW, INFINITE wait, clean release."""
    fake = _FakeWinMutexApi(create_result=0xABCD)
    _patch_mutex_api(monkeypatch, fake)
    name = f"pc-agent-orb-t-mutexid-{os.getpid()}"
    handle = single_instance._windows_mutex_acquire(name, 0xFFFFFFFF)
    assert handle == 0xABCD
    assert fake.create_calls == [single_instance._mutex_name(name)]
    assert fake.create_calls[0].startswith("Global\\")
    assert fake.wait_calls == [(0xABCD, 0xFFFFFFFF)]
    single_instance._windows_mutex_release(handle)
    assert fake.release_calls == [0xABCD]
    assert fake.close_calls == [0xABCD]
