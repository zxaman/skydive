"""PC Agent entry point.

Phase 1 (core foundation): initializes configuration, structured logging and
centralized error handling, then reports readiness. The floating orb and the
agent engine arrive in later phases.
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

__all__ = ["main"]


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


def main(argv: list[str] | None = None) -> int:
    """Application entry point. Returns a process exit code."""
    _harden_stream(sys.stdout)
    _harden_stream(sys.stderr)
    try:
        build_parser().parse_args(argv)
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
    print(f"PC Agent {__version__} - Phase 1 foundation initialized. Logs: {log_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
