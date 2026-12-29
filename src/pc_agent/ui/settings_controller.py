"""Settings persistence for the provider panel (MVP M2). Qt-free.

The dialog calls this controller and never touches files, the credential
store, or HTTP directly. Every save goes through :class:`AppConfig.save`
(atomic temp-file + rename, existing precedent). Keys go only to the
credential store; the config file receives the opaque ref.
"""

from __future__ import annotations

from pathlib import Path

from pc_agent.config.settings import AppConfig
from pc_agent.providers.config import ProvidersConfig
from pc_agent.providers.credentials import CredentialService, select_credential_store
from pc_agent.providers.setup import (
    ConnectionTestResult,
    ensure_openai_connection,
    run_connection_test,
    select_model,
    store_api_key,
)

__all__ = ["SettingsController"]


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

    def load_providers(self) -> ProvidersConfig:
        return ensure_openai_connection(AppConfig.load(self._config_path).providers)

    def _save_providers(self, providers: ProvidersConfig) -> None:
        # providers is already validated by the setup functions; model_copy avoids
        # re-running settings sources (environment variables) on save.
        current = AppConfig.load(self._config_path)
        current.model_copy(update={"providers": providers}).save(self._config_path)

    def save_api_key(self, connection_id: str, secret: str) -> None:
        """Store the key in the credential store and persist only its ref."""
        providers = store_api_key(self.load_providers(), connection_id, secret, self._credentials)
        self._save_providers(providers)

    def choose_model(self, connection_id: str, model_id: str) -> None:
        self._save_providers(select_model(self.load_providers(), connection_id, model_id))

    def test_connection(self, connection_id: str) -> ConnectionTestResult:
        """Blocking network call. Callers run it off the UI thread."""
        providers = self.load_providers()
        conn = next((c for c in providers.items if c.id == connection_id), None)
        if conn is None:
            raise KeyError(connection_id)
        active = providers.active
        model_id = (
            active.model_id if active is not None and active.connection_id == conn.id else None
        )
        return run_connection_test(conn, self._credentials, model_id=model_id)
