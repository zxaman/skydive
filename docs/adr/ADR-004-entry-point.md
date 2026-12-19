# ADR-004: Entry point — `pc-agent` console script and `--orb` flag

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 2 — Floating AI Orb · Sprint 2.1 · task S1
- **Supersedes/extends:** ADR-001 (Python-first stack), ADR-003 (layout/deps)

## Context

Phase 1 established a single entry point: the `pc-agent` console script →
`pc_agent.__main__:main()`, which parses arguments, loads configuration,
initializes logging/error handling and reports readiness.

Phase 2 needs a second *mode* — the floating orb — launched both manually
(`pc-agent --orb`) and, in a later sprint, by autostart as
`[pc-agent.exe, --orb]` (frozen) or `[pythonw.exe, -m, pc_agent, --orb]`
(dev). This had to be added without changing any existing CLI behavior
(S1 acceptance criterion 1: `pc-agent --version` byte-identical) and
without prematurely implementing application lifecycle (S2) or the orb
window (S4), which the approved plan assigns to later tasks.

## Decision

1. **One entry point, one flag.** The console script stays
   `pc-agent = "pc_agent.__main__:main"` (ADR-003). The orb is selected by
   a new boolean flag `--orb` — no second console script, no subcommand.
2. **Dispatch order in `main()`:** harden stdio → parse args
   (`--version`/`--help` handled byte-identically by argparse) → early
   `setup_logging()` + excepthooks → `AppConfig.load()` (invalid config →
   exit 2, **shared by both modes**) → log `pc_agent_started` →
   **if `--orb`: `return run_orb()`** → otherwise print the Phase 1
   readiness line and return 0.
3. **`run_orb() -> int` lives in `__main__.py`** (S1 scope: "modify
   `__main__.py` to add the `--orb` entry point"). Its S1 body is the
   *contract only*: log the JSON event `orb_entry_reached`, return `0`.
   **No Qt import, no `QApplication`, no window** — the orb path skips the
   CLI readiness print (that line belongs to the CLI mode).
4. **Evolution without contract breakage:** S2 implements the
   application lifecycle and single-instance handling, S4 the window.
   Either may move `run_orb`'s *implementation* into its own module (with
   `__main__` importing it) — the flag name, dispatch point and
   "callable returning an int exit code" contract remain stable.
5. **Exit-code semantics:** `main()` returns `run_orb()`'s value, so
   future orb failures surface as non-zero process exit codes.

## Consequences

- Autostart (later sprint) and manual launch share one argv form.
- The orb path needs no console — compatible with `pythonw`/`--orb`
  (no stdout dependency introduced in S1).
- Tests pin the contract: exact `--version` bytes (AC1), routing to
  `run_orb` with exit-code propagation (AC2), shared config validation,
  and unchanged default CLI behavior.

## Alternatives rejected

- **`pc-agent orb` subcommand** — the plan approved the flag form;
  subcommands complicate frozen autostart argv and argparse routing.
- **Separate `pc-agent-orb` console script** — duplicates packaging and
  autostart targets for no benefit.
- **Creating an S2 lifecycle module in S1 (e.g. `ui/app.py`) to host
  `run_orb`** — would implement part of S2 (explicitly excluded by the
  S1 card) and add a file the approved file list does not include.
