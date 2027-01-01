"""Contextual panel UI foundation (Phase 2 — S4.5.3; ownership S4.5.2).

A compact, dark, frameless, always-on-top companion window to the
floating orb: opened by clicking the orb, dismissed by clicking the orb
again, pressing Escape, the panel's close control, or dragging the orb.

The panel is the first complete visual foundation of the contextual
control centre (S4.5.3): a header (PC Agent identity indicator,
operational status, compact close control), a *Current Activity*
section with a truthful idle state and a reserved progress area, a
*Main Controls* section (Pause / Resume / Microphone / Stop), and a
*Preferences* section (Settings entry point). The agent execution and
voice systems do not exist yet, so every control is presented as
**disabled** and the microphone explicitly as **unavailable** — no
control has a click handler and nothing pretends to operate. The status
is a static "Idle": with no task runtime in the build, idle is the only
truthful operational state. Real controls belong to later tasks.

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
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from pc_agent.ui.activity_state import ActivityStatus, idle
from pc_agent.ui.orb_window import _screen_at
from pc_agent.ui.positioning import ScreenMetrics, screens_from_qgui

__all__ = ["PANEL_GAP", "PANEL_MIN_SIZE", "PANEL_SIZE", "OrbPanel", "place_panel"]

logger = structlog.get_logger(__name__)

#: Compact control-centre footprint (logical pixels). Sized for the
#: S4.5.3 sections at readable Windows scaling without covering a
#: large portion of the desktop — a panel, not a dashboard.
PANEL_SIZE = (320, 400)
#: Smallest size the user can resize the panel to. Every control stays readable at this size.
PANEL_MIN_SIZE = (300, 380)

#: Gap between the orb edge and the panel edge (logical pixels).
PANEL_GAP = 8

#: Dark, modern stylesheet: rounded surfaces, subtle borders, clear
#: hierarchy, indigo accents keeping the panel visually connected to
#: the orb. Scoped to this window only (children of OrbPanel).
_PANEL_STYLESHEET = """
QLabel { background: transparent; }
QLabel#panelTitle { color: #F9FAFB; font-size: 12px; font-weight: 600; }
QLabel#panelStatus { color: #9CA3AF; font-size: 11px; }
QLabel#sectionTitle { color: #9CA3AF; font-size: 11px; font-weight: 600; }
QLabel#sectionCaption { color: #6B7280; font-size: 10px; }
QLabel#activityText { color: #E5E7EB; font-size: 12px; }
QFrame#identityDot {
    background: #4F46E5;
    border: 1px solid rgba(255, 255, 255, 70);
    border-radius: 7px;
}
QPushButton {
    background: #1F2937;
    color: #E5E7EB;
    border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 7px;
    padding: 3px 8px;
    font-size: 12px;
}
QPushButton:disabled {
    background: #161E2B;
    color: #6B7280;
    border: 1px solid rgba(255, 255, 255, 12);
}
QPushButton#closeButton {
    background: transparent;
    color: #9CA3AF;
    border: none;
    border-radius: 9px;
    padding: 0;
    font-size: 14px;
}
QPushButton#closeButton:hover {
    background: rgba(239, 68, 68, 90);
    color: #FFFFFF;
}
QProgressBar#progressReserved {
    background: #1F2937;
    border: none;
    border-radius: 2px;
}
QProgressBar#progressReserved::chunk {
    background: #4F46E5;
    border-radius: 2px;
}
QProgressBar#progressReserved:disabled {
    background: #1F2937;
}
"""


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


def _section_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("sectionTitle")
    return label


def _fit_button(button: QPushButton) -> None:
    """Let a button grow with its column and keep a height floor for its text."""
    button.setMinimumHeight(26)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class OrbPanel(QWidget):
    """Compact frameless contextual control centre (S4.5.3 foundation).

    ``settings_requested`` fires when the user clicks Settings. The owner
    (the orb window) opens the Settings dialog; the panel itself stays passive.

    Dark, polished body drawn in ``paintEvent`` (rounded corners,
    subtle border) with an indigo identity accent connecting it to the
    orb. Sections: header (identity, status, close), Current Activity
    (idle text + reserved progress), Main Controls (disabled Pause /
    Resume / Microphone / Stop), Preferences (Settings opens the provider dialog).
    ``Escape`` and the close control dismiss it; the owner (the orb)
    toggles it and closes it on drag or shutdown.
    """

    settings_requested = Signal()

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
        # Resizable (MVP F): the layout grows with the window, never below the minimum.
        self.setMinimumSize(*PANEL_MIN_SIZE)
        self.resize(*PANEL_SIZE)
        self.setObjectName("orbPanel")
        self.setStyleSheet(_PANEL_STYLESHEET)
        # Focusable so the window receives key events (Escape) after
        # the orb shows and activates it.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # --- Header: identity indicator, name, status, close control --
        indicator = QFrame()
        indicator.setObjectName("identityDot")
        indicator.setFixedSize(14, 14)
        title = QLabel("PC Agent")
        title.setObjectName("panelTitle")
        # Operational status. No agent/voice runtime exists in this
        # build, so "Idle" is the only truthful state — never a
        # fabricated task/execution status (S4.5.3: no fake states).
        self._status = QLabel("Idle")
        self._status.setObjectName("panelStatus")
        # U+00D7 multiplication sign as the close glyph (escaped so the
        # source stays unambiguous-ASCII clean).
        close_button = QPushButton("\u00d7")
        close_button.setObjectName("closeButton")
        close_button.setFixedSize(18, 18)
        close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # Real behaviour only: closing the panel is implemented (the
        # S4.5.1 dismissal contract), so this handler is genuine.
        close_button.clicked.connect(lambda: self.hide_with_reason("close_button"))

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        header.addWidget(indicator)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self._status)
        header.addWidget(close_button)

        # --- Current activity: truthful idle + reserved progress ------
        activity_title = _section_title("Current Activity")
        self._activity = QLabel("No task running.")
        self._activity.setObjectName("activityText")
        self._activity.setWordWrap(True)
        # Reserved area for future progress information: an empty,
        # disabled bar (value 0) — it displays nothing now and cannot
        # fabricate progress (S4.5.3: no fake execution states).
        self._progress = QProgressBar()
        self._progress.setObjectName("progressReserved")
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(5)
        self._progress.setEnabled(False)

        # --- Main controls: present, visibly disabled, no handlers ----
        controls_title = _section_title("Main Controls")
        controls_caption = QLabel(
            "Pause, Resume and Stop need task execution, which is not built yet. "
            "Mic is unavailable in this build."
        )
        controls_caption.setObjectName("sectionCaption")
        controls_caption.setWordWrap(True)

        # Deliberately NO clicked connections: the execution and voice
        # systems do not exist, so these buttons must not pretend to
        # work and must not trigger fake state transitions.
        self._pause = QPushButton("Pause")
        self._pause.setObjectName("btnPause")
        self._resume = QPushButton("Resume")
        self._resume.setObjectName("btnResume")
        # Explicitly unavailable (voice is a different missing system
        # than execution) — the label carries the state honestly.
        self._microphone = QPushButton("Mic")
        self._microphone.setToolTip("Voice input is not available in this build")
        self._microphone.setObjectName("btnMicrophone")
        self._stop = QPushButton("Stop")
        self._stop.setObjectName("btnStop")
        for button in (self._pause, self._resume, self._microphone, self._stop):
            button.setEnabled(False)
            _fit_button(button)

        # Two equal columns that share the width; each button may grow but has a
        # height floor, so resizing never clips or overlaps a label.
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        grid.addWidget(self._pause, 0, 0)
        grid.addWidget(self._resume, 0, 1)
        grid.addWidget(self._microphone, 1, 0)
        grid.addWidget(self._stop, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        # --- Preferences: settings entry point, ready for a later task
        preferences_title = _section_title("Preferences")
        self._settings = QPushButton("Settings")
        self._settings.setObjectName("btnSettings")
        # MVP M2: Settings opens the provider dialog (owner handles the signal).
        self._settings.setEnabled(True)
        self._settings.clicked.connect(self.settings_requested)
        _fit_button(self._settings)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        layout.addLayout(header)
        layout.addWidget(activity_title)
        layout.addWidget(self._activity)
        layout.addWidget(self._progress)
        layout.addWidget(controls_title)
        layout.addWidget(controls_caption)
        layout.addLayout(grid)
        layout.addWidget(preferences_title)
        layout.addWidget(self._settings)
        layout.addStretch(1)

    def set_activity(self, status: ActivityStatus) -> None:
        """Show an activity state (MVP F). Verified provider is not a running task."""
        self._status.setText(status.label)
        self._activity.setText(status.detail)

    def reset_activity(self) -> None:
        self.set_activity(idle())

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the rounded dark panel body (orb-consistent accents)."""
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = self.rect()
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1.5))
            painter.setBrush(QColor("#111827"))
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
