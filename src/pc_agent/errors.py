"""Centralized error types and global error handling for PC Agent.

Every module raises errors derived from :class:`PcAgentError`. Uncaught
exceptions (main thread and worker threads) are routed through the hooks
installed by :func:`install_error_handlers` so nothing dies silently.
"""

from __future__ import annotations

import sys
import threading
from types import TracebackType

import structlog

logger = structlog.get_logger(__name__)

__all__ = [
    "ConfigError",
    "PcAgentError",
    "install_error_handlers",
    "restore_default_error_handlers",
]


class PcAgentError(Exception):
    """Base class for all PC Agent errors."""


class ConfigError(PcAgentError):
    """Raised when configuration cannot be loaded or validated."""


def _log_uncaught(
    exc_type: type[BaseException],
    exc_value: BaseException,
    traceback: TracebackType | None,
    *,
    source: str,
) -> None:
    """Record an uncaught exception without letting it kill the process silently."""
    if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        logger.info("shutdown_interrupted", source=source)
        return
    logger.error(
        "uncaught_exception",
        source=source,
        exc_info=(exc_type, exc_value, traceback),
    )


def _excepthook(
    exc_type: type[BaseException],
    exc_value: BaseException,
    traceback: TracebackType | None,
) -> None:
    _log_uncaught(exc_type, exc_value, traceback, source="main_thread")


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    exc_value = args.exc_value
    if args.exc_type is None or exc_value is None:
        logger.error("uncaught_exception", source="thread", detail="incomplete exception info")
        return
    thread_name = args.thread.name if args.thread is not None else "unknown"
    _log_uncaught(
        args.exc_type,
        exc_value,
        args.exc_traceback,
        source=f"thread:{thread_name}",
    )


def install_error_handlers() -> None:
    """Install global exception hooks (idempotent)."""
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook


def restore_default_error_handlers() -> None:
    """Restore the default exception hooks (used by tests)."""
    sys.excepthook = sys.__excepthook__
    threading.excepthook = threading.__excepthook__
