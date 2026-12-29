"""Cross-process safety of the shared pc-agent log file.

The primary and secondary pc-agent processes append to one log file. These
tests check that concurrent writers lose no records and that the lock fails
open (a record is written even if the lock file cannot be used).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

import pc_agent.logging_setup as logging_setup

WORKERS = 4
RECORDS_PER_WORKER = 300

_CHILD = """
import logging, sys
from pathlib import Path
from pc_agent.logging_setup import _SafeFileHandler

log_file, worker, count = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
handler = _SafeFileHandler(log_file, maxBytes=512 * 1024 * 1024, backupCount=0, encoding="utf-8")
handler.setFormatter(logging.Formatter("%(message)s"))
logger = logging.getLogger(f"stress.{worker}")
logger.handlers[:] = [handler]
logger.propagate = False
logger.setLevel(logging.INFO)
for i in range(count):
    logger.info('{"worker": %d, "i": %d, "pad": "%s"}', worker, i, "x" * 200)
handler.close()
"""


def test_concurrent_writers_lose_no_records(tmp_path: Path) -> None:
    log_file = tmp_path / "pc-agent.log"
    env = os.environ.copy()
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _CHILD, str(log_file), str(w), str(RECORDS_PER_WORKER)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for w in range(WORKERS)
    ]
    for proc in procs:
        _out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err[-800:]

    lines = log_file.read_text(encoding="utf-8").splitlines()
    parsed = [json.loads(line) for line in lines if line.strip()]
    seen = {(r["worker"], r["i"]) for r in parsed}
    expected = {(w, i) for w in range(WORKERS) for i in range(RECORDS_PER_WORKER)}
    missing = expected - seen
    assert not missing, f"{len(missing)} records lost, e.g. {sorted(missing)[:5]}"
    assert len(parsed) == len(expected), f"duplicate or extra records: {len(parsed)}"


def test_lock_fails_open_when_lock_file_unusable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If the lock file cannot be opened, the record is still written."""
    log_file = tmp_path / "pc-agent.log"
    handler = logging_setup._SafeFileHandler(
        log_file, maxBytes=10 * 1024 * 1024, backupCount=0, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    real_open = os.open

    def failing_open(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if str(path).endswith(".lock"):
            raise OSError("lock file unavailable")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(logging_setup.os, "open", failing_open)
    record = logging.LogRecord("t", logging.INFO, __file__, 1, '{"event": "fail_open"}', None, None)
    handler.emit(record)
    handler.close()
    assert '{"event": "fail_open"}' in log_file.read_text(encoding="utf-8")
