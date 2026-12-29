"""SettingsController persistence (MVP M2). Offline: temp config file, in-memory credentials.

No live network: the connection test is replaced by a fake. The test key is
synthetic and must never appear in the config file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.setup import DEFAULT_OPENAI_CONNECTION_ID, ConnectionTestResult
from pc_agent.ui import settings_controller as sc
from pc_agent.ui.settings_controller import SettingsController

KEY = "sk-test-CONTROLLER-KEY-7777"


def _controller(tmp_path: Path) -> tuple[SettingsController, CredentialService, Path]:
    path = tmp_path / "config.json"
    creds = CredentialService(InMemoryCredentialStore())
    return SettingsController(path, creds), creds, path


def test_save_api_key_stores_secret_in_credential_store_and_only_a_ref_on_disk(
    tmp_path: Path,
) -> None:
    ctl, creds, path = _controller(tmp_path)
    ctl.save_api_key(DEFAULT_OPENAI_CONNECTION_ID, KEY)

    conn = ctl.load_providers().items[0]
    assert conn.credential_ref is not None
    assert creds.preflight(conn.credential_ref) == KEY
    assert path.exists()
    assert KEY not in path.read_text(encoding="utf-8")


def test_choose_model_persists_the_active_selection(tmp_path: Path) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.choose_model(DEFAULT_OPENAI_CONNECTION_ID, "gpt-test-model")

    reloaded = SettingsController(path, _creds).load_providers()
    assert reloaded.active is not None
    assert reloaded.active.connection_id == DEFAULT_OPENAI_CONNECTION_ID
    assert reloaded.active.model_id == "gpt-test-model"


def test_key_save_keeps_an_existing_model_selection(tmp_path: Path) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.choose_model(DEFAULT_OPENAI_CONNECTION_ID, "gpt-test-model")
    ctl.save_api_key(DEFAULT_OPENAI_CONNECTION_ID, KEY)

    active = ctl.load_providers().active
    assert active is not None
    assert active.model_id == "gpt-test-model"


def test_test_connection_uses_the_active_model_and_returns_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.choose_model(DEFAULT_OPENAI_CONNECTION_ID, "gpt-test-model")
    seen: dict[str, object] = {}

    def fake(conn: object, creds: object, *, model_id: str | None = None) -> ConnectionTestResult:
        seen["model_id"] = model_id
        return ConnectionTestResult(
            status="ok", message="Connection OK.", models=("gpt-test-model",)
        )

    monkeypatch.setattr(sc, "run_connection_test", fake)
    result = ctl.test_connection(DEFAULT_OPENAI_CONNECTION_ID)

    assert result.ok
    assert seen["model_id"] == "gpt-test-model"


def test_test_connection_unknown_id_raises_key_error(tmp_path: Path) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    with pytest.raises(KeyError):
        ctl.test_connection("no-such-connection")
