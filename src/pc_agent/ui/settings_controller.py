"""Provider settings persistence for the Settings dialog (Qt-free).

The dialog calls this controller and never touches files, the credential
store, or HTTP directly. Configuration is written through
:func:`save_provider_items`, which changes only the ``providers.items`` list and
never writes environment overrides. Keys go only to the credential store;
the config holds the opaque ref.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from pc_agent.config.settings import (
    AppConfig,
    config_file_path,
    provider_list_override_vars,
    save_provider_items,
)
from pc_agent.errors import ConfigError
from pc_agent.providers.catalog import CATALOG, ProviderSpec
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

__all__ = ["SettingsController"]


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

    def _persist(self, providers: ProvidersConfig) -> None:
        # Only the connection list is written; env overrides and other keys stay out of the file.
        try:
            save_provider_items(providers.items, self._config_path)
        except (ConfigError, OSError):
            raise SetupError("The configuration could not be saved. Nothing was changed.") from None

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

        First save: if the configuration cannot be saved, the newly created
        credential is deleted, so no orphan key remains.

        Replacement (F1): the previous secret is read first. If it cannot be
        read, nothing is changed. If the configuration cannot be saved after the
        new key is written, the previous secret is written back under the same
        ref. The secret is held only in this call and is never logged or shown.
        """
        self._refuse_if_locked()
        providers = self.load()
        before = next((c for c in providers.items if c.id == connection_id), None)
        if before is None:
            raise SetupError("unknown provider")
        if before.credential_ref is None:
            updated = store_api_key(providers, connection_id, secret, self._credentials)
            new_ref = next(c for c in updated.items if c.id == connection_id).credential_ref
            try:
                self._persist(updated)
            except SetupError:
                if new_ref is not None:
                    self._best_effort_delete(new_ref)
                raise SetupError(
                    "The configuration could not be saved, so the key was not kept."
                ) from None
            return

        ref = before.credential_ref
        previous = self._read_previous(ref)
        updated = store_api_key(providers, connection_id, secret, self._credentials)
        try:
            self._persist(updated)
        except SetupError:
            if not self._restore(ref, previous):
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
            raise SetupError(
                "The configuration could not be saved. The previous API key is still in use."
            ) from None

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
        except CredentialError:
            return False
        return True

    def set_primary(self, connection_id: str) -> None:
        self._refuse_if_locked()
        self._persist(set_primary(self.load(), connection_id))

    def choose_model(self, connection_id: str, model_id: str) -> None:
        self._refuse_if_locked()
        self._persist(select_model(self.load(), connection_id, model_id))

    def remove_provider(self, connection_id: str) -> None:
        """Remove the provider. The config is saved first, then its key is deleted."""
        self._refuse_if_locked()
        providers, ref = remove_provider(self.load(), connection_id)
        self._persist(providers)
        if ref is not None:
            self._best_effort_delete(ref)

    def _best_effort_delete(self, ref: str) -> None:
        # The provider is already removed from configuration. If the key cannot
        # be deleted it may remain in Credential Manager; nothing secret is shown.
        with contextlib.suppress(CredentialError):
            self._credentials.delete(ref)

    # -- connection test (network; call off the UI thread) ---------------------

    def test_connection(self, connection_id: str) -> ConnectionTestResult:
        conn = self.connection_for(connection_id)
        if conn is None:
            raise KeyError(connection_id)
        return run_connection_test(conn, self._credentials, model_id=conn.selected_model)
