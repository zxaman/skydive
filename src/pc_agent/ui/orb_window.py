"""Floating orb window foundation (Phase 2, S4.1).

A reusable, frameless, translucent, always-on-top 64x64 logical-pixel
Qt window hosting a static circular placeholder orb. Pure presentation:

- no dragging or mouse interaction,
- no position restore/save (S3 positioning stays unwired),
- no tray, hotkeys, popover or lifecycle behavior,
- no QApplication and no event loop of its own.

The component is independently constructible in any process that already
owns a QApplication. The S2/S3 invariant stands: tests never create an
application in the shared pytest process — the window is exercised in an
offscreen subprocess instead.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPaintEvent, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

__all__ = ["ORB_WINDOW_SIZE", "OrbWindow"]

#: Single source of truth for the window footprint (logical pixels).
ORB_WINDOW_SIZE = 64

#: Transparent margin between the window edge and the circle, so the
#: surrounding window area stays visibly transparent on all sides.
_ORB_INSET = 4


class OrbWindow(QWidget):
    """Frameless, translucent, always-on-top orb window (S4.1).

    Static placeholder rendering only: a centered circular gradient
    sphere that establishes the visual foundation for the future
    listening / thinking / execution states (later S4 tasks).
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(ORB_WINDOW_SIZE, ORB_WINDOW_SIZE)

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
