"""Provider settings persistence for the Settings dialog (Qt-free).

The dialog calls this controller and never touches files, the credential
store, or HTTP directly. Configuration is written through
:func:`save_provider_items`, which changes only the ``providers.items`` list and
never writes environment overrides. Keys go only to the credential store;
the config holds the opaque ref.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, NoReturn

from pc_agent.config.settings import (
    AppConfig,
    config_file_path,
    provider_list_override_vars,
    save_provider_items,
)
from pc_agent.errors import ConfigError
from pc_agent.providers.catalog import CATALOG, ProviderSpec, is_routable_kind
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig
from pc_agent.providers.credentials import (
    CredentialError,
    CredentialService,
    select_credential_store,
)
from pc_agent.providers.setup import (
    ConnectionTestResult,
    SetupError,
    add_provider,
    remove_provider,
    run_connection_test,
    select_model,
    set_primary,
    store_api_key,
)

__all__ = ["RemovalOutcome", "SettingsController", "removal_message"]

#: What happened to a removed connection's key (F3). Never reported as deleted
#: unless the store accepted the delete.
RemovalOutcome = Literal["none", "deleted", "delete_failed", "kept_shared"]

_CONFIG_FAILED_KEY_STILL_STORED = (
    "The configuration could not be saved, so this key is not used. It could not be "
    "deleted from Windows Credential Manager and may still be stored there. "
    "Remove it manually in Credential Manager."
)

#: Shown when a choice is not one of the models the provider listed (F4).
_MODEL_NOT_LISTED = (
    "Choose a model from the list this provider returned. Test the connection to load that list."
)


_BACKUP_NOTE = "If the file was migrated, the original is kept in config.json.pre-a1.bak."
_UNCONFIRMED_SAVE = (
    "The configuration could not be confirmed as saved. Check the provider settings before "
    "use. " + _BACKUP_NOTE
)
_UNCONFIRMED_KEY_KEPT = (
    "The configuration was written, but the save could not be confirmed. The new key was "
    "kept. Check the provider settings before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_KEY_KEPT_UNKNOWN = (
    "The configuration could not be read to confirm the save, so its state is unknown. The "
    "new key was kept. Check the provider settings before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_KEY_REMOVED = (
    "The configuration could not be confirmed as saved. The new key was removed where "
    "possible. If the provider still shows a key, re-enter it. Check the provider settings "
    "before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_KEY_STILL_STORED = (
    "The configuration could not be confirmed as saved. The new key could not be deleted "
    "from Windows Credential Manager and may still be stored there. Remove it manually in "
    "Credential Manager. Check the provider settings before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_NEW_KEPT = (
    "The configuration could not be confirmed as saved. The new key was kept, because the "
    "configuration may refer to it. Check the provider settings before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_PREVIOUS_RESTORED = (
    "The configuration could not be confirmed as saved. The previous API key was put back. "
    "Check the provider settings before use. " + _BACKUP_NOTE
)
_UNCONFIRMED_RESTORE_FAILED = (
    "The configuration could not be confirmed as saved, and the previous API key could not "
    "be restored. The new key may still be stored under the same reference. Check the "
    "provider settings and verify the API key before use. " + _BACKUP_NOTE
)


class _PersistFailed(SetupError):
    """A configuration save raised. ``outcome`` says what the file shows afterwards:
    ``unchanged``, ``changed`` (written, result not verified) or ``unknown`` (could not be
    compared). Subclasses SetupError so callers that catch SetupError still work."""

    def __init__(self, message: str, outcome: str) -> None:
        super().__init__(message)
        self.outcome = outcome


def _snapshot(path: Path) -> tuple[bool, bytes | None]:
    """(readable, bytes) of *path*. A missing file is readable with no bytes."""
    try:
        return True, path.read_bytes()
    except FileNotFoundError:
        return True, None
    except OSError:
        return False, None


def _outcome_since(baseline: tuple[bool, bytes | None], path: Path) -> str:
    """ "unchanged", "changed" or "unknown", comparing the file with its earlier bytes."""
    base_readable, base = baseline
    if not base_readable:
        return "unknown"
    readable, now = _snapshot(path)
    if not readable:
        return "unknown"
    return "unchanged" if now == base else "changed"


def _reference_on_disk(path: Path, connection_id: str, ref: str) -> str:
    """ "referenced", "not_referenced" or "unknown". Every entry of every connection is inspected.

    "referenced" if any valid entry, for any connection, names *ref*. "unknown" for an
    unreadable or unparseable file, any malformed entry, or duplicate entries for the
    connection that do not name *ref*. Only a clean "not_referenced" allows deletion.
    """
    readable, raw = _snapshot(path)
    if not readable:
        return "unknown"
    if raw is None:
        return "not_referenced"
    try:
        doc = json.loads(raw.decode("utf-8"))
        items = doc["providers"]["items"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        return "unknown"
    if not isinstance(items, list):
        return "unknown"
    # Pass 1: a malformed entry makes the whole result unknown, whatever else the file holds.
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return "unknown"
        cref = item.get("credential_ref")
        if cref is not None and not isinstance(cref, str):
            return "unknown"
    # Pass 2: any valid entry naming the credential keeps it, whichever connection owns it.
    if any(item.get("credential_ref") == ref for item in items):
        return "referenced"
    matches = [item for item in items if item.get("id") == connection_id]
    if len(matches) > 1:
        return "unknown"  # duplicate entries for this connection, none naming ref
    return "not_referenced"


def _is_shared(providers: ProvidersConfig, connection_id: str, ref: str | None) -> bool:
    """True when another connection in *providers* references the same credential."""
    return ref is not None and any(
        c.id != connection_id and c.credential_ref == ref for c in providers.items
    )


def removal_message(label: str, outcome: RemovalOutcome) -> str:
    """Honest result text for a removal. It never says a key was deleted if the delete failed."""
    if outcome == "none":
        return f"{label} was removed. No API key was saved for it."
    if outcome == "deleted":
        return f"{label} was removed. No API key for it remains in Windows Credential Manager."
    if outcome == "kept_shared":
        return f"{label} was removed. Its API key is kept because another connection still uses it."
    return (
        f"{label} was removed from your settings, but its API key could not be deleted from "
        "Windows Credential Manager. The key may still be stored there. Remove it manually in "
        "Credential Manager."
    )


_UNREADABLE = SetupError(
    "The configuration file could not be read. Provider settings are read-only until it is fixed."
)


def provider_list_locked_message(names: tuple[str, ...]) -> str:
    """Fixed text shown while the environment controls the provider list (F2).

    It names the variables but never shows their values.
    """
    return (
        f"Provider settings are controlled by environment variable {', '.join(names)} "
        "for this session. They are read-only here, and nothing is saved to the "
        "settings file while it is set."
    )


def _file_is_json_object(path: Path) -> bool:
    """True when *path* is missing, empty, or a JSON object. False otherwise."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError):
        return False
    if not raw.strip():
        return True
    try:
        return isinstance(json.loads(raw), dict)
    except json.JSONDecodeError:
        return False


class SettingsController:
    """Reads and writes the provider section of the application configuration."""

    def __init__(self, config_path: Path | None, credentials: CredentialService) -> None:
        self._config_path = config_path
        self._credentials = credentials
        # Models the provider listed in a successful test this session (F4). In
        # memory only: never written to the file, and cleared with the controller.
        self._listed_models: dict[str, tuple[str, ...]] = {}

    @classmethod
    def for_environment(cls, config_path: Path | None = None) -> SettingsController:
        """Production wiring: Windows Credential Manager on Windows (S0-06 §3)."""
        config = AppConfig.load(config_path)
        store = select_credential_store(environment=config.environment)
        return cls(config_path, CredentialService(store))

    @property
    def credentials(self) -> CredentialService:
        return self._credentials

    @staticmethod
    def catalog() -> tuple[ProviderSpec, ...]:
        return CATALOG

    def load(self) -> ProvidersConfig:
        """Current provider configuration. Raises SetupError if the file cannot be read.

        ``AppConfig.load`` quietly falls back to defaults when the file is corrupt.
        Settings must not show that empty fallback, because saving from it would
        overwrite the user's providers. The file is therefore checked first.
        """
        target = self._config_path if self._config_path is not None else config_file_path()
        if not _file_is_json_object(target):
            raise _UNREADABLE
        try:
            return AppConfig.load(self._config_path).providers
        except ConfigError:
            raise _UNREADABLE from None

    def _target(self) -> Path:
        """The configuration file this controller reads and writes (default when unset)."""
        return self._config_path if self._config_path is not None else config_file_path()

    def _persist(self, providers: ProvidersConfig) -> None:
        # Only the connection list is written; env overrides and other keys stay out of the file.
        path = self._target()
        baseline = _snapshot(path)
        try:
            save_provider_items(providers.items, path)
        except Exception:
            # Any failure (known or not) is classified by what the file shows afterwards.
            outcome = _outcome_since(baseline, path)
            if outcome == "unchanged":
                # Nothing was written, so this known message is accurate.
                raise _PersistFailed(
                    "The configuration could not be saved. Nothing was changed.", outcome
                ) from None
            raise _PersistFailed(_UNCONFIRMED_SAVE, outcome) from None

    def listed_models(self, connection_id: str) -> tuple[str, ...]:
        """Models the provider listed in this session's last successful test."""
        return self._listed_models.get(connection_id, ())

    def provider_list_locked(self) -> tuple[str, ...]:
        """Environment variables that control the provider list. Empty when none."""
        return provider_list_override_vars()

    def _refuse_if_locked(self) -> None:
        names = provider_list_override_vars()
        if names:
            raise SetupError(provider_list_locked_message(names))

    def connection_for(self, connection_id: str) -> ConnectionConfig | None:
        return next((c for c in self.load().items if c.id == connection_id), None)

    # -- configuration edits -------------------------------------------------

    def add_provider(self, kind: str) -> str:
        """Add a provider with an adapter. Returns its connection id."""
        self._refuse_if_locked()
        providers = add_provider(self.load(), kind)
        self._persist(providers)
        return next(c.id for c in providers.items if c.kind == kind)

    def save_api_key(self, connection_id: str, secret: str) -> None:
        """Store the key and reference it from the connection.

        A new key may see different models, so the session's model list is cleared.

        First save: if the configuration cannot be saved, the newly created
        credential is deleted, so no orphan key remains.

        Shared reference (approved option B): if another connection uses the same
        credential_ref, this connection gets a new reference instead, so the shared
        credential is never written. See _replace_on_new_reference.

        Replacement (F1): the previous secret is read first. If it cannot be
        read, nothing is changed. If the configuration cannot be saved after the
        new key is written, the previous secret is written back under the same
        ref. The secret is held only in this call and is never logged or shown.
        """
        self._refuse_if_locked()
        self._listed_models.pop(connection_id, None)
        providers = self.load()
        before = next((c for c in providers.items if c.id == connection_id), None)
        if before is None:
            raise SetupError("unknown provider")
        if before.credential_ref is None:
            updated = store_api_key(providers, connection_id, secret, self._credentials)
            new_ref = next(c for c in updated.items if c.id == connection_id).credential_ref
            try:
                self._persist(updated)
            except _PersistFailed as exc:
                self._roll_back_new_key(connection_id, new_ref, exc.outcome)
            return

        ref = before.credential_ref
        if _is_shared(providers, connection_id, ref):
            # Approved (option B): the shared credential is never written. This
            # connection gets its own reference; the other connections keep theirs.
            self._replace_on_new_reference(providers, connection_id, secret)
            return
        previous = self._read_previous(ref)
        updated = store_api_key(providers, connection_id, secret, self._credentials)
        try:
            self._persist(updated)
        except _PersistFailed as exc:
            unconfirmed = exc.outcome != "unchanged"
            if previous is None and unconfirmed:
                # The configuration may refer to this reference, and there is no previous key
                # to put back. Deleting the new key could leave a broken reference, so it is kept.
                raise SetupError(_UNCONFIRMED_NEW_KEPT) from None
            if not self._restore(ref, previous):
                if unconfirmed:
                    raise SetupError(_UNCONFIRMED_RESTORE_FAILED) from None
                raise SetupError(
                    "The configuration could not be saved, and the previous API key could "
                    "not be restored. The new key is stored under the same reference. "
                    "Re-enter the API key before use."
                ) from None
            if previous is None:
                # There was no stored key before, so none is in use now.
                raise SetupError(
                    "The configuration could not be saved, so the key was not kept."
                ) from None
            if unconfirmed:
                raise SetupError(_UNCONFIRMED_PREVIOUS_RESTORED) from None
            raise SetupError(
                "The configuration could not be saved. The previous API key is still in use."
            ) from None

    def _replace_on_new_reference(
        self, providers: ProvidersConfig, connection_id: str, secret: str
    ) -> None:
        """Replace the key of a connection whose credential_ref is shared (option B).

        The connection is detached from the shared reference so that store_api_key
        mints a new one. The shared credential is not read, written or deleted here.
        If the configuration cannot be saved, only the newly created credential is
        deleted; a failed delete is reported, never hidden.
        """
        detached = providers.model_copy(
            update={
                "items": [
                    c.model_copy(update={"credential_ref": None}) if c.id == connection_id else c
                    for c in providers.items
                ]
            }
        )
        updated = store_api_key(detached, connection_id, secret, self._credentials)
        new_ref = next(c for c in updated.items if c.id == connection_id).credential_ref
        try:
            self._persist(updated)
        except _PersistFailed as exc:
            self._roll_back_new_key(connection_id, new_ref, exc.outcome)

    def _roll_back_new_key(self, connection_id: str, new_ref: str | None, outcome: str) -> NoReturn:
        """Undo a save whose persist raised, using the file on disk (F-5).

        A new credential that the configuration refers to is kept. One it does not refer to
        is deleted. If the file cannot be read or parsed, the credential is kept and the
        outcome is reported as unknown.
        """
        if new_ref is not None and outcome != "unchanged":
            found = _reference_on_disk(self._target(), connection_id, new_ref)
            if found == "referenced":
                raise SetupError(_UNCONFIRMED_KEY_KEPT) from None
            if found == "unknown":
                raise SetupError(_UNCONFIRMED_KEY_KEPT_UNKNOWN) from None
        if new_ref is not None and not self._delete_quietly(new_ref):
            # F-1: never report a clean rollback when the credential survived.
            raise SetupError(
                _CONFIG_FAILED_KEY_STILL_STORED
                if outcome == "unchanged"
                else _UNCONFIRMED_KEY_STILL_STORED
            ) from None
        if outcome == "unchanged":
            raise SetupError(
                "The configuration could not be saved, so the key was not kept."
            ) from None
        raise SetupError(_UNCONFIRMED_KEY_REMOVED) from None

    def _delete_quietly(self, ref: str) -> bool:
        """Delete a credential used by the first-save rollback. True only if the store
        accepted the delete. Never raises and never logs the secret."""
        try:
            self._credentials.delete(ref)
        except Exception:  # F-5: reported as not deleted
            return False
        return True

    def replace_api_key(self, connection_id: str, secret: str) -> None:
        """Same rule as first entry: validated, stored in place, ref unchanged."""
        self.save_api_key(connection_id, secret)

    def _read_previous(self, ref: str) -> str | None:
        """Read the current secret before replacing it. Refuses if it cannot be read."""
        try:
            return self._credentials.read(ref)
        except CredentialError:
            raise SetupError(
                "The current API key could not be read from Windows Credential Manager. "
                "Nothing was changed."
            ) from None

    def _restore(self, ref: str, previous: str | None) -> bool:
        """Put the previous secret back under *ref*. Returns False if that fails."""
        try:
            if previous is None:
                self._credentials.delete(ref)
            else:
                # Direct store write: a previous value is restored exactly as read.
                self._credentials.store.store(ref, previous)
        except Exception:  # F-5: reported as a failed restore
            return False
        return True

    def set_primary(self, connection_id: str) -> None:
        self._refuse_if_locked()
        self._persist(set_primary(self.load(), connection_id))

    def choose_model(self, connection_id: str, model_id: str) -> None:
        """Save the model choice. Only a model the provider listed this session, or the
        model already saved, can be chosen. Arbitrary IDs are refused (F4)."""
        self._refuse_if_locked()
        providers = self.load()
        conn = next((c for c in providers.items if c.id == connection_id), None)
        if conn is None:
            raise SetupError("unknown provider")
        if not is_routable_kind(conn.kind):
            raise SetupError("this provider is not available in this build")
        cleaned = model_id.strip()
        if cleaned != conn.selected_model and cleaned not in self._listed_models.get(
            connection_id, ()
        ):
            raise SetupError(_MODEL_NOT_LISTED)
        self._persist(select_model(providers, connection_id, cleaned))

    def remove_provider(self, connection_id: str) -> RemovalOutcome:
        """Remove a connection, catalogued or quarantined (F3).

        The configuration is saved first; if that fails, no key is touched. A
        credential still used by another connection is kept (F-2). Otherwise the
        key is deleted, and the outcome says whether the delete succeeded. A failed
        delete is reported, never hidden.
        """
        self._refuse_if_locked()
        providers, ref = remove_provider(self.load(), connection_id)
        self._persist(providers)
        self._listed_models.pop(connection_id, None)
        if ref is None:
            return "none"
        if any(item.credential_ref == ref for item in providers.items):
            # F-2: another connection still references this credential. Keep it.
            return "kept_shared"
        try:
            self._credentials.delete(ref)
        except CredentialError:
            return "delete_failed"
        return "deleted"

    # -- connection test (network; call off the UI thread) ---------------------

    def test_connection(self, connection_id: str) -> ConnectionTestResult:
        conn = self.connection_for(connection_id)
        if conn is None:
            raise KeyError(connection_id)
        result = run_connection_test(conn, self._credentials, model_id=conn.selected_model)
        if result.models and result.status in ("ok", "model_unavailable"):
            self._listed_models[connection_id] = tuple(result.models)
        return result
