"""S1 — structured logging redaction (S0-06 §5, S0-05 §4).

Canary: ``sk-canary-123`` is planted in structured fields, nested data,
exception messages and the cause chain. It must never reach the log
file or the console, and the processor must run before format_exc_info.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import structlog

from pc_agent.config import LoggingConfig
from pc_agent.logging_setup import setup_logging
from pc_agent.redaction import REDACTED, redaction_processor, sanitize_text

CANARY = "sk-canary-123"


def test_sanitize_text_scrubs_known_secret_shapes() -> None:
    assert CANARY not in sanitize_text(f"key {CANARY} here")
    assert "Bearer" not in sanitize_text("Authorization: Bearer abc.def-ghi")
    # The whole name=value pair is replaced — the value is never left behind.
    assert sanitize_text("token=abc123") == REDACTED
    assert "abc123" not in sanitize_text("password: hunter2 done")
    assert sanitize_text("AIzaSyD-1234567890abcdef") == REDACTED


def test_secret_keys_redacted_wholesale_including_nested() -> None:
    event = {
        "event": "provider_call",
        "api_key": CANARY,
        "Authorization": "Bearer abc",
        "credential_ref": "cred_" + "0" * 32,
        "meta": {"password": "hunter2", "safe": "ok"},
        "items": [{"token": CANARY}],
    }
    out = redaction_processor(None, "info", dict(event))
    assert out["api_key"] == REDACTED
    assert out["Authorization"] == REDACTED
    assert out["credential_ref"] == REDACTED  # key rule: 'credential' matches
    assert out["meta"]["password"] == REDACTED
    assert out["meta"]["safe"] == "ok"
    assert out["items"][0]["token"] == REDACTED
    assert CANARY not in repr(out)


def test_secret_value_in_unrelated_key_is_scrubbed_by_value() -> None:
    out = redaction_processor(None, "info", {"event": "x", "detail": f"sent {CANARY} upstream"})
    assert CANARY not in out["detail"]


def _chained_exception() -> RuntimeError:
    try:
        try:
            raise ValueError(f"inner leak {CANARY}")
        except ValueError as inner:
            raise RuntimeError(f"outer leak {CANARY}") from inner
    except RuntimeError as exc:
        return exc
    raise AssertionError("unreachable")


def test_original_exception_is_not_mutated_by_processor() -> None:
    """Copy-based sanitization: the live exception keeps its args, cause and context."""
    exc = _chained_exception()
    cause = exc.__cause__
    context = exc.__context__
    original_args = exc.args
    original_cause_args = cause.args if cause is not None else None

    redaction_processor(None, "error", {"event": "boom", "exc_info": exc})

    assert exc.args == original_args
    assert CANARY in str(exc)
    assert exc.__cause__ is cause
    assert exc.__context__ is context
    assert cause is not None and cause.args == original_cause_args
    assert CANARY in str(cause)


def test_processor_removes_raw_exc_info_and_emits_sanitized_text() -> None:
    exc = _chained_exception()
    out = redaction_processor(None, "error", {"event": "boom", "exc_info": exc})
    assert "exc_info" not in out
    rendered = out["exception"]
    assert "Traceback (most recent call last)" in rendered
    assert "outer leak" in rendered and "inner leak" in rendered  # chain preserved
    assert CANARY not in rendered


def test_exc_info_tuple_is_rendered_without_mutation() -> None:
    captured: BaseException | None = None
    try:
        raise ValueError(f"tuple leak {CANARY}")
    except ValueError as exc:
        captured = exc
        info = (type(exc), exc, exc.__traceback__)
        out = redaction_processor(None, "error", {"event": "boom", "exc_info": info})
        assert CANARY not in out["exception"]
    assert captured is not None
    assert CANARY in str(captured)  # untouched


def test_exc_info_true_uses_current_exception_and_scrubs() -> None:
    try:
        raise ValueError(f"current leak {CANARY}")
    except ValueError as exc:
        out = redaction_processor(None, "error", {"event": "boom", "exc_info": True})
        assert CANARY not in out["exception"]
        assert CANARY in str(exc)


def test_formatted_json_log_never_contains_canary_and_exception_survives(
    tmp_path: Path,
) -> None:
    """End-to-end: the formatted file output carries the scrubbed traceback."""
    log_file = setup_logging(LoggingConfig(console=False, level="DEBUG"), log_dir=tmp_path)
    exc = _chained_exception()
    structlog.get_logger("pc_agent.test_exc").error("forced_failure", exc_info=exc)
    for handler in __import__("logging").getLogger().handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    assert "forced_failure" in text
    assert "outer leak" in text  # traceback survived sanitization
    assert CANARY not in text
    assert CANARY in str(exc)  # original still intact after logging


@pytest.fixture()
def configured_logging(tmp_path: Path) -> Path:
    cfg = LoggingConfig(console=True, json_format=True, level="DEBUG")
    log_file = setup_logging(cfg, log_dir=tmp_path / "logs")
    return log_file


def test_canary_absent_from_file_console_and_pytest_capture(
    configured_logging: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = structlog.get_logger("pc_agent.test_redaction")
    log.info("provider_call", api_key=CANARY, note=f"planted {CANARY}")
    log.info("provider_nested", data={"authorization": f"Bearer {CANARY}"})
    try:
        raise ValueError(f"forced failure with {CANARY}")
    except ValueError:
        log.error("forced_failure", exc_info=True)
    for handler in __import__("logging").getLogger().handlers:
        handler.flush()

    file_text = configured_logging.read_text(encoding="utf-8")
    console_text = capsys.readouterr().err
    assert "forced_failure" in file_text
    assert CANARY not in file_text
    assert CANARY not in console_text
    assert REDACTED in file_text


def test_processor_runs_before_format_exc_info(tmp_path: Path) -> None:
    """Order guard (S0-06 §5.1): redaction precedes format_exc_info."""
    setup_logging(LoggingConfig(console=False), log_dir=tmp_path)
    chain = list(structlog.get_config()["processors"])
    redaction_index = next(i for i, p in enumerate(chain) if p is redaction_processor)
    exc_index = next(i for i, p in enumerate(chain) if p is structlog.processors.format_exc_info)
    assert redaction_index < exc_index
