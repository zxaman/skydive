"""Contextual panel UI foundation (Phase 2 — S4.5.3).

Offscreen subprocess tests for the panel's structured interface:
section construction, the truthful idle presentation, the
disabled/unavailable control presentation (nothing pretends to work),
the absence of fake control state transitions, and the one genuine
control — the close button. Open/close, ownership, Escape, drag
dismissal, placement and teardown keep their S4.5.1/S4.5.2 tests in
``test_orb_click_panel.py`` (they run against this UI unchanged).
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap


def _script(body: str) -> str:
    # Dedent header and body separately: they live at different source
    # depths, so a joint dedent would leave the body partially indented.
    header = """
        import tempfile
        from pathlib import Path

        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import (
            QApplication, QFrame, QLabel, QProgressBar, QPushButton,
        )

        from pc_agent.ui.orb_panel import PANEL_SIZE, OrbPanel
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
                    etype, local, QPointF(gx, gy), button, buttons,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )

        def _click(window, gx, gy):
            _send(window, QEvent.Type.MouseButtonPress, gx, gy,
                  Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
            _send(window, QEvent.Type.MouseButtonRelease, gx, gy,
                  Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)

        def _click_widget(widget, gx, gy):
            # Click a specific child widget in global coordinates.
            local = QPointF(gx, gy)
            QApplication.sendEvent(
                widget,
                QMouseEvent(
                    QEvent.Type.MouseButtonPress, local, local,
                    Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            QApplication.sendEvent(
                widget,
                QMouseEvent(
                    QEvent.Type.MouseButtonRelease, local, local,
                    Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )

        def _open(window):
            _click(window, window.x() + 32, window.y() + 32)
            panel = window._panel
            assert panel is not None and panel.isVisible(), "panel must open"
            return panel

        def _by_name(panel, name):
            matches = panel.findChildren(QPushButton) + panel.findChildren(QLabel)
            for w in matches:
                if w.objectName() == name:
                    return w
            raise AssertionError(f"widget {name!r} not found")

        state = tmp / "ui.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()
    """
    return textwrap.dedent(header) + textwrap.dedent(body)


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


def test_panel_constructs_all_sections() -> None:
    # S4.5.3 construction: header (identity, title, status, close),
    # Current Activity (title + idle text + reserved progress), Main
    # Controls (four buttons in a grid), Preferences (settings entry).
    body = """
        panel = _open(window)
        assert (panel.width(), panel.height()) == PANEL_SIZE, panel.size()

        # Header
        dots = panel.findChildren(QFrame)
        assert any(d.objectName() == "identityDot" for d in dots), "identity indicator"
        assert _by_name(panel, "panelTitle").text() == "PC Agent"
        assert _by_name(panel, "panelStatus").text() == "Idle"
        assert _by_name(panel, "closeButton").text() in ("\u00d7", "x", "X")

        # Current activity
        titles = [l.text() for l in panel.findChildren(QLabel)
                  if l.objectName() == "sectionTitle"]
        assert "Current Activity" in titles, titles
        assert "Main Controls" in titles, titles
        assert "Preferences" in titles, titles
        assert _by_name(panel, "activityText").text() == "No task running."

        # Reserved progress area: present, empty, disabled
        progress = panel.findChildren(QProgressBar)
        assert len(progress) == 1, "exactly one reserved progress area"
        assert progress[0].objectName() == "progressReserved"
        assert progress[0].value() == 0, "progress must not fabricate values"
        assert not progress[0].isEnabled()

        # Controls + preferences
        for name in ("btnPause", "btnResume", "btnMicrophone", "btnStop", "btnSettings"):
            _by_name(panel, name)
        print("SECTIONS_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "SECTIONS_OK")


def test_idle_presentation_is_truthful() -> None:
    # Status and activity must show the only truthful states of this
    # build: Idle / no task — never a fabricated task or progress.
    body = """
        panel = _open(window)
        assert _by_name(panel, "panelStatus").text() == "Idle"
        assert _by_name(panel, "activityText").text() == "No task running."
        progress = panel.findChildren(QProgressBar)[0]
        assert progress.value() == 0 and progress.maximum() == 100
        # The status/activity labels never change on their own.
        before = (_by_name(panel, "panelStatus").text(),
                  _by_name(panel, "activityText").text(), progress.value())
        app.processEvents()
        after = (_by_name(panel, "panelStatus").text(),
                 _by_name(panel, "activityText").text(), progress.value())
        assert before == after, (before, after)
        print("IDLE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "IDLE_OK")


def test_controls_are_disabled_and_microphone_unavailable() -> None:
    # Execution controls are disabled; the microphone is explicitly
    # unavailable in its label; Settings is an enabled entry point (MVP M2).
    body = """
        panel = _open(window)
        pause = _by_name(panel, "btnPause")
        resume = _by_name(panel, "btnResume")
        mic = _by_name(panel, "btnMicrophone")
        stop = _by_name(panel, "btnStop")
        settings = _by_name(panel, "btnSettings")

        for b in (pause, resume, mic, stop):
            assert not b.isEnabled(), f"{b.objectName()} must be disabled"
        assert settings.isEnabled(), "btnSettings opens the provider dialog (MVP M2)"
        assert mic.text() == "Mic", mic.text()
        assert "not available" in mic.toolTip().lower(), mic.toolTip()
        assert pause.text() == "Pause"
        assert resume.text() == "Resume"
        assert stop.text() == "Stop"
        assert settings.text() == "Settings"
        # The caption states the disabled reason honestly (exact text, as shipped).
        expected = (
            "Pause, Resume and Stop need task execution, which is not built yet. "
            "Mic is unavailable in this build."
        )
        captions = [l.text() for l in panel.findChildren(QLabel)
                    if l.objectName() == "sectionCaption"]
        assert captions == [expected], captions
        print("DISABLED_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "DISABLED_OK")


def test_no_fake_control_state_transitions() -> None:
    # Clicking every control must change nothing: no status/activity
    # mutation, no progress movement, no enabling — and no state file.
    # (The buttons are disabled, so Qt discards the clicks; this test
    # pins the contract that no handler smuggles in fake transitions.)
    body = """
        panel = _open(window)
        names = ("btnPause", "btnResume", "btnMicrophone", "btnStop")
        widgets = [_by_name(panel, n) for n in names]

        def snapshot():
            return (
                _by_name(panel, "panelStatus").text(),
                _by_name(panel, "activityText").text(),
                panel.findChildren(QProgressBar)[0].value(),
                tuple(w.isEnabled() for w in widgets),
                tuple(w.text() for w in widgets),
            )

        before = snapshot()
        for w in widgets:
            centre = w.rect().center()
            _click_widget(w, centre.x(), centre.y())
            app.processEvents()
        after = snapshot()
        assert before == after, f"fake transition: {before} -> {after}"
        assert not state.exists(), "controls must not write orb_state.json"
        print("NO_FAKE_TRANSITIONS_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "NO_FAKE_TRANSITIONS_OK")


def test_close_button_genuinely_closes_and_reuses() -> None:
    # The one real control: the header close button hides the panel
    # (implemented S4.5.1 dismissal, reason close_button) and the next
    # orb click reopens the same instance.
    body = """
        panel = _open(window)
        close_button = _by_name(panel, "closeButton")
        assert close_button.isEnabled(), "close is the one implemented control"

        centre = close_button.rect().center()
        _click_widget(close_button, centre.x(), centre.y())
        app.processEvents()
        assert not panel.isVisible(), "close button must hide the panel"
        assert window._panel is panel, "instance kept for reuse"

        _click(window, window.x() + 32, window.y() + 32)
        assert panel.isVisible() and window._panel is panel, "orb click reopens"
        print("CLOSE_BUTTON_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "CLOSE_BUTTON_OK")


def test_dark_theme_and_compact_size() -> None:
    # Visual foundation: compact footprint (not a dashboard) and the
    # dark body painted by the panel itself.
    body = """
        panel = _open(window)
        w, h = panel.width(), panel.height()
        assert w <= 360 and h <= 440, f"panel too large for a compact control centre: {w}x{h}"
        # Dark body rendered: centre pixel of the grab is the dark fill.
        grab = panel.grab()
        image = grab.toImage()
        # Sample the left edge inside the rounded body (x=6 is past the
        # corner radius, left of the 14px content margin) — guaranteed
        # dark panel fill, never a child-widget pixel.
        edge = image.pixelColor(6, h // 2)
        # #111827 body — dark blue-grey, far from white and from the
        # old indigo fill (kept only as accents).
        assert edge.red() < 60 and edge.green() < 70 and edge.blue() < 90, (
            f"expected dark body, got rgba({edge.red()},{edge.green()},{edge.blue()})"
        )
        assert "font-size" in panel.styleSheet(), "typography must be defined"
        print("VISUAL_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "VISUAL_OK")


def test_panel_is_resizable_and_controls_never_overlap_or_clip() -> None:
    # MVP F: the panel grows with the window and keeps every control inside
    # its bounds, with no two controls overlapping, at the minimum and above.
    body = """
        from pc_agent.ui.orb_panel import PANEL_MIN_SIZE

        panel = _open(window)
        assert panel.minimumSize().width() == PANEL_MIN_SIZE[0]
        assert panel.maximumSize().width() > PANEL_MIN_SIZE[0], "panel must be resizable"

        names = ("btnPause", "btnResume", "btnMicrophone", "btnStop", "btnSettings")
        for width, height in (
            PANEL_MIN_SIZE,
            (PANEL_MIN_SIZE[0] + 120, PANEL_MIN_SIZE[1] + 80),
        ):
            panel.resize(width, height)
            app.processEvents()
            bounds = panel.rect()
            buttons = [_by_name(panel, n) for n in names]
            for button in buttons:
                assert bounds.contains(button.geometry()), (
                    button.objectName(), button.geometry(), bounds,
                )
            four = buttons[:4]
            for i, first in enumerate(four):
                for second in four[i + 1:]:
                    assert not first.geometry().intersects(second.geometry()), (
                        first.objectName(), second.objectName(),
                    )
        print("RESPONSIVE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "RESPONSIVE_OK")
