"""PC Agent entry point.

Phase 1 (core foundation): initializes configuration, structured logging and
centralized error handling, then reports readiness.

Phase 2, Sprint 2.1 (task S1): ``--orb`` routes to :func:`run_orb` — the
contract-only entry point for the floating orb. The application lifecycle
(S2) and the orb window (S4) are implemented behind this entry point in
their own tasks; see ``docs/adr/ADR-004-entry-point.md``.
"""

from __future__ import annotations

import argparse
import contextlib
import platform
import sys
from typing import TextIO

import structlog

from pc_agent import __version__
from pc_agent.config import AppConfig, ConfigError
from pc_agent.errors import install_error_handlers
from pc_agent.logging_setup import setup_logging

__all__ = ["main", "run_orb"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pc-agent",
        description="PC Agent - floating autonomous AI computer operator for Windows",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pc-agent {__version__}",
        help="print the version and exit",
    )
    parser.add_argument(
        "--orb",
        action="store_true",
        help="launch the floating orb interface (Phase 2)",
    )
    return parser


def _harden_stream(stream: TextIO) -> None:
    """Prevent UnicodeEncodeError on legacy Windows code pages.

    When stdout/stderr is redirected, Python encodes with the locale code
    page (cp437, cp852, ...). Unencodable characters - typically non-ASCII
    characters inside file paths - would otherwise crash the CLI. With
    ``errors="backslashreplace"`` they are rendered as escapes instead.
    """
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return
    with contextlib.suppress(ValueError, OSError):
        reconfigure(errors="backslashreplace")


def run_orb() -> int:
    """Floating-orb entry point (S1 routing contract; S2 lifecycle behind it).

    S1 established that ``pc-agent --orb`` reaches this callable (ADR-004).
    S2 fills the body with the application lifecycle: single-instance
    election, QApplication event loop and signal-driven shutdown
    (ADR-006). The import stays lazy so non-orb CLI paths never load Qt.
    """
    structlog.get_logger("pc_agent.orb").info("orb_entry_reached")
    from pc_agent.ui.application import run_orb_application

    return run_orb_application()


def main(argv: list[str] | None = None) -> int:
    """Application entry point. Returns a process exit code."""
    _harden_stream(sys.stdout)
    _harden_stream(sys.stderr)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --version / --help / argument errors
        return int(exc.code or 0)

    # Early logging so configuration warnings are captured, then re-applied
    # with the resolved configuration (setup_logging is idempotent).
    setup_logging()
    install_error_handlers()

    try:
        config = AppConfig.load()
    except ConfigError as exc:
        structlog.get_logger("pc_agent.main").error("config_load_failed", error=str(exc))
        print(f"PC Agent configuration error: {exc}", file=sys.stderr)
        return 2

    log_file = setup_logging(config.logging)
    log = structlog.get_logger("pc_agent.main")
    log.info(
        "pc_agent_started",
        version=__version__,
        phase=1,
        environment=config.environment,
        python=platform.python_version(),
        log_file=str(log_file),
    )
    if args.orb:
        # Orb path (S1): routing contract only — no readiness print (that
        # line belongs to the Phase 1 CLI path; ADR-004).
        return run_orb()
    print(f"PC Agent {__version__} - Phase 1 foundation initialized. Logs: {log_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
