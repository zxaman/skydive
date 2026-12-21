"""S4.4 unit tests — orb window in the primary application lifecycle.

Runs the real ``_run_primary`` in the shared pytest process using the
conftest seams (stubbed ``_exec_event_loop``, isolated endpoint and
config) — the same mechanism ``test_orb_application.py`` has always
used for the S2 lifecycle. Process-level invariants (real event loop,
secondary stays GUI-free) are covered by
``tests/integration/test_orb_window_lifecycle.py``.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

from pc_agent.config import config_file_path
from pc_agent.logging_setup import setup_logging
from pc_agent.ui import application
from pc_agent.ui import single_instance as si_module
from pc_agent.ui.single_instance import CMD_SHOW_ORB, encode_frame


@pytest.fixture(autouse=True)
def _logging_to_file() -> None:
    """Route structlog events to the isolated per-test log file.

    These tests call ``_run_primary`` directly (bypassing main(),
    which normally configures logging), so set it up here — mirroring
    ``test_orb_application.py``.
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


def _run_primary() -> int:
    """Run the real primary path once on the test's isolated endpoint."""
    name = os.environ["PC_AGENT_ORB_SOCKET"]
    server = si_module._make_server()
    assert server.listen(name)
    try:
        return application._run_primary(server, name, "primary")
    finally:
        if server.isListening():  # failed before teardown claimed it
            server.close()
        si_module.QLocalServer.removeServer(name)


def _spy_window_class(
    created: list[Any], order: list[str]
) -> type[Any]:
    """OrbWindow subclass recording construction, show() and raise_()."""
    import pc_agent.ui.orb_window as orb_window_module

    class SpyWindow(orb_window_module.OrbWindow):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            created.append(self)
            order.append("created")
            self.show_calls = 0
            self.raise_calls = 0

        def show(self, *args: Any, **kwargs: Any) -> None:
            self.show_calls += 1
            order.append("show")
            super().show(*args, **kwargs)

        def raise_(self) -> None:
            self.raise_calls += 1
            order.append("raise")
            super().raise_()

    return SpyWindow


def test_primary_startup_creates_one_window_restores_then_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1-AC3: exactly one OrbWindow, restored before first display,
    visible when the event loop starts."""
    import pc_agent.ui.orb_positioning as orb_positioning_module
    import pc_agent.ui.orb_window as orb_window_module

    created: list[Any] = []
    order: list[str] = []
    monkeypatch.setattr(orb_window_module, "OrbWindow", _spy_window_class(created, order))

    real_restore = orb_positioning_module.restore_orb_position

    def spy_restore(window: Any, state_path: Any = None) -> Any:
        order.append("restore")
        return real_restore(window, state_path)

    monkeypatch.setattr(orb_positioning_module, "restore_orb_position", spy_restore)

    def exec_spy(app: Any) -> int:
        assert len(created) == 1, f"expected exactly one OrbWindow, got {len(created)}"
        assert created[0].isVisible(), "orb must be visible when the loop starts"
        assert order == ["created", "restore", "show"], f"wrong order: {order}"
        return 0

    monkeypatch.setattr(application, "_exec_event_loop", exec_spy)
    assert _run_primary() == 0
    assert application._orb_window is None, "window reference must be cleared"
    assert not created[0].isVisible(), "teardown must close the window"
    # the startup display is observable in the structured log
    shown = [r for r in _log_records() if r.get("event") == "orb_window_shown"]
    assert any(r.get("source") == "startup" for r in shown), shown


def test_show_orb_ipc_reuses_the_same_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC4-AC6: show_orb shows+raises the existing window; repeated
    requests never create additional windows."""
    import pc_agent.ui.orb_window as orb_window_module

    created: list[Any] = []
    order: list[str] = []
    monkeypatch.setattr(orb_window_module, "OrbWindow", _spy_window_class(created, order))

    def exec_spy(app: Any) -> int:
        window = application._orb_window
        assert window is not None, "primary startup must have created the window"
        assert window.isVisible()
        show_before = window.show_calls
        raise_before = window.raise_calls

        application._handle_frame(encode_frame(CMD_SHOW_ORB))
        application._handle_frame(encode_frame(CMD_SHOW_ORB))

        assert len(created) == 1, (
            f"repeated show_orb must reuse the window, got {len(created)} windows"
        )
        assert application._orb_window is window, "the same window must be reused"
        assert window.show_calls == show_before + 2, "both requests must show"
        assert window.raise_calls == raise_before + 2, "both requests must raise"
        assert window.isVisible()
        return 0

    monkeypatch.setattr(application, "_exec_event_loop", exec_spy)
    assert _run_primary() == 0

    ipc_shown = [
        r
        for r in _log_records()
        if r.get("event") == "orb_window_shown" and r.get("source") == "ipc"
    ]
    assert len(ipc_shown) == 2, f"expected two ipc show events, got {ipc_shown}"
    created_events = [r for r in _log_records() if r.get("event") == "orb_window_created"]
    assert len(created_events) == 1, "startup must create exactly one window"


def test_shutdown_closes_window_and_cleans_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC7: teardown closes the window, stops the timers, clears the
    window reference and the accepted IPC connections."""
    import pc_agent.ui.orb_window as orb_window_module

    created: list[Any] = []
    order: list[str] = []
    monkeypatch.setattr(orb_window_module, "OrbWindow", _spy_window_class(created, order))

    captured: dict[str, Any] = {}
    real_teardown = application._teardown

    def spy_teardown(server: Any, name: str, previous: Any, state: dict[str, Any]) -> None:
        real_teardown(server, name, previous, state)
        captured["state"] = state

    monkeypatch.setattr(application, "_teardown", spy_teardown)
    # conftest already stubs _exec_event_loop to return 0 immediately,
    # so the run ends at the first loop entry and teardown executes.
    assert _run_primary() == 0

    state = captured["state"]
    assert state["done"] is True, "teardown must have run exactly-once logic"
    assert not state["heartbeat"].isActive(), "heartbeat timer must be stopped"
    assert not state["ownership_timer"].isActive(), "ownership timer must be stopped"
    window = state["window"]
    assert not window.isVisible(), "teardown must close the orb window"
    assert application._orb_window is None, "module window reference must be cleared"
    assert state["wiring"]._buffers == {}, "accepted IPC connections must be released"
    # Signal-handler restoration is asserted by S2's
    # test_primary_lifecycle_runs_and_tears_down (unchanged behavior).
