"""A1 configuration migration: fixtures and acceptance tests AC-1.1 to AC-1.10 (S1.1). Offline.

No Credential Manager, no network, no real keys. Every test uses ``tmp_path``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from pc_agent.config.settings import AppConfig, save_provider_items
from pc_agent.errors import ConfigError
from pc_agent.providers import migration
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig, primary_connection
from pc_agent.providers.migration import (
    MigrationError,
    backup_path_for,
    migrate_providers_payload,
    restore_pre_a1_backup,
)

BACKUP = "config.json.pre-a1.bak"


def _conn(cid: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": cid,
        "kind": "openai",
        "label": cid.title(),
        "credential_ref": "cred_" + "0" * 32,
        "models": [],
    }
    base.update(extra)
    return base


def _doc(providers: dict[str, Any]) -> dict[str, Any]:
    return {"providers": providers}


def _write(path: Path, document: dict[str, Any]) -> bytes:
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


# -- AC-1.1 M2 shapes migrate to the expected ordering and priorities -----------

# (name, raw providers section, expected ordered (id, priority) for enabled routable)
M2_FIXTURES: list[tuple[str, dict[str, Any], list[tuple[str, int]]]] = [
    (
        "one_primary",
        {"items": [_conn("a", role="primary", selected_model="m1")]},
        [("a", 0)],
    ),
    (
        "primary_second_of_three",
        {
            "items": [
                _conn("a", role="secondary"),
                _conn("b", role="primary"),
                _conn("c", role="secondary"),
            ]
        },
        [("b", 0), ("a", 1), ("c", 2)],
    ),
    (
        "primary_disabled",
        {
            "items": [
                _conn("a", role="primary", enabled=False),
                _conn("b", role="secondary"),
            ]
        },
        [("b", 0)],
    ),
    (
        "two_role_primaries",
        {"items": [_conn("a", role="primary"), _conn("b", role="primary")]},
        [("a", 0), ("b", 1)],
    ),
    (
        "selected_model_alone",
        {"items": [_conn("a", selected_model="gpt-x")]},
        [("a", 0)],
    ),
    (
        "selected_model_with_routing_models",
        {"items": [_conn("a", selected_model="y", routing_models=["x"])]},
        [("a", 0)],
    ),
    (
        "no_failover_key",
        {"items": [_conn("a", role="primary")]},
        [("a", 0)],
    ),
    (
        "legacy_active_key",
        {
            "items": [_conn("a"), _conn("b")],
            "active": {"connection_id": "b", "model_id": "gpt-x"},
        },
        [("b", 0), ("a", 1)],
    ),
    (
        "quarantined_kind_is_not_renumbered",
        {
            "items": [
                _conn("a", role="primary", priority=7),
                _conn("old", kind="anthropic", role="secondary", priority=3),
            ]
        },
        [("a", 0)],
    ),
]


@pytest.mark.parametrize(("name", "raw", "expected"), M2_FIXTURES, ids=[f[0] for f in M2_FIXTURES])
def test_m2_shapes_migrate_to_the_expected_order(
    tmp_path: Path, name: str, raw: dict[str, Any], expected: list[tuple[str, int]]
) -> None:
    migrated, _report = migrate_providers_payload(raw)
    cfg = ProvidersConfig.model_validate(migrated)
    routable = sorted(
        (c for c in cfg.items if c.kind == "openai" and c.enabled), key=lambda c: c.priority
    )
    assert [(c.id, c.priority) for c in routable] == expected
    assert "role" not in json.dumps(migrated)
    assert "active" not in migrated
    assert "selected_model" not in json.dumps(migrated)


def test_selected_model_moves_to_routing_models_with_prepend() -> None:
    migrated, _ = migrate_providers_payload(
        {"items": [_conn("a", selected_model="y", routing_models=["x"])]}
    )
    assert migrated["items"][0]["routing_models"] == ["y", "x"]
    unchanged, _ = migrate_providers_payload(
        {"items": [_conn("a", selected_model="x", routing_models=["x", "z"])]}
    )
    assert unchanged["items"][0]["routing_models"] == ["x", "z"]


def test_missing_failover_becomes_disabled() -> None:
    migrated, _ = migrate_providers_payload({"items": []})
    assert migrated["failover"] == {"enabled": False}


def test_quarantined_connection_is_kept_verbatim_apart_from_role() -> None:
    raw = {"items": [_conn("old", kind="anthropic", role="secondary", priority=3, models=[])]}
    migrated, _ = migrate_providers_payload(raw)
    item = migrated["items"][0]
    assert item["kind"] == "anthropic"
    assert item["priority"] == 3
    assert item["credential_ref"] == raw["items"][0]["credential_ref"]
    assert "role" not in item


def test_extra_primary_demotion_is_reported_without_secrets() -> None:
    _migrated, report = migrate_providers_payload(
        {"items": [_conn("a", role="primary"), _conn("b", role="primary")]}
    )
    assert len(report) == 1
    assert "'b'" in report[0]
    assert "cred_" not in report[0]


# -- AC-1.2 idempotency ---------------------------------------------------------


@pytest.mark.parametrize(("name", "raw", "_expected"), M2_FIXTURES, ids=[f[0] for f in M2_FIXTURES])
def test_migrating_a_migrated_payload_changes_nothing(
    name: str, raw: dict[str, Any], _expected: list[tuple[str, int]]
) -> None:
    once, _ = migrate_providers_payload(copy.deepcopy(raw))
    twice, report = migrate_providers_payload(copy.deepcopy(once))
    assert twice == once
    assert report == ()


# -- AC-1.3 load never writes ---------------------------------------------------


def test_load_never_writes_to_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary", selected_model="m")]}))

    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("load must not write to disk")

    monkeypatch.setattr(migration, "atomic_write_bytes", _forbidden)
    monkeypatch.setattr(migration.os, "replace", _forbidden)
    cfg = AppConfig.load(path)
    assert primary_connection(cfg.providers.items) is not None
    assert path.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


# -- AC-1.4 first migrating save: exclusive backup, verified, then replace --------


def test_first_migrating_save_creates_a_verified_backup(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(
        path,
        _doc({"items": [_conn("a", role="primary", selected_model="m1")], "active": {}}),
    )
    cfg = AppConfig.load(path)
    save_provider_items(cfg.providers.items, path)
    assert (tmp_path / BACKUP).read_bytes() == original
    saved = json.loads(path.read_text(encoding="utf-8"))["providers"]
    assert "role" not in saved["items"][0]
    assert saved["items"][0]["routing_models"] == ["m1"]
    assert saved["failover"] == {"enabled": False}
    assert "active" not in saved


# -- AC-1.5 a different existing backup stops the migration -----------------------


def test_a_different_existing_backup_stops_the_migration(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary")]}))
    other = b'{"providers": {"items": []}}\n'
    backup = tmp_path / BACKUP
    backup.write_bytes(other)
    cfg = AppConfig.load(path)
    with pytest.raises(ConfigError, match="different backup"):
        save_provider_items(cfg.providers.items, path)
    assert path.read_bytes() == original
    assert backup.read_bytes() == other


def test_an_identical_existing_backup_allows_a_rerun(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary")]}))
    (tmp_path / BACKUP).write_bytes(original)
    cfg = AppConfig.load(path)
    save_provider_items(cfg.providers.items, path)
    assert (tmp_path / BACKUP).read_bytes() == original
    assert "role" not in json.loads(path.read_text(encoding="utf-8"))["providers"]["items"][0]


# -- AC-1.6 schema failure before write leaves the original byte-identical ---------


def test_a_schema_failure_before_write_leaves_the_original_untouched(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    # ``failover.enabled`` must be a bool, so the migrated document is invalid.
    original = _write(
        path,
        _doc({"items": [_conn("a", role="primary")], "failover": {"enabled": "yes"}}),
    )
    items = [ConnectionConfig.model_validate(_conn("a"))]
    with pytest.raises(ConfigError):
        save_provider_items(items, path)
    assert path.read_bytes() == original
    assert not backup_path_for(path).exists()


def test_an_interrupted_write_leaves_the_original_or_nothing_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary")]}))
    cfg = AppConfig.load(path)

    def _crash(*_args: object, **_kwargs: object) -> None:
        raise OSError("simulated power loss")

    monkeypatch.setattr(migration.os, "replace", _crash)
    with pytest.raises(OSError):
        save_provider_items(cfg.providers.items, path)
    assert path.read_bytes() == original
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".config-")]


# -- AC-1.7 credential refs, ids and labels are preserved -------------------------


def test_credential_refs_ids_and_labels_survive_migration(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    ref = "cred_" + "ab" * 16
    _write(
        path,
        _doc(
            {
                "items": [
                    _conn("a", role="secondary", credential_ref=ref, label="Work key"),
                    _conn("b", role="primary", credential_ref=None, label="Second"),
                ]
            }
        ),
    )
    before = {c.id: (c.credential_ref, c.label) for c in AppConfig.load(path).providers.items}
    save_provider_items(AppConfig.load(path).providers.items, path)
    after = {c.id: (c.credential_ref, c.label) for c in AppConfig.load(path).providers.items}
    assert before == after == {"a": (ref, "Work key"), "b": (None, "Second")}


# -- AC-1.8 no Credential Manager call during migration ---------------------------


def _credential_surfaces() -> list[tuple[type, str]]:
    """Every credential-store entry point that could be reached from migration.

    Discovered from the classes themselves, so a new store or service method is
    covered automatically. Only methods defined on the class are spied.
    """
    from pc_agent.providers import credentials as creds

    stores = [creds.CredentialStore, *_all_subclasses(creds.CredentialStore)]
    surfaces: list[tuple[type, str]] = []
    for cls in stores:
        for name in ("store", "load", "delete", "list_refs"):
            if name in cls.__dict__:
                surfaces.append((cls, name))
    for name, value in vars(creds.CredentialService).items():
        if not name.startswith("_") and callable(value):
            surfaces.append((creds.CredentialService, name))
    return surfaces


def _all_subclasses(cls: type) -> list[type]:
    found: list[type] = []
    for sub in cls.__subclasses__():
        found.append(sub)
        found.extend(_all_subclasses(sub))
    return found


def test_migration_never_calls_the_credential_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-1.8: migration, save and load never reach any credential-store operation.

    Every store method and every CredentialService method is replaced by a spy
    that records the call. The Windows API entry point is also blocked. No real
    store is touched, so this test is safe on any machine.
    """
    from pc_agent.providers import credentials as creds

    calls: list[str] = []

    def _spy(label: str) -> Any:
        def _record(*_args: object, **_kwargs: object) -> None:
            calls.append(label)
            raise AssertionError(f"credential operation during migration: {label}")

        return _record

    surfaces = _credential_surfaces()
    assert surfaces, "no credential surfaces discovered; the spy would be vacuous"
    for cls, name in surfaces:
        monkeypatch.setattr(cls, name, _spy(f"{cls.__name__}.{name}"))
    monkeypatch.setattr(creds, "_cred_api", _spy("_cred_api"))
    monkeypatch.setattr(creds, "select_credential_store", _spy("select_credential_store"))

    path = tmp_path / "config.json"
    _write(
        path,
        _doc(
            {
                "items": [
                    _conn(
                        "a", role="primary", selected_model="m", credential_ref="cred_" + "1" * 32
                    ),
                    _conn("b", role="secondary"),
                ]
            }
        ),
    )
    cfg = AppConfig.load(path)
    save_provider_items(cfg.providers.items, path)
    AppConfig.load(path)
    assert calls == []


# -- AC-1.9 unknown keys are still rejected after migration ---------------------


def test_unknown_keys_are_rejected_after_migration(tmp_path: Path) -> None:
    raw = {"items": [_conn("a", role="primary", surprise=True)]}
    with pytest.raises(Exception, match=r"surprise|extra"):
        ProvidersConfig.model_validate(raw)


# -- AC-1.10 restore_pre_a1_backup -------------------------------------------------


def test_restore_is_byte_identical_and_keeps_the_backup(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary", selected_model="m")]}))
    save_provider_items(AppConfig.load(path).providers.items, path)
    assert path.read_bytes() != original
    restore_pre_a1_backup(path)
    assert path.read_bytes() == original
    assert (tmp_path / BACKUP).read_bytes() == original


def test_restore_refuses_without_a_backup(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": []}))
    with pytest.raises(MigrationError, match="no backup"):
        restore_pre_a1_backup(path)
    assert path.read_bytes() == original


# -- Fixtures: corrupt file and newer version -----------------------------------


def test_a_corrupt_json_file_is_not_modified(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = b"{not json"
    path.write_bytes(original)
    with pytest.raises(ConfigError, match="not valid JSON"):
        save_provider_items([], path)
    assert path.read_bytes() == original
    assert not backup_path_for(path).exists()


def test_a_newer_schema_version_is_refused_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"version": 2, "items": []}))
    with pytest.raises(ConfigError, match="newer version"):
        save_provider_items([], path)
    assert path.read_bytes() == original


# -- Round trip and environment override -----------------------------------------


def test_migrate_save_load_keeps_the_same_effective_primary(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        _doc(
            {
                "items": [
                    _conn("a", role="secondary"),
                    _conn("b", role="primary", selected_model="m"),
                    _conn("c", role="secondary"),
                ]
            }
        ),
    )
    before = primary_connection(AppConfig.load(path).providers.items)
    save_provider_items(AppConfig.load(path).providers.items, path)
    after = primary_connection(AppConfig.load(path).providers.items)
    assert before is not None and after is not None
    assert (before.id, before.selected_model) == (after.id, after.selected_model) == ("b", "m")


def test_environment_override_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    _write(path, _doc({"items": [_conn("a", role="primary")]}))
    monkeypatch.setenv("PC_AGENT_APP_NAME", "OVERRIDE-MUST-NOT-APPEAR")
    save_provider_items(AppConfig.load(path).providers.items, path)
    assert "OVERRIDE-MUST-NOT-APPEAR" not in path.read_text(encoding="utf-8")


# -- PR-5: enabled routable priorities are unique ------------------------------


def test_duplicate_priorities_among_enabled_routable_connections_are_healed_on_input() -> None:
    # Migration runs before validation, so a tie is renumbered rather than
    # left ambiguous. The after-validator then sees a unique set.
    cfg = ProvidersConfig.model_validate(
        {"items": [_conn("b", priority=0), _conn("a", priority=0)]}
    )
    assert sorted((c.id, c.priority) for c in cfg.items) == [("a", 0), ("b", 1)]


def test_disabled_connections_may_share_a_priority() -> None:
    cfg = ProvidersConfig.model_validate(
        {"items": [_conn("a", priority=0), _conn("b", priority=0, enabled=False)]}
    )
    assert len(cfg.items) == 2


# -- AC-5.4 a pre-existing anthropic item is quarantined, not discarded -------------


def test_a_user_anthropic_item_is_quarantined_and_kept(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        _doc(
            {
                "items": [
                    _conn("a", role="primary"),
                    _conn("old-claude", kind="anthropic", credential_ref=None, role="secondary"),
                ]
            }
        ),
    )
    cfg = AppConfig.load(path)
    kinds = {c.id: c.kind for c in cfg.providers.items}
    assert kinds == {"a": "openai", "old-claude": "anthropic"}
    quarantined = {r.connection.id: r.reason for r in cfg.provider_resolutions if not r.resolved}
    assert quarantined == {"old-claude": "adapter_unknown"}
    assert [c.id for c in cfg.resolved_providers] == ["a"]
    # A save keeps the quarantined entry in the file.
    save_provider_items(cfg.providers.items, path)
    saved_ids = [
        c["id"] for c in json.loads(path.read_text(encoding="utf-8"))["providers"]["items"]
    ]
    assert "old-claude" in saved_ids


# -- AC-1.4 byte verification of the backup -----------------------------------------


def test_a_backup_that_does_not_verify_stops_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    original = _write(path, _doc({"items": [_conn("a", role="primary")]}))
    cfg = AppConfig.load(path)

    def _truncated(backup: Path, data: bytes) -> None:
        backup.write_bytes(data[: len(data) // 2])

    monkeypatch.setattr(migration, "_write_new_backup", _truncated)
    with pytest.raises(ConfigError, match="could not be verified"):
        save_provider_items(cfg.providers.items, path)
    assert path.read_bytes() == original
