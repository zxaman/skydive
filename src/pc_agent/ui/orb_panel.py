"""Contextual panel foundation (Phase 2 — S4.5.1, ownership S4.5.2).

A compact, frameless, always-on-top companion window to the floating
orb: opened by clicking the orb, dismissed by clicking the orb again,
pressing Escape, or dragging the orb. The panel is a *foundation only* —
a minimal placeholder layout demonstrating open/close; real Pause /
Resume / Stop / Mute / Settings controls belong to later tasks.

Window ownership (S4.5.2): the panel is constructed with its
:class:`~pc_agent.ui.orb_window.OrbWindow` as parent and shown with
``Qt.Tool`` — an *owned tool window*. On Windows that yields a single
PC Agent taskbar entry and no separate Alt+Tab application for the
panel (``WS_EX_TOOLWINDOW`` + owner), while the panel stays above its
orb and closes with it. Placement, toggle/Escape/drag dismissal and
single-instance reuse are unchanged from S4.5.1.

Separation of concerns:

- Rendering and interaction state live here, never in
  :class:`~pc_agent.ui.orb_window.OrbWindow` beyond a lazily created
  reference (the orb *opens* the panel; this module owns its widget).
- Placement is a pure function (:func:`place_panel`): below the anchor
  with a small gap, flipping above when the work area is short,
  clamped into the screen work area — never obscuring the anchor.
- Like the orb, this module creates no ``QApplication`` and no event
  loop; it is only ever imported inside the primary process (the orb
  imports it lazily on first click, so secondary processes stay
  GUI-free).
"""

from __future__ import annotations

import structlog
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from pc_agent.ui.orb_window import _screen_at
from pc_agent.ui.positioning import ScreenMetrics, screens_from_qgui

__all__ = ["PANEL_GAP", "PANEL_SIZE", "OrbPanel", "place_panel"]

logger = structlog.get_logger(__name__)

#: Compact placeholder footprint (logical pixels) — a panel, not a
#: dashboard (S4.5.1 scope).
PANEL_SIZE = (200, 112)

#: Gap between the orb edge and the panel edge (logical pixels).
PANEL_GAP = 8


def place_panel(
    panel_w: int, panel_h: int, anchor: QRect, screens: list[ScreenMetrics]
) -> tuple[int, int]:
    """Return the top-left corner for a panel anchored at *anchor*.

    Pure placement rule (no Qt application required):

    - the screen is the one containing the anchor's center (falling
      back to the first screen, matching the drag-target rule);
    - the panel sits below the anchor with ``PANEL_GAP`` spacing and
      flips above when the work area has no room below;
    - the result is clamped into that screen's work area, so panels
      near the right/bottom/left/top edges shift inward instead of
      overflowing (signed/negative coordinates included).
    """
    center = anchor.center()
    target = _screen_at(center.x(), center.y(), screens) or (screens[0] if screens else None)
    if target is None:
        # No live topology at all (defensive; production always passes
        # the snapshot from screens_from_qgui()).
        return (anchor.left(), anchor.bottom() + PANEL_GAP)
    below = anchor.bottom() + PANEL_GAP
    above = anchor.top() - PANEL_GAP - panel_h
    y = below if below + panel_h <= target.bottom else above
    # Horizontally centred on the anchor (the panel never covers it).
    x = anchor.left() + (anchor.width() - panel_w) // 2
    # Final work-area clamp (also handles panels larger than the space).
    x = max(target.x, min(x, target.right - panel_w))
    y = max(target.y, min(y, target.bottom - panel_h))
    return (x, y)


class OrbPanel(QWidget):
    """Compact frameless contextual panel with a placeholder layout.

    Visually consistent with the orb: translucent background, indigo
    fill, thin white border, rounded corners. ``Escape`` closes it;
    the owner (the orb) toggles it and closes it on drag or shutdown.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        # Passing the orb window as parent makes this an *owned* window
        # (S4.5.2): the owner relationship plus the Tool flag below are
        # what Windows needs to fold the panel into the orb's single
        # taskbar entry and keep it out of Alt+Tab.
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(*PANEL_SIZE)
        # Focusable so the window receives key events (Escape) after
        # the orb shows and activates it.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        title = QLabel("Contextual panel")
        title.setStyleSheet("color: #FFFFFF; font-weight: bold; background: transparent;")
        hint = QLabel("Placeholder — controls arrive in a later task.")
        hint.setStyleSheet("color: #E0E7FF; background: transparent;")
        hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addStretch(1)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the rounded indigo panel body (orb-consistent palette)."""
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = self.rect()
            painter.setPen(QPen(QColor(255, 255, 255, 70), 1.5))
            painter.setBrush(QColor("#4F46E5"))
            painter.drawRoundedRect(
                rect.x() + 1,
                rect.y() + 1,
                rect.width() - 2,
                rect.height() - 2,
                12.0,
                12.0,
            )

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape dismisses the panel (S4.5.1 interaction contract)."""
        if event.key() == Qt.Key.Key_Escape:
            self.hide_with_reason("escape")
            event.accept()
            return
        super().keyPressEvent(event)

    def open_relative_to(self, anchor: QRect) -> None:
        """Show the panel positioned next to *anchor* (the orb)."""
        screens = screens_from_qgui()
        x, y = place_panel(self.width(), self.height(), anchor, screens)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        logger.info("orb_panel_shown", x=x, y=y)

    def hide_with_reason(self, reason: str) -> None:
        """Hide the panel (idempotent) with a structured log event."""
        if not self.isVisible():
            return
        self.hide()
        logger.info("orb_panel_hidden", reason=reason)
