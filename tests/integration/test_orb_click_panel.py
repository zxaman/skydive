"""Orb click detection & contextual panel (Phase 2 — S4.5.1).

Offscreen subprocess tests (the S2/S3/S4.1 invariant — no QApplication
in the shared pytest process): a left press+release on the orb is a
*click* that toggles the contextual panel without moving or persisting
the orb, while a travel >= 4px drag keeps every S4.3 guarantee and
never opens the panel. Escape closes, the panel instance is reused,
placement stays inside the work area and off the orb, and teardown
with the panel open leaves no visible orphan widget.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

_HEADER = """
    import json
    import tempfile
    from pathlib import Path

    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication

    from pc_agent.ui.orb_panel import OrbPanel
    from pc_agent.ui.orb_window import OrbWindow
    from pc_agent.ui.positioning import screens_from_qgui

    assert QApplication.instance() is None, "module import created a QApplication"
    app = QApplication([])
    screen = screens_from_qgui()[0]
    tmp = Path(tempfile.mkdtemp())


    def _send(window, etype, gx, gy, button, buttons):
        local = QPointF(gx - window.x(), gy - window.y())
        QApplication.sendEvent(
            window,
            QMouseEvent(
                etype,
                local,
                QPointF(gx, gy),
                button,
                buttons,
                Qt.KeyboardModifier.NoModifier,
            ),
        )


    def _press(window, gx, gy, button=Qt.MouseButton.LeftButton):
        _send(window, QEvent.Type.MouseButtonPress, gx, gy, button, button)


    def _move(window, gx, gy, buttons=Qt.MouseButton.LeftButton):
        _send(window, QEvent.Type.MouseMove, gx, gy, Qt.MouseButton.NoButton, buttons)


    def _release(window, gx, gy, button=Qt.MouseButton.LeftButton):
        _send(window, QEvent.Type.MouseButtonRelease, gx, gy, button, Qt.MouseButton.NoButton)


    def _click(window, gx, gy):
        # S4.5.1 click = press + release at the same point.
        _press(window, gx, gy)
        _release(window, gx, gy)


    def _panel_of(window):
        return window._panel


    def _live_panels():
        return [w for w in QApplication.allWidgets() if isinstance(w, OrbPanel)]
"""


def _script(body: str) -> str:
    # Dedent header and body separately: they live at different source
    # depths, so a joint dedent would leave the body partially indented.
    return textwrap.dedent(_HEADER) + textwrap.dedent(body)


def _run_offscreen(script: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _assert_ok(result: subprocess.CompletedProcess[str], marker: str) -> None:
    assert result.returncode == 0, (
        f"script failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert marker in result.stdout, f"missing {marker!r} in:\n{result.stdout}"


def test_click_opens_panel_without_moving_or_persisting() -> None:
    # Item 1: press+release == click — the panel opens below the orb,
    # the orb does not move, and no state file is written (a click is
    # not a drag). The S4.5.3 UI foundation is present (sections, idle
    # activity state — no real controls).
    body = """
        state = tmp / "click.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)  # orb centre
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "click must open the panel"
        assert (window.x(), window.y()) == (400, 400), "click must not move the orb"
        assert not state.exists(), "click must not persist orb_state.json"

        frame = panel.frameGeometry()
        orb = window.frameGeometry()
        assert frame.top() >= orb.bottom(), (
            f"panel {frame.top()} should sit below orb bottom {orb.bottom()}"
        )
        assert not frame.intersects(orb), "panel must not obscure the orb"
        scr = app.primaryScreen().availableGeometry()
        assert scr.contains(frame), f"panel {frame} outside work area {scr}"

        from PySide6.QtWidgets import QLabel
        labels = {l.objectName(): l.text() for l in panel.findChildren(QLabel)}
        assert labels.get("panelTitle") == "PC Agent", labels
        assert labels.get("activityText") == "No task running.", labels
        assert labels.get("sectionTitle"), "section titles must exist"
        print("CLICK_OPEN_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "CLICK_OPEN_OK")


def test_second_click_closes_third_reuses_single_panel() -> None:
    # Item 2: click toggles closed, click again reopens — always the
    # same instance, never a second OrbPanel widget (no duplicates).
    body = """
        state = tmp / "toggle.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)
        p1 = _panel_of(window)
        assert p1 is not None and p1.isVisible(), "first click opens"

        _click(window, 432, 432)
        assert not p1.isVisible(), "second click closes"
        assert _panel_of(window) is p1, "closed panel instance is kept"

        _click(window, 432, 432)
        assert p1.isVisible(), "third click reopens"
        assert _panel_of(window) is p1, "reopen must reuse the instance"
        assert len(_live_panels()) == 1, (
            f"expected exactly one OrbPanel widget, got {len(_live_panels())}"
        )
        print("TOGGLE_REUSE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "TOGGLE_REUSE_OK")


def test_drag_closes_open_panel_and_still_persists() -> None:
    # Item 3: with the panel open, a meaningful drag closes it (at the
    # first qualifying move) and every S4.3 persistence guarantee holds:
    # final position + screen written exactly once in the OrbState schema.
    body = """
        state = tmp / "drag_open.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "panel must be open first"

        _press(window, 432, 432)
        _move(window, 502, 472)  # +70, +40 — a real drag
        assert not panel.isVisible(), "panel must close once the drag is meaningful"
        _release(window, 502, 472)
        assert (window.x(), window.y()) == (470, 440), "drag moved the orb as in S4.3"
        assert state.exists(), "a qualifying drag must persist"
        raw = json.loads(state.read_text(encoding="utf-8"))
        assert raw["x"] == 470 and raw["y"] == 440, raw
        assert raw["screen"] == screen.name, "screen name must be recorded"
        assert raw["version"] == 1, raw
        print("DRAG_CLOSES_PANEL_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "DRAG_CLOSES_PANEL_OK")


def test_sub_threshold_jitter_still_classifies_as_click() -> None:
    # Item 4: travel below the 4px threshold never persists (S4.3 rule
    # unchanged) and the release still classifies as a click — the panel
    # toggles open. The live sub-pixel move itself is pre-existing S4.3
    # behaviour (the threshold gates persistence, not cursor tracking).
    body = """
        state = tmp / "jitter.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _press(window, 432, 432)
        _move(window, 434, 432)  # +2px travel < DRAG_THRESHOLD
        _release(window, 434, 432)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), (
            "sub-threshold release is still a click -> panel opens"
        )
        assert not state.exists(), "sub-threshold travel must not persist"
        print("JITTER_CLICK_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "JITTER_CLICK_OK")


def test_escape_closes_panel_and_instance_stays_reusable() -> None:
    # Item 5: Escape on the open panel closes it; the next click reopens
    # the very same instance (teardown reuse contract).
    body = """
        state = tmp / "escape.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "panel must be open"
        assert panel.focusPolicy() != Qt.FocusPolicy.NoFocus, (
            "panel must accept focus so Escape reaches it"
        )

        QApplication.sendEvent(
            panel,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                      Qt.KeyboardModifier.NoModifier),
        )
        app.processEvents()
        assert not panel.isVisible(), "Escape must close the panel"

        _click(window, 432, 432)
        assert panel.isVisible() and _panel_of(window) is panel, (
            "the same instance must be reused after Escape"
        )
        print("ESCAPE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "ESCAPE_OK")


def test_placement_is_edge_aware_and_never_covers_the_orb() -> None:
    # Item 6: with the orb near the bottom-right corner the panel flips
    # above it, clamps horizontally, stays inside the work area and
    # never intersects the orb frame.
    body = """
        state = tmp / "edge.json"
        window = OrbWindow(state_path=state)
        scr = app.primaryScreen().availableGeometry()
        window.move(scr.right() - 68, scr.bottom() - 68)
        window.show()
        app.processEvents()

        _click(window, window.x() + 32, window.y() + 32)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "panel must be open"

        frame = panel.frameGeometry()
        orb = window.frameGeometry()
        assert not frame.intersects(orb), f"panel {frame} covers orb {orb}"
        assert scr.contains(frame), f"panel {frame} outside work area {scr}"
        assert frame.bottom() <= orb.top(), (
            f"panel {frame} must flip above orb {orb} near the bottom edge"
        )
        print("EDGE_PLACEMENT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "EDGE_PLACEMENT_OK")


def test_panel_is_owned_tool_window_of_orb() -> None:
    # S4.5.2: the panel is an *owned Qt.Tool window* of its orb — on
    # Windows that means one PC Agent taskbar entry and no separate
    # Alt+Tab application (WS_EX_TOOLWINDOW + owner). Ownership and
    # flags must survive close/reopen reuse without duplicate widgets.
    body = """
        state = tmp / "owned.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "panel must be open"
        assert panel.parent() is window, "panel must be owned by the orb window"
        assert panel.isWindow(), "panel must stay a window (not a child widget)"
        flags = panel.windowFlags()
        assert flags & Qt.WindowType.Tool, "panel must be a Qt.Tool window"
        assert flags & Qt.WindowType.FramelessWindowHint, "panel stays frameless"
        assert flags & Qt.WindowType.WindowStaysOnTopHint, "panel stays on top"

        # Ownership + flags survive the toggle cycle (reuse, no duplicates).
        _click(window, 432, 432)
        assert not panel.isVisible(), "second click closes"
        _click(window, 432, 432)
        assert panel.isVisible() and _panel_of(window) is panel, "reopen reuses"
        assert panel.parent() is window, "ownership must survive reuse"
        assert panel.windowFlags() & Qt.WindowType.Tool, "flags must survive reuse"
        assert len(_live_panels()) == 1, "exactly one panel widget"
        print("OWNED_TOOL_WINDOW_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "OWNED_TOOL_WINDOW_OK")


def test_teardown_with_panel_open_hides_and_releases_it() -> None:
    # Item 7: closing the window (teardown path) with the panel open
    # hides the panel and releases the reference — no visible orphan.
    body = """
        state = tmp / "teardown.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        _click(window, 432, 432)
        panel = _panel_of(window)
        assert panel is not None and panel.isVisible(), "panel must be open"

        window.close()
        app.processEvents()
        assert not panel.isVisible(), "teardown must hide the panel"
        assert _panel_of(window) is None, "teardown must release the panel reference"
        for live in _live_panels():
            assert not live.isVisible(), "no OrbPanel may stay visible after teardown"
        print("TEARDOWN_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "TEARDOWN_OK")
