"""S1 tests — ``--orb`` flag + entry-point routing (ADR-004).

Phase 2, Sprint 2.1, task S1 acceptance criteria:

- AC1: ``pc-agent --version`` behavior remains byte-identical.
- AC2: ``--orb`` reaches ``run_orb()``.

S1 deliberately implements no Qt lifecycle or window (S2/S4 own those);
these tests pin the routing contract only.
"""

from __future__ import annotations

import json

import pytest

import pc_agent
from pc_agent.__main__ import main
from pc_agent.config import config_file_path


def test_version_output_byte_identical(capsys: pytest.CaptureFixture[str]) -> None:
    # AC1: byte-identical output — exact line, exact trailing newline.
    code = main(["--version"])
    out = capsys.readouterr().out
    assert code == 0
    assert out == f"pc-agent {pc_agent.__version__}\n"


def test_orb_flag_reaches_run_orb(monkeypatch: pytest.MonkeyPatch) -> None:
    # AC2: --orb must dispatch to run_orb() and propagate its exit code.
    calls: list[int] = []

    def fake_run_orb() -> int:
        calls.append(1)
        return 0

    monkeypatch.setattr("pc_agent.__main__.run_orb", fake_run_orb)
    code = main(["--orb"])
    assert code == 0
    assert calls == [1]


def test_orb_run_propagates_nonzero_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The flag contract carries run_orb()'s return value to the process
    # exit code (future S2 failures surface here).
    monkeypatch.setattr("pc_agent.__main__.run_orb", lambda: 3)
    assert main(["--orb"]) == 3


def test_orb_entry_logs_event_and_skips_readiness(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Real run_orb(): contract = JSON event + exit 0, no readiness print
    # (the Phase 1 readiness line is CLI-path-only, ADR-004).
    code = main(["--orb"])
    out = capsys.readouterr().out
    assert code == 0
    assert out == ""
    log_file = config_file_path().parent / "logs" / "pc-agent.log"
    records = [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(r.get("event") == "orb_entry_reached" for r in records)


def test_orb_dispatch_happens_after_config_validation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Orb mode shares Phase 1 config loading: an invalid config still
    # exits 2 before run_orb() is reached.
    path = config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"logging": {"level": "LOUD"}}), encoding="utf-8")
    code = main(["--orb"])
    capsys.readouterr()  # discard stderr usage message
    assert code == 2


def test_help_advertises_orb_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "--orb" in capsys.readouterr().out


def test_default_cli_path_unchanged(capsys: pytest.CaptureFixture[str]) -> None:
    # Without --orb, Phase 1 behavior is untouched: readiness line printed,
    # no orb event logged.
    code = main([])
    out = capsys.readouterr().out
    assert code == 0
    assert "Phase 1 foundation initialized" in out
    log_file = config_file_path().parent / "logs" / "pc-agent.log"
    records = [
        json.loads(line)
        for line in log_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert not any(r.get("event") == "orb_entry_reached" for r in records)
