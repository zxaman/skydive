"""S2 integration tests — real processes, real Qt event loop (G10).

Runs the actual ``python -m pc_agent --orb`` in subprocesses: first
instance becomes primary (blocking event loop), a second instance must
signal it via ``show_orb`` and exit fast. On POSIX the primary is stopped
with SIGTERM to verify the production signal-driven shutdown path.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pytest
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pc_agent.config import config_file_path
from pc_agent.ui.single_instance import CMD_SHOW_ORB, encode_frame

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


def _direct_interpreter(
    cmd: list[str], env: dict[str, str]
) -> tuple[list[str], dict[str, str]]:
    """Launch the real interpreter on Windows venvs (CPython pattern).

    On Windows, ``sys.executable`` inside a venv is CPython's
    venvlauncher redirector: it spawns the base interpreter as a child
    and waits, so ``Popen.pid`` is the redirector's PID while
    ``os.getpid()`` in the child is the real interpreter's — any test
    comparing the two fails deterministically (observed on Windows 11:
    concurrent-startup race, logged 10624 vs Popen 2124). CPython
    itself bypasses the redirector the same way in
    ``Lib/multiprocessing/popen_spawn_win32.py``: run
    ``sys._base_executable`` with ``__PYVENV_LAUNCHER__`` set to the
    venv interpreter so the child keeps its venv identity. Off Windows
    (or outside a venv) the command and env are returned unchanged.
    """
    if sys.platform != "win32":
        return cmd, env
    base = getattr(sys, "_base_executable", None)
    if not base or base == sys.executable:
        return cmd, env
    return [base, *cmd[1:]], {**env, "__PYVENV_LAUNCHER__": sys.executable}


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


# ---------------------------------------------------------------------------
# Review fixes (S2 round 2)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX blind-unlink semantics (ADR-006)")
def test_lost_bind_race_never_unlinks_winners_endpoint() -> None:
    """Review finding 1: a loser that already listened must exit via
    flush_and_exit (os._exit) so its QLocalServer destructor never
    deletes the winner's live endpoint.

    The child runs elect() on an absent endpoint; between its listen()
    and its ownership confirm, the parent binds (the winner). The real
    confirm reports ``lost``; the child must signal the winner and exit
    without destructors.
    """
    name = f"pc-agent-orb-t-loser-{uuid.uuid4().hex[:8]}"
    child_src = textwrap.dedent(
        """
        import sys

        import pc_agent.ui.single_instance as si

        original_confirm = si._confirm_ownership

        def sync_confirm(server, endpoint):
            print("CONFIRMING", flush=True)  # listen() already succeeded
            sys.stdin.readline()  # wait until the parent binds
            return original_confirm(server, endpoint)  # real confirm -> lost

        si._confirm_ownership = sync_confirm
        result = si.elect(sys.argv[1])
        # Unreachable when the fix works: the loser exits inside elect().
        print("FellThrough:" + result.role.value, flush=True)
        sys.exit(99)
        """
    )
    env = os.environ.copy()
    env["PC_AGENT_ORB_SOCKET"] = name
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    child = subprocess.Popen(
        [sys.executable, "-c", child_src, name],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    winner: QLocalServer | None = None
    try:
        # Child prints CONFIRMING once its listen() succeeded.
        line = ""
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not line:
            ready, _, _ = select.select([child.stdout], [], [], 0.2)
            if ready:
                line = child.stdout.readline()
            elif child.poll() is not None:
                break
        assert line.strip() == "CONFIRMING", (
            f"unexpected child output {line!r} rc={child.poll()} "
            f"err={child.stderr.read()[-400:] if child.poll() is not None else 'n/a'}"
        )

        # Parent becomes the winner: bind over the child's endpoint.
        winner = QLocalServer()
        winner.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        assert winner.listen(name), winner.serverError()

        # Release the child to run the REAL ownership confirm (-> lost).
        child.stdin.write("GO\n")
        child.stdin.flush()
        out, err = child.communicate(timeout=20)
        assert child.returncode == 0, f"loser rc={child.returncode}: {err[-800:]}"
        assert "FellThrough" not in out, (
            "loser returned normally - its QLocalServer destructor would run"
        )

        # The winner's endpoint must still exist and accept the signal.
        accepted = winner.waitForNewConnection(3000)
        accepted = accepted[0] if isinstance(accepted, tuple) else accepted
        assert accepted, "winner's endpoint was destroyed by the loser"
        conn = winner.nextPendingConnection()
        assert conn.waitForReadyRead(3000)
        assert conn.readAll().data() == encode_frame(CMD_SHOW_ORB)
        conn.disconnectFromServer()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        if winner is not None:
            winner.close()
            QLocalServer.removeServer(name)


def test_concurrent_startup_race_yields_single_primary() -> None:
    """Review finding 3: two processes racing from an absent endpoint.

    Exactly one primary must survive, the loser must exit safely (or
    signal the winner), the winner's endpoint must remain usable, and no
    second primary may remain active.
    """
    name = f"pc-agent-orb-t-race-{uuid.uuid4().hex[:8]}"

    def spawn() -> subprocess.Popen[str]:
        env = os.environ.copy()
        env["PC_AGENT_ORB_SOCKET"] = name
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        # Real interpreter (not the Windows venv redirector) so that
        # Popen.pid below IS the pid logged by orb_app_started.
        cmd, env = _direct_interpreter(
            [sys.executable, "-m", "pc_agent", "--orb"], env
        )
        return subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    first, second = spawn(), spawn()
    try:
        # Wait for one process to settle (exit); the other must survive.
        deadline = time.monotonic() + 25
        exited: subprocess.Popen[str] | None = None
        while time.monotonic() < deadline and exited is None:
            if first.poll() is not None:
                exited = first
            elif second.poll() is not None:
                exited = second
            else:
                time.sleep(0.05)
        survivor = second if exited is first else first
        assert exited is not None, (
            "neither process exited: two primaries would be active"
        )
        time.sleep(0.5)  # catch a delayed second exit (double-primary churn)
        assert survivor.poll() is None, "no surviving primary (both exited)"

        # Exactly one primary started, and it is the survivor.
        started = [
            r
            for r in _events()
            if r.get("event") == "orb_app_started" and r.get("socket") == name
        ]
        assert len(started) == 1, f"expected exactly one primary, got {len(started)}"
        assert started[0].get("pid") == survivor.pid

        # The loser exited safely: it signaled the winner (rc 0) or failed
        # closed with a machine-readable reason (rc 1) - never a crash.
        _out, err = exited.communicate(timeout=10)
        rc = exited.returncode
        if rc == 0:
            assert ("orb_signal_sent" in err) or ("orb_app_quit" in err), err[-800:]
        else:
            assert rc == 1, f"unexpected loser exit code {rc}: {err[-800:]}"
            # rc 1 has two machine-readable outcomes: the election
            # itself failed (orb_single_instance_failed), or the
            # election correctly yielded to the winner but show_orb
            # delivery failed (orb_signal_failed, reason
            # signal_send_failed:*). Both are safe structured exits;
            # a crash would log neither.
            assert ("orb_single_instance_failed" in err) or (
                "orb_signal_failed" in err
            ), err[-800:]

        # The winner's endpoint remains usable.
        client = QLocalSocket()
        client.connectToServer(name)
        assert client.waitForConnected(3000), client.errorString()
        client.disconnectFromServer()

        # No second primary remains active.
        assert survivor.poll() is None
    finally:
        for proc in (first, second):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def test_spawned_interpreter_pid_matches_popen_pid() -> None:
    """Popen.pid must be the interpreter that reports os.getpid().

    Deterministic regression for the Windows venv-redirector bug that
    broke the concurrent-startup race's identity assertion on
    Windows 11 (round 8): raw ``sys.executable`` there spawns
    venvlauncher.exe, which relaunches the base interpreter as a
    child, so Popen.pid (redirector) never equals the child's
    os.getpid(). Spawning through ``_direct_interpreter`` runs the
    real interpreter directly, so the two PIDs must match on every
    platform. No race involved: this fails 100% if the bypass is
    reverted on a Windows venv.
    """
    env = os.environ.copy()
    cmd, env = _direct_interpreter(
        [sys.executable, "-c", "import os; print(os.getpid())"], env
    )
    proc = subprocess.Popen(
        cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err
    reported = out.strip()
    assert reported == str(proc.pid), (
        f"Popen.pid {proc.pid} != interpreter pid {reported!r} "
        "(venv redirector not bypassed)"
    )


@pytest.mark.skipif(
    sys.platform != "linux", reason="SO_PEERCRED pause point is Linux-only"
)
def test_endpoint_lock_serializes_verify_close_window() -> None:
    """Review round 3: verify -> close must be atomic across processes.

    Choreography (deterministic):
      1. B takes genuine stale probe evidence on the absent endpoint.
      2. A runs the real ``--orb`` flow and pauses AFTER its SO_PEERCRED
         verification - inside the endpoint-lock critical section,
         before ``server.close()``.
      3. B attempts the production bind path (``_bind_and_claim``: lock
         -> re-probe -> listen -> claim). The actual flock mechanism
         must block B: no bind, no endpoint change while A is paused.
      4. A resumes: close + re-listen + confirm, then runs its loop.
      5. B unblocks, re-probes under the lock, resolves to secondary,
         signals the winner and exits safely.
    """
    name = f"pc-agent-orb-t-lock-{uuid.uuid4().hex[:8]}"
    endpoint = Path("/tmp") / name  # Qt resolves relative names here

    b_src = textwrap.dedent(
        f"""
        import sys, time
        import pc_agent.ui.single_instance as si
        name = {name!r}
        outcome, sock, err = si._probe(name)
        assert outcome is si.ProbeOutcome.STALE, (outcome, err)
        print("STALE", flush=True)
        sys.stdin.readline()  # GO: primary is paused holding the lock
        result = si._bind_and_claim(name, time.perf_counter())
        print(f"RESULT:{{result.role.value}}:{{result.signal_ok}}", flush=True)
        sys.exit(0 if result.role.value == "secondary" and result.signal_ok else 1)
        """
    )
    a_src = textwrap.dedent(
        """
        import sys
        import pc_agent.ui.single_instance as si
        orig = si.linux_peer_pid
        def paused_verify(sock):
            r = orig(sock)
            print("VERIFIED", flush=True)
            sys.stdin.readline()  # pause INSIDE the endpoint-lock section
            return r
        si.linux_peer_pid = paused_verify
        from pc_agent.__main__ import main
        sys.exit(main(["--orb"]))
        """
    )

    def spawn(src: str) -> subprocess.Popen[str]:
        env = os.environ.copy()
        env["PC_AGENT_ORB_SOCKET"] = name
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        return subprocess.Popen(
            [sys.executable, "-c", src],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def wait_line(proc: subprocess.Popen[str], prefix: str, timeout: float = 20.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([proc.stdout], [], [], 0.2)
            if ready:
                line = proc.stdout.readline()
                if line.startswith(prefix):
                    return line.strip()
            elif proc.poll() is not None:
                raise AssertionError(
                    f"process died (rc={proc.poll()}): {proc.stderr.read()[-600:]}"
                )
        raise AssertionError(f"timeout waiting for {prefix!r}")

    competitor = spawn(b_src)
    primary = spawn(a_src)
    try:
        # 1. Genuine stale evidence while the endpoint is absent.
        assert wait_line(competitor, "STALE") == "STALE"

        # 2. Primary binds, verifies ownership, pauses holding the lock.
        assert wait_line(primary, "VERIFIED") == "VERIFIED"
        assert endpoint.exists(), "primary endpoint missing after verify"
        inode_paused = endpoint.stat().st_ino

        # 3. Competing bind attempt must block on the real flock.
        competitor.stdin.write("GO\n")
        competitor.stdin.flush()
        deadline = time.monotonic() + 1.0
        early: list[str] = []
        while time.monotonic() < deadline:
            ready, _, _ = select.select([competitor.stdout], [], [], 0.1)
            if ready:
                early.append(competitor.stdout.readline().strip())
            assert competitor.poll() is None, (
                f"competitor died during contention: {competitor.stderr.read()[-600:]}"
            )
        assert early == [], (
            f"competitor was NOT blocked by endpoint_lock (early output: {early})"
        )
        assert endpoint.stat().st_ino == inode_paused, (
            "endpoint changed while the primary held the lock"
        )

        # 4. Resume the primary: close + re-listen + confirm + run loop.
        primary.stdin.write("GO\n")
        primary.stdin.flush()

        # 5. Competitor unblocks, resolves secondary, signals, exits 0.
        result = wait_line(competitor, "RESULT:", timeout=20.0)
        assert result == "RESULT:secondary:True", result
        assert competitor.wait(timeout=10) == 0, competitor.stderr.read()[-600:]

        # Winner's endpoint is usable: it received the show_orb signal.
        received = _wait_for_event("orb_show_orb_received", RECEIPT_TIMEOUT)
        assert received is not None, "winner never received show_orb"

        # No second primary: exactly one start, and it is the survivor.
        started = [
            r
            for r in _events()
            if r.get("event") == "orb_app_started" and r.get("socket") == name
        ]
        assert len(started) == 1, f"expected one primary, got {len(started)}"
        assert started[0].get("pid") == primary.pid
        assert primary.poll() is None, "primary exited unexpectedly"

        # Safe loser exit already asserted (rc 0); now clean primary
        # shutdown: SIGTERM -> rc 0, endpoint removed by own teardown.
        primary.terminate()
        assert primary.wait(timeout=10) == 0, primary.stderr.read()[-600:]
        assert _wait_for_event("orb_app_quit", 2.0) is not None
        assert not endpoint.exists(), "endpoint left behind after clean quit"
    finally:
        for proc in (competitor, primary):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        endpoint.unlink(missing_ok=True)
