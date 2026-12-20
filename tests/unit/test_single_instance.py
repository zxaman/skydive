"""S2 unit tests — protocol, socket identity and single-instance election.

Covers the S2 plan Revision 4 rules as adapted to Qt 6.12 semantics
(ADR-006): probe-first election (a live endpoint is never listened on or
removed), Guard-R POSIX stale recovery in the rare AddressInUse branch
(evidence + inode + bounded removal), Windows fail-closed policy, and the
secondary fast path (subprocess: a QCoreApplication must never be created
in the pytest process).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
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


def _inject_in_use(monkeypatch: pytest.MonkeyPatch, failures: int = 1) -> None:
    """Make the next ``failures`` listen() attempts fail with AddressInUseError.

    The in-use branch is only reachable via a TOCTOU race on Qt 6.12 POSIX
    (listen() unlinks otherwise), so it is exercised through this seam
    while keeping every other operation real.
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
                return SocketError.AddressInUseError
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
    """Windows in-use contradiction + live winner on re-probe -> secondary."""
    removals = _install_removal_spy(monkeypatch)
    monkeypatch.setattr(single_instance, "_is_windows", lambda: True)
    _inject_in_use(monkeypatch, failures=1)
    name = f"pc-agent-orb-t-winrace-{os.getpid()}"
    server = _listen_existing(name)  # live winner for the re-probe
    real_probe = single_instance._probe
    calls = {"n": 0}

    def fake_probe(probe_name: str) -> tuple[ProbeOutcome, QLocalSocket | None, str | None]:
        calls["n"] += 1
        if calls["n"] == 1:
            return (ProbeOutcome.STALE, None, "ServerNotFoundError")  # raced
        return real_probe(probe_name)  # re-probe sees the live winner

    monkeypatch.setattr(single_instance, "_probe", fake_probe)
    try:
        result = elect(name)
        assert result.role is Role.SECONDARY
        assert result.signal_ok is True
        assert removals == []
        raw = server.waitForNewConnection(5000)
        accepted = raw[0] if isinstance(raw, tuple) else raw
        assert accepted
        conn = server.nextPendingConnection()
        assert conn.waitForReadyRead(5000)
        assert conn.readAll().data() == encode_frame(CMD_SHOW_ORB)
        conn.disconnectFromServer()
    finally:
        server.close()
        QLocalServer.removeServer(name)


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
    try:
        child = subprocess.run(
            [sys.executable, "-c", _CHILD_ELECT_SCRIPT, name],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert child.returncode == 0, child.stderr
        line = next(
            (ln for ln in child.stdout.splitlines() if ln.startswith("RESULT:")), None
        )
        assert line is not None, child.stdout
        payload = json.loads(line.removeprefix("RESULT:"))
        assert payload["role"] == "secondary"
        assert payload["signal_ok"] is True
        assert payload["removals"] == 0  # live endpoint: zero removals
        # G7 (spike amendment): exact type check, never QApplication.
        assert payload["core_type"] == "QCoreApplication"
        assert payload["is_qapp"] is False

        # The parent (live primary) must receive the show_orb frame.
        raw = server.waitForNewConnection(5000)  # (connected, timedOut)
        accepted = raw[0] if isinstance(raw, tuple) else raw
        assert accepted, "primary never accepted a connection"
        conn = server.nextPendingConnection()
        assert conn.waitForReadyRead(5000)
        frame = conn.readAll().data()
        assert frame == encode_frame(CMD_SHOW_ORB)
        conn.disconnectFromServer()
    finally:
        server.close()
        QLocalServer.removeServer(name)


# ---------------------------------------------------------------------------
# Endpoint lock hardening (review round 4)
# ---------------------------------------------------------------------------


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


def test_endpoint_lock_fails_closed_without_nofollow_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing O_NOFOLLOW must fail closed — never silently substitute 0."""
    monkeypatch.delattr(os, "O_NOFOLLOW")
    with (
        pytest.raises(RuntimeError, match="missing_required_open_flags"),
        single_instance.endpoint_lock("pc-agent-orb-flag-test"),
    ):
        pass  # unreachable: flags check runs before any open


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
