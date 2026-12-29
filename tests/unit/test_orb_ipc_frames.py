"""Round 12 regression tests: frame dispatch in the primary's IPC wiring.

Covers two defects in ``application._ServerWiring``:

* a single read carrying several frames only dispatched the first one;
* a frame already buffered when the peer disconnects was discarded
  unprocessed (Windows named pipes can deliver the disconnect before the
  pending readyRead is dispatched).

The buffer-level tests are deterministic and run on every platform.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket

import pc_agent.ui.single_instance as si_module
from pc_agent.ui import application
from pc_agent.ui.single_instance import CMD_SHOW_ORB, encode_frame

LINE = encode_frame(CMD_SHOW_ORB).rstrip(b"\n")
_APP: QCoreApplication | None = None


def _core_app() -> QCoreApplication:
    """Return the process QCoreApplication, creating it if no test has yet."""
    global _APP
    existing = QCoreApplication.instance()
    if existing is not None:
        return existing
    _APP = QCoreApplication(["pc-agent-tests"])
    return _APP


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    caught: list[bytes] = []
    monkeypatch.setattr(application, "_handle_frame", caught.append)
    return caught


def _pump_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    app = _core_app()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _wiring_with_client(name: str):  # type: ignore[no-untyped-def]
    _core_app()
    server = si_module._make_server()
    assert server.listen(name), server.errorString()
    client = QLocalSocket()
    client.connectToServer(name)
    assert client.waitForConnected(1000), client.errorString()
    assert server.waitForNewConnection(1000)
    wiring = application._ServerWiring(server)
    conn = next(iter(wiring._buffers))
    return server, client, wiring, conn


def _teardown(server, client, wiring) -> None:  # type: ignore[no-untyped-def]
    with contextlib.suppress(Exception):
        wiring.close_all_connections()
    with contextlib.suppress(Exception):
        client.disconnectFromServer()
    with contextlib.suppress(Exception):
        server.close()
    app = _core_app()
    for _ in range(3):
        app.processEvents()


def test_two_frames_in_one_read_are_both_dispatched(recorded: list[bytes]) -> None:
    name = f"pc-agent-orb-t-twoframes-{os.getpid()}"
    server, client, wiring, conn = _wiring_with_client(name)
    try:
        wiring._dispatch_frames(conn, bytearray(encode_frame(CMD_SHOW_ORB) * 2), closing=False)
        assert recorded == [LINE, LINE]
    finally:
        _teardown(server, client, wiring)


def test_real_back_to_back_writes_are_both_served(recorded: list[bytes]) -> None:
    name = f"pc-agent-orb-t-realtwo-{os.getpid()}"
    server, client, wiring, _conn = _wiring_with_client(name)
    try:
        assert client.write(encode_frame(CMD_SHOW_ORB) * 2) != -1
        client.flush()
        client.waitForBytesWritten(1000)
        _pump_until(lambda: len(recorded) >= 2)
        assert recorded == [LINE, LINE]
    finally:
        _teardown(server, client, wiring)


def test_frame_buffered_before_disconnect_is_still_served(recorded: list[bytes]) -> None:
    name = f"pc-agent-orb-t-discframe-{os.getpid()}"
    server, client, wiring, conn = _wiring_with_client(name)
    try:
        # Bytes read but not yet dispatched when the peer disconnects.
        wiring._buffers[conn] = bytearray(encode_frame(CMD_SHOW_ORB))
        wiring._on_disconnected(conn)
        assert recorded == [LINE]
        assert conn not in wiring._buffers
    finally:
        _teardown(server, client, wiring)


def test_partial_frame_at_disconnect_is_not_dispatched(recorded: list[bytes]) -> None:
    name = f"pc-agent-orb-t-partial-{os.getpid()}"
    server, client, wiring, conn = _wiring_with_client(name)
    try:
        wiring._buffers[conn] = bytearray(encode_frame(CMD_SHOW_ORB)[:10])
        wiring._on_disconnected(conn)
        assert recorded == []
    finally:
        _teardown(server, client, wiring)


def test_oversize_line_is_skipped_and_following_frame_served(recorded: list[bytes]) -> None:
    name = f"pc-agent-orb-t-oversize-{os.getpid()}"
    server, client, wiring, conn = _wiring_with_client(name)
    try:
        junk = b"x" * (application._MAX_BUFFER + 1) + b"\n"
        wiring._dispatch_frames(conn, bytearray(junk + encode_frame(CMD_SHOW_ORB)), closing=False)
        assert recorded == [LINE]
    finally:
        _teardown(server, client, wiring)
