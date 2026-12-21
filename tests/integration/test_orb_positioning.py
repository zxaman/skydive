"""S4.2 integration tests — orb position restoration in offscreen subprocesses.

The shared pytest process must never create a QApplication, QGuiApplication
or QCoreApplication (S2/S3/S4.1 invariant), so every restoration check runs
in a fresh interpreter with Qt's offscreen platform — the established
integration pattern. The S3 resolver's extensive matrix stays in
``tests/unit/test_positioning.py``; these tests cover only the adapter
contract (load -> snapshot -> resolve with actual window size -> move).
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

    from PySide6.QtWidgets import QApplication

    from pc_agent.ui.orb_positioning import restore_orb_position
    from pc_agent.ui.orb_window import OrbWindow
    from pc_agent.ui.positioning import screens_from_qgui

    assert QApplication.instance() is None, "module import created a QApplication"
    app = QApplication([])
    screen = screens_from_qgui()[0]
    tmp = Path(tempfile.mkdtemp())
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
    assert marker in result.stdout


def test_restore_applies_saved_position() -> None:
    # Items 1, 7, 8, 9: saved state applied, result matches the window,
    # window stays hidden, no second QApplication (an entered event loop
    # would hang this subprocess and trip the timeout).
    body = """
        state = tmp / "saved.json"
        state.write_text(
            json.dumps({"version": 1, "x": 100, "y": 80, "screen": screen.name}),
            encoding="utf-8",
        )
        window = OrbWindow()
        result = restore_orb_position(window, state_path=state)
        assert (window.x(), window.y()) == (100, 80), f"window at {window.x(), window.y()}"
        assert (result.x, result.y) == (window.x(), window.y()), (
            "returned ResolvedPosition must match the applied position"
        )
        assert result.clamped is False, "an in-bounds saved point must not be clamped"
        assert not window.isVisible(), "restore must not show the window"
        assert QApplication.instance() is app, (
            "restore must not create or replace the QApplication"
        )
        print("SAVED_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "SAVED_OK")


def test_restore_uses_default_when_state_missing() -> None:
    # Item 2: no saved state -> primary bottom-right with the 24 px margin.
    body = """
        window = OrbWindow()
        result = restore_orb_position(window, state_path=tmp / "absent.json")
        expected = (
            screen.right - window.width() - 24,
            screen.bottom - window.height() - 24,
        )
        assert (result.x, result.y) == expected, (
            f"default {(result.x, result.y)} != expected {expected}"
        )
        assert (window.x(), window.y()) == expected, "window must sit at the default"
        assert result.clamped is False
        print("DEFAULT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "DEFAULT_OK")


def test_restore_falls_back_on_corrupt_state() -> None:
    # Item 3: corrupt state fails soft to the default position.
    body = """
        state = tmp / "corrupt.json"
        state.write_text("{not json", encoding="utf-8")
        window = OrbWindow()
        result = restore_orb_position(window, state_path=state)
        expected = (
            screen.right - window.width() - 24,
            screen.bottom - window.height() - 24,
        )
        assert (result.x, result.y) == expected == (window.x(), window.y())
        assert not window.isVisible()
        print("CORRUPT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "CORRUPT_OK")


def test_restore_falls_back_when_saved_monitor_missing() -> None:
    # Item 4: saved screen gone -> primary-screen fallback (S3 behavior),
    # an in-bounds point survives with coordinates unchanged.
    body = """
        state = tmp / "gone.json"
        state.write_text(
            json.dumps({"version": 1, "x": 50, "y": 60, "screen": "HDMI-GONE-42"}),
            encoding="utf-8",
        )
        window = OrbWindow()
        result = restore_orb_position(window, state_path=state)
        assert (window.x(), window.y()) == (50, 60), "in-bounds point must survive"
        assert (result.x, result.y) == (50, 60)
        assert result.screen == screen.name, "fallback must land on the primary screen"
        assert result.clamped is False
        print("FALLBACK_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "FALLBACK_OK")


def test_restore_clamps_into_changed_work_area() -> None:
    # Item 5: point outside the live work area is clamped fully inside.
    body = """
        state = tmp / "outside.json"
        state.write_text(
            json.dumps(
                {"version": 1, "x": screen.right + 500, "y": 200, "screen": screen.name}
            ),
            encoding="utf-8",
        )
        window = OrbWindow()
        result = restore_orb_position(window, state_path=state)
        expected = (screen.right - window.width(), 200)
        assert (result.x, result.y) == expected, (
            f"clamped {(result.x, result.y)} != expected {expected}"
        )
        assert (window.x(), window.y()) == expected
        assert result.clamped is True
        # the entire orb stays inside the work area
        assert window.x() + window.width() <= screen.right
        assert window.y() + window.height() <= screen.bottom
        print("CLAMP_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "CLAMP_OK")


def test_restore_passes_actual_window_dimensions() -> None:
    # Item 6: the resolver receives the window's real size, not a
    # hardcoded 64 — a 150x100 subclass must get its own default math.
    body = """
        class BigOrb(OrbWindow):
            def __init__(self) -> None:
                super().__init__()
                self.setFixedSize(150, 100)

        window = BigOrb()
        assert window.width() == 150 and window.height() == 100
        result = restore_orb_position(window, state_path=tmp / "absent.json")
        expected = (
            screen.right - 150 - 24,
            screen.bottom - 100 - 24,
        )
        assert (result.x, result.y) == expected == (window.x(), window.y()), (
            f"default {(result.x, result.y)} must use 150x100, expected {expected}"
        )
        print("SIZE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "SIZE_OK")
