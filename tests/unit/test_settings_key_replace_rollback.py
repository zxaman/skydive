"""F1 regression: a failed key replacement keeps or restores the previous secret.

Uses only the in-memory credential store. No real key, no real Credential Manager.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import pc_agent.config.settings as settings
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


# --- F-5 v2: failed saves are classified by what the file shows afterwards -------


def _raiser(exc_type: type[Exception]) -> object:
    """Fails without writing the file, so the outcome is 'unchanged'."""

    def raise_it(*_: object, **__: object) -> None:
        raise exc_type("unexpected failure injected by the test")

    return raise_it


def _write_then_raise(payload: bytes) -> object:
    """Writes *payload* to the config file, then fails: the outcome is 'changed'."""

    def write_then_raise(_items: object, path: Path) -> None:
        path.write_bytes(payload)
        raise RuntimeError("unexpected failure after the file was written")

    return write_then_raise


def _save_then_raise(real: object) -> object:
    """Runs the real save (the file is written), then fails."""

    def save_then_raise(items: object, path: Path) -> None:
        real(items, path)  # type: ignore[operator]
        raise RuntimeError("unexpected failure after the file was written")

    return save_then_raise


def _make_legacy(path: Path) -> None:
    """Make the file pre-A1 (role field, no failover) so the next save migrates it."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["providers"].pop("failover", None)
    doc["providers"]["items"][0]["role"] = "primary"
    path.write_text(json.dumps(doc), encoding="utf-8")
    # Setup only: an earlier save wrote a backup of a different file. Remove it so the next
    # migration writes its own backup of this legacy content.
    path.with_name(path.name + ".pre-a1.bak").unlink(missing_ok=True)


def _fail_second_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first validation (before the write) passes; the re-validation after the replace
    fails. This is the A1 section 7.4 step 7 failure."""
    real = settings._validate_providers_section
    calls = {"n": 0}

    def validate(section: object) -> None:
        calls["n"] += 1
        real(section)  # type: ignore[operator]
        if calls["n"] == 2:
            raise ValueError("injected re-validation failure")

    monkeypatch.setattr(settings, "_validate_providers_section", validate)


def _ref_in_file(path: Path) -> str | None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc["providers"]["items"][0].get("credential_ref")


@pytest.mark.parametrize("exc_type", [RuntimeError, ValueError])
def test_f5_unexpected_save_failure_on_replacement_restores_the_previous_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exc_type: type[Exception],
) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    cfg_before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(sc, "save_provider_items", _raiser(exc_type))

    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "previous API key is still in use" in message  # the file was not written
    assert "could not be confirmed" not in message
    assert creds.preflight(ref) == KEY_OLD
    assert path.read_text(encoding="utf-8") == cfg_before
    _no_secret_in(message)
    _no_secret_in(caplog.text)


@pytest.mark.parametrize("exc_type", [RuntimeError, ValueError])
def test_f5_unexpected_save_failure_on_first_save_deletes_the_new_credential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exc_type: type[Exception],
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    monkeypatch.setattr(sc, "save_provider_items", _raiser(exc_type))

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "not kept" in message  # the file was not written, so this is accurate
    assert store.list_refs() == []  # no orphan credential left behind
    _no_secret_in(message)
    _no_secret_in(caplog.text)


def test_f5_unexpected_restore_failure_is_reported_as_re_entry_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Writes: 1 = initial OLD key, 2 = NEW key rotated in place, 3 = restore (fails).
    store = _ScriptedStore(fail_writes=frozenset({3}))
    ctl, _creds, _path = _controller(tmp_path, store)
    monkeypatch.setattr(sc, "save_provider_items", _raiser(RuntimeError))

    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "could not be restored" in message
    assert "Re-enter the API key" in message
    _no_secret_in(message)


def test_f7_uncertain_restore_failure_says_the_key_may_be_stored_and_not_to_re_enter_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Writes: 1 = OLD key at setup, 2 = NEW key rotated in place, 3 = restore (fails).
    # The failed save writes a file whose bytes differ from the original, so the outcome is
    # "changed" (uncertain), not "unchanged".
    store = _ScriptedStore(fail_writes=frozenset({3}))
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    payload = _doc_with_items([{"id": OPENAI, "credential_ref": ref}])
    monkeypatch.setattr(sc, "save_provider_items", _write_then_raise(payload))

    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "could not be confirmed as saved" in message
    assert "could not be restored" in message
    assert "may still be stored" in message
    assert "Check the provider settings and verify the API key before use." in message
    assert "Re-enter" not in message
    assert "re-enter" not in message.lower()
    assert "config.json.pre-a1.bak" in message  # backup note kept
    _no_secret_in(message)
    assert creds.preflight(ref) == KEY_NEW  # the new key is the one stored
    assert _ref(path) == ref  # the configuration refers to the same reference


def test_f5_unexpected_delete_failure_keeps_the_stored_key_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    creds = CredentialService(store)
    ctl = SettingsController(path, creds)
    ctl.add_provider("openai")
    monkeypatch.setattr(sc, "save_provider_items", _raiser(RuntimeError))
    monkeypatch.setattr(creds, "delete", _raiser(RuntimeError))

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    # Never reports a clean rollback when the credential may still be stored (F-1).
    message = str(info.value)
    assert "may still be stored" in message
    _no_secret_in(message)


def test_f5b_migration_validation_failure_after_replace_keeps_the_credential_the_config_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # First save of a new key on a pre-A1 file: the migration writes, then re-validation fails.
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    _make_legacy(path)
    _fail_second_validation(monkeypatch)

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    ref = _ref_in_file(path)
    assert ref is not None  # the migrated file was written with the new reference
    assert store.list_refs() == [ref]  # the credential is kept, not deleted
    assert "The new key was kept" in message
    assert "Nothing was changed" not in message
    assert "not kept" not in message
    assert "config.json.pre-a1.bak" in message  # A1 section 7.4 step 7
    assert (tmp_path / "config.json.pre-a1.bak").exists()
    _no_secret_in(message)
    _no_secret_in(caplog.text)


def test_f5b_credential_is_retained_when_the_configuration_references_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    real = sc.save_provider_items
    monkeypatch.setattr(sc, "save_provider_items", _save_then_raise(real))

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    ref = _ref_in_file(path)
    assert ref is not None and store.list_refs() == [ref]
    assert "The new key was kept" in str(info.value)
    _no_secret_in(str(info.value))


def test_f5b_credential_is_deleted_when_the_configuration_does_not_reference_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    # A readable configuration that holds the providers section but not this connection.
    empty_providers = {"app_name": "y", "providers": {"failover": {"enabled": False}, "items": []}}
    monkeypatch.setattr(
        sc, "save_provider_items", _write_then_raise(json.dumps(empty_providers).encode())
    )

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    assert store.list_refs() == []  # readable, and not referenced: safe to delete
    assert "removed where possible" in str(info.value)
    _no_secret_in(str(info.value))


def test_f5b_unreadable_configuration_reports_an_unknown_outcome_and_keeps_the_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    monkeypatch.setattr(sc, "save_provider_items", _write_then_raise(b"{not valid json"))

    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "state is unknown" in message
    assert "The new key was kept" in message
    assert len(store.list_refs()) == 1  # kept: the configuration could not be checked
    _no_secret_in(message)


def test_f5b_migration_failure_after_replace_on_replacement_restores_the_previous_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    ctl, creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    _make_legacy(path)
    _fail_second_validation(monkeypatch)

    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    message = str(info.value)
    assert "previous API key was put back" in message
    assert "config.json.pre-a1.bak" in message
    assert creds.preflight(ref) == KEY_OLD  # same reference, so the config stays valid
    _no_secret_in(message)


def test_f5b_migration_failure_after_replace_keeps_the_new_key_when_no_previous_key_existed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    ctl, _creds, path = _controller(tmp_path, store)
    ref = _ref(path)
    store.delete(ref)  # dangling reference: the configuration names a ref with no secret
    _make_legacy(path)
    _fail_second_validation(monkeypatch)

    with pytest.raises(SetupError) as info:
        ctl.replace_api_key(OPENAI, KEY_NEW)

    # Deleting the new key here would leave the migrated configuration pointing at nothing.
    assert "The new key was kept" in str(info.value)
    assert store.load(ref) == KEY_NEW
    _no_secret_in(str(info.value))


def test_f5c_default_config_path_save_does_not_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Production wiring passes no path. The save must use the default file, not fail first.
    default_path = tmp_path / "config.json"
    default_path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    monkeypatch.setattr(sc, "config_file_path", lambda: default_path)
    monkeypatch.setattr(settings, "config_file_path", lambda: default_path)
    store = _ScriptedStore()
    ctl = SettingsController(None, CredentialService(store))

    ctl.add_provider("openai")
    ctl.save_api_key(OPENAI, KEY_OLD)

    ref = _ref(default_path)
    assert store.load(ref) == KEY_OLD


def test_f5d_other_config_writers_still_raise_setup_error_when_the_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # add_provider, set_primary and the others call the same persist path. They must still
    # raise SetupError, which is what the Settings dialog catches.
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(_ScriptedStore()))
    monkeypatch.setattr(sc, "save_provider_items", _raiser(RuntimeError))

    with pytest.raises(SetupError):
        ctl.add_provider("openai")


# --- F-5 v2.1: duplicate and malformed entries must never allow deletion ---------------


def _doc_with_items(items: list[object]) -> bytes:
    return json.dumps(
        {"app_name": "y", "providers": {"failover": {"enabled": False}, "items": items}}
    ).encode("utf-8")


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        # Duplicate ID: first entry names another credential, second names the new one.
        (
            [
                {"id": OPENAI, "credential_ref": "cred_other"},
                {"id": OPENAI, "credential_ref": "NEW"},
            ],
            "referenced",
        ),
        # Duplicate ID: first entry names the new credential, second names another.
        (
            [
                {"id": OPENAI, "credential_ref": "NEW"},
                {"id": OPENAI, "credential_ref": "cred_other"},
            ],
            "referenced",
        ),
        # Duplicate ID, both entries name the new credential.
        (
            [{"id": OPENAI, "credential_ref": "NEW"}, {"id": OPENAI, "credential_ref": "NEW"}],
            "referenced",
        ),
        # Duplicate ID, neither names the new credential: ambiguous, so kept.
        (
            [
                {"id": OPENAI, "credential_ref": "cred_a"},
                {"id": OPENAI, "credential_ref": "cred_b"},
            ],
            "unknown",
        ),
        # Duplicate ID where one entry has no reference: ambiguous, so kept.
        (
            [{"id": OPENAI, "credential_ref": None}, {"id": OPENAI, "credential_ref": "cred_b"}],
            "unknown",
        ),
        # A malformed entry (not an object) could hide a reference: kept.
        ([42, {"id": "other", "credential_ref": "cred_x"}], "unknown"),
        # A malformed ID on any entry: kept.
        ([{"id": 7, "credential_ref": "NEW"}], "unknown"),
        # A malformed reference on the only matching entry: kept.
        ([{"id": OPENAI, "credential_ref": 5}], "unknown"),
        # One entry, naming another credential: safe to delete the new one.
        ([{"id": OPENAI, "credential_ref": "cred_other"}], "not_referenced"),
        # Connection absent from the file: safe to delete.
        ([{"id": "other", "credential_ref": "cred_x"}], "not_referenced"),
        # Items is not a list: kept.
        ({"id": OPENAI}, "unknown"),
    ],
)
def test_f5e_reference_on_disk_inspects_every_entry(
    tmp_path: Path, items: object, expected: str
) -> None:
    path = tmp_path / "config.json"
    if isinstance(items, list):
        path.write_bytes(_doc_with_items(items))
    else:
        path.write_bytes(json.dumps({"providers": {"items": items}}).encode("utf-8"))
    assert sc._reference_on_disk(path, OPENAI, "NEW") == expected


def test_f5e_missing_file_is_not_referenced(tmp_path: Path) -> None:
    assert sc._reference_on_disk(tmp_path / "absent.json", OPENAI, "NEW") == "not_referenced"


def test_f5e_duplicate_id_that_references_the_new_key_keeps_it_on_failed_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Before the fix, the first duplicate (cred_other) was read and the new key was deleted,
    # although the file also names it in the second duplicate.
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")

    def write_duplicates_then_fail(items: object, target: Path) -> None:
        new_ref = next(c for c in items if c.id == OPENAI).credential_ref  # type: ignore[attr-defined]
        target.write_bytes(
            _doc_with_items(
                [
                    {"id": OPENAI, "credential_ref": "cred_other"},
                    {"id": OPENAI, "credential_ref": new_ref},
                ]
            )
        )
        raise RuntimeError("unexpected failure after the file was written")

    monkeypatch.setattr(sc, "save_provider_items", write_duplicates_then_fail)
    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    assert "The new key was kept" in str(info.value)
    assert len(store.list_refs()) == 1  # the new credential is still stored
    _no_secret_in(str(info.value))


def test_f5e_ambiguous_duplicates_on_failed_save_keep_the_key_and_report_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")
    monkeypatch.setattr(
        sc,
        "save_provider_items",
        _write_then_raise(
            _doc_with_items(
                [
                    {"id": OPENAI, "credential_ref": "cred_a"},
                    {"id": OPENAI, "credential_ref": "cred_b"},
                ]
            )
        ),
    )
    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    assert "state is unknown" in str(info.value)
    assert len(store.list_refs()) == 1  # kept, not deleted


# --- F-5 v2.2: any valid entry naming the new credential keeps it, whatever its connection ---


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        # A different connection references the new credential.
        ([{"id": "other", "credential_ref": "NEW"}], "referenced"),
        # Two connections share the new credential.
        (
            [
                {"id": OPENAI, "credential_ref": "NEW"},
                {"id": "other", "credential_ref": "NEW"},
            ],
            "referenced",
        ),
        # The target names another credential, while a different connection names the new one.
        (
            [
                {"id": OPENAI, "credential_ref": "cred_other"},
                {"id": "other", "credential_ref": "NEW"},
            ],
            "referenced",
        ),
        # No connection names the new credential: deletion remains safe.
        (
            [
                {"id": OPENAI, "credential_ref": None},
                {"id": "other", "credential_ref": "cred_b"},
            ],
            "not_referenced",
        ),
        (
            [
                {"id": OPENAI, "credential_ref": "cred_a"},
                {"id": "other", "credential_ref": "cred_b"},
            ],
            "not_referenced",
        ),
        # Malformed entries: unknown, even when a valid entry names the new credential.
        ([{"id": "other", "credential_ref": "NEW"}, 42], "unknown"),
        (
            [
                {"id": "other", "credential_ref": "NEW"},
                {"id": 7, "credential_ref": "cred_b"},
            ],
            "unknown",
        ),
        (
            [
                {"id": "other", "credential_ref": "NEW"},
                {"id": "x", "credential_ref": 5},
            ],
            "unknown",
        ),
        (
            [
                {"id": "other", "credential_ref": "cred_b"},
                {"id": "x", "credential_ref": ["NEW"]},
            ],
            "unknown",
        ),
    ],
)
def test_f5f_any_valid_entry_naming_the_new_credential_is_referenced(
    tmp_path: Path, items: list[object], expected: str
) -> None:
    path = tmp_path / "config.json"
    path.write_bytes(_doc_with_items(items))
    assert sc._reference_on_disk(path, OPENAI, "NEW") == expected


def test_f5f_valid_entries_with_null_or_absent_credential_ref_are_not_referenced(
    tmp_path: Path,
) -> None:
    # Several valid connections, none holding a credential: null and absent are both valid, so
    # the result is "not_referenced", not "unknown" (malformed).
    path = tmp_path / "config.json"
    path.write_bytes(
        _doc_with_items(
            [
                {"id": OPENAI, "credential_ref": None},
                {"id": "other", "credential_ref": None},
                {"id": "third"},
            ]
        )
    )
    assert sc._reference_on_disk(path, OPENAI, "NEW") == "not_referenced"


def test_f5f_credential_referenced_by_another_connection_is_kept_on_failed_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The file written by the failed save names the new credential only through another
    # connection. Before the fix, the target connection was the only one checked, so the
    # credential was deleted.
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    ctl.add_provider("openai")

    def write_other_connection_then_fail(items: object, target: Path) -> None:
        new_ref = next(c for c in items if c.id == OPENAI).credential_ref  # type: ignore[attr-defined]
        target.write_bytes(_doc_with_items([{"id": "other", "credential_ref": new_ref}]))
        raise RuntimeError("unexpected failure after the file was written")

    monkeypatch.setattr(sc, "save_provider_items", write_other_connection_then_fail)
    with pytest.raises(SetupError) as info:
        ctl.save_api_key(OPENAI, KEY_NEW)

    assert "The new key was kept" in str(info.value)
    assert len(store.list_refs()) == 1  # the credential another connection names is still stored
    _no_secret_in(str(info.value))


def test_f5f_shared_credential_survives_a_failed_save_of_one_sharing_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Real path, no injected file contents: two connections share one credential. The second
    # connection's save fails; the shared credential must survive, and both connections must
    # still reference it.
    store = _ScriptedStore()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_name": "x"}), encoding="utf-8")
    ctl = SettingsController(path, CredentialService(store))
    first = ctl.add_provider("openai")
    ctl.save_api_key(first, KEY_OLD)
    shared_ref = ctl.load().items[0].credential_ref
    assert shared_ref is not None
    # add_provider allows one connection per kind, so the second connection is a copy of the
    # first with its own ID. Setup only: both connections now name the same credential.
    second = "openai-second"
    copy = ctl.load().items[0].model_copy(update={"id": second, "credential_ref": shared_ref})
    sc.save_provider_items([*ctl.load().items, copy], path)

    monkeypatch.setattr(sc, "save_provider_items", _raiser(RuntimeError))
    with pytest.raises(SetupError):
        ctl.save_api_key(second, KEY_NEW)

    assert store.list_refs() == [shared_ref]  # only the new, unused credential was removed
    assert store.load(shared_ref) == KEY_OLD
    refs = [
        item["credential_ref"]
        for item in json.loads(path.read_text(encoding="utf-8"))["providers"]["items"]
    ]
    assert refs == [shared_ref, shared_ref]
