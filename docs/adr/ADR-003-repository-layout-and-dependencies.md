# ADR-003: Repository layout and dependency policy

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 1

## Context

The repository starts empty (`skydive`, single README). We need a structure that
scales to 10 phases without rework, and a dependency policy that keeps the
application installable on modest hardware (8 GB RAM dev machine).

## Decision

**Layout — monorepo with `src` layout:**

```
src/pc_agent/          # importable package (src layout prevents accidental
│                      #  imports of the working tree)
│  config/ logging_setup.py errors.py __main__.py   # Phase 1
│  ui/ core/ providers/ automation/ voice/
│  security/ storage/ verification/                 # future phases
tests/unit/            # pytest
docs/adr/              # architecture decision records
pyproject.toml         # single source for deps + tool config
```

- Future-phase packages exist as empty placeholder modules from day one so the
  structure is visible and imports are stable — each carries a docstring naming
  its phase.
- `src` layout + `pythonpath = ["src"]` in pytest config: tests never depend on
  an editable install, CI stays simple.

**Dependency policy**
- **Base runtime deps (3 only):** `pydantic`, `pydantic-settings`, `structlog`.
  Heavy/phase-specific libraries (PySide6, faster-whisper, playwright,
  pywinauto, PyAutoGUI, onnxruntime…) are added **in the phase that needs them**,
  ideally as optional extras (`[voice]`, `[automation]`, …).
- Dev deps: `pytest`, `pytest-cov`, `ruff`, `mypy` — enforced as quality gates.
- Version ranges pinned with upper bounds (`>=X,<Y`) to avoid surprise majors.

## Consequences

- `pip install -e ".[dev]"` stays fast and light during Phases 1–2.
- Package renames/moves later would be costly — module paths are now contractual.
- PyInstaller (Phase 10) consumes the same `pyproject.toml` metadata.

---

## Addendum — Phase 2 dependencies (Sprint 2.1, task S0, 2026-12-19)

Amends the "Dependency policy" above. Approved in the Phase 2 Technical
Plan (Revision 2, decision 1).

| Group | Package | Why it is required |
|---|---|---|
| runtime | `PySide6-Essentials>=6.7,<7` | The floating orb, popups, tray and menus (QtWidgets/QtGui), threads and timers (QtCore), and the `QLocalServer`/`QLocalSocket` single-instance IPC (QtNetwork). **Verified** against the 6.12.1 wheel: all four modules ship in Essentials. The full `PySide6` metapackage is rejected — it adds WebEngine/Multimedia/3D/etc. (hundreds of MB) that Phase 2 does not use. |
| dev | `pytest-qt>=4.4,<5` | Qt event-loop integration for pytest (`qtbot` fixture, QApplication lifecycle) — required for UI behavior tests; runs headless via the `offscreen` platform plugin. |

**Consequences**

- Base runtime deps are now **4**: `pydantic`, `pydantic-settings`,
  `structlog`, `PySide6-Essentials`.
- Guard test: `tests/unit/test_qt_smoke.py` asserts QtCore/QtGui/QtWidgets/
  QtNetwork import and that `PySide6.QtWebEngineWidgets` is **absent**
  (Essentials-only policy). A future phase needing an Addons module must
  update this policy test consciously.
- If a later phase needs another Qt module set (e.g. QtMultimedia), add
  `PySide6-Addons` in that phase only.
