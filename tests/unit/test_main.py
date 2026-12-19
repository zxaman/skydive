"""Tests for the application entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import pc_agent
from pc_agent.__main__ import main
from pc_agent.config import config_file_path


def test_main_initializes_successfully(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    out = capsys.readouterr().out
    assert code == 0
    assert "Phase 1 foundation initialized" in out
    assert pc_agent.__version__ in out
    # Log file created under the isolated config dir.
    log_file = config_file_path().parent / "logs" / "pc-agent.log"
    assert log_file.exists()
    records = [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(r.get("event") == "pc_agent_started" for r in records)


def test_main_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--version"])
    out = capsys.readouterr().out
    assert code == 0
    assert pc_agent.__version__ in out


def test_main_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--help"])
    out = capsys.readouterr().out
    assert code == 0
    assert "usage:" in out


def test_main_rejects_unknown_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--bogus"])
    assert code == 2
    capsys.readouterr()  # discard usage output


def test_main_returns_2_on_invalid_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"logging": {"level": "LOUD"}}), encoding="utf-8")
    code = main([])
    err = capsys.readouterr().err
    assert code == 2
    assert "configuration error" in err
