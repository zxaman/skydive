"""Orb application lifecycle (Phase 2, Sprint 2.1, task S2).

Implements the S2 plan Revision 4 sequence:

1. Role election happens before any Qt application instance exists.
2. The primary process owns the ``QApplication`` (created only after a
   successful listen) and runs the event loop.
3. A secondary process only ever uses ``QCoreApplication`` — never GUI
   initialization (enforced by tests).
4. Production exit paths are OS signals only (no shutdown IPC command);
   teardown removes only an endpoint this process created.

The orb *window* is S4.4: the primary creates exactly one
:class:`~pc_agent.ui.orb_window.OrbWindow`, restores its saved position
*before* first display, shows it at startup, and answers ``show_orb``
IPC by raising that same window (never a new one); teardown closes it.
See ``docs/adr/ADR-006-single-instance-and-lifecycle.md``.
"""

from __future__ import annotations

import contextlib
import os
import signal
import time
from functools import partial
from typing import TYPE_CHECKING, Any

import structlog
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pc_agent.ui import single_instance
from pc_agent.ui.single_instance import CMD_SHOW_ORB, FrameError, Role, parse_frame

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

logger = structlog.get_logger(__name__)

__all__ = ["run_orb_application"]

_MAX_BUFFER = single_instance.MAX_FRAME_BYTES

#: The primary process's single orb window (S4.4). Set by
#: ``_run_primary`` once endpoint ownership is proven, cleared by
#: ``_teardown``. Secondary processes never reach either path, and the
#: orb modules are only imported lazily inside ``_run_primary``, so a
#: secondary never loads the orb window code at all.
_orb_window: QWidget | None = None


def _on_show_orb() -> None:
    """Handle a received ``show_orb`` request (S4.4): show + raise.

    Reuses the primary's single window — repeated IPC requests never
    create additional windows. A request arriving before startup
    finished creating the window is logged and dropped fail-soft.
    """
    window = _orb_window
    if window is None:
        # Startup race: the server wiring can accept a frame before
        # the window exists (both happen right after ownership proof).
        logger.warning("orb_show_orb_no_window")
        return
    window.show()
    window.raise_()
    logger.info("orb_window_shown", source="ipc", x=window.x(), y=window.y())


def _handle_frame(raw: bytes) -> None:
    """Validate and dispatch one received frame (allowlist-only)."""
    try:
        frame = parse_frame(raw)
    except FrameError as exc:
        logger.warning("orb_message_invalid", reason=str(exc))
        return
    logger.info("orb_show_orb_received", cmd=frame.cmd)
    if frame.cmd == CMD_SHOW_ORB:
        _on_show_orb()


class _ServerWiring:
    """Bridges QLocalServer signals to frame handling for the primary."""

    def __init__(self, server: QLocalServer) -> None:
        self._server = server
        self._buffers: dict[QLocalSocket, bytearray] = {}
        self.accept_count = 0  # bumped per accepted connection (ownership checks)
        # Note: PySide6 6.12 QLocalServer exposes no error signal; listen
        # errors surface via serverError() in elect() (ADR-006).
        server.newConnection.connect(self._on_new_connection)
        # Round 10: connections accepted before this wiring existed
        # (startup confirm / pre-rebind accepts) already fired
        # newConnection with no slot connected — drain them now so their
        # in-flight signal data is read instead of orphaned.
        self._on_new_connection()

    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            self.accept_count += 1
            conn = self._server.nextPendingConnection()
            self._buffers[conn] = bytearray()
            conn.readyRead.connect(partial(self._on_ready_read, conn))
            conn.disconnected.connect(partial(self._on_disconnected, conn))
            if conn.bytesAvailable():
                self._on_ready_read(conn)

    def _on_ready_read(self, conn: QLocalSocket) -> None:
        buffer = self._buffers.get(conn)
        if buffer is None:
            return
        buffer.extend(conn.readAll().data())
        self._dispatch_frames(conn, buffer, closing=False)

    def _dispatch_frames(self, conn: QLocalSocket, buffer: bytearray, *, closing: bool) -> None:
        """Handle every complete newline-terminated frame in *buffer*.

        Round 12: a single read may carry several frames (e.g. two
        show_orb requests written back-to-back). The old one-frame-per-
        readyRead handling left the second frame stranded in the buffer
        until another readyRead that might never come. A trailing partial
        frame is never dispatched. When *closing* is True the peer has
        already gone, so an oversize buffer is only discarded.
        """
        while True:
            if b"\n" not in buffer:
                if len(buffer) > _MAX_BUFFER:
                    logger.warning("orb_message_invalid", reason="oversize")
                    if not closing:
                        self._drop(conn)
                return
            line, _, rest = bytes(buffer).partition(b"\n")
            buffer[:] = rest
            if len(line) > _MAX_BUFFER:
                logger.warning("orb_message_invalid", reason="oversize")
                continue
            _handle_frame(line)

    def _on_disconnected(self, conn: QLocalSocket) -> None:
        # Round 12: the peer may close before its readyRead is dispatched
        # (a secondary writes its show_orb and exits at once). Bytes
        # already read into the buffer must still be served; dropping the
        # buffer unprocessed silently lost the request while the sender
        # had already reported success.
        buffer = self._buffers.get(conn)
        if buffer is not None:
            with contextlib.suppress(Exception):
                buffer.extend(conn.readAll().data())
            self._dispatch_frames(conn, buffer, closing=True)
        self._buffers.pop(conn, None)
        with contextlib.suppress(RuntimeError):
            conn.deleteLater()

    def close_all_connections(self) -> None:
        """Close every accepted connection this server handed out.

        ``QLocalServer.close()`` explicitly does **not** touch
        already-accepted connections ("Existing connections are not
        affected" — qtbase qlocalserver.cpp), and ``removeServer()`` is
        a no-op on Windows, so a lingering accepted handle keeps the
        named-pipe object alive after teardown: the next process's
        probe then hits ``ERROR_PIPE_BUSY`` (5 s ``WaitNamedPipe``)
        and fails closed. Closing our own connections in teardown
        releases every handle so the pipe name disappears. Safe on
        POSIX too (disconnecting our own sockets at exit is normal
        cleanup).
        """
        for conn in list(self._buffers):
            with contextlib.suppress(Exception):
                conn.disconnectFromServer()
        self._buffers.clear()

    def _drop(self, conn: QLocalSocket) -> None:
        self._buffers.pop(conn, None)
        conn.disconnectFromServer()


def _exec_event_loop(app: QCoreApplication) -> int:
    """Run the Qt event loop. Test seam: unit tests stub this (conftest)."""
    return app.exec()


def _ownership_tick(
    server: QLocalServer, name: str, state: dict[str, Any], app: QCoreApplication
) -> None:
    """Periodically verify this primary still owns the endpoint (ADR-006).

    Qt 6.12 ``listen()`` unlinks existing paths, so a concurrent starter
    could steal the endpoint later; this process must notice and quit so
    exactly one instance survives. Also guarantees a Python callback runs
    regularly, which is what makes pending OS signal handlers execute
    during the Qt event loop (see heartbeat timer).
    """
    if state.get("done"):
        return
    wiring = state.get("wiring")
    seq = wiring.accept_count if wiring is not None else 0
    client = QLocalSocket()
    client.connectToServer(name)
    if not client.waitForConnected(150):
        state["reason"] = "ownership_lost"
        state["ownership_lost"] = True
        logger.error(
            "orb_ownership_lost", socket=name, reason=client.error().name
        )
        app.quit()
        return
    deadline = time.monotonic() + 0.15
    while time.monotonic() < deadline:
        if wiring is not None and wiring.accept_count > seq:
            break
        QCoreApplication.processEvents()
        time.sleep(0.005)
    owned = wiring is not None and wiring.accept_count > seq
    with contextlib.suppress(Exception):
        client.disconnectFromServer()
    if not owned:
        state["reason"] = "ownership_lost"
        state["ownership_lost"] = True
        logger.error("orb_ownership_lost", socket=name, reason="stolen")
        app.quit()


def _pump_quit(state: dict[str, Any], app: QCoreApplication) -> None:
    """Heartbeat callback: re-issue a quit requested before the loop ran.

    A SIGTERM/SIGINT landing between handler installation and ``exec()``
    runs the Python handler while ``in_exec`` is still false, so
    ``QCoreApplication.quit()`` returns without doing anything and the
    signal is consumed — the loop would never learn about it (observed
    as an unstoppable primary under load). The heartbeat re-issues the
    quit on its first tick inside the loop; once the loop is running a
    plain ``quit()`` already works, so this is a no-op then.
    """
    if state.get("quit_requested"):
        app.quit()


def _install_signal_handlers(
    app: QCoreApplication, state: dict[str, Any]
) -> dict[int, Any]:
    """Map OS signals to a clean quit (production exit path; D2: no IPC)."""

    def _quit(signum: int, _frame: object) -> None:
        state["reason"] = f"signal:{signum}"
        # Remember the request: if this lands before exec() sets
        # in_exec, QCoreApplication.quit() is a silent no-op and the
        # signal is consumed — _pump_quit re-issues it inside the loop.
        state["quit_requested"] = True
        app.quit()

    previous: dict[int, Any] = {}
    candidates: list[int] = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)  # Windows console
    if sigbreak is not None:
        candidates.append(sigbreak)
    for sig in candidates:
        try:
            previous[sig] = signal.signal(sig, _quit)
        except (ValueError, OSError, RuntimeError):
            # Not the main thread (or unsupported) - skip; tests run in main.
            continue
    return previous


def _restore_signal_handlers(previous: dict[int, Any]) -> None:
    for sig, handler in previous.items():
        with contextlib.suppress(ValueError, OSError, TypeError, RuntimeError):
            signal.signal(sig, handler)


def _teardown(
    server: QLocalServer,
    name: str,
    previous_handlers: dict[int, Any],
    state: dict[str, Any],
) -> None:
    """Idempotent cleanup: close and remove ONLY our own endpoint (rule 3)."""
    if state.get("done"):
        return
    state["done"] = True
    for key in ("heartbeat", "ownership_timer"):
        timer = state.get(key)
        if timer is not None:
            timer.stop()
    # Own-instance guard (rule 3): close/remove only while we still own
    # the endpoint. Qt 6.12 close()/destructor blindly unlinks the path,
    # so after a lost-ownership event we must NOT touch it (ADR-006).
    # The endpoint lock serializes this unbind against concurrent binds
    # (close + removeServer is the same check-then-act window).
    if server.isListening() and not state.get("ownership_lost"):
        with single_instance.endpoint_lock(name):
            wiring = state.get("wiring")
            if wiring is not None:
                # Release accepted-connection handles BEFORE close():
                # close() spares them, and on Windows a lingering
                # handle keeps the pipe name alive for the next run.
                wiring.close_all_connections()
            server.close()
            with contextlib.suppress(OSError):
                QLocalServer.removeServer(name)
    # S4.4: release the orb window with the rest of the UI state.
    # Idempotent (done-flag above): safe from aboutToQuit and from the
    # post-exec path; the module-level reference is cleared so a later
    # run_orb_application() starts from a clean slate.
    window = state.get("window")
    if window is not None:
        window.close()
        window.deleteLater()
    global _orb_window
    _orb_window = None
    _restore_signal_handlers(previous_handlers)


def _flush_and_exit(code: int) -> None:
    """Loser-safe exit: flush logs, skip Qt/Python destructors (ADR-006).

    Qt 6.12 POSIX ``close()``/``~QLocalServer`` blindly unlink the
    endpoint path; a process that lost or cannot prove ownership must
    never run them. Delegates to
    :func:`pc_agent.ui.single_instance.flush_and_exit`.
    """
    single_instance.flush_and_exit(code)


def _yield_to_winner(
    sock: QLocalSocket, name: str, start: float, reason: str
) -> None:
    """Lost the endpoint: signal the winner, then exit without destructors."""
    result = single_instance._complete_secondary(sock, name, start)
    code = 0 if result.signal_ok else 1
    logger.info("orb_app_quit", reason=reason, exit_code=code)
    _flush_and_exit(code)


def _confirm_owned_signal(
    server: QLocalServer, name: str, wiring: _ServerWiring
) -> tuple[str, QLocalSocket | None]:
    """Post-rebind ownership check via the (now live) newConnection signal."""
    seq = wiring.accept_count
    client = QLocalSocket()
    client.connectToServer(name)
    if not client.waitForConnected(150):
        logger.warning("orb_ownership_unverifiable", socket=name, error=client.error().name)
        return "anomaly", None
    deadline = time.monotonic() + 0.15
    while time.monotonic() < deadline and wiring.accept_count == seq:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    if wiring.accept_count > seq:
        with contextlib.suppress(Exception):
            client.disconnectFromServer()
        return "owned", None
    logger.warning("orb_ownership_lost_at_startup", socket=name)
    return "lost", client


def _run_primary(server: QLocalServer, name: str, mode: str) -> int:
    """Create the QApplication, bind/verify the endpoint, run, tear down.

    Sequence (ADR-006): the whole (a)-(c) read-modify-write runs inside
    the cross-process endpoint lock, so verify -> close -> re-listen ->
    confirm is atomic against other protocol participants: (a) positive
    ownership proof on every platform (SO_PEERCRED / Windows named-pipe
    server PID) — unverifiable → fail closed without touching the
    server; (b) re-bind under the live event dispatcher —
    a pre-app ``listen()`` leaves the accept notifier dead so
    ``newConnection`` never fires; (c) signal-based ownership confirm;
    then the loop with heartbeat (signals) and periodic ownership tick.
    """
    from PySide6.QtWidgets import QApplication  # lazy: GUI only for the primary

    app = QApplication.instance()
    if app is None:
        app = QApplication(["pc-agent"])
    start = time.perf_counter()

    # Critical section (ADR-006): hold the endpoint lock across
    # verify -> close -> re-listen -> confirm. No protocol participant
    # can bind inside this window, so close() can only unlink our own
    # binding. flush_and_exit releases the lock via process exit.
    with single_instance.endpoint_lock(name):
        # (a) Positive ownership proof before ANY close()/rebind. Qt
        # close() and the destructor blindly unlink the endpoint path on
        # POSIX, so closing an endpoint we cannot prove we own may delete
        # another process's live endpoint; on Windows close() only drops
        # our own pipe handles, but an unproven binding still means we
        # may not be the owner (Qt's listen() is not name-exclusive
        # there) — so the proof runs on every platform: connect, then
        # read the server's PID (SO_PEERCRED on Linux,
        # GetNamedPipeServerProcessId on Windows). No proof -> fail
        # closed; proof of someone else -> yield to the winner.
        check = QLocalSocket()
        check.connectToServer(name)
        if not check.waitForConnected(150):
            # Cannot reach the endpoint -> cannot prove we own it.
            logger.error(
                "orb_single_instance_failed",
                reason="ownership_check_connect_failed",
                error=check.error().name,
            )
            _flush_and_exit(1)
            return 1  # unreachable: flush_and_exit never returns
        owner = single_instance.endpoint_peer_pid(check)
        if owner is None:
            # No peer-PID facility (non-Linux POSIX without
            # SO_PEERCRED, or an OS query failure): fail closed.
            logger.error(
                "orb_single_instance_failed",
                reason="ownership_unverifiable",
            )
            _flush_and_exit(1)
            return 1  # unreachable: flush_and_exit never returns
        if owner != os.getpid():
            _yield_to_winner(check, name, start, "ownership_lost_at_startup")
            return 1  # unreachable: _yield_to_winner exits the process
        with contextlib.suppress(Exception):
            check.disconnectFromServer()

        # (b) Re-bind so the accept notifier is created under a live
        # dispatcher. Ownership was proven positive in (a) — and atomic
        # under the lock (flock on POSIX, named mutex on Windows).
        # Round 10: accept whatever is still queued on the pre-rebind
        # listener first — close() drops the kernel backlog, which would
        # otherwise kill a racing secondary's in-flight connection.
        # Accepted connections land in Qt's pending list (independent
        # sockets: close() spares them) and are served by the
        # _ServerWiring init drain below. Bounded: a startup window
        # queues only a handful.
        for _ in range(16):
            raw = server.waitForNewConnection(0)
            if not (raw[0] if isinstance(raw, tuple) else raw):
                break
        server.close()
        if not server.listen(name):
            error = server.serverError()
            outcome, sock, error_name = single_instance._probe(name)
            if outcome is single_instance.ProbeOutcome.CONNECTED and sock is not None:
                _yield_to_winner(sock, name, start, "rebind_lost")
                return 1  # unreachable
            logger.error(
                "orb_single_instance_failed",
                reason="rebind_listen_failed",
                error=error.name,
                probe=error_name,
            )
            return 1  # not listening -> dtor is harmless

        wiring = _ServerWiring(server)

        # (c) Confirm we own the fresh binding before running the loop.
        status, thief = _confirm_owned_signal(server, name, wiring)
        if status == "lost" and thief is not None:
            _yield_to_winner(thief, name, start, "ownership_lost_at_startup")
            return 1  # unreachable
        if status == "anomaly":
            # No positive proof of the fresh binding: never close()/destroy
            # here (a blind unlink could remove another process's endpoint).
            # Fail closed; any leftover stale file is recovered probe-first
            # on the next launch (ADR-006).
            logger.error(
                "orb_single_instance_failed",
                reason="ownership_unverifiable",
                socket=name,
            )
            _flush_and_exit(1)
            return 1  # unreachable: flush_and_exit never returns

    state: dict[str, Any] = {"done": False, "reason": "event_loop_end"}
    state["wiring"] = wiring
    previous = _install_signal_handlers(app, state)

    # Heartbeat: a regular Python callback is what lets pending OS signal
    # handlers (SIGINT/SIGTERM/SIGBREAK) execute inside the Qt loop
    # (PySide6 does not pump Python signals on its own) - ADR-006. The
    # pump also re-issues a quit that was requested before exec() began.
    heartbeat = QTimer()
    heartbeat.setInterval(200)
    heartbeat.timeout.connect(partial(_pump_quit, state, app))
    heartbeat.start()
    state["heartbeat"] = heartbeat

    # Periodic ownership verification (protects against endpoint stealing
    # by a concurrent starter on Qt 6.12 POSIX semantics).
    ownership = QTimer()
    ownership.setInterval(2000)
    ownership.timeout.connect(partial(_ownership_tick, server, name, state, app))
    ownership.start()
    state["ownership_timer"] = ownership

    def _about_to_quit() -> None:
        _teardown(server, name, previous, state)

    app.aboutToQuit.connect(_about_to_quit)
    logger.info("orb_app_started", pid=os.getpid(), socket=name, mode=mode)

    # S4.4: the primary's one and only orb window — created after
    # ownership is proven, position restored BEFORE the first display,
    # then shown for the startup. Lazy imports keep Qt GUI modules and
    # the orb components out of secondary processes entirely.
    from pc_agent.ui.orb_positioning import restore_orb_position
    from pc_agent.ui.orb_window import OrbWindow

    global _orb_window
    _orb_window = OrbWindow()
    logger.info("orb_window_created", pid=os.getpid())
    restored = restore_orb_position(_orb_window)
    logger.info(
        "orb_window_restored",
        x=restored.x,
        y=restored.y,
        screen=restored.screen,
        clamped=restored.clamped,
    )
    _orb_window.show()
    logger.info(
        "orb_window_shown", source="startup", x=_orb_window.x(), y=_orb_window.y()
    )
    state["window"] = _orb_window

    rc = int(_exec_event_loop(app))
    _teardown(server, name, previous, state)  # covers stubbed exec / exceptions
    logger.info("orb_app_quit", reason=state["reason"], exit_code=rc)
    if state.get("ownership_lost"):
        # Endpoint belongs to someone else now: skip destructors that
        # would blind-unlink their live file (ADR-006).
        _flush_and_exit(rc)
    return rc


def run_orb_application() -> int:
    """Run the orb application (S2 lifecycle) and return an exit code."""
    name = single_instance.socket_name()
    result = single_instance.elect(name)

    if result.role is Role.FAILED:
        # elect() already logged orb_single_instance_failed with a reason.
        return 1
    if result.role is Role.SECONDARY:
        # Fast path done: signal delivered (or failed -> non-zero exit).
        return 0 if result.signal_ok else 1

    assert result.server is not None  # PRIMARY
    return _run_primary(result.server, name, result.mode)
