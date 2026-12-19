"""Structured logging setup for PC Agent.

Configures structlog on top of the stdlib logging system with a rotating
JSON-lines file handler (and an optional console handler). Idempotent:
calling :func:`setup_logging` again replaces only the handlers previously
installed by this module.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

import structlog

from pc_agent.config import LoggingConfig, default_log_dir

__all__ = ["setup_logging"]

_HANDLER_MARKER = "_pc_agent_handler"
_LOG_FILE_NAME = "pc-agent.log"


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
            handler.close()

    file_handler = logging.handlers.RotatingFileHandler(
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
        console_handler = logging.StreamHandler(sys.stderr)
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
