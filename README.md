# PC Agent

**A floating, autonomous AI computer operator for Windows.**

> *"Talk to your computer naturally. Let AI operate it for you."*

PC Agent is a lightweight, Python-first tool whose primary interface is a small,
Siri-like **floating orb** that stays on top of the Windows desktop. The user gives
natural-language instructions (English, Hindi, Hinglish — text or voice) and the AI
engine controls the actual computer: mouse, keyboard, windows, browser, files.

> **Repository:** `zxaman/skydive` · **Current stage:** Phase 2 — Floating AI Orb · **Methodology:** Agile

---

## Project status

See [PROJECT_STATUS.md](PROJECT_STATUS.md) for the full phase/milestone tracker.

| | |
|---|---|
| **Phase** | 2 of 10 — Floating AI Orb (Sprint 2.1 in progress; S0, S1, S2, S3, S4.1–S4.4 and S4.5.1 + S4.5.2 merged; S4.5.3 merged (PR #14, merge `00de095`), Windows verification pending) |
| **Milestone** | 1 of 5 — Foundation |
| **Next** | Windows 11 verification of S4.5.3 (contextual panel UI foundation + signal-shutdown defect fix, merged via PR #14) |

**Phase 1 delivered:** project structure, dependency management (`pyproject.toml`),
configuration management, structured logging, centralized error handling, testing
infrastructure, documentation and architectural decision records.

**Phase 2 (Sprint 2.1) delivered so far:** PySide6-Essentials dependency with Qt
import smoke tests (S0), `pc-agent --orb` entry-point routing (S1, ADR-004), the
single-instance election + application lifecycle for `--orb` (S2, ADR-006):
first instance becomes the primary (Qt event loop, `QLocalServer` endpoint), a
second instance delivers `show_orb` and exits without starting a GUI, OS-signal
shutdown with clean teardown, and the orb position persistence + screen-boundary
foundation (S3, ADR-007): versioned `orb_state.json` state file, logical-pixel
coordinates, multi-monitor/DPI-safe clamped restore logic, and the floating orb
window foundation (S4.1): a reusable frameless, translucent, always-on-top
64×64 logical-pixel window with a static circular placeholder orb, the
position restoration adapter (S4.2): `restore_orb_position()` loads saved
state (or the S3 default), resolves against the live screen topology using
the window's actual dimensions, and moves the existing window, and dragging
with position persistence (S4.3): left-button dragging inside the painted
circle with cursor-offset preservation, live screen-clamped movement, and
`orb_state.json` saved only after a meaningful drag release (fail-soft —
persistence errors are logged, never crash the UI), and the orb lifecycle
integration (S4.4): the primary `pc-agent --orb` creates exactly one orb
window, restores its saved position before the first display, shows it at
startup, raises the same window on every `show_orb` IPC request, and
closes it during shutdown — secondary processes stay GUI-free, and
click detection with the contextual panel (S4.5.1): a left click on
the orb (no drag movement) toggles a compact frameless panel anchored
beside the orb — Escape or the panel's close control dismisses it, a
drag closes it and keeps the S4.3 persistence guarantees, and one
panel instance is reused for the window's lifetime — as an owned Qt
tool window of the orb (S4.5.2), so Windows shows a single PC Agent
taskbar entry and no separate Alt+Tab application for the panel. The
panel UI foundation (S4.5.3) structures that panel into a dark,
compact control centre: header (PC Agent identity, idle status,
close), Current Activity (truthful "No task running" idle state with
a reserved progress area), Main Controls (Pause / Resume / Microphone
/ Stop — visible but disabled, the microphone explicitly unavailable)
and a Preferences entry point (Settings — disabled); no control has a
handler and nothing pretends to operate.

**Explicitly not yet implemented (by design):** AI agent, LLM providers, mouse/keyboard
automation, tray, voice, functioning in-panel controls (Pause/Resume/Stop/Mute/Settings
are shown as disabled placeholders — the execution and voice systems do not exist yet).

## Architecture (summary)

Python-first, modular, single-process:

```
┌─────────────────────────────────────────────────────────┐
│  pc_agent (Python 3.11+)                                │
│                                                         │
│  ui/ (Phase 2)      core/ (Phase 4)     providers/ (3)  │
│  ├─ orb             ├─ planner          ├─ ollama       │
│  ├─ tray            ├─ executor         └─ cloud        │
│  └─ controls        └─ orchestrator                     │
│                                                         │
│  automation/ (5)     voice/ (8)         security/ (4/10)│
│  verification/ (6/9) storage/ (9)      config/ logging/ │
└─────────────────────────────────────────────────────────┘
```

- **No Electron, no Angular, no mandatory HTTP server.**
- Phases in parentheses indicate when each package is implemented.
- Detailed decisions: [docs/adr/](docs/adr/).

## Requirements

- Python **3.11+**
- Windows 10/11 for the target product (development/tests also run on Linux/macOS
  for non-automation modules)
- **Phase 2 UI (Sprint 2.1):** [PySide6-Essentials](https://pypi.org/project/PySide6-Essentials/)
  6.x — provides Qt Core/Gui/Widgets/Network for the floating orb, system tray and
  single-instance IPC. Full `PySide6` is deliberately not used (see ADR-003 addendum).

## Quick start

### Windows — one-click setup

Double-click **`setup.bat`** in the project folder (or run it from a terminal):

```bat
setup.bat          :: standard install: runtime dependencies from pyproject.toml
setup.bat --dev    :: development install: + pytest, pytest-cov, ruff, mypy
```

What it does:

1. Checks for **Python 3.11+** (clear instructions if missing — it never
   installs Python itself)
2. Creates `.venv` if needed, or **reuses** an existing one (safe to re-run)
3. Activates the environment, upgrades pip
4. Installs the project with `pip install -e .` — `pyproject.toml` is the
   single source of truth for dependency versions, including dependencies
   added by later phases (just re-run `setup.bat` after pulling)
5. Verifies the install and keeps the window open so you can see the result

No administrator privileges are required, and no user-specific paths are
hardcoded. Then:

```bat
.venv\Scripts\pc-agent --version
.venv\Scripts\pc-agent
.venv\Scripts\pc-agent --orb     :: Phase 2 S4.4: single-instance primary launches the orb window, restores its saved position, shows it at startup
.venv\Scripts\pytest          :: available with --dev
```

#### Verify the installation (Phase 1 check)

After setup completes, run the verification script:

```bat
verify_windows.bat
```

It performs four checks — `.venv` exists, `.venv\Scripts\pc-agent.exe`
exists, `pc-agent --version`, and the normal readiness run — displays the
**exit code of both commands**, and prints a final **VERIFICATION PASS**
or **VERIFICATION FAIL** summary. It never modifies application files and
is safe to re-run. Exit code: `0` = all checks passed, `1` = failure.

### Linux / macOS — manual setup

```bash
git clone https://github.com/zxaman/skydive.git
cd skydive

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -e ".[dev]"

pc-agent --version                 # print version
pc-agent                           # initialize config + logging, report readiness
pc-agent --orb                     # Phase 2 S4.4: single-instance primary launches the orb window, restores its saved position, shows it at startup
python -m pc_agent                 # equivalent module form
```

## Development commands

| Command | Purpose |
|---|---|
| `ruff check .` | Lint |
| `mypy src` | Type check |
| `pytest` | Run unit tests (Qt tests run headless via `QT_QPA_PLATFORM=offscreen`, set in `tests/conftest.py`) |
| `pytest --cov=pc_agent` | Tests with coverage |
| `pc-agent` | Run the application entry point |
| `pc-agent --orb` | Orb entry point (Phase 2 S2 — single-instance primary/secondary lifecycle; window in S4) |

## Configuration

Precedence (highest first):

1. Explicit code-level overrides
2. **Environment variables** — prefix `PC_AGENT_`, nested with `__`
   (e.g. `PC_AGENT_LOGGING__LEVEL=DEBUG`; see [.env.example](.env.example))
3. **JSON config file** — `<config dir>/PCAgent/config.json`
4. Built-in defaults

Platform config directories:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\PCAgent\` |
| Linux | `$XDG_CONFIG_HOME/PCAgent/` (default `~/.config/PCAgent/`) |
| macOS | `~/Library/Application Support/PCAgent/` |

Invalid values raise a readable `ConfigError` at startup; a corrupt file falls back
to defaults with a warning. Saves are atomic (temp file + rename).

Example `config.json`:

```json
{
  "environment": "production",
  "logging": {
    "level": "INFO",
    "console": false,
    "json_format": true,
    "max_bytes": 10485760,
    "backup_count": 5
  }
}
```

## Logging

- Structured **JSON-lines** via [structlog](https://structlog.readthedocs.io/) over
  stdlib logging.
- Rotating file: `<config dir>/PCAgent/logs/pc-agent.log`
  (default 10 MB × 5 backups), optional console mirror.
- Events carry machine-readable fields (`event`, `level`, `timestamp`, plus
  context such as `task_id` once tasks exist).
- Uncaught exceptions (main thread **and** worker threads) are captured by global
  hooks — nothing dies silently.

## Repository layout

```
skydive/
├── src/pc_agent/          # Application package (src layout)
│   ├── __main__.py        # Entry point: config + logging + error hooks
│   ├── config/            # pydantic-settings configuration (Phase 1 ✅)
│   ├── logging_setup.py   # structlog setup (Phase 1 ✅)
│   ├── errors.py          # Error hierarchy + global excepthooks (Phase 1 ✅)
│   ├── ui/                # Floating orb, tray (Phase 2)
│   ├── providers/         # LLM adapters (Phase 3)
│   ├── core/              # Planner, executor, orchestrator (Phase 4)
│   ├── automation/        # Mouse/keyboard/UIA (Phase 5)
│   ├── verification/      # Visual verification (Phase 6)
│   ├── voice/             # Push-to-Talk input and local STT (proposed M5b; no TTS)
│   ├── security/          # Permissions, audit (Phase 4/10)
│   └── storage/           # SQLite persistence (Phase 9)
├── tests/unit/            # pytest suite (33 tests, Phase 1)
├── docs/adr/              # Architecture decision records
├── pyproject.toml         # Dependencies, tool config
├── PROJECT_STATUS.md      # Phase/milestone tracker
└── .env.example           # Environment variable documentation
```

## Roadmap (10 phases · 5 milestones)

| Milestone | Phases | Outcome |
|---|---|---|
| 1 — Foundation | 1–2 | Runs as a lightweight floating desktop companion |
| 2 — AI intelligence | 3–4 | Understands instructions, produces executable plans |
| 3 — Actual computer control | 5–6 | Genuinely operates Windows applications |
| 4 — Productivity & voice | 7–8 | Delegates practical tasks through natural conversation |
| 5 — Autonomy & release | 9–10 | Distributable Windows AI operator |

**Proposed, not approved:** a voice input milestone, **M5b — Push-to-Talk**, between M5 and M6. Written responses only; no TTS, no continuous listening. See [docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md](docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md). Phase 8 scope is under review (OD-22).

## License

TBD by repository owner.
