"""Tests for structured logging setup."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import structlog

from pc_agent.config import LoggingConfig
from pc_agent.logging_setup import setup_logging


def _read_log_lines(log_file: Path) -> list[str]:
    return [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_setup_creates_log_file(tmp_path: Path) -> None:
    log_file = setup_logging(LoggingConfig(), log_dir=tmp_path)
    assert log_file == tmp_path / "pc-agent.log"
    assert log_file.exists()


def test_json_event_written(tmp_path: Path) -> None:
    setup_logging(LoggingConfig(level="INFO", console=False), log_dir=tmp_path)
    structlog.get_logger("test").info("test_event", foo=1, task_id="t-42")
    lines = _read_log_lines(tmp_path / "pc-agent.log")
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "test_event"
    assert record["foo"] == 1
    assert record["task_id"] == "t-42"
    assert record["level"] == "info"
    assert "timestamp" in record


def test_level_filtering(tmp_path: Path) -> None:
    setup_logging(LoggingConfig(level="WARNING", console=False), log_dir=tmp_path)
    log = structlog.get_logger("test")
    log.info("hidden_event")
    log.warning("visible_event")
    text = (tmp_path / "pc-agent.log").read_text(encoding="utf-8")
    assert "hidden_event" not in text
    assert "visible_event" in text


def test_rotation_settings_applied(tmp_path: Path) -> None:
    setup_logging(
        LoggingConfig(console=False, max_bytes=2048, backup_count=3),
        log_dir=tmp_path,
    )
    handlers = [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.handlers.RotatingFileHandler)
    ]
    assert handlers, "expected a RotatingFileHandler on the root logger"
    assert handlers[0].maxBytes == 2048
    assert handlers[0].backupCount == 3


def test_setup_is_idempotent(tmp_path: Path) -> None:
    cfg = LoggingConfig(console=False)
    setup_logging(cfg, log_dir=tmp_path)
    setup_logging(cfg, log_dir=tmp_path)  # second call must not duplicate handlers
    structlog.get_logger("test").info("once_event")
    lines = _read_log_lines(tmp_path / "pc-agent.log")
    assert len(lines) == 1
    tagged = [
        h
        for h in logging.getLogger().handlers
        if getattr(h, "_pc_agent_handler", False)
    ]
    assert len(tagged) == 1


def test_console_handler_disabled(tmp_path: Path) -> None:
    setup_logging(LoggingConfig(console=False), log_dir=tmp_path)
    tagged = [
        h
        for h in logging.getLogger().handlers
        if getattr(h, "_pc_agent_handler", False)
    ]
    assert all(not isinstance(h, logging.StreamHandler) or h.level >= 0 for h in tagged)
    assert not any(
        isinstance(h, logging.StreamHandler)
        and not isinstance(h, logging.handlers.RotatingFileHandler)
        for h in tagged
    )


def test_text_renderer_when_json_disabled(tmp_path: Path) -> None:
    setup_logging(LoggingConfig(console=False, json_format=False), log_dir=tmp_path)
    structlog.get_logger("test").info("plain_event", key="value")
    text = (tmp_path / "pc-agent.log").read_text(encoding="utf-8")
    assert "plain_event" in text
    assert '"event"' not in text
