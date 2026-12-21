"""S4.3 integration tests — orb dragging and position persistence.

The shared pytest process must never create a QApplication, QGuiApplication
or QCoreApplication (S2/S3/S4.1 invariant), so every drag check runs in a
fresh interpreter with Qt's offscreen platform — the established
integration pattern.

Mouse events are constructed explicitly (``QMouseEvent`` +
``QApplication.sendEvent``) rather than via ``QTest``: manual events give
exact global-cursor control, which the threshold and persistence
assertions require (``QTest`` re-derives globals from the window's
*current* position, feeding the drag offset back into the inputs). The
manual path was probe-verified on this build; ``tuple(QPoint)`` and
``QPoint.manhattanDistance`` are avoided deliberately (they crash / are
absent in PySide6 6.12.1 here).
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
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from structlog.testing import capture_logs

    from pc_agent.ui.orb_positioning import restore_orb_position
    from pc_agent.ui.orb_window import (
        DRAG_THRESHOLD,
        ORB_WINDOW_SIZE,
        OrbWindow,
        _ORB_HIT_RADIUS,
        _screen_at,
    )
    from pc_agent.ui.positioning import (
        OrbState,
        ScreenMetrics,
        resolve_position,
        screens_from_qgui,
    )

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


    def _drag(window, targets):
        # Full left-drag: press at the orb center, move the window to
        # each target (desired window position), release at the last
        # cursor position. The cursor-to-window offset is preserved.
        px, py = window.x() + 32, window.y() + 32
        _press(window, px, py)
        ox, oy = px - window.x(), py - window.y()
        cx, cy = px, py
        for tx, ty in targets:
            cx, cy = tx + ox, ty + oy
            _move(window, cx, cy)
        _release(window, cx, cy)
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


def test_left_drag_moves_the_orb() -> None:
    # Item 1: a left-button drag repositions the orb; press and release
    # alone never move it. Offset = press global - window pos = (32, 32).
    body = """
        state = tmp / "drag.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        _press(window, 132, 132)  # orb center
        assert (window.x(), window.y()) == (100, 100), "press must not move the window"
        _move(window, 182, 172)  # cursor +50, +40
        assert (window.x(), window.y()) == (150, 140), (
            f"drag moved orb to {window.x()},{window.y()}, expected 150,140"
        )
        _release(window, 182, 172)
        assert (window.x(), window.y()) == (150, 140), "release must not move the orb"
        print("LEFT_DRAG_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "LEFT_DRAG_OK")


def test_cursor_offset_preserved_no_jump() -> None:
    # Item 2: the press-time cursor-to-window offset is preserved — the
    # window moves by exactly the cursor delta, never snapping the orb
    # under the cursor (no initial jump).
    body = """
        state = tmp / "offset.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        _press(window, 110, 120)  # local (10, 20), still on the circle
        assert (window.x(), window.y()) == (100, 100), "no jump when the drag starts"
        _move(window, 310, 220)  # cursor +200, +100
        assert (window.x(), window.y()) == (300, 200), (
            f"orb must track the cursor delta exactly, got {window.x()},{window.y()}"
        )
        _move(window, 410, 320)  # cursor +100, +100 more
        assert (window.x(), window.y()) == (400, 300), "offset must stay preserved"
        _release(window, 410, 320)
        assert (window.x(), window.y()) == (400, 300)
        print("OFFSET_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "OFFSET_OK")


def test_other_mouse_buttons_never_drag() -> None:
    # Item 3: right and middle buttons neither move the orb nor persist.
    body = """
        state = tmp / "other.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        for button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            _press(window, 132, 132, button=button)
            _move(window, 332, 332, buttons=button)
            assert (window.x(), window.y()) == (100, 100), (
                f"{button} must not start a drag"
            )
            _release(window, 332, 332, button=button)
        assert (window.x(), window.y()) == (100, 100)
        assert not state.exists(), "non-left releases must never persist"
        print("OTHER_BUTTONS_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "OTHER_BUTTONS_OK")


def test_release_ends_drag_and_resets_state() -> None:
    # Item 4: release ends the drag (later moves are ignored) and resets
    # the drag state (a fresh press starts a new drag).
    body = """
        state = tmp / "release.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        _press(window, 132, 132)
        _move(window, 182, 172)
        assert (window.x(), window.y()) == (150, 140)
        _release(window, 182, 172)
        assert (window.x(), window.y()) == (150, 140), "release must not move the orb"
        assert state.exists(), "a qualifying drag must persist"

        _move(window, 400, 400, buttons=Qt.MouseButton.NoButton)
        assert (window.x(), window.y()) == (150, 140), "drag must have ended on release"

        _press(window, 182, 172)  # orb center at the new position
        _move(window, 232, 222)  # cursor +50, +50
        assert (window.x(), window.y()) == (200, 190), (
            "a fresh press must start a new drag"
        )
        _release(window, 232, 252)
        print("RELEASE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "RELEASE_OK")


def test_final_position_and_screen_persisted() -> None:
    # Item 5: the final logical-pixel coordinates and the live screen
    # name are persisted exactly once, in the OrbState schema — and the
    # S4.2 restore adapter round-trips them (no second format).
    body = """
        state = tmp / "persist.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        _drag(window, [(200, 150)])
        assert (window.x(), window.y()) == (200, 150)

        data = json.loads(state.read_text(encoding="utf-8"))
        assert data == {"version": 1, "x": 200, "y": 150, "screen": screen.name}, (
            f"unexpected state file content: {data}"
        )

        restored = OrbWindow()
        result = restore_orb_position(restored, state_path=state)
        assert (restored.x(), restored.y()) == (200, 150), "restore must round-trip"
        assert (result.x, result.y) == (200, 150)
        assert not restored.isVisible(), "restore must not show the window"
        print("PERSIST_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "PERSIST_OK")


def test_click_without_movement_writes_nothing() -> None:
    # Item 6: a plain click, a sub-threshold jitter, and a
    # threshold-crossing move that the clamp pins back to the press
    # position all write nothing; a real drag does (control).
    body = """
        assert DRAG_THRESHOLD > 2, "test jitter must stay below the threshold"
        state = tmp / "click.json"
        window = OrbWindow(state_path=state)
        window.move(0, 0)
        window.show()
        app.processEvents()

        # (a) click without any movement
        _press(window, 32, 32)
        _release(window, 32, 32)
        assert not state.exists(), "a click must not write state"

        # (b) 2 px jitter: position changes, travel stays under threshold
        _press(window, 34, 32)
        _move(window, 36, 32)
        assert (window.x(), window.y()) == (2, 0), "jitter did move the orb"
        _release(window, 36, 32)
        assert not state.exists(), "sub-threshold travel must not write state"

        # (c) travel >= threshold but the clamp pins the orb back to the
        # press position (cursor moves left of the screen edge)
        window.move(0, 0)
        _press(window, 32, 32)
        _move(window, 27, 32)  # candidate x = -5 -> clamped to 0
        assert (window.x(), window.y()) == (0, 0), "clamp must pin the orb"
        _release(window, 27, 32)
        assert not state.exists(), "an unmoved orb must not write state"

        # (d) control: a real drag does write
        _press(window, 32, 32)
        _move(window, 132, 32)
        assert (window.x(), window.y()) == (100, 0)
        _release(window, 132, 32)
        assert state.exists(), "a real drag must persist"
        data = json.loads(state.read_text(encoding="utf-8"))
        assert data == {"version": 1, "x": 100, "y": 0, "screen": screen.name}
        print("CLICK_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "CLICK_OK")


def test_boundary_keeps_orb_fully_visible() -> None:
    # Item 7: dragging far past every edge clamps the orb fully inside
    # the screen work area at each step (live topology, logical px).
    body = """
        state = tmp / "edge.json"
        window = OrbWindow(state_path=state)
        window.move(400, 400)
        window.show()
        app.processEvents()

        def fully_visible() -> bool:
            return (
                screen.x <= window.x()
                and window.x() + window.width() <= screen.right
                and screen.y <= window.y()
                and window.y() + window.height() <= screen.bottom
            )

        _press(window, 432, 432)  # offset (32, 32)
        # right edge: cursor far beyond the right work-area edge
        _move(window, 5432, 432)
        assert window.x() == screen.right - window.width(), f"x={window.x()}"
        assert fully_visible(), "orb must stay visible at the right edge"
        # left edge
        _move(window, -4968, 432)
        assert window.x() == screen.x, f"x={window.x()}"
        assert fully_visible(), "orb must stay visible at the left edge"
        # top edge
        _move(window, 32, -4968)
        assert window.y() == screen.y, f"y={window.y()}"
        assert fully_visible(), "orb must stay visible at the top edge"
        # bottom edge
        _move(window, 32, 5432)
        assert window.y() == screen.bottom - window.height(), f"y={window.y()}"
        assert fully_visible(), "orb must stay visible at the bottom edge"
        _release(window, 32, 5432)
        assert fully_visible()
        print("EDGE_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "EDGE_OK")


def test_multi_monitor_and_negative_coordinates() -> None:
    # Item 8: offscreen Qt exposes a single screen, so multi-monitor and
    # negative-coordinate behavior is exercised against the exact pure
    # helpers the drag path composes (_screen_at + resolve_position)
    # with a synthetic topology: a negative-coordinate left monitor and
    # a gap between monitors.
    body = """
        screens = [
            ScreenMetrics(name="MAIN", x=0, y=0, width=1920, height=1040, is_primary=True),
            ScreenMetrics(name="LEFT", x=-3000, y=-144, width=2560, height=1440),
        ]
        # screen selection: negative coordinates, gaps, off-everywhere
        left = _screen_at(-2000, 500, screens)
        assert left is not None and left.name == "LEFT"
        main = _screen_at(100, 100, screens)
        assert main is not None and main.name == "MAIN"
        assert _screen_at(-200, 100, screens) is None, "gap between monitors"
        assert _screen_at(5000, 5000, screens) is None, "outside every screen"
        # the drag-target fallback expression (gap -> current -> first)
        target = (
            _screen_at(-200, 100, screens)
            or _screen_at(100, 100, screens)
            or screens[0]
        )
        assert target.name == "MAIN"

        # resolver composition: clamp fully inside the negative screen
        r = resolve_position(OrbState(x=-460, y=-100, screen="LEFT"), screens, (64, 64))
        assert (r.x, r.y, r.screen, r.clamped) == (-504, -100, "LEFT", True), r
        r2 = resolve_position(OrbState(x=-2000, y=2000, screen="LEFT"), screens, (64, 64))
        assert (r2.x, r2.y, r2.screen, r2.clamped) == (-2000, 1232, "LEFT", True), r2
        # a candidate point left of the main screen clamps to its edge
        r3 = resolve_position(OrbState(x=-10, y=10, screen="MAIN"), screens, (64, 64))
        assert (r3.x, r3.y, r3.screen, r3.clamped) == (0, 10, "MAIN", True), r3
        # unplugged screen name -> primary fallback, coords kept
        r4 = resolve_position(OrbState(x=100, y=100, screen="GONE"), screens, (64, 64))
        assert (r4.x, r4.y, r4.screen, r4.clamped) == (100, 100, "MAIN", False), r4
        print("MULTIMON_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "MULTIMON_OK")


def test_persistence_failure_logged_ui_survives() -> None:
    # Item 9: a failing save (state path is a directory, so the atomic
    # rename cannot succeed) is caught, logged as a structured event and
    # never crashes the drag UI — subsequent drags keep working.
    body = """
        failing = tmp / "statedir"
        failing.mkdir()
        window = OrbWindow(state_path=failing)
        window.move(100, 100)
        window.show()
        app.processEvents()

        with capture_logs() as logs:
            _drag(window, [(300, 300)])
        assert any(entry.get("event") == "orb_position_save_failed" for entry in logs), (
            f"missing save-failure event: {logs}"
        )
        assert (window.x(), window.y()) == (300, 300), "UI must survive the failure"

        # the orb remains fully draggable afterwards
        with capture_logs() as logs2:
            _drag(window, [(350, 350)])
        assert any(entry.get("event") == "orb_position_save_failed" for entry in logs2), (
            f"missing second save-failure event: {logs2}"
        )
        assert (window.x(), window.y()) == (350, 350)
        assert failing.is_dir(), "the failing path must stay untouched"
        print("FAILSOFT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "FAILSOFT_OK")


def test_existing_s3_s41_s42_behavior_intact() -> None:
    # Item 10: the new constructor kwarg and drag code must not disturb
    # the S4.1 window contract or the S4.2 restoration contract (the
    # full suites are re-run in the quality gates as well).
    body = """
        window = OrbWindow()
        assert window.width() == 64 and window.height() == 64, "size must stay 64x64"
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        flags = window.windowFlags()
        assert flags & Qt.WindowType.FramelessWindowHint, "must stay frameless"
        assert flags & Qt.WindowType.WindowStaysOnTopHint, "must stay on top"
        assert QApplication.instance() is app, "no second QApplication"

        # restoration still works for a state_path-less default window
        result = restore_orb_position(window, state_path=tmp / "absent.json")
        expected = (
            screen.right - window.width() - 24,
            screen.bottom - window.height() - 24,
        )
        assert (result.x, result.y) == expected == (window.x(), window.y())
        assert not window.isVisible()
        print("INTACT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "INTACT_OK")


def test_hit_area_is_the_painted_circle() -> None:
    # Locked design decision: presses only start a drag inside the
    # painted circle (r = 28); transparent corners ignore the mouse.
    body = """
        state = tmp / "hit.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()

        # transparent corner (local 2, 2): distance from center ~42 > 28
        _press(window, 102, 102)
        _move(window, 402, 402)
        assert (window.x(), window.y()) == (100, 100), "corner press must not drag"
        _release(window, 402, 402)
        assert not state.exists(), "corner interaction must not persist"

        # just inside the circle edge (local (59, 32): dx = 27 <= 28)
        _press(window, 159, 132)
        _move(window, 259, 132)
        assert (window.x(), window.y()) == (200, 100), "circle press must drag"
        _release(window, 259, 132)
        assert state.exists(), "a circle drag must persist"
        print("HIT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "HIT_OK")


def test_rendered_radius_matches_s41_and_hit_area_aligned() -> None:
    # Review finding 1: the S4.3 change must not alter the S4.1 visual
    # rendering — painted circle radius stays exactly 28 logical pixels
    # ((64 - 2 * 4) / 2, inset on both sides) — and the circle-only hit
    # area must stay aligned with that painted circle.
    body = """
        assert ORB_WINDOW_SIZE == 64
        assert _ORB_HIT_RADIUS == (ORB_WINDOW_SIZE - 2 * 4) / 2 == 28.0, (
            f"hit radius {_ORB_HIT_RADIUS} must equal the S4.1 painted radius 28"
        )

        window = OrbWindow()
        window.move(0, 0)
        window.show()
        app.processEvents()
        image = window.grab().toImage()
        assert image.width() == 64 and image.height() == 64

        # painted circle center + transparent corners (S4.1 contract)
        assert image.pixelColor(32, 32).alpha() > 0, "circle center must be painted"
        assert image.pixelColor(1, 1).alpha() == 0, "corner must stay transparent"
        assert image.pixelColor(63, 63).alpha() == 0, "corner must stay transparent"

        # radius pin: with radius 28 + 1.5 px pen the center row's
        # leftmost painted pixel sits at x ~= 3; the S4.3 regression to
        # radius 30 would paint x ~= 1 (caught by the lower bound).
        row = 31
        leftmost = next(
            (x for x in range(64) if image.pixelColor(x, row).alpha() > 0), None
        )
        rightmost = next(
            (x for x in range(63, -1, -1) if image.pixelColor(x, row).alpha() > 0), None
        )
        assert leftmost is not None and leftmost in (2, 3, 4), (
            f"leftmost painted pixel {leftmost}: S4.1 radius 28 expects ~3 "
            "(radius 30 renders ~1)"
        )
        assert rightmost is not None and rightmost in (59, 60, 61), (
            f"rightmost painted pixel {rightmost}: S4.1 radius 28 expects ~60"
        )

        # hit area aligned with the painted circle: outside first (dist
        # 29 > r28 must neither drag nor persist — a drifted hit radius
        # of 30 would start a drag here), then inside (dist 27 <= r28).
        state = tmp / "radius.json"
        probe = OrbWindow(state_path=state)
        probe.move(100, 100)
        probe.show()
        app.processEvents()
        _press(probe, 161, 132)  # local (61, 32): dist 29 > 28
        _move(probe, 261, 132)
        assert (probe.x(), probe.y()) == (100, 100), (
            "outside the painted circle must not drag (hit radius drifted)"
        )
        _release(probe, 261, 132)
        assert not state.exists(), "outside-circle interaction must not persist"

        _press(probe, 159, 132)  # local (59, 32): dist 27 <= 28
        _move(probe, 259, 132)
        assert (probe.x(), probe.y()) == (200, 100), "inside the painted circle must drag"
        _release(probe, 259, 132)
        assert state.exists(), "a circle drag must persist"
        print("RADIUS_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "RADIUS_OK")


def test_drag_terminated_by_buttonless_move() -> None:
    # Review finding 2: a move event without the left button held while
    # a drag is active terminates the drag and clears all drag state,
    # applying the same threshold + persistence rules as a release —
    # with at-most-once persistence if a later release event arrives.
    body = """
        # (a) qualifying interruption: persists exactly once, state cleared
        state = tmp / "interrupt.json"
        window = OrbWindow(state_path=state)
        window.move(100, 100)
        window.show()
        app.processEvents()
        with capture_logs() as logs:
            _press(window, 132, 132)  # offset (32, 32)
            _move(window, 182, 172)  # normal drag -> window (150, 140)
            assert (window.x(), window.y()) == (150, 140)
            # interrupted: move arrives with NO buttons held
            _move(window, 482, 372, buttons=Qt.MouseButton.NoButton)
            assert (window.x(), window.y()) == (150, 140), (
                "the terminating move must not reposition the orb"
            )
            assert window._drag_active is False, "drag state must be cleared"
            assert window._drag_screen == "", "drag screen state must be cleared"
            # a later left-button move must not resume the cleared drag
            _move(window, 999, 999)
            assert (window.x(), window.y()) == (150, 140), (
                "a cleared drag must never resume"
            )
            saved = [e for e in logs if e.get("event") == "orb_position_saved"]
            assert len(saved) == 1, f"expected one save, got {saved}"
            # a subsequent release event must not persist a second time
            _release(window, 482, 372)
            saved_after = [e for e in logs if e.get("event") == "orb_position_saved"]
            assert len(saved_after) == 1, (
                f"release after interruption duplicated persistence: {saved_after}"
            )
        assert state.exists(), "a qualifying interrupted drag must persist"
        data = json.loads(state.read_text(encoding="utf-8"))
        assert data == {"version": 1, "x": 150, "y": 140, "screen": screen.name}, data
        assert window._drag_active is False

        # (b) sub-threshold interruption: same rules as a release — no write
        state2 = tmp / "interrupt2.json"
        window2 = OrbWindow(state_path=state2)
        window2.move(100, 100)
        window2.show()
        app.processEvents()
        with capture_logs() as logs2:
            _press(window2, 132, 132)
            _move(window2, 134, 132)  # travel 2 px (< DRAG_THRESHOLD)
            _move(window2, 134, 132, buttons=Qt.MouseButton.NoButton)
            assert window2._drag_active is False, "interrupted drag must clear state"
            # late left release for the already-ended drag: ignored
            _release(window2, 134, 132)
        saved2 = [e for e in logs2 if e.get("event") == "orb_position_saved"]
        assert saved2 == [], f"sub-threshold interruption must not persist: {saved2}"
        assert not state2.exists(), "no state file may appear for an unmoved drag"
        assert (window2.x(), window2.y()) == (102, 100)
        print("INTERRUPT_OK")
    """
    _assert_ok(_run_offscreen(_script(body)), "INTERRUPT_OK")
