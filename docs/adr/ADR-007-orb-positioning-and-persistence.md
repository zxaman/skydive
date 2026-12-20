# ADR-007: Orb position representation, persistence and screen resolution

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 2 — Floating AI Orb · Sprint 2.1 · task S3
- **Extends:** ADR-002 (configuration & logging — reuses `app_config_dir()`,
  the atomic temp-file+rename write and the fail-soft file philosophy),
  ADR-006 (single-instance lifecycle — defines the `orb_app_started` point
  where S4 will wire the restore call)
- **Note on numbering:** ADR-006's header references ADR-005 (S1 spike:
  `run_orb` contract) although no ADR-005 file exists in the tree. The
  number is therefore treated as **taken**; this ADR is numbered 007 and
  005 is never backfilled (backfilling would misdate a decision we cannot
  reconstruct).

## Context

S3 is the positioning and persistence foundation for the floating orb
(S4). The orb must reappear where the user left it across restarts, and
it must never come back off-screen — after a resolution change, a DPI
change, or unplugging a monitor. The task card forbids shipping a
window, dragging, or any lifecycle change in S3, so everything must be
delivered as a library that S4 consumes.

Repository constraints that shape the design:

- `config/settings.py` holds **user configuration** (`AppConfig`):
  precedence kwargs > `PC_AGENT_*` env > `config.json` > defaults,
  `extra="forbid"`. A saved window position is **machine state**, not
  configuration — env vars must not be able to pin it, and drag-end
  writes must not rewrite the user's config document.
- `storage/` is explicitly reserved for Phase 9 SQLite (settings, task
  history); a 4-integer record does not warrant it.
- No code anywhere in `src/` yet touches Qt geometry (`QScreen`,
  `QRect`, `move()`), so there is no competing convention to follow.
- S2 established the invariant that the pytest process must never
  create a `QCoreApplication`/`QGuiApplication` (tests branch on
  `QCoreApplication.instance() is None`); Qt objects in tests must live
  in subprocesses (the `tests/integration/` pattern).

## Decisions

1. **Versioned JSON state file, separate from config.**
   `<app_config_dir>/orb_state.json` holds exactly
   `{"version": 1, "x": <int>, "y": <int>, "screen": <str>}`. Location
   reuses `app_config_dir()`; the writer mirrors `AppConfig.save()`
   (mkstemp → fsync → `os.replace`, parent dirs created); the reader is
   fail-soft like `JsonConfigFileSource`: missing/unreadable/corrupt →
   `None` + machine-readable event (`orb_state_unreadable`,
   `orb_state_corrupt`, `orb_state_unsupported_version`), never an
   exception. Unsupported or missing `version` is treated as "no state".
2. **Signed logical (device-independent) pixels only.** Qt6 speaks one
   logical coordinate space across mixed-DPI monitors (per-monitor-v2 is
   Qt's Windows default); `QScreen.availableGeometry()` and
   `QWidget.move()` share it. Device pixels and `devicePixelRatio` are
   never persisted — if a future phase needs native pixels it converts
   at the use site.
3. **Screen identity = `QScreen.name()` string, with primary fallback.**
   The saved name selects the target monitor; when it no longer matches
   (unplugged/renamed), resolution falls back to the primary screen.
   Screen *index* and stored geometry are rejected as identities
   (unstable across reboots / changes by definition).
4. **Pure resolver over a Qt-free `ScreenMetrics` snapshot.**
   `resolve_position(saved, screens, orb_size)` is a total function:
   no state or no screens → default; name miss → primary; then clamp
   `[x, y, x+w, y+h]` fully inside the target screen's **work area**
   (`availableGeometry()`, excluding taskbar/dock; oversized footprints
   pin to the screen origin). The screen name is trusted over the
   coordinates: a point sitting on a different monitor is pulled back to
   the screen the user saved against. `clamped` reports only coordinate
   changes (a name fallback with unchanged coordinates reports the new
   `screen` with `clamped=False`).
5. **Default = primary work-area bottom-right, 24 logical px margin.**
   Deterministic, fully visible, non-obstructive; used only when there
   is no usable saved state or no screens at all.
6. **Footprint is a parameter, not state.** `orb_size` is passed into
   resolve/default by S4, so a future orb-size change can never
   invalidate saved coordinates.
7. **Zero-touch integration.** S3 ships `ui/positioning.py`, tests and
   this ADR only; `application.py`, `single_instance.py` and
   `settings.py` remain byte-identical. S4 wires the restore after
   `orb_app_started` (screens are only enumerable once `QApplication`
   exists): `load_state()` → `resolve_position()` → `window.move()`,
   and `save_state()` on drag-end. The single-instance election
   guarantees one writer, so no file locking is needed.
8. **Qt adapter runs in a subprocess.** `screens_from_qgui()` lazily
   imports QtGui and raises `RuntimeError` without a running
   `QGuiApplication`; it is verified in an offscreen child interpreter,
   keeping the S2 no-app-in-pytest-process invariant intact.

## Consequences

- Position restore, boundary repair and persistence are fully testable
  without a window or a display: the resolver is pure (`ScreenMetrics`
  fakes cover multi-monitor, negative-coordinate, shrunk-resolution and
  oversized-footprint cases) and persistence rides the existing
  isolated-config test fixtures.
- The state file is written but never read by anything until S4 lands;
  an S3-only install creates it only in tests. Logs gain three new
  machine-readable events, consistent with Phase-1 logging style.
- Logical-pixel storage means a saved position stays correct across DPI
  changes only in combination with decision 4's live-topology repair —
  by design, no stored value can go stale without being clamped.
- Name-based screen identity depends on the OS keeping `QScreen.name()`
  stable; when it does not, the primary-screen fallback (decision 3)
  degrades gracefully rather than losing the position.
- Small deliberate duplication: the ~10-line atomic writer mirrors
  `AppConfig.save()` instead of refactoring `settings.py`, keeping
  Phase-1 code byte-identical (a shared helper can be extracted later
  if a third writer appears).

## Rejected alternatives

- **Section inside `AppConfig`/`config.json`:** config is
  precedence-layered (`PC_AGENT_ORB__X` would freeze the position) and
  `extra="forbid"` couples machine state to a user-editable document;
  drag-end saves would rewrite the whole config.
- **SQLite via `storage/`:** explicitly reserved for Phase 9; adds
  startup I/O and a schema for four integers.
- **Normalized coordinates (fraction of screen):** ambiguous across
  multi-monitor layouts (fraction of *which* screen?) and no more
  DPI-safe than logical pixels.
- **Persisting screen index or full geometry + DPR:** index reorders
  across reboots; geometry and DPR are exactly the values that change
  between sessions — storing them would persist the staleness.
- **Persisting the orb footprint:** S4 product constant, not user
  state; would invalidate saved coordinates on a size change.
- **Clamping to full `geometry()`:** would let the orb rest under the
  taskbar/dock; the work area is the visible region.
