"""F2 regression: an environment-set provider list is read-only and never persisted.

Qt-free. Uses only temporary files and the in-memory credential store.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import pc_agent.ui.settings_controller as sc
from pc_agent.config.settings import (
    AppConfig,
    provider_list_override_vars,
    save_provider_items,
)
from pc_agent.errors import ConfigError
from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.setup import ConnectionTestResult, SetupError
from pc_agent.ui.settings_controller import SettingsController

FILE_REF = "cred_" + "1" * 32
ENV_REF = "cred_" + "2" * 32
ENV_LABEL = "ENV-ONLY LABEL"
FILE_LABEL = "File label"
KEY = "sk-ENVTEST-" + "k" * 30


def _env_item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": "openai-default",
        "kind": "openai",
        "label": ENV_LABEL,
        "enabled": True,
        "priority": 0,
        "credential_ref": ENV_REF,
        "models": [],
        "routing_models": [],
    }
    item.update(overrides)
    return item


def _write_file(path: Path, items: list[dict[str, Any]] | None = None) -> bytes:
    document: dict[str, Any] = {"app_name": "From File"}
    if items is not None:
        document["providers"] = {"version": 1, "items": items}
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _file_item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": "openai-default",
        "kind": "openai",
        "label": FILE_LABEL,
        "enabled": True,
        "priority": 0,
        "credential_ref": FILE_REF,
        "models": [],
        "routing_models": [],
    }
    item.update(overrides)
    return item


# -- detection ----------------------------------------------------------------


@pytest.mark.parametrize(
    "environ",
    [
        {"PC_AGENT_PROVIDERS__ITEMS": "[]"},
        {"pc_agent_providers__items": "[]"},
        {"PC_AGENT_PROVIDERS__ITEMS__0__LABEL": "x"},
        {"PC_AGENT_PROVIDERS": json.dumps({"items": []})},
        {"PC_AGENT_PROVIDERS": json.dumps({"ITEMS": []})},
        {"PC_AGENT_PROVIDERS": "not json"},
        {"PC_AGENT_PROVIDERS": json.dumps(["not", "an", "object"])},
    ],
)
def test_both_supported_forms_lock_the_provider_list(environ: dict[str, str]) -> None:
    assert provider_list_override_vars(environ) != ()


def test_top_level_form_without_items_does_not_lock() -> None:
    environ = {"PC_AGENT_PROVIDERS": json.dumps({"selection": {"mode": "auto"}})}
    assert provider_list_override_vars(environ) == ()


@pytest.mark.parametrize(
    "environ",
    [
        {"PC_AGENT_PROVIDERS__SELECTION__MODE": "auto"},
        {"PC_AGENT_PROVIDERS__FAILOVER__ENABLED": "true"},
        {"PC_AGENT_ENVIRONMENT": "production"},
        {"PC_AGENT_PROVIDERS_EXTRA": "x"},
        {},
    ],
)
def test_unrelated_environment_variables_do_not_lock(environ: dict[str, str]) -> None:
    assert provider_list_override_vars(environ) == ()


def test_detection_returns_names_only_never_values() -> None:
    secret_like = "sk-VALUE-SHOULD-NOT-APPEAR-" + "v" * 20
    names = provider_list_override_vars({"PC_AGENT_PROVIDERS__ITEMS": secret_like})
    assert names == ("PC_AGENT_PROVIDERS__ITEMS",)
    assert secret_like not in repr(names)


def test_detection_reads_the_real_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PC_AGENT_PROVIDERS__ITEMS", "[]")
    assert provider_list_override_vars() == ("PC_AGENT_PROVIDERS__ITEMS",)


# -- effective view and environment-only connections --------------------------


def test_environment_only_connection_is_effective_but_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    original = _write_file(path)  # the file has no providers at all
    monkeypatch.setenv("PC_AGENT_PROVIDERS__ITEMS", json.dumps([_env_item()]))
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))

    effective = ctl.load().items
    assert [c.label for c in effective] == [ENV_LABEL]
    assert path.read_bytes() == original


@pytest.mark.parametrize("form", ["items", "top_level"])
def test_each_form_is_effective_at_runtime_and_locks_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    path = tmp_path / "config.json"
    original = _write_file(path, [_file_item()])
    if form == "items":
        monkeypatch.setenv("PC_AGENT_PROVIDERS__ITEMS", json.dumps([_env_item()]))
    else:
        monkeypatch.setenv("PC_AGENT_PROVIDERS", json.dumps({"version": 1, "items": [_env_item()]}))
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))

    assert [c.label for c in AppConfig.load(path).providers.items] == [ENV_LABEL]
    assert ctl.provider_list_locked() != ()
    assert path.read_bytes() == original


# -- controller refusal at the write boundary --------------------------------


def _locked_controller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[SettingsController, InMemoryCredentialStore, Path, bytes]:
    path = tmp_path / "config.json"
    original = _write_file(path, [_file_item()])
    monkeypatch.setenv("PC_AGENT_PROVIDERS__ITEMS", json.dumps([_env_item()]))
    store = InMemoryCredentialStore()
    store.store(FILE_REF, "sk-FILEKEY-" + "f" * 30)
    store.store(ENV_REF, "sk-ENVKEY-" + "e" * 30)
    ctl = SettingsController(path, CredentialService(store))
    return ctl, store, path, original


def _assert_refused(action: Any) -> None:
    with pytest.raises(SetupError) as info:
        action()
    message = str(info.value)
    assert "PC_AGENT_PROVIDERS__ITEMS" in message
    assert "read-only" in message
    assert ENV_LABEL not in message
    assert KEY not in message
    assert "sk-" not in message


_WRITE_ACTIONS = {
    "add_provider": lambda ctl: ctl.add_provider("openai"),
    "save_api_key": lambda ctl: ctl.save_api_key("openai-default", KEY),
    "replace_api_key": lambda ctl: ctl.replace_api_key("openai-default", KEY),
    "choose_model": lambda ctl: ctl.choose_model("openai-default", "gpt-x"),
    "set_primary": lambda ctl: ctl.set_primary("openai-default"),
    "remove_provider": lambda ctl: ctl.remove_provider("openai-default"),
}


@pytest.mark.parametrize("action", sorted(_WRITE_ACTIONS))
def test_provider_write_is_refused_and_nothing_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    ctl, store, path, original = _locked_controller(tmp_path, monkeypatch)
    refs_before = sorted(store.list_refs())
    file_secret_before = store.load(FILE_REF)
    env_secret_before = store.load(ENV_REF)
    writes = {"n": 0}
    original_store = store.store
    original_delete = store.delete

    def counting_store(ref: str, secret: str) -> None:
        writes["n"] += 1
        original_store(ref, secret)

    def counting_delete(ref: str) -> None:
        writes["n"] += 1
        original_delete(ref)

    monkeypatch.setattr(store, "store", counting_store)
    monkeypatch.setattr(store, "delete", counting_delete)

    _assert_refused(lambda: _WRITE_ACTIONS[action](ctl))

    assert writes["n"] == 0  # no credential was written or deleted
    assert sorted(store.list_refs()) == refs_before
    assert store.load(FILE_REF) == file_secret_before
    assert store.load(ENV_REF) == env_secret_before
    assert path.read_bytes() == original  # the config file is byte-identical


def test_save_provider_items_refuses_while_the_list_is_environment_controlled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    original = _write_file(path, [_file_item()])
    monkeypatch.setenv("PC_AGENT_PROVIDERS__ITEMS", json.dumps([_env_item()]))
    env_connection = ConnectionConfig.model_validate(_env_item())

    with pytest.raises(ConfigError, match="PC_AGENT_PROVIDERS__ITEMS"):
        save_provider_items([env_connection], path)
    assert ENV_LABEL not in path.read_text(encoding="utf-8")
    assert path.read_bytes() == original


# -- normal behaviour when no override is set ---------------------------------


def test_normal_editing_is_unchanged_when_no_override_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PC_AGENT_PROVIDERS__ITEMS", raising=False)
    monkeypatch.delenv("PC_AGENT_PROVIDERS", raising=False)
    path = tmp_path / "config.json"
    _write_file(path)
    store = InMemoryCredentialStore()
    ctl = SettingsController(path, CredentialService(store))

    assert ctl.provider_list_locked() == ()
    ctl.add_provider("openai")
    ctl.save_api_key("openai-default", KEY)
    monkeypatch.setattr(
        sc,
        "run_connection_test",
        lambda *_a, **_k: ConnectionTestResult(status="ok", message="ok", models=("gpt-x",)),
    )
    ctl.test_connection("openai-default")
    ctl.choose_model("openai-default", "gpt-x")
    ctl.set_primary("openai-default")
    saved = json.loads(path.read_text(encoding="utf-8"))["providers"]["items"]
    assert saved[0]["id"] == "openai-default"
    assert saved[0]["routing_models"] == ["gpt-x"]
    assert saved[0]["credential_ref"] is not None
    assert KEY not in path.read_text(encoding="utf-8")


def test_unrelated_override_keeps_editing_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PC_AGENT_PROVIDERS__SELECTION__MODE", "auto")
    path = tmp_path / "config.json"
    _write_file(path)
    ctl = SettingsController(path, CredentialService(InMemoryCredentialStore()))

    assert ctl.provider_list_locked() == ()
    ctl.add_provider("openai")
    assert "selection" not in json.loads(path.read_text(encoding="utf-8"))["providers"]


def test_refusal_message_is_the_same_text_the_dialog_shows() -> None:
    names = ("PC_AGENT_PROVIDERS__ITEMS",)
    text = sc.provider_list_locked_message(names)
    assert "PC_AGENT_PROVIDERS__ITEMS" in text
    assert "read-only" in text
