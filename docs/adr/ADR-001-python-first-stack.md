# ADR-001: Python-first stack (PySide6, no Electron/Angular/FastAPI)

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 1

## Context

Earlier proposals specified Electron + Angular + Python FastAPI. The product
concept changed to a lightweight **floating orb** as the only primary interface,
with the Python agent engine doing the real work. We must pick one stack.

## Decision

Build PC Agent as a **single-process, Python-first application**:

| Concern | Choice |
|---|---|
| Language | Python 3.11+ |
| Floating orb UI | **PySide6** (Qt 6) |
| LLM providers | Pluggable adapters (Ollama local, Nemotron-compatible, cloud) |
| Local storage | SQLite |
| Validation | Pydantic / pydantic-settings |
| Packaging | PyInstaller (onedir) |

**Rejected:** Electron, Angular, mandatory FastAPI server, conventional dashboard.

## Consequences

**Positive**
- The ML/automation stack (faster-whisper, pywinauto, Playwright, PyAutoGUI) is
  Python-native — no cross-language IPC, no schema drift, one runtime to package.
- PySide6 is **LGPL** — safe for redistribution (unlike PyQt's GPL/commercial).
- Qt 6 provides frameless + translucent + always-on-top + `Qt.Tool` (no taskbar)
  windows, per-monitor DPI, and `QSystemTrayIcon` out of the box.
- Far smaller installer and memory footprint than Electron.

**Negative / accepted trade-offs**
- Qt process ≈ 60–100 MB RSS — acceptable for a background-first companion.
- Python GIL means CPU-heavy work (ASR) needs worker threads/processes and
  lazy model loading on 8 GB machines.
- Global hotkeys are not a Qt feature — require Win32 `RegisterHotKey` (Phase 2).

**Revisit if:** measured resource footprint becomes a problem, or the orb UI
outgrows Qt's strengths (not expected).
