"""F1 regression: a failed key replacement keeps or restores the previous secret.

Uses only the in-memory credential store. No real key, no real Credential Manager.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import pc_agent.ui.settings_controller as sc
from pc_agent.errors import ConfigError
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.errors import CredentialError
from pc_agent.providers.setup import SetupError
from pc_agent.ui.settings_controller import SettingsController

OPENAI = "openai-default"
KEY_OLD = "sk-OLD-" + "a" * 30
KEY_NEW = "sk-NEW-" + "b" * 30


class _ScriptedStore(InMemoryCredentialStore):
    """In-memory store whose N-th write (1-based) fails when listed."""

    def __init__(self, fail_writes: frozenset[int] = frozenset()) -> None:
        super().__init__()
        self._fail_writes = fail_writes
        self.write_count = 0

    def store(self, ref: str, secret: str) -> None:
        self.write_count += 1
        if self.write_count in self._fail_writes:
            raise CredentialError("injected write failure", ref=ref)
        super().store(ref, secret)


def _controller(
    tmp_path: Path, store: InMemoryCredentialStore
) -> tuple[SettingsController, CredentialService, Path]:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    creds = CredentialService(store)
    ctl = SettingsController(path, creds)
    ctl.add_provider("openai")
    ctl.save_api_key(OPENAI, KEY_OLD)
    return ctl, creds, path


def _ref(path: Path) -> str:
    return json.loads(path.read_text(encoding="utf-8"))["providers"]["items"][0]["credential_ref"]


def _no_secret_in(text: str) -> None:
    assert KEY_OLD not in text
    assert KEY_NEW not in text
    assert "sk-" not in text


def test_successful_replacement_keeps_the_ref_and_stores_the_new_key(tmp_path: Path) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)

    ctl.replace_api_key(OPENAI, KEY_NEW)

    assert _ref(path) == ref
    assert creds.preflight(ref) == KEY_NEW


def test_failed_config_save_restores_the_previous_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    assert "still in use" in str(info.value)
    assert creds.preflight(ref) == KEY_OLD  # previous key restored under the same ref
    assert _ref(path) == ref
    _no_secret_in(str(info.value))
    assert info.value.__cause__ is None  # no chained exception carrying detail
    captured = capsys.readouterr()
    _no_secret_in(captured.out + captured.err)


def test_restore_failure_reports_that_reentry_is_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Write 1 is the save of KEY_OLD in setup; write 2 is the new key; write 3 is the restore.
    store = _ScriptedStore(fail_writes=frozenset({3}))
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "could not be restored" in message
    assert "Re-enter the API key" in message
    assert "same reference" in message
    _no_secret_in(message)
    assert creds.preflight(ref) == KEY_NEW  # the new key is the one stored
    assert _ref(path) == ref


def test_unreadable_previous_key_refuses_before_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    writes_before = store.write_count
    store._fail_next_reads = 1  # the next read of the previous secret fails

    saved: list[bool] = []
    monkeypatch.setattr(sc, "save_provider_items", lambda *a, **k: saved.append(True))
    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    assert "could not be read" in str(info.value)
    assert "Nothing was changed" in str(info.value)
    assert store.write_count == writes_before  # nothing written to the store
    assert saved == []  # nothing written to the configuration
    assert creds.preflight(ref) == KEY_OLD
    # A failed read of the previous secret is not a store outage signal.
    assert creds.consecutive_read_failures == 0
    _no_secret_in(str(info.value))


def test_restore_of_an_absent_previous_secret_removes_the_new_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    ctl, _creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    store.delete(ref)  # the config refers to a ref with no stored secret (dangling)

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    assert "not kept" in str(info.value)
    assert store.load(ref) is None  # no key left that the config did not expect
    _no_secret_in(str(info.value))


def test_invalid_replacement_key_is_refused_before_the_previous_key_is_touched(
    tmp_path: Path,
) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    writes_before = store.write_count

    with pytest.raises(SetupError):
        ctl.replace_api_key(OPENAI, "not-a-key")

    assert store.write_count == writes_before
    assert creds.preflight(ref) == KEY_OLD


def test_first_save_failure_still_deletes_the_new_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Unchanged behaviour for a first save (no previous key): the new key is removed.
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    creds = CredentialService(store)
    ctl = SettingsController(path, creds)
    ctl.add_provider("openai")

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError, match="not kept"):
        ctl.save_api_key(OPENAI, KEY_NEW)
    assert creds.list_refs() == []


# -- F-1: a failed rollback delete on first save is reported honestly ---------


class _DeleteRaises(InMemoryCredentialStore):
    """Writes succeed; every delete fails. Simulates a Credential Manager refusal."""

    def delete(self, ref: str) -> None:
        raise CredentialError("injected delete failure", ref=ref)


def test_first_save_rollback_delete_failure_is_reported_and_the_key_is_still_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _DeleteRaises()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    # The configuration failure and the surviving credential are both stated.
    assert "could not be saved" in message
    assert "could not be deleted" in message
    assert "may still be stored" in message
    assert "Credential Manager" in message
    assert "Remove it manually" in message
    # Never a claim of successful cleanup after a failed delete.
    assert "so the key was not kept." not in message
    assert "was deleted" not in message
    assert "removed" not in message.lower()
    assert store.list_refs() != []  # the credential really remains (the delete failed)
    _no_secret_in(message)
    assert info.value.__cause__ is None  # no chained detail
    captured = capsys.readouterr()
    _no_secret_in(captured.out + captured.err)


# -- Shared credential reference: replacement splits the connection (approved B) --

SHARED_REF = "cred_" + "a" * 32
OTHER = "other-conn"


class _RecordingStore(InMemoryCredentialStore):
    """Records every ref written, so a test can prove the shared ref was never written."""

    def __init__(self) -> None:
        super().__init__()
        self.stored_refs: list[str] = []

    def store(self, ref: str, secret: str) -> None:
        self.stored_refs.append(ref)
        super().store(ref, secret)


def _shared_config(
    tmp_path: Path, store: InMemoryCredentialStore, *, other_kind: str = "openai"
) -> tuple[SettingsController, Path]:
    """Connection OPENAI and OTHER reference one credential (hand-edited config)."""
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "items": [
                        {
                            "id": OPENAI,
                            "kind": "openai",
                            "label": "A",
                            "credential_ref": SHARED_REF,
                            "priority": 0,
                            "models": [],
                        },
                        {
                            "id": OTHER,
                            "kind": other_kind,
                            "label": "B",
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
    store.store(SHARED_REF, KEY_OLD)
    store.stored_refs.clear()  # only writes made by the operation under test are recorded
    return SettingsController(path, CredentialService(store)), path


def _refs_in_file(path: Path) -> dict[str, str]:
    items = json.loads(path.read_text(encoding="utf-8"))["providers"]["items"]
    return {item["id"]: item["credential_ref"] for item in items}


def test_shared_reference_replacement_within_the_same_provider_keeps_the_other_key(
    tmp_path: Path,
) -> None:
    store = _RecordingStore()
    ctl, path = _shared_config(tmp_path, store, other_kind="openai")

    ctl.replace_api_key(OPENAI, KEY_NEW)

    refs = _refs_in_file(path)
    assert refs[OTHER] == SHARED_REF
    assert refs[OPENAI] != SHARED_REF  # the edited connection has its own reference
    assert store.load(SHARED_REF) == KEY_OLD  # the other connection's key is untouched
    assert store.load(refs[OPENAI]) == KEY_NEW
    assert SHARED_REF not in store.stored_refs  # the shared credential was never written


def test_shared_reference_replacement_across_providers_keeps_the_other_key(
    tmp_path: Path,
) -> None:
    store = _RecordingStore()
    # The other connection is a quarantined Anthropic connection (not routable here).
    ctl, path = _shared_config(tmp_path, store, other_kind="anthropic")

    ctl.replace_api_key(OPENAI, KEY_NEW)

    refs = _refs_in_file(path)
    assert refs[OTHER] == SHARED_REF
    assert store.load(SHARED_REF) == KEY_OLD  # the other provider's key is not overwritten
    assert store.load(refs[OPENAI]) == KEY_NEW
    assert SHARED_REF not in store.stored_refs


def test_config_save_failure_on_a_shared_reference_preserves_the_original_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _RecordingStore()
    ctl, path = _shared_config(tmp_path, store)
    before = path.read_bytes()

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError):
        ctl.replace_api_key(OPENAI, KEY_NEW)

    assert path.read_bytes() == before  # the configuration is unchanged
    assert store.load(SHARED_REF) == KEY_OLD  # the original shared credential survives
    assert store.list_refs() == [SHARED_REF]  # the newly created credential was deleted
    assert SHARED_REF not in store.stored_refs  # never overwritten during the operation


def test_failed_cleanup_of_the_new_credential_is_reported_accurately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _RecordingDeleteRaises(_RecordingStore):
        def delete(self, ref: str) -> None:  # every delete fails: the new credential stays
            raise CredentialError("injected delete failure", ref=ref)

    store = _RecordingDeleteRaises()
    ctl, path = _shared_config(tmp_path, store)
    before = path.read_bytes()

    def refuse(*_: object, **__: object) -> None:
        raise ConfigError("disk full")

    monkeypatch.setattr(sc, "save_provider_items", refuse)
    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "could not be deleted" in message
    assert "may still be stored" in message
    assert "was deleted" not in message
    _no_secret_in(message)
    assert path.read_bytes() == before
    assert store.load(SHARED_REF) == KEY_OLD  # the original shared credential survives
    assert len(store.list_refs()) == 2  # the new credential remains, and is reported as such


def test_unshared_replacement_still_rotates_in_place_with_no_new_reference(
    tmp_path: Path,
) -> None:
    store = _RecordingStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    ctl.save_api_key(OPENAI, KEY_OLD)
    ref = _ref(path)
    store.stored_refs.clear()

    ctl.replace_api_key(OPENAI, KEY_NEW)

    assert _ref(path) == ref
    assert store.stored_refs == [ref]  # rotated in place; no second reference created
    assert store.list_refs() == [ref]
