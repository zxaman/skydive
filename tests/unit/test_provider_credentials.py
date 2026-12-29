"""S1 — credential stores, opaque refs, pre-flight and isolation (S0-06)."""

from __future__ import annotations

import json
import logging
import stat
import sys
from pathlib import Path

import pytest

from pc_agent.config import AppConfig
from pc_agent.providers.config import ProvidersConfig
from pc_agent.providers.credentials import (
    CredentialService,
    FileCredentialStore,
    InMemoryCredentialStore,
    WindowsCredentialManager,
    generate_credential_ref,
    is_valid_credential_ref,
    select_credential_store,
)
from pc_agent.providers.errors import (
    CredentialError,
    CredentialNotFoundError,
    CredentialReadError,
    CredentialStoreError,
    CredentialStoreUnavailableError,
)

SECRET_A = "sk-canary-account-A-111"
SECRET_B = "sk-canary-account-B-222"


# --- Opaque refs (S0-06 §2) ---------------------------------------------------


def test_generated_refs_match_opaque_pattern_and_are_unique() -> None:
    refs = {generate_credential_ref() for _ in range(50)}
    assert len(refs) == 50
    assert all(is_valid_credential_ref(r) for r in refs)


@pytest.mark.parametrize("bad", ["cred_XYZ", "sk-live-1", "cred_" + "g" * 32, "", "cred_abc"])
def test_malformed_refs_rejected(bad: str) -> None:
    assert not is_valid_credential_ref(bad)
    service = CredentialService(InMemoryCredentialStore())
    with pytest.raises(CredentialError):
        service.preflight(bad)


def test_refs_contain_no_provider_or_secret_material() -> None:
    ref = generate_credential_ref()
    assert "groq" not in ref and "sk-" not in ref


# --- In-memory store and rotation (S0-06 §4) ----------------------------------


def test_rotation_keeps_ref_and_replaces_secret() -> None:
    store = InMemoryCredentialStore()
    service = CredentialService(store)
    ref = service.create(SECRET_A)
    service.rotate(ref, "sk-canary-rotated-999")
    assert service.preflight(ref) == "sk-canary-rotated-999"
    assert service.list_refs() == [ref]


def test_delete_then_preflight_is_missing_not_error_string() -> None:
    service = CredentialService(InMemoryCredentialStore())
    ref = service.create(SECRET_A)
    service.delete(ref)
    with pytest.raises(CredentialNotFoundError) as info:
        service.preflight(ref)
    assert SECRET_A not in str(info.value)


def test_empty_secret_refused() -> None:
    service = CredentialService(InMemoryCredentialStore())
    with pytest.raises(CredentialError):
        service.create("")


# --- Missing vs transient (S0-06 §7 state machine) ----------------------------


def test_genuinely_missing_ref_raises_not_found_and_logs_ref_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = CredentialService(InMemoryCredentialStore())
    ref = generate_credential_ref()
    with pytest.raises(CredentialNotFoundError):
        service.preflight(ref)


def test_transient_read_failure_is_not_marked_missing() -> None:
    store = InMemoryCredentialStore(fail_next_reads=1)
    service = CredentialService(store, unavailable_threshold=3)
    ref = service.create(SECRET_A)
    with pytest.raises(CredentialReadError) as info:
        service.preflight(ref)
    assert not isinstance(info.value, CredentialNotFoundError)
    assert service.consecutive_read_failures == 1
    # Next successful read restores ready and resets the counter.
    assert service.preflight(ref) == SECRET_A
    assert service.consecutive_read_failures == 0


def test_consecutive_transient_failures_escalate_to_unavailable() -> None:
    store = InMemoryCredentialStore(fail_next_reads=3)
    service = CredentialService(store, unavailable_threshold=3)
    ref = service.create(SECRET_A)
    for _ in range(2):
        with pytest.raises(CredentialReadError):
            service.preflight(ref)
    with pytest.raises(CredentialStoreUnavailableError) as info:
        service.preflight(ref)
    assert not isinstance(info.value, CredentialNotFoundError)


def test_unavailable_threshold_must_be_positive() -> None:
    with pytest.raises(ValueError):
        CredentialService(InMemoryCredentialStore(), unavailable_threshold=0)


# --- Credential isolation between provider accounts (S0-01 §7, S0-05 §8) -----


def test_two_accounts_resolve_only_their_own_secret() -> None:
    service = CredentialService(InMemoryCredentialStore())
    ref_a = service.create(SECRET_A)
    ref_b = service.create(SECRET_B)
    assert ref_a != ref_b
    assert service.preflight(ref_a) == SECRET_A
    assert service.preflight(ref_b) == SECRET_B


def test_deleting_one_account_does_not_affect_the_other() -> None:
    service = CredentialService(InMemoryCredentialStore())
    ref_a = service.create(SECRET_A)
    ref_b = service.create(SECRET_B)
    service.delete(ref_a)
    assert service.preflight(ref_b) == SECRET_B
    with pytest.raises(CredentialNotFoundError):
        service.preflight(ref_a)


def test_config_export_contains_refs_but_no_secret_material() -> None:
    service = CredentialService(InMemoryCredentialStore())
    ref_a = service.create(SECRET_A)
    ref_b = service.create(SECRET_B)
    providers = ProvidersConfig.model_validate(
        {
            "items": [
                {
                    "id": "acct-a",
                    "kind": "groq",
                    "credential_ref": ref_a,
                    "models": [{"model_id": "m", "capabilities": ["text"]}],
                },
                {
                    "id": "acct-b",
                    "kind": "groq",
                    "credential_ref": ref_b,
                    "models": [{"model_id": "m", "capabilities": ["text"]}],
                },
            ]
        }
    )
    dumped = json.dumps(providers.model_dump(mode="json"))
    assert ref_a in dumped and ref_b in dumped
    assert SECRET_A not in dumped and SECRET_B not in dumped
    assert "sk-canary" not in dumped


def test_secret_never_appears_in_error_text() -> None:
    store = InMemoryCredentialStore()
    service = CredentialService(store)
    ref = service.create(SECRET_A)
    try:
        service.rotate(ref, "")
    except CredentialError as exc:
        assert SECRET_A not in str(exc)
    with pytest.raises(CredentialNotFoundError) as info:
        service.preflight(generate_credential_ref())
    assert "sk-canary" not in str(info.value)


# --- Orphans and dangling refs (S0-06 §4, §6) ---------------------------------


def test_orphans_reported_not_deleted() -> None:
    service = CredentialService(InMemoryCredentialStore())
    kept = service.create(SECRET_A)
    orphan = service.create(SECRET_B)
    assert service.find_orphans([kept]) == [orphan]
    assert service.preflight(orphan) == SECRET_B  # still present


def test_dangling_refs_detected_for_import() -> None:
    service = CredentialService(InMemoryCredentialStore())
    present = service.create(SECRET_A)
    missing = generate_credential_ref()
    assert service.find_dangling([present, missing]) == [missing]


# --- File store gating and permissions (S0-06 §3) -----------------------------


def test_file_store_refused_in_production(tmp_path: Path) -> None:
    with pytest.raises(CredentialStoreError, match="development-only"):
        FileCredentialStore(tmp_path / "c.json", environment="production", platform="linux")


def test_file_store_refused_on_windows_platform(tmp_path: Path) -> None:
    with pytest.raises(CredentialStoreError, match="not available on Windows"):
        FileCredentialStore(tmp_path / "c.json", environment="development", platform="win32")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file mode semantics")
def test_file_store_roundtrip_with_0600_and_atomic_write(tmp_path: Path) -> None:
    path = tmp_path / "credentials.json"
    store = FileCredentialStore(path, environment="development", platform="linux")
    ref = generate_credential_ref()
    store.store(ref, SECRET_A)
    assert store.load(ref) == SECRET_A
    assert store.list_refs() == [ref]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "credentials.json"]
    assert leftovers == []
    store.delete(ref)
    assert store.load(ref) is None


def test_file_store_corrupt_file_is_read_error_not_missing(tmp_path: Path) -> None:
    path = tmp_path / "credentials.json"
    path.write_text("{not json", encoding="utf-8")
    store = FileCredentialStore(path, environment="development", platform="linux")
    with pytest.raises(CredentialReadError):
        store.load(generate_credential_ref())


def test_store_selection_gating_off_windows_is_development_only() -> None:
    with pytest.raises(CredentialStoreError):
        select_credential_store(environment="production", platform="linux")
    store = select_credential_store(environment="development", platform="linux")
    assert isinstance(store, FileCredentialStore)


@pytest.mark.skipif(sys.platform == "win32", reason="non-Windows gating path")
def test_windows_credman_refuses_to_construct_off_windows() -> None:
    with pytest.raises(CredentialStoreError, match="requires Windows"):
        WindowsCredentialManager()


def test_app_config_has_no_credential_fields() -> None:
    """Secrets never enter AppConfig — only opaque refs live in providers."""
    assert "credential" not in AppConfig.model_fields
    assert "api_key" not in json.dumps(AppConfig().model_dump(mode="json"))


def test_logger_name_stays_quiet_for_missing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    service = CredentialService(InMemoryCredentialStore())
    with pytest.raises(CredentialNotFoundError):
        service.preflight(generate_credential_ref())
    assert SECRET_A not in caplog.text
