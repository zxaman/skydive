"""Shared pytest fixtures for PC Agent."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# Phase 2 (S0): Qt tests must run without a display server (CI/headless
# Linux). setdefault keeps an explicit user/CI override working.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_config_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Redirect PC Agent's config directory to a temp location.

    Also clears any ``PC_AGENT_*`` environment variables so tests are
    deterministic regardless of the host environment. Returns the temp root.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    for key in [k for k in os.environ if k.startswith("PC_AGENT_")]:
        monkeypatch.delenv(key, raising=False)
    yield tmp_path
