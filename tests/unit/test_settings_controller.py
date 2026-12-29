"""SettingsController persistence (Qt-free). Offline: temp config file, in-memory credentials.

No live network: the connection test is replaced by a fake. The test key is
synthetic and must never appear in the config file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pc_agent.config.settings import AppConfig
from pc_agent.errors import ConfigError
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.setup import ConnectionTestResult, SetupError
from pc_agent.ui import settings_controller as sc
from pc_agent.ui.settings_controller import SettingsController

KEY = "sk-proj-CONTROLLER-KEY-7777abcdef"
OPENAI = "openai-default"


def _controller(tmp_path: Path) -> tuple[SettingsController, CredentialService, Path]:
    path = tmp_path / "config.json"
    creds = CredentialService(InMemoryCredentialStore())
    return SettingsController(path, creds), creds, path


def _file(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_add_then_save_key_stores_secret_in_store_and_only_a_ref_on_disk(tmp_path: Path) -> None:
    ctl, creds, path = _controller(tmp_path)
    assert ctl.add_provider("openai") == OPENAI
    ctl.save_api_key(OPENAI, KEY)

    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.credential_ref is not None
    assert creds.preflight(conn.credential_ref) == KEY
    assert KEY not in path.read_text(encoding="utf-8")


def test_choose_model_persists_per_connection(tmp_path: Path) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    ctl.choose_model(OPENAI, "gpt-test-model")
    reloaded = SettingsController(path, _creds).connection_for(OPENAI)
    assert reloaded is not None
    assert reloaded.selected_model == "gpt-test-model"


def test_key_save_keeps_an_existing_model_selection(tmp_path: Path) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    ctl.choose_model(OPENAI, "gpt-test-model")
    ctl.save_api_key(OPENAI, KEY)
    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.selected_model == "gpt-test-model"


def test_remove_provider_deletes_the_key_and_the_config_entry(tmp_path: Path) -> None:
    ctl, creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    ctl.save_api_key(OPENAI, KEY)
    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.credential_ref is not None
    ref = conn.credential_ref
    ctl.remove_provider(OPENAI)
    assert ctl.connection_for(OPENAI) is None
    assert ref not in creds.list_refs()
    assert _file(path)["providers"]["items"] == []


def test_set_primary_is_persisted(tmp_path: Path) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    ctl.set_primary(OPENAI)
    assert _file(path)["providers"]["items"][0]["role"] == "primary"


def test_test_connection_uses_the_saved_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    ctl.choose_model(OPENAI, "gpt-test-model")
    seen: dict[str, object] = {}

    def fake(
        conn: object, creds: object, *, model_id: str | None = None, **_: object
    ) -> ConnectionTestResult:
        seen["model_id"] = model_id
        return ConnectionTestResult(status="ok", message="ok", models=("gpt-test-model",))

    monkeypatch.setattr(sc, "run_connection_test", fake)
    assert ctl.test_connection(OPENAI).ok
    assert seen["model_id"] == "gpt-test-model"


def test_test_connection_unknown_id_raises_key_error(tmp_path: Path) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    with pytest.raises(KeyError):
        ctl.test_connection("no-such-connection")


# -- regression: environment overrides are never written to the file ----------


def test_environment_overrides_are_not_written_to_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "From File"}), encoding="utf-8")
    monkeypatch.setenv("PC_AGENT_ENVIRONMENT", "production")
    monkeypatch.setenv("PC_AGENT_PROVIDERS__SELECTION__MODE", "auto")
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))

    ctl.add_provider("openai")
    ctl.choose_model(OPENAI, "gpt-test-model")

    saved = _file(path)
    assert "environment" not in saved
    assert saved["app_name"] == "From File"  # other keys in the file are untouched
    assert "selection" not in saved["providers"]  # the override was not written
    assert "auto" not in path.read_text(encoding="utf-8")
    # The override still applies at runtime; it simply was not persisted.
    loaded = AppConfig.load(path)
    assert loaded.environment == "production"
    assert loaded.providers.selection.mode == "auto"


# -- regression: legacy M2 "active" is migrated and not kept --------------------


def test_legacy_active_selection_is_migrated_and_removed_on_next_save(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "items": [{"id": OPENAI, "kind": "openai", "models": []}],
                    "active": {"connection_id": OPENAI, "model_id": "gpt-old"},
                }
            }
        ),
        encoding="utf-8",
    )
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))
    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.role == "primary" and conn.selected_model == "gpt-old"

    ctl.choose_model(OPENAI, "gpt-new")
    saved = _file(path)["providers"]
    assert "active" not in saved
    # The user's newest choice must survive the next load (the legacy key would undo it).
    reloaded = SettingsController(
        path, CredentialService(InMemoryCredentialStore())
    ).connection_for(OPENAI)
    assert reloaded is not None and reloaded.selected_model == "gpt-new"


# -- failure handling ------------------------------------------------------


def test_an_unparseable_config_file_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{ not json", encoding="utf-8")
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))
    with pytest.raises(SetupError, match="read-only"):
        ctl.add_provider("openai")
    assert path.read_text(encoding="utf-8") == "{ not json"


def test_a_failed_config_save_deletes_the_newly_created_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError, match="not kept"):
        ctl.save_api_key(OPENAI, KEY)
    assert creds.list_refs() == []  # no orphan credential


def test_invalid_key_is_refused_before_anything_is_saved(tmp_path: Path) -> None:
    ctl, creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(SetupError, match="space, line break"):
        ctl.save_api_key(OPENAI, "Bearer " + KEY)
    assert path.read_text(encoding="utf-8") == before
    assert creds.list_refs() == []
