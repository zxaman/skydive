"""Floating orb window (Phase 2 — S4.1 foundation, S4.3 dragging, S4.5.1 clicks).

A reusable, frameless, translucent, always-on-top 64x64 logical-pixel
Qt window hosting a static circular placeholder orb:

- **Presentation (S4.1):** static circular gradient rendering only —
  no animations, no tray / hotkey / popover / lifecycle behavior.
- **Interaction (S4.3):** left-button dragging *inside the painted
  circle* with cursor-offset preservation (no jump), live
  full-visibility clamping through the existing S3 resolver, and
  position persistence on a meaningful drag end — release or an
  interrupted (buttonless) move, at most once per drag (fail-soft:
  persistence errors are logged, never crash the UI).
- **Clicks (S4.5.1):** a release that did not qualify as a meaningful
  drag toggles the contextual panel (:class:`~pc_agent.ui.orb_panel.
  OrbPanel`, lazily created and owned here; Escape/drag/shutdown close
  it). A meaningful drag never opens the panel and closes it instead.
  The drag threshold and circle hit area are unchanged. The panel is an
  owned ``Qt.Tool`` window of this orb (S4.5.2): Windows then shows a
  single PC Agent taskbar entry and no separate Alt+Tab application.

Creates no ``QApplication`` / ``QGuiApplication`` and no event loop of
its own: the component is independently constructible in any process
that already owns a QApplication. Position restoration stays in
:func:`pc_agent.ui.orb_positioning.restore_orb_position` (S4.2);
application lifecycle wiring belongs to S4.4. The S2/S3/S4.1 invariant
stands: tests never create an application in the shared pytest process —
the window is exercised in an offscreen subprocess instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import structlog
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from pc_agent.ui.positioning import (
    OrbState,
    ScreenMetrics,
    resolve_position,
    save_state,
    screens_from_qgui,
)

if TYPE_CHECKING:
    from pc_agent.ui.orb_panel import OrbPanel

__all__ = ["DRAG_THRESHOLD", "ORB_WINDOW_SIZE", "OrbWindow"]

logger = structlog.get_logger(__name__)

#: Single source of truth for the window footprint (logical pixels).
ORB_WINDOW_SIZE = 64

#: Transparent margin between the window edge and the circle, so the
#: surrounding window area stays visibly transparent on all sides.
_ORB_INSET = 4

#: Minimum cursor travel in logical pixels (Qt's default drag-start
#: distance) — combined with an actual window-position change — before a
#: release persists state. Clicks and sub-threshold jitter never write.
DRAG_THRESHOLD = 4

#: Hit area: exactly the painted circle radius (S4.1 rendering — the
#: inset applies to both sides of the diameter), so the interactive
#: circle and the drawn circle can never drift apart.
_ORB_HIT_RADIUS = (ORB_WINDOW_SIZE - 2 * _ORB_INSET) / 2


def _screen_at(x: int, y: int, screens: list[ScreenMetrics]) -> ScreenMetrics | None:
    """Return the screen whose work area contains ``(x, y)``, else ``None``.

    Pure topology helper for drag targeting: signed coordinates (monitors
    left of / above the primary) and layout gaps between monitors are
    handled by returning ``None`` so the caller can pick a fallback. No
    Qt required.
    """
    for screen in screens:
        if screen.x <= x < screen.right and screen.y <= y < screen.bottom:
            return screen
    return None


class OrbWindow(QWidget):
    """Frameless, translucent, always-on-top orb window (S4.1 + S4.3).

    Static placeholder rendering (S4.1) plus left-button dragging with
    cursor-offset preservation, resolver-based visibility clamping and
    drag-end position persistence (S4.3). ``state_path`` optionally
    points at an isolated state file (tests); ``None`` uses the regular
    ``<app_config_dir>/orb_state.json`` (ADR-007).
    """

    def __init__(self, parent: QWidget | None = None, *, state_path: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(ORB_WINDOW_SIZE, ORB_WINDOW_SIZE)
        # Deliver mouse moves even while no button is held: an active
        # drag must observe buttonless moves to terminate cleanly
        # (without tracking Qt drops them before mouseMoveEvent).
        self.setMouseTracking(True)

        self._state_path = state_path
        self._drag_active = False
        self._drag_offset = QPoint()
        self._drag_start_global = QPoint()
        self._drag_press_pos = QPoint()
        #: Screen name of the last resolver result during a drag; only
        #: written by move events, and a qualifying release always has
        #: had at least one move (travel + position-change gates).
        self._drag_screen = ""
        #: Contextual panel (S4.5.1): lazily created on the first click,
        #: reused for the window's lifetime, released by closeEvent.
        self._panel: OrbPanel | None = None

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the placeholder orb centered in the transparent window."""
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            center = QPointF(ORB_WINDOW_SIZE / 2, ORB_WINDOW_SIZE / 2)
            radius = (ORB_WINDOW_SIZE - 2 * _ORB_INSET) / 2

            # Soft sphere: light source upper-left, dark falloff to the
            # lower-right edge — static, no animation (S4.1 scope).
            gradient = QRadialGradient(
                QPointF(center.x() - 7.0, center.y() - 9.0), radius + 8.0
            )
            gradient.setColorAt(0.0, QColor("#818CF8"))
            gradient.setColorAt(0.5, QColor("#4F46E5"))
            gradient.setColorAt(1.0, QColor("#3730A3"))

            painter.setPen(QPen(QColor(255, 255, 255, 70), 1.5))
            painter.setBrush(QBrush(gradient))
            painter.drawEllipse(center, radius, radius)

            # Static specular highlight (no animation — S4.1 scope).
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 90))
            painter.drawEllipse(QPointF(center.x() - 8.0, center.y() - 10.0), 5.5, 4.0)

    def _on_orb(self, pos: QPointF) -> bool:
        """True when widget-local *pos* lies inside the painted circle."""
        dx = pos.x() - ORB_WINDOW_SIZE / 2
        dy = pos.y() - ORB_WINDOW_SIZE / 2
        return dx * dx + dy * dy <= _ORB_HIT_RADIUS * _ORB_HIT_RADIUS

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Begin a left-button drag only when pressing the orb circle."""
        if event.button() != Qt.MouseButton.LeftButton or not self._on_orb(event.position()):
            event.ignore()
            return
        global_pos = event.globalPosition().toPoint()
        # Cursor-to-window offset captured once: the window tracks the
        # cursor by exactly this offset from now on (no jump on start).
        self._drag_offset = global_pos - self.pos()
        self._drag_start_global = global_pos
        self._drag_press_pos = QPoint(self.pos())
        self._drag_active = True
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Follow the cursor while dragging; a buttonless move ends the drag."""
        if not self._drag_active:
            event.ignore()
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            # The left button is no longer held (released outside the
            # window / interrupted drag): terminate exactly like a
            # left-button release — same threshold and persistence rules.
            if self._end_drag(event.globalPosition().toPoint()):
                # An interrupted *drag* closes the panel; an interrupted
                # press never toggles it (toggles are release-driven).
                self._close_panel("drag")
            event.accept()
            return
        candidate = event.globalPosition().toPoint() - self._drag_offset
        screens = screens_from_qgui()
        half = ORB_WINDOW_SIZE // 2
        target = _screen_at(candidate.x() + half, candidate.y() + half, screens)
        if target is None:
            # Proposed center in a layout gap or off every screen: keep
            # the screen currently under the window, else the first one.
            target = (
                _screen_at(self.pos().x() + half, self.pos().y() + half, screens) or screens[0]
            )
        # Reuse the S3 resolver unchanged: it clamps the point fully
        # inside the target screen's work area (negative coordinates
        # included) and reports the screen the orb actually rests on.
        resolved = resolve_position(
            OrbState(x=candidate.x(), y=candidate.y(), screen=target.name),
            screens,
            (self.width(), self.height()),
        )
        self.move(resolved.x, resolved.y)
        self._drag_screen = resolved.screen
        # S4.5.1: once the drag is meaningful the panel closes at once;
        # sub-threshold jitter leaves it alone so the eventual release
        # still classifies as a click.
        if self._panel is not None and self._panel.isVisible():
            moved_global = event.globalPosition().toPoint()
            travel = abs(moved_global.x() - self._drag_start_global.x()) + abs(
                moved_global.y() - self._drag_start_global.y()
            )
            if travel >= DRAG_THRESHOLD and self.pos() != self._drag_press_pos:
                self._close_panel("drag")
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """End the drag; classify the interaction (S4.5.1).

        A meaningful drag closes the panel (and never opens one); a
        release without meaningful movement is a *click* and toggles
        the contextual panel. Either way the drag state ends consistent.
        """
        if not self._drag_active or event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        meaningful = self._end_drag(event.globalPosition().toPoint())
        event.accept()
        if meaningful:
            self._close_panel("drag")
        else:
            self._toggle_panel()

    def _end_drag(self, global_pos: QPoint) -> bool:
        """Terminate the active drag: clear all state, persist if meaningful.

        Shared by the left-button release and by a move that arrives
        without the left button held (interrupted drag). Idempotent: the
        drag state is cleared *before* persisting, so a later release
        event for the same drag is a no-op and persistence happens at
        most once per drag. The meaningful-drag rules are identical for
        both paths: cursor travel >= ``DRAG_THRESHOLD`` AND a position
        change, otherwise nothing is written.

        Returns whether the drag was meaningful (True iff persistence
        was attempted) — the click-vs-drag signal for S4.5.1.
        """
        if not self._drag_active:
            return False
        travel = abs(global_pos.x() - self._drag_start_global.x()) + abs(
            global_pos.y() - self._drag_start_global.y()
        )
        moved = self.pos() != self._drag_press_pos
        meaningful = travel >= DRAG_THRESHOLD and moved
        screen = self._drag_screen
        # Clear every piece of drag state first: after this point the
        # drag can never re-enter or persist again (at-most-once).
        self._drag_active = False
        self._drag_offset = QPoint()
        self._drag_start_global = QPoint()
        self._drag_press_pos = QPoint()
        self._drag_screen = ""
        if not meaningful:
            # Click or sub-threshold jitter: nothing to persist.
            return False
        try:
            final = self.pos()
            save_state(
                OrbState(x=final.x(), y=final.y(), screen=screen),
                self._state_path,
            )
            logger.debug("orb_position_saved", x=final.x(), y=final.y(), screen=screen)
        except Exception as exc:  # persistence must never crash the UI
            logger.warning("orb_position_save_failed", error=str(exc))
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        """Release the contextual panel with the window (S4.5.1 teardown)."""
        self._close_panel("shutdown")
        self._panel = None
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Contextual panel (S4.5.1) — ownership stays with the orb window;
    # the panel widget itself lives in pc_agent.ui.orb_panel.
    # ------------------------------------------------------------------

    def _toggle_panel(self) -> None:
        """Click semantics: open when hidden, close when visible."""
        if self._panel is not None and self._panel.isVisible():
            self._close_panel("toggle")
        else:
            self._open_panel()

    def _open_panel(self) -> None:
        # Lazy import: the panel module (Qt GUI) loads on first click;
        # secondary processes never import this path at all.
        from pc_agent.ui.orb_panel import OrbPanel

        if self._panel is None:
            # Owner = this orb window (S4.5.2): the panel becomes an
            # owned tool window — one PC Agent taskbar entry, no
            # separate Alt+Tab application on Windows.
            self._panel = OrbPanel(self)
            self._panel.settings_requested.connect(self._open_settings)
        self._panel.open_relative_to(self.frameGeometry())

    def _open_settings(self) -> None:
        # Lazy import keeps the dialog and its Qt widgets off the startup path.
        from pc_agent.ui.settings_controller import SettingsController
        from pc_agent.ui.settings_dialog import SettingsDialog

        controller = SettingsController.for_environment()
        dialog = SettingsDialog(controller, parent=self._panel)
        # Provider checks update the panel's activity line (Connecting / Ready / Failed).
        if self._panel is not None:
            dialog.provider_status_changed.connect(self._panel.set_activity)
        # Deleted on close so no key text lingers in a hidden widget.
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.exec()

    def _close_panel(self, reason: str) -> None:
        """Idempotent dismissal — safe when no panel was ever opened."""
        if self._panel is None or not self._panel.isVisible():
            return
        self._panel.hide_with_reason(reason)
