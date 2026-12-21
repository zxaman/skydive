"""Orb position persistence and screen-boundary resolution (Phase 2, S3).

Foundation for the future floating orb (S4): a versioned, platform-independent
representation of the orb's window position, persisted as a small JSON state
file next to ``config.json``, plus a pure resolver that repairs any saved
point against the live screen topology (boundaries, resolution changes,
multi-monitor layouts, DPI-logical coordinates).

This module never creates windows and never touches the application
lifecycle: S4 wires ``load_state`` → ``resolve_position`` → ``window.move``
into the primary run path and saves on drag-end (ADR-007).
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict, ValidationError

from pc_agent.config.settings import app_config_dir

logger = structlog.get_logger(__name__)

__all__ = [
    "DEFAULT_MARGIN",
    "ORB_STATE_FILE_NAME",
    "OrbState",
    "ResolvedPosition",
    "ScreenMetrics",
    "default_position",
    "load_state",
    "resolve_position",
    "save_state",
    "screens_from_qgui",
    "state_file_path",
]

ORB_STATE_FILE_NAME = "orb_state.json"
DEFAULT_MARGIN = 24


class OrbState(BaseModel):
    """Saved orb position in signed logical (device-independent) pixels.

    ``screen`` is the ``QScreen.name()`` the position was saved against.
    The orb's footprint is deliberately not persisted — S4 passes its size
    to :func:`resolve_position`, so a future size change can never
    invalidate saved coordinates (ADR-007).

    Strict schema (approved review finding): exact types only — no
    string/float coercion, no bools as coordinates — and no unknown
    fields, so malformed state is rejected and fails soft through
    :func:`load_state`.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    version: Literal[1] = 1
    x: int
    y: int
    screen: str = ""


@dataclass(frozen=True)
class ScreenMetrics:
    """Qt-free description of one screen's work area in logical pixels.

    Work area = ``QScreen.availableGeometry()`` (excludes taskbar/dock);
    coordinates are signed and may be negative for monitors left of or
    above the primary.
    """

    name: str
    x: int
    y: int
    width: int
    height: int
    is_primary: bool = False

    @property
    def right(self) -> int:
        """Exclusive right edge (``x + width``)."""
        return self.x + self.width

    @property
    def bottom(self) -> int:
        """Exclusive bottom edge (``y + height``)."""
        return self.y + self.height


@dataclass(frozen=True)
class ResolvedPosition:
    """Result of :func:`resolve_position`: a point guaranteed fully visible
    inside ``screen``'s work area.

    ``clamped`` is True only when repair changed the saved *coordinates*;
    a screen-name fallback that keeps the coordinates reports the new
    screen name with ``clamped=False``.
    """

    x: int
    y: int
    screen: str
    clamped: bool


def state_file_path() -> Path:
    """Default location: ``<app_config_dir>/orb_state.json`` (ADR-007)."""
    return app_config_dir() / ORB_STATE_FILE_NAME


def load_state(path: Path | None = None) -> OrbState | None:
    """Read the saved orb position. Never raises.

    Missing, unreadable, corrupt or unsupported-version files return
    ``None`` (fail-soft, mirroring the config file source) with a
    machine-readable log event.
    """
    target = path if path is not None else state_file_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as exc:
        # A ValueError, NOT an OSError — must be caught explicitly or it
        # escapes the never-raises contract (review finding 1).
        logger.warning(
            "orb_state_corrupt", path=str(target), reason="invalid_utf8", error=str(exc)
        )
        return None
    except OSError as exc:
        logger.warning("orb_state_unreadable", path=str(target), error=str(exc))
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning(
            "orb_state_corrupt", path=str(target), reason="invalid_json", error=str(exc)
        )
        return None
    if not isinstance(payload, dict):
        logger.warning("orb_state_corrupt", path=str(target), reason="not_an_object")
        return None
    version = payload.get("version")
    if version is None:
        logger.warning("orb_state_corrupt", path=str(target), reason="missing_version")
        return None
    # Exact-int check: Literal[1] matches True/1.0 by equality, so the
    # gate must reject non-int versions before model validation.
    if type(version) is not int or version != 1:
        logger.warning("orb_state_unsupported_version", path=str(target), version=version)
        return None
    try:
        return OrbState.model_validate(payload)
    except ValidationError as exc:
        logger.warning(
            "orb_state_corrupt", path=str(target), reason="schema_validation", error=str(exc)
        )
        return None


def save_state(state: OrbState, path: Path | None = None) -> Path:
    """Persist the position atomically (temp file + fsync + rename),
    mirroring ``AppConfig.save``. Creates parent directories.

    Returns:
        The path written to.
    """
    target = path if path is not None else state_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = state.model_dump(mode="json")
    fd, tmp_name = tempfile.mkstemp(prefix=".orb-state-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return target


def default_position(
    screens: Sequence[ScreenMetrics],
    orb_size: tuple[int, int],
    margin: int = DEFAULT_MARGIN,
) -> ResolvedPosition:
    """Deterministic fallback: bottom-right corner of the primary screen's
    work area, ``margin`` logical px inset (ADR-007).

    Uses the first screen when none is flagged primary; with an empty
    screen list returns the origin (defensive — :func:`resolve_position`
    only calls this with the live list). Footprints larger than the
    screen pin to its origin instead of overflowing.
    """
    screen = _primary_screen(screens)
    if screen is None:
        return ResolvedPosition(x=0, y=0, screen="", clamped=False)
    width, height = orb_size
    x = max(screen.x, screen.right - width - margin)
    y = max(screen.y, screen.bottom - height - margin)
    return ResolvedPosition(x=x, y=y, screen=screen.name, clamped=False)


def resolve_position(
    saved: OrbState | None,
    screens: Sequence[ScreenMetrics],
    orb_size: tuple[int, int],
    margin: int = DEFAULT_MARGIN,
) -> ResolvedPosition:
    """Map a saved position onto the live screen topology. Total function.

    Repair order (ADR-007): no usable state or no screens → default;
    saved screen name missing (unplugged/renamed monitor) → primary
    screen; any saved point → clamped fully inside the target screen's
    work area. The screen *name* is trusted over the coordinates: a point
    that happens to sit on another monitor is pulled back to the screen
    the user saved it against.
    """
    if saved is None or not screens:
        return default_position(screens, orb_size, margin)
    target = _find_screen(screens, saved.screen)
    if target is None:
        # Non-empty list: falls back to the primary, else the first screen.
        target = next((s for s in screens if s.is_primary), screens[0])
    width, height = orb_size
    x = max(target.x, min(saved.x, target.right - width))
    y = max(target.y, min(saved.y, target.bottom - height))
    return ResolvedPosition(
        x=x, y=y, screen=target.name, clamped=(x, y) != (saved.x, saved.y)
    )


def screens_from_qgui() -> list[ScreenMetrics]:
    """Snapshot the live screens (work areas, logical px) for the resolver.

    Requires a running ``QGuiApplication`` — S4 calls this after the
    primary has created its ``QApplication``; raises ``RuntimeError``
    otherwise. The QtGui import is lazy so the rest of this module stays
    Qt-free and unit-testable without a display.
    """
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is None:
        raise RuntimeError("screens_from_qgui requires a running QGuiApplication")
    primary = QGuiApplication.primaryScreen()
    snapshots: list[ScreenMetrics] = []
    for screen in QGuiApplication.screens():
        area = screen.availableGeometry()
        snapshots.append(
            ScreenMetrics(
                name=screen.name(),
                x=area.x(),
                y=area.y(),
                width=area.width(),
                height=area.height(),
                is_primary=primary is not None and screen is primary,
            )
        )
    return snapshots


def _find_screen(screens: Sequence[ScreenMetrics], name: str) -> ScreenMetrics | None:
    """Look up a screen by ``QScreen.name()``; empty names never match."""
    if not name:
        return None
    for screen in screens:
        if screen.name == name:
            return screen
    return None


def _primary_screen(screens: Sequence[ScreenMetrics]) -> ScreenMetrics | None:
    """The screen flagged primary, else the first entry, else ``None``."""
    for screen in screens:
        if screen.is_primary:
            return screen
    return screens[0] if screens else None
