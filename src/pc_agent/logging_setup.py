"""Structured logging setup for PC Agent.

Configures structlog on top of the stdlib logging system with a rotating
JSON-lines file handler (and an optional console handler). Idempotent:
calling :func:`setup_logging` again replaces only the handlers previously
installed by this module.
"""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import structlog

from pc_agent.config import LoggingConfig, default_log_dir
from pc_agent.redaction import redaction_processor

__all__ = ["setup_logging"]

_HANDLER_MARKER = "_pc_agent_handler"
_LOG_FILE_NAME = "pc-agent.log"


_LOCK_TIMEOUT_S = 2.0


@contextlib.contextmanager
def _cross_process_lock(lock_path: str) -> Iterator[None]:
    """Hold an exclusive lock on *lock_path* across processes (fail-open).

    The primary and secondary pc-agent processes append to the same log file.
    Without serialisation, concurrent appends on Windows can overwrite each
    other, silently losing a record (observed as a missing orb event). If the
    lock cannot be taken within ``_LOCK_TIMEOUT_S`` the write proceeds
    unlocked: a record is never dropped while waiting for the lock.
    """
    fd: int | None
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        fd = None
    locked = False
    if fd is not None:
        deadline = time.monotonic() + _LOCK_TIMEOUT_S
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.005)
            except Exception:  # e.g. platform module unavailable: fail open
                break
    try:
        yield
    finally:
        if fd is not None:
            if locked:
                with contextlib.suppress(Exception):
                    if sys.platform == "win32":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.close(fd)


class _SafeFileHandler(logging.handlers.RotatingFileHandler):
    """Rotating file handler that never raises on a closed stream.

    ``logging.shutdown()`` (atexit) flushes handlers *outside* emit's
    try/except; a handler whose stream was already closed — pytest
    capture/session teardown ordering (observed as
    ``ValueError: I/O operation on closed file`` on Windows), an
    interrupted rollover, or a removed log directory — would otherwise
    escape as an unhandled exception during cleanup. A logging backend
    must never crash the app (ADR-006 / production hardening).
    """

    def emit(self, record: logging.LogRecord) -> None:
        # Serialise with other pc-agent processes writing the same file, and
        # append at the current end of file (another process may have written
        # since this handle last wrote).
        with (
            contextlib.suppress(ValueError, OSError),
            _cross_process_lock(self.baseFilename + ".lock"),
        ):
            if self.stream is not None:
                with contextlib.suppress(ValueError, OSError):
                    self.stream.seek(0, os.SEEK_END)
            super().emit(record)  # stream closed or file gone — drop the record

    def flush(self) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().flush()

    def close(self) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().close()

    def handleError(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().handleError(record)  # even the error report stream may be closed


class _SafeStreamHandler(logging.StreamHandler):
    """Stderr console handler that never raises on a closed stream.

    The console stream is captured at setup time (pytest capture,
    redirected stderr, a Windows console that later disappears);
    writing to it after close must not break emit/flush/shutdown.
    """

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().emit(record)

    def flush(self) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().flush()

    def handleError(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(ValueError, OSError):
            super().handleError(record)


def setup_logging(config: LoggingConfig | None = None, *, log_dir: Path | None = None) -> Path:
    """Configure logging and return the path of the active log file."""
    cfg = config if config is not None else LoggingConfig()
    directory = log_dir if log_dir is not None else (cfg.directory or default_log_dir())
    directory.mkdir(parents=True, exist_ok=True)
    log_file = directory / _LOG_FILE_NAME

    level = logging.getLevelNamesMapping()[cfg.level]

    root = logging.getLogger()
    root.setLevel(level)

    # Replace only handlers installed by this module (idempotency).
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            root.removeHandler(handler)
            with contextlib.suppress(ValueError, OSError):
                handler.close()

    file_handler = _SafeFileHandler(
        log_file,
        maxBytes=cfg.max_bytes,
        backupCount=cfg.backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(logging.Formatter("%(message)s"))
    setattr(file_handler, _HANDLER_MARKER, True)
    root.addHandler(file_handler)

    if cfg.console:
        console_handler = _SafeStreamHandler(sys.stderr)
        console_handler.setLevel(level)
        console_handler.setFormatter(logging.Formatter("%(message)s"))
        setattr(console_handler, _HANDLER_MARKER, True)
        root.addHandler(console_handler)

    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        # S0-06 §5.1: secret redaction must precede format_exc_info so that
        # unscrubbed kwargs and exception text never render.
        redaction_processor,
        structlog.processors.format_exc_info,
    ]
    if cfg.json_format:
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )
    return log_file
