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
from pc_agent.providers.errors import CredentialError
from pc_agent.providers.setup import ConnectionTestResult, SetupError
from pc_agent.ui import settings_controller as sc
from pc_agent.ui.settings_controller import SettingsController, removal_message

KEY = "sk-proj-CONTROLLER-KEY-7777abcdef"
OPENAI = "openai-default"


def _controller(tmp_path: Path) -> tuple[SettingsController, CredentialService, Path]:
    path = tmp_path / "config.json"
    creds = CredentialService(InMemoryCredentialStore())
    return SettingsController(path, creds), creds, path


def _list_models(ctl: SettingsController, monkeypatch: pytest.MonkeyPatch, *models: str) -> None:
    """Simulate a successful test that returned ``models`` (offline, no network)."""

    def fake(
        conn: object, creds: object, *, model_id: str | None = None, **_: object
    ) -> ConnectionTestResult:
        return ConnectionTestResult(status="ok", message="ok", models=models)

    monkeypatch.setattr(sc, "run_connection_test", fake)
    assert ctl.test_connection(OPENAI).ok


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


def test_choose_model_persists_per_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-test-model")
    ctl.choose_model(OPENAI, "gpt-test-model")
    reloaded = SettingsController(path, _creds).connection_for(OPENAI)
    assert reloaded is not None
    assert reloaded.selected_model == "gpt-test-model"


def test_key_save_keeps_an_existing_model_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-test-model")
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
    assert _file(path)["providers"]["items"][0]["priority"] == 0


def test_test_connection_uses_the_saved_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-test-model")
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
    _list_models(ctl, monkeypatch, "gpt-test-model")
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


def test_legacy_active_selection_is_migrated_and_removed_on_next_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    assert conn is not None and conn.priority == 0 and conn.selected_model == "gpt-old"

    _list_models(ctl, monkeypatch, "gpt-new")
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


# -- F4: only models the provider listed can be chosen -------------------------


@pytest.mark.parametrize(
    "bad_model",
    ["gpt-custom-typed", "gpt-4o-mini ", "", "   ", "x" * 300],
)
def test_choose_model_refuses_an_id_the_provider_did_not_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_model: str
) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-listed")
    before = path.read_text(encoding="utf-8")
    with pytest.raises(SetupError):
        ctl.choose_model(OPENAI, bad_model)
    assert path.read_text(encoding="utf-8") == before
    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.selected_model is None


def test_choose_model_accepts_a_listed_model_after_whitespace_trim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-listed")
    ctl.choose_model(OPENAI, "  gpt-listed  ")
    conn = ctl.connection_for(OPENAI)
    assert conn is not None and conn.selected_model == "gpt-listed"


def test_choose_model_refuses_any_id_before_a_successful_test(tmp_path: Path) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    with pytest.raises(SetupError, match="Test the connection"):
        ctl.choose_model(OPENAI, "gpt-x")


def test_listed_models_are_cleared_when_a_new_key_is_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-listed")
    assert ctl.listed_models(OPENAI) == ("gpt-listed",)
    ctl.save_api_key(OPENAI, KEY)
    assert ctl.listed_models(OPENAI) == ()


def test_choose_model_refuses_a_quarantined_connection(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "items": [
                        {
                            "id": "old-claude",
                            "kind": "anthropic",
                            "credential_ref": None,
                            "priority": 0,
                            "models": [],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))
    before = path.read_text(encoding="utf-8")
    with pytest.raises(SetupError, match="not available"):
        ctl.choose_model("old-claude", "claude-x")
    assert path.read_text(encoding="utf-8") == before


# -- F3: removal of catalogued and quarantined connections ---------------------

QUARANTINED = "old-claude"
QREF = "cred_" + "6" * 32
OTHER_REF = "cred_" + "7" * 32


def _write_quarantine(path: Path, *, with_openai: bool) -> None:
    items: list[dict[str, Any]] = [
        {
            "id": QUARANTINED,
            "kind": "anthropic",
            "label": "Claude work",
            "credential_ref": QREF,
            "priority": 0,
            "models": [],
        }
    ]
    if with_openai:
        items.append(
            {
                "id": OPENAI,
                "kind": "openai",
                "label": "OpenAI",
                "credential_ref": OTHER_REF,
                "priority": 1,
                "models": [],
            }
        )
    path.write_text(json.dumps({"providers": {"items": items}}), encoding="utf-8")


class _FailingDelete(InMemoryCredentialStore):
    def __init__(self) -> None:
        super().__init__()
        self.attempts: list[str] = []

    def delete(self, ref: str) -> None:
        self.attempts.append(ref)
        raise CredentialError("simulated Credential Manager failure")


def test_remove_quarantined_connection_deletes_its_credential_and_config_entry(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.json"
    _write_quarantine(path, with_openai=True)
    store = InMemoryCredentialStore()
    store.store(QREF, "sk-QUARANTINED-" + "q" * 30)
    store.store(OTHER_REF, "sk-OTHER-" + "o" * 30)
    ctl = SettingsController(path, CredentialService(store))

    outcome = ctl.remove_provider(QUARANTINED)

    assert outcome == "deleted"
    assert QREF not in store.list_refs()
    saved = _file(path)["providers"]["items"]
    assert [item["id"] for item in saved] == [OPENAI]  # unrelated connection kept
    assert store.load(OTHER_REF) == "sk-OTHER-" + "o" * 30  # its credential untouched
    assert ctl.connection_for(OPENAI) is not None


def test_remove_quarantined_connection_without_a_credential_reports_none(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "items": [
                        {
                            "id": QUARANTINED,
                            "kind": "anthropic",
                            "credential_ref": None,
                            "priority": 0,
                            "models": [],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    store = InMemoryCredentialStore()
    ctl = SettingsController(path, CredentialService(store))
    assert ctl.remove_provider(QUARANTINED) == "none"
    assert _file(path)["providers"]["items"] == []


def test_remove_reports_failure_when_the_credential_cannot_be_deleted(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_quarantine(path, with_openai=False)
    store = _FailingDelete()
    store.store(QREF, "sk-QUARANTINED-" + "q" * 30)
    ctl = SettingsController(path, CredentialService(store))

    outcome = ctl.remove_provider(QUARANTINED)

    # The config entry is gone (saved first), but the failed delete is reported honestly.
    assert outcome == "delete_failed"
    assert store.attempts == [QREF]
    assert _file(path)["providers"]["items"] == []
    message = removal_message("Claude work", outcome)
    assert "could not be deleted" in message
    assert "No API key for it remains" not in message


def test_removal_message_never_claims_deletion_after_a_failure() -> None:
    assert "remains in Windows Credential Manager" in removal_message("X", "deleted")
    failed = removal_message("X", "delete_failed")
    assert "could not be deleted" in failed
    assert "was deleted" not in failed and "No API key" not in failed


def test_a_failed_config_save_leaves_the_credential_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    _write_quarantine(path, with_openai=False)
    store = InMemoryCredentialStore()
    store.store(QREF, "sk-QUARANTINED-" + "q" * 30)
    ctl = SettingsController(path, CredentialService(store))

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError):
        ctl.remove_provider(QUARANTINED)
    assert QREF in store.list_refs()  # nothing was deleted when the config was not saved
    assert _file(path)["providers"]["items"][0]["id"] == QUARANTINED


# -- F4 regression: arbitrary IDs refused at the controller, not just in the UI --


@pytest.mark.parametrize("model_id", ["gpt-typed-by-hand", "../../etc", "gpt-4o"])
def test_unlisted_model_is_refused_and_leaves_the_config_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model_id: str
) -> None:
    ctl, _creds, path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-listed-a", "gpt-listed-b")
    before = path.read_bytes()
    with pytest.raises(SetupError):
        ctl.choose_model(OPENAI, model_id)
    assert path.read_bytes() == before


def test_a_model_from_an_earlier_list_is_refused_after_a_new_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, _creds, _path = _controller(tmp_path)
    ctl.add_provider("openai")
    _list_models(ctl, monkeypatch, "gpt-listed")
    ctl.save_api_key(OPENAI, KEY)
    with pytest.raises(SetupError, match="Test the connection"):
        ctl.choose_model(OPENAI, "gpt-listed")


# -- F-2: a credential shared by two connections is kept while another uses it --

SHARED_REF = "cred_" + "8" * 32
SECOND = "openai-second"
SHARED_KEY = "sk-SHARED-" + "s" * 30


def _shared_pair(
    tmp_path: Path, store: InMemoryCredentialStore | None = None
) -> tuple[SettingsController, InMemoryCredentialStore, Path]:
    """Two OpenAI connections that reference one credential (hand-edited config)."""
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "items": [
                        {
                            "id": OPENAI,
                            "kind": "openai",
                            "label": "First",
                            "credential_ref": SHARED_REF,
                            "priority": 0,
                            "models": [],
                        },
                        {
                            "id": SECOND,
                            "kind": "openai",
                            "label": "Second",
                            "credential_ref": SHARED_REF,
                            "priority": 1,
                            "models": [],
                        },
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    backing = store if store is not None else InMemoryCredentialStore()
    backing.store(SHARED_REF, SHARED_KEY)
    return SettingsController(path, CredentialService(backing)), backing, path


@pytest.mark.parametrize(("removed", "kept"), [(OPENAI, SECOND), (SECOND, OPENAI)])
def test_removing_either_connection_keeps_the_credential_for_the_other(
    tmp_path: Path, removed: str, kept: str
) -> None:
    ctl, store, _path = _shared_pair(tmp_path)

    assert ctl.remove_provider(removed) == "kept_shared"

    assert ctl.connection_for(removed) is None
    remaining = ctl.connection_for(kept)
    assert remaining is not None and remaining.credential_ref == SHARED_REF
    assert store.load(SHARED_REF) == SHARED_KEY  # the other connection's key survives
    assert CredentialService(store).preflight(SHARED_REF) == SHARED_KEY


def test_removing_the_last_connection_using_the_credential_deletes_it(tmp_path: Path) -> None:
    ctl, store, path = _shared_pair(tmp_path)
    assert ctl.remove_provider(OPENAI) == "kept_shared"

    assert ctl.remove_provider(SECOND) == "deleted"

    assert SHARED_REF not in store.list_refs()
    assert _file(path)["providers"]["items"] == []


def test_a_failed_final_delete_is_reported_for_a_shared_credential(tmp_path: Path) -> None:
    store = _FailingDelete()
    ctl, _backing, _path = _shared_pair(tmp_path, store)
    assert ctl.remove_provider(OPENAI) == "kept_shared"
    assert store.attempts == []  # no delete while another connection still uses it

    assert ctl.remove_provider(SECOND) == "delete_failed"
    assert store.attempts == [SHARED_REF]


def test_shared_removal_config_save_failure_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctl, store, path = _shared_pair(tmp_path)
    before = path.read_bytes()

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError):
        ctl.remove_provider(OPENAI)

    assert path.read_bytes() == before
    assert store.load(SHARED_REF) == SHARED_KEY


def test_removal_message_for_a_kept_shared_credential_does_not_claim_deletion() -> None:
    message = removal_message("First", "kept_shared")
    assert "was removed" in message
    assert "kept" in message and "another connection" in message
    assert "deleted" not in message and "could not be deleted" not in message
