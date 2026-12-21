"""Orb position restoration adapter (Phase 2, S4.2).

Bridges the S3 positioning library (:mod:`pc_agent.ui.positioning`) to an
already-created :class:`~pc_agent.ui.orb_window.OrbWindow`: load the saved
state (fail-soft), snapshot the live screen topology, resolve with the
window's **actual** dimensions, and move the window — returning the
:class:`~pc_agent.ui.positioning.ResolvedPosition` for inspection.

Reusable and independently testable. Creates no ``QApplication`` /
``QGuiApplication`` and no event loop, never shows or hides the window,
and holds no global state. S4.3 owns dragging and persistence-on-movement;
S4.4 owns application lifecycle integration (the ADR-007 restore call
site) — neither is wired here.
"""

from __future__ import annotations

from pathlib import Path

from pc_agent.ui.orb_window import OrbWindow
from pc_agent.ui.positioning import (
    ResolvedPosition,
    load_state,
    resolve_position,
    screens_from_qgui,
)

__all__ = ["restore_orb_position"]


def restore_orb_position(
    window: OrbWindow, state_path: Path | None = None
) -> ResolvedPosition:
    """Move *window* to its restored position and return the resolution.

    ``state_path`` optionally points at an isolated state file (tests);
    by default the regular ``<app_config_dir>/orb_state.json`` is used.

    Behavior is entirely S3's: missing/corrupt/unsupported state ->
    default position (primary work-area bottom-right, 24-logical-px
    margin); saved screen gone -> primary fallback; out-of-work-area
    points clamped fully inside the target screen. Visibility is never
    changed.
    """
    saved = load_state(state_path)
    screens = screens_from_qgui()
    resolved = resolve_position(saved, screens, (window.width(), window.height()))
    window.move(resolved.x, resolved.y)
    return resolved
