"""Tests for centralized error handling."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from pc_agent.config import LoggingConfig
from pc_agent.errors import (
    ConfigError,
    PcAgentError,
    install_error_handlers,
    restore_default_error_handlers,
)
from pc_agent.logging_setup import setup_logging


@pytest.fixture(autouse=True)
def _error_handlers(tmp_path: Path):
    setup_logging(LoggingConfig(console=False), log_dir=tmp_path)
    install_error_handlers()
    yield
    restore_default_error_handlers()


def test_exception_hierarchy() -> None:
    assert issubclass(ConfigError, PcAgentError)
    assert issubclass(PcAgentError, Exception)


def test_excepthook_logs_uncaught_exception(caplog: pytest.LogCaptureFixture) -> None:
    install_error_handlers()
    exc = ValueError("boom")
    try:
        sys.excepthook(ValueError, exc, None)  # type: ignore[misc]
    except Exception:  # pragma: no cover - hook must not raise
        pytest.fail("excepthook must not raise")
    assert "uncaught_exception" in caplog.text
    assert "boom" in caplog.text


def test_excepthook_ignores_keyboard_interrupt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    install_error_handlers()
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)  # type: ignore[misc]
    assert "uncaught_exception" not in caplog.text
    assert "shutdown_interrupted" in caplog.text


def test_thread_excepthook_logs_uncaught_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    install_error_handlers()
    thread = threading.Thread(target=lambda: None, name="worker-1")
    args = SimpleNamespace(
        exc_type=RuntimeError,
        exc_value=RuntimeError("thread failed"),
        exc_traceback=None,
        thread=thread,
    )
    threading.excepthook(args)  # type: ignore[arg-type]
    assert "uncaught_exception" in caplog.text
    assert "thread:worker-1" in caplog.text


def test_install_is_idempotent() -> None:
    install_error_handlers()
    first = sys.excepthook
    install_error_handlers()
    assert sys.excepthook is first


def test_restore_default_handlers() -> None:
    install_error_handlers()
    restore_default_error_handlers()
    assert sys.excepthook is sys.__excepthook__
    assert threading.excepthook is threading.__excepthook__


def test_structlog_reaches_file(tmp_path: Path) -> None:
    setup_logging(LoggingConfig(console=False), log_dir=tmp_path)
    install_error_handlers()
    sys.excepthook(ValueError, ValueError("file-check"), None)  # type: ignore[misc]
    text = (tmp_path / "pc-agent.log").read_text(encoding="utf-8")
    assert "uncaught_exception" in text
    assert "file-check" in text
