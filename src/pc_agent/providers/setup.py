"""Provider setup logic for Settings (Phase 3 MVP M2). Qt-free and offline-testable.

- :func:`store_api_key` writes the key to the credential store and keeps only
  the opaque ref in configuration (S0-06). The key is never returned, logged,
  or written to the config file.
- :func:`select_model` records the chosen connection and model.
- :func:`run_connection_test` checks that the key works and that the chosen
  model is visible. It returns a fixed status and a fixed message. It never
  includes provider text, request bodies, or the key.

Every function that changes configuration returns a new, re-validated
:class:`ProvidersConfig`. The input is never mutated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from pc_agent.errors import ConfigError
from pc_agent.providers.config import ConnectionConfig, ModelConfig, ProvidersConfig
from pc_agent.providers.credentials import (
    CredentialError,
    CredentialNotFoundError,
    CredentialService,
)
from pc_agent.providers.errors import (
    AuthError,
    BillingError,
    ProviderError,
    QuotaExceededError,
    RateLimitError,
    ServerError,
    UnexpectedRedirectError,
    UrlValidationError,
)
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError
from pc_agent.providers.openai_adapter import OPENAI_KIND, OpenAIAdapter
from pc_agent.providers.urls import DestinationPolicyError, Resolver, _default_resolver

__all__ = [
    "DEFAULT_OPENAI_CONNECTION_ID",
    "ConnectionTestResult",
    "SetupError",
    "ensure_openai_connection",
    "run_connection_test",
    "select_model",
    "store_api_key",
]

DEFAULT_OPENAI_CONNECTION_ID = "openai-default"

_MAX_KEY_CHARS = 512
_KEY_FORBIDDEN = re.compile(r"[\s\x00-\x1f\x7f]")
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")

ConnectionStatus = Literal[
    "ok",
    "model_unavailable",
    "key_missing",
    "key_unreadable",
    "auth_failed",
    "quota_or_billing",
    "rate_limited",
    "network_failed",
    "destination_refused",
    "configuration_invalid",
    "provider_unavailable",
    "provider_error",
]

#: Fixed user-facing messages. Provider text is never shown, so nothing
#: sensitive can reach the screen through this path.
_MESSAGES: dict[str, str] = {
    "ok": "Connected to the provider.",
    "model_unavailable": "The selected model is not visible to this API key.",
    "key_missing": "No API key is stored for this connection.",
    "key_unreadable": "The API key could not be read from Credential Manager.",
    "auth_failed": "The provider rejected this API key.",
    "quota_or_billing": "This account has no available quota or billing balance.",
    "rate_limited": "The provider is rate-limiting requests. Try again later.",
    "network_failed": "Could not reach the provider. Check the internet connection.",
    "destination_refused": "The provider address was refused by the local safety policy.",
    "configuration_invalid": "The provider configuration is invalid.",
    "provider_unavailable": "The provider is temporarily unavailable.",
    "provider_error": "The provider returned an unexpected response.",
}


class SetupError(Exception):
    """A setup input was rejected. The message is fixed text, never user input."""


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    status: ConnectionStatus
    message: str
    models: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status == "ok"


# -- configuration edits (pure) ----------------------------------------------


def _revalidate(
    providers: ProvidersConfig, items: list[ConnectionConfig], active: Any
) -> ProvidersConfig:
    """Rebuild a ProvidersConfig through validation so every edit is re-checked."""
    data = providers.model_dump(mode="python")
    data["items"] = [item.model_dump(mode="python") for item in items]
    data["active"] = active
    try:
        return ProvidersConfig.model_validate(data)
    except ValueError as exc:
        raise SetupError("provider configuration would be invalid") from exc


def ensure_openai_connection(providers: ProvidersConfig) -> ProvidersConfig:
    """Add the default OpenAI connection if none exists."""
    if any(item.kind == OPENAI_KIND for item in providers.items):
        return providers
    default = ConnectionConfig(
        id=DEFAULT_OPENAI_CONNECTION_ID,
        kind=OPENAI_KIND,
        label="OpenAI",
        models=[],
    )
    return _revalidate(providers, [*providers.items, default], _active_dump(providers))


def _find(providers: ProvidersConfig, connection_id: str) -> ConnectionConfig:
    for item in providers.items:
        if item.id == connection_id:
            return item
    raise SetupError("unknown connection")


def _active_dump(providers: ProvidersConfig) -> Any:
    return None if providers.active is None else providers.active.model_dump(mode="python")


def store_api_key(
    providers: ProvidersConfig,
    connection_id: str,
    secret: str,
    credentials: CredentialService,
) -> ProvidersConfig:
    """Store *secret* and reference it from the connection. Returns the new config.

    A first save creates a ref. Later saves rotate the same ref in place, so
    the config never changes its reference when the key changes.
    """
    cleaned = secret.strip()
    if not cleaned or len(cleaned) > _MAX_KEY_CHARS or _KEY_FORBIDDEN.search(cleaned):
        raise SetupError("the API key format is invalid")
    conn = _find(providers, connection_id)
    try:
        if conn.credential_ref is None:
            ref = credentials.create(cleaned)
        else:
            credentials.rotate(conn.credential_ref, cleaned)
            ref = conn.credential_ref
    except CredentialError as exc:
        raise SetupError("the API key could not be stored") from exc
    updated = conn.model_copy(update={"credential_ref": ref})
    items = [updated if item.id == connection_id else item for item in providers.items]
    return _revalidate(providers, items, _active_dump(providers))


def select_model(providers: ProvidersConfig, connection_id: str, model_id: str) -> ProvidersConfig:
    """Make *model_id* the active selection on *connection_id*."""
    cleaned = model_id.strip()
    if not _MODEL_ID.fullmatch(cleaned):
        raise SetupError("the model identifier is invalid")
    conn = _find(providers, connection_id)
    models = list(conn.models)
    if not any(model.model_id == cleaned for model in models):
        models.append(ModelConfig(model_id=cleaned, capabilities=["text"]))
    updated = conn.model_copy(update={"models": models})
    items = [updated if item.id == connection_id else item for item in providers.items]
    active = {"connection_id": connection_id, "model_id": cleaned}
    return _revalidate(providers, items, active)


# -- connection test (network; run off the UI thread) ------------------------


def run_connection_test(
    conn: ConnectionConfig,
    credentials: CredentialService,
    *,
    model_id: str | None = None,
    resolver: Resolver = _default_resolver,
    http_transport: httpx.BaseTransport | None = None,
) -> ConnectionTestResult:
    """Verify the key and model visibility. Read-only: lists models, sends no prompt."""

    def fail(status: ConnectionStatus, models: tuple[str, ...] = ()) -> ConnectionTestResult:
        return ConnectionTestResult(status=status, message=_MESSAGES[status], models=models)

    if conn.credential_ref is None:
        return fail("key_missing")
    try:
        adapter = OpenAIAdapter(
            conn,
            credentials=credentials,
            resolver=resolver,
            http_transport=http_transport,
        )
    except (UrlValidationError, ConfigError):
        return fail("configuration_invalid")
    try:
        models = adapter.list_models()
    except CredentialNotFoundError:
        return fail("key_missing")
    except CredentialError:
        return fail("key_unreadable")
    except DestinationPolicyError:
        return fail("destination_refused")
    except AuthError:
        return fail("auth_failed")
    except (QuotaExceededError, BillingError):
        return fail("quota_or_billing")
    except RateLimitError:
        return fail("rate_limited")
    except ProviderTimeoutError:
        return fail("network_failed")
    except ServerError:
        return fail("provider_unavailable")
    except (UnexpectedRedirectError, ProviderError):
        return fail("provider_error")
    finally:
        adapter.close()
    if model_id is not None and model_id not in models:
        return fail("model_unavailable", models)
    return ConnectionTestResult(status="ok", message=_MESSAGES["ok"], models=models)
