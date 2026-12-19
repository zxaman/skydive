"""Tests for configuration management (US: configuration and logging)."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

import pc_agent
from pc_agent.config import AppConfig, app_config_dir, config_file_path, default_log_dir
from pc_agent.errors import ConfigError


def _write_config(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_defaults_when_file_missing(tmp_path: Path) -> None:
    cfg = AppConfig.load(tmp_path / "missing.json")
    assert cfg.app_name == "PC Agent"
    assert cfg.environment == "development"
    assert cfg.logging.level == "INFO"
    assert cfg.logging.console is True
    assert cfg.logging.json_format is True


def test_file_overrides_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_config(path, {"logging": {"level": "DEBUG", "console": False}})
    cfg = AppConfig.load(path)
    assert cfg.logging.level == "DEBUG"
    assert cfg.logging.console is False
    # Unspecified nested keys keep their defaults (deep merge behaviour).
    assert cfg.logging.json_format is True
    assert cfg.app_name == "PC Agent"


def test_unknown_key_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_config(path, {"typo_key": 1})
    with pytest.raises(ConfigError, match="typo_key"):
        AppConfig.load(path)


def test_invalid_value_rejected_with_readable_error(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_config(path, {"logging": {"level": "LOUD"}})
    with pytest.raises(ConfigError, match=r"logging\.level"):
        AppConfig.load(path)


def test_corrupt_file_falls_back_to_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("not json {{{", encoding="utf-8")
    cfg = AppConfig.load(path)  # must not raise
    assert cfg.logging.level == "INFO"


def test_non_object_json_falls_back_to_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    cfg = AppConfig.load(path)  # must not raise
    assert cfg.app_name == "PC Agent"


def test_env_overrides_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.json"
    _write_config(path, {"logging": {"level": "WARNING"}})
    monkeypatch.setenv("PC_AGENT_LOGGING__LEVEL", "ERROR")
    cfg = AppConfig.load(path)
    assert cfg.logging.level == "ERROR"


def test_save_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    cfg = AppConfig.load(path)
    cfg.logging.level = "DEBUG"
    cfg.environment = "production"
    written = cfg.save(path)
    assert written == path
    reloaded = AppConfig.load(path)
    assert reloaded.logging.level == "DEBUG"
    assert reloaded.environment == "production"


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    cfg = AppConfig.load(path)
    cfg.save(path)
    cfg.save(path)  # overwrite existing
    entries = sorted(p.name for p in tmp_path.iterdir())
    assert entries == ["config.json"]


def test_save_creates_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "deeper" / "config.json"
    AppConfig.load(tmp_path / "missing.json").save(path)
    assert path.exists()


def test_default_paths_use_config_dir() -> None:
    assert config_file_path().name == "config.json"
    assert config_file_path().parent.name == "PCAgent"
    assert default_log_dir() == config_file_path().parent / "logs"


def test_win32_config_dir_uses_appdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression: on Windows the config root must come from %APPDATA%.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    expected = tmp_path / "Roaming" / "PCAgent"
    assert app_config_dir() == expected
    assert config_file_path() == expected / "config.json"
    assert default_log_dir() == expected / "logs"


def test_win32_config_dir_falls_back_without_appdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression: if %APPDATA% is unset, fall back to the home directory.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("APPDATA", raising=False)
    assert app_config_dir() == Path.home() / "AppData" / "Roaming" / "PCAgent"


def test_version_matches_pyproject() -> None:
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    assert data["project"]["version"] == pc_agent.__version__


def test_config_error_hierarchy() -> None:
    assert issubclass(ConfigError, Exception)


def test_invalid_nested_value_in_file_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_config(path, {"logging": {"max_bytes": 1}})  # below ge=1024
    with pytest.raises(ConfigError, match=r"logging\.max_bytes"):
        AppConfig.load(path)
