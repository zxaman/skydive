"""Configuration migration to the A1 model (A1-20, AMENDMENT-A1 §7).

Two layers, kept apart on purpose:

- :func:`migrate_providers_payload` is **pure**: it maps a raw ``providers``
  mapping to the migrated mapping and a report. It touches no disk, no
  credential store and no environment. ``ProvidersConfig`` runs it in memory
  before strict validation, so loading, importing and saving all see the same
  result. Loading never writes.
- The write procedure (:func:`write_migrated_document`,
  :func:`restore_pre_a1_backup`) runs only on an explicit save. It makes an
  exclusive-create backup, verifies its bytes, validates in memory, replaces
  the file atomically, then re-reads and re-validates (A1 §7.4).

Connection ``credential_ref`` values, ids and labels are copied unchanged. No
key or secret is read, written or logged here.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pc_agent.errors import ConfigError
from pc_agent.providers.catalog import is_routable_kind

__all__ = [
    "BACKUP_SUFFIX",
    "DEFAULT_PRIORITY",
    "MigrationError",
    "atomic_write_bytes",
    "backup_path_for",
    "encode_document",
    "migrate_providers_payload",
    "needs_migration",
    "restore_pre_a1_backup",
    "write_migrated_document",
]

#: Backup name is ``<config file name>`` + this suffix (``config.json.pre-a1.bak``).
BACKUP_SUFFIX = ".pre-a1.bak"

#: ``priority`` default used by M2 files, which never set it (A1 §7.2).
DEFAULT_PRIORITY = 100


class MigrationError(ConfigError):
    """A migration or restore stopped. The original file is left unchanged."""


def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
    priority = item.get("priority", DEFAULT_PRIORITY)
    # Invalid types are rejected by strict validation later; sort them stably here.
    return (priority if isinstance(priority, int) else 0, str(item.get("id", "")))


def migrate_providers_payload(raw: Mapping[str, Any]) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Return ``(migrated, report)`` for a raw ``providers`` mapping (A1 §7.3).

    Rules, in order:

    1. legacy ``active`` is converted to ``role`` and ``selected_model`` (M2 rule);
    2. legacy ``selected_model`` becomes ``routing_models`` and is dropped;
    3. enabled routable connections are ordered: the first enabled ``role=primary``
       (file order), then the rest by ``(priority, id)``;
    4. those connections are renumbered ``0..n-1``. Disabled and quarantined
       connections keep their priority values (A1 §5.2);
    5. ``role`` is removed everywhere. Extra primaries are demoted by the
       ordering and recorded in the report;
    6. a missing ``failover`` becomes ``{"enabled": false}``.

    The result is idempotent: migrating it again returns an equal mapping.
    """
    data: dict[str, Any] = dict(raw)
    report: list[str] = []

    legacy_active = data.pop("active", None)
    if "failover" not in data:
        data["failover"] = {"enabled": False}

    items_raw = data.get("items")
    if not isinstance(items_raw, list):
        return data, tuple(report)
    items: list[Any] = [dict(item) if isinstance(item, dict) else item for item in items_raw]
    data["items"] = items
    dict_items = [item for item in items if isinstance(item, dict)]

    if isinstance(legacy_active, dict):
        for item in dict_items:
            if item.get("id") == legacy_active.get("connection_id"):
                item["role"] = "primary"
                item["selected_model"] = legacy_active.get("model_id")
                break

    for item in dict_items:
        if "selected_model" in item:
            selected = item.pop("selected_model")
            routing = item.get("routing_models")
            if routing is None:
                item["routing_models"] = [] if selected is None else [selected]
            elif isinstance(routing, list) and selected is not None and selected not in routing:
                item["routing_models"] = [selected, *routing]
        item.setdefault("routing_models", [])

    candidates = [
        item
        for item in dict_items
        if isinstance(item.get("kind"), str)
        and is_routable_kind(item["kind"])
        and item.get("enabled", True) is True
    ]
    primaries = [item for item in candidates if item.get("role") == "primary"]
    first = primaries[0] if primaries else None
    rest = sorted((item for item in candidates if item is not first), key=_sort_key)
    ordered = ([first] if first is not None else []) + rest
    for extra in primaries[1:]:
        report.append(
            f"connection {extra.get('id')!r}: legacy role 'primary' demoted; priority decides"
        )
    for position, item in enumerate(ordered):
        item["priority"] = position

    for item in dict_items:
        item.pop("role", None)
    return data, tuple(report)


def needs_migration(raw: Mapping[str, Any]) -> bool:
    """True when the raw ``providers`` mapping differs from its migrated form."""
    migrated, _ = migrate_providers_payload(raw)
    return migrated != dict(raw)


def backup_path_for(target: Path) -> Path:
    """``config.json`` -> ``config.json.pre-a1.bak`` in the same directory."""
    return target.with_name(target.name + BACKUP_SUFFIX)


def encode_document(document: Mapping[str, Any]) -> bytes:
    """Serialise a configuration document the way the app always has."""
    text = json.dumps(dict(document), indent=2, ensure_ascii=False, sort_keys=True)
    return (text + "\n").encode("utf-8")


def atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Write via a temp file in the same directory, ``fsync``, then ``os.replace``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _write_new_backup(backup: Path, original: bytes) -> None:
    """Exclusive create (``xb``), then fsync. Raises ``FileExistsError`` if present."""
    with backup.open("xb") as handle:
        handle.write(original)
        handle.flush()
        os.fsync(handle.fileno())


def _ensure_backup(target: Path, original: bytes) -> None:
    """A1 §7.4 steps 2-4: exclusive-create backup, then verify its bytes."""
    backup = backup_path_for(target)
    try:
        _write_new_backup(backup, original)
    except FileExistsError:
        try:
            existing = backup.read_bytes()
        except OSError as exc:
            raise MigrationError(
                "the existing backup could not be read; the configuration was not changed"
            ) from exc
        if existing != original:
            raise MigrationError(
                f"a different backup already exists ({backup.name}); resolve it manually. "
                "The configuration was not changed."
            ) from None
        # Identical backup: a re-run after an interrupted attempt. Continue.
    except OSError as exc:
        with contextlib.suppress(OSError):
            backup.unlink()
        raise MigrationError(
            "the backup could not be created; the configuration was not changed"
        ) from exc
    try:
        verified = backup.read_bytes()
    except OSError as exc:
        raise MigrationError(
            "the backup could not be verified; the configuration was not changed"
        ) from exc
    if verified != original:
        raise MigrationError("the backup could not be verified; the configuration was not changed")


def write_migrated_document(
    target: Path,
    original: bytes,
    document: Mapping[str, Any],
    validate: Callable[[Mapping[str, Any]], None],
) -> None:
    """Migration write procedure (A1 §7.4), used only when migration is needed.

    ``document`` is the full configuration with the migrated ``providers``
    section. ``validate`` receives that section and must raise on failure.
    Validation runs before the backup, so a schema failure leaves the file and
    the backup untouched.
    """
    providers = document.get("providers")
    if not isinstance(providers, Mapping):
        raise MigrationError("the migrated document has no providers section; it was not changed")
    try:
        validate(providers)
    except Exception as exc:
        raise MigrationError(
            "the migrated provider configuration would be invalid; it was not changed"
        ) from exc
    _ensure_backup(target, original)
    atomic_write_bytes(target, encode_document(document))
    try:
        reread = json.loads(target.read_bytes().decode("utf-8"))
        validate(reread["providers"])
    except Exception as exc:
        raise MigrationError(
            f"the migrated file failed re-validation; the original is kept in "
            f"{backup_path_for(target).name}"
        ) from exc


def restore_pre_a1_backup(target: Path) -> Path:
    """Restore the byte-identical pre-A1 file over *target* (A1 §7.5).

    Refuses when the backup is missing or is not a JSON object. The backup is
    never deleted. Credential Manager entries are never touched.
    """
    backup = backup_path_for(target)
    if not backup.exists():
        raise MigrationError(f"no backup ({backup.name}) exists; nothing was restored")
    try:
        data = backup.read_bytes()
    except OSError as exc:
        raise MigrationError("the backup could not be read; nothing was restored") from exc
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MigrationError("the backup is not valid JSON; nothing was restored") from exc
    if not isinstance(parsed, dict):
        raise MigrationError("the backup is not a JSON object; nothing was restored")
    atomic_write_bytes(target, data)
    if target.read_bytes() != data:
        raise MigrationError("the restored file did not match the backup")
    return target
