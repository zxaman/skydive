"""Provider configuration logic for Settings (Qt-free, offline-testable).

Every function that changes configuration takes a :class:`ProvidersConfig`
and returns a new, re-validated one. The input is never mutated.

- Keys go only to the credential store (S0-06). Configuration keeps the
  opaque ``credential_ref`` and nothing else.
- Each provider has its own key rules (:mod:`pc_agent.providers.catalog`)
  and its own model selection (``ConnectionConfig.selected_model``).
- Exactly one enabled provider is primary. Adding a provider makes it
  secondary once a primary exists. There is no automatic failover.
- The connection test is read-only (lists models, sends no prompt). It runs
  only for providers with an adapter. Its results carry fixed text and the
  HTTP status code, never provider text, request data, or the key.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import httpx

from pc_agent.errors import ConfigError
from pc_agent.providers.catalog import (
    KeyFormatError,
    ProviderSpec,
    get_spec,
    validate_api_key,
)
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig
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
    UrlValidationError,
)
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError
from pc_agent.providers.openai_adapter import OPENAI_KIND, OpenAIAdapter
from pc_agent.providers.urls import DestinationPolicyError, Resolver, _default_resolver

__all__ = [
    "DEFAULT_OPENAI_CONNECTION_ID",
    "ConnectionTestResult",
    "SetupError",
    "add_provider",
    "remove_provider",
    "run_connection_test",
    "select_model",
    "set_primary",
    "store_api_key",
]

DEFAULT_OPENAI_CONNECTION_ID = "openai-default"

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
    "adapter_unavailable",
    "provider_unavailable",
    "provider_error",
]

#: Fixed user-facing messages. Provider text is never shown.
_MESSAGES: dict[str, str] = {
    "ok": "Connected. The provider accepted this API key.",
    "model_unavailable": "The selected model is not visible to this API key.",
    "key_missing": "No API key is saved for this provider.",
    "key_unreadable": "The API key could not be read from Windows Credential Manager.",
    "auth_failed": "The provider rejected this API key (HTTP {code}).",
    "quota_or_billing": "This account has no available quota or billing balance.",
    "rate_limited": "The provider is rate-limiting requests. Try again later.",
    "network_failed": "Could not reach the provider. Check the internet connection.",
    "destination_refused": "The provider address was refused by the local safety policy.",
    "configuration_invalid": "The provider configuration is invalid.",
    "adapter_unavailable": "This provider has no working adapter in this build.",
    "provider_unavailable": "The provider is temporarily unavailable (HTTP {code}).",
    "provider_error": "The provider returned an unexpected response (HTTP {code}).",
}


class SetupError(Exception):
    """A setup input was rejected. The message is fixed text, never user input."""


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    status: ConnectionStatus
    message: str
    models: tuple[str, ...] = ()
    http_status: int | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


# -- configuration edits (pure) ----------------------------------------------


def _revalidate(providers: ProvidersConfig, items: list[ConnectionConfig]) -> ProvidersConfig:
    """Rebuild a ProvidersConfig through validation so every edit is re-checked."""
    data = providers.model_dump(mode="python")
    data["items"] = [item.model_dump(mode="python") for item in items]
    try:
        return ProvidersConfig.model_validate(data)
    except ValueError as exc:
        raise SetupError("provider configuration would be invalid") from exc


def _find(providers: ProvidersConfig, connection_id: str) -> ConnectionConfig:
    for item in providers.items:
        if item.id == connection_id:
            return item
    raise SetupError("unknown provider")


def _spec_for(conn: ConnectionConfig) -> ProviderSpec:
    spec = get_spec(conn.kind)
    if spec is None:
        raise SetupError("unknown provider")
    return spec


def add_provider(providers: ProvidersConfig, kind: str) -> ProvidersConfig:
    """Add a provider. Refused unless its adapter exists in this build.

    The first enabled provider becomes primary; later ones are secondary.
    """
    spec = get_spec(kind)
    if spec is None:
        raise SetupError("unknown provider")
    if not spec.adapter_available:
        raise SetupError("this provider has no adapter in this build")
    if any(item.kind == kind for item in providers.items):
        raise SetupError("this provider is already configured")
    has_primary = any(c.enabled and c.role == "primary" for c in providers.items)
    new = ConnectionConfig(
        id=spec.default_connection_id,
        kind=kind,
        label=spec.display_name,
        enabled=True,
        role="secondary" if has_primary else "primary",
        models=[],
    )
    return _revalidate(providers, [*providers.items, new])


def set_primary(providers: ProvidersConfig, connection_id: str) -> ProvidersConfig:
    """Make *connection_id* the only primary. It must be enabled."""
    target = _find(providers, connection_id)
    if not target.enabled:
        raise SetupError("a disabled provider cannot be primary")
    items = [
        item.model_copy(update={"role": "primary" if item.id == connection_id else "secondary"})
        for item in providers.items
    ]
    return _revalidate(providers, items)


def remove_provider(
    providers: ProvidersConfig, connection_id: str
) -> tuple[ProvidersConfig, str | None]:
    """Remove a provider. Returns the new config and the credential ref to delete.

    If the removed provider was primary, the first remaining enabled provider
    is promoted. The caller saves the config first, then deletes the key.
    """
    target = _find(providers, connection_id)
    remaining = [item for item in providers.items if item.id != connection_id]
    return _revalidate(providers, remaining), target.credential_ref


def store_api_key(
    providers: ProvidersConfig,
    connection_id: str,
    secret: str,
    credentials: CredentialService,
) -> ProvidersConfig:
    """Validate and store *secret* for the connection. Returns the new config.

    The key format is checked for this provider first. A first save creates a
    ref. Later saves overwrite the same secret in place, so the ref never
    changes.
    """
    conn = _find(providers, connection_id)
    try:
        cleaned = validate_api_key(_spec_for(conn), secret)
    except KeyFormatError as exc:
        raise SetupError(str(exc)) from None
    try:
        if conn.credential_ref is None:
            ref = credentials.create(cleaned)
        else:
            credentials.rotate(conn.credential_ref, cleaned)
            ref = conn.credential_ref
    except CredentialError as exc:
        raise SetupError("the API key could not be stored in Windows Credential Manager") from exc
    updated = conn.model_copy(update={"credential_ref": ref})
    items = [updated if item.id == connection_id else item for item in providers.items]
    return _revalidate(providers, items)


def select_model(providers: ProvidersConfig, connection_id: str, model_id: str) -> ProvidersConfig:
    """Save the model chosen for this provider. Each provider keeps its own choice."""
    cleaned = model_id.strip()
    if not _MODEL_ID.fullmatch(cleaned):
        raise SetupError("the model identifier is invalid")
    conn = _find(providers, connection_id)
    updated = conn.model_copy(update={"selected_model": cleaned})
    items = [updated if item.id == connection_id else item for item in providers.items]
    return _revalidate(providers, items)


# -- connection test (network; run off the UI thread) ------------------------


def _with_code(status: ConnectionStatus, code: int | None) -> str:
    text = _MESSAGES[status]
    return text.format(code=code if code is not None else "n/a") if "{code}" in text else text


def _result(
    status: ConnectionStatus, models: tuple[str, ...] = (), code: int | None = None
) -> ConnectionTestResult:
    return ConnectionTestResult(
        status=status,
        message=_with_code(status, code),
        models=models,
        http_status=code,
    )


def _from_provider_error(exc: ProviderError) -> ConnectionTestResult:
    code = exc.status_code
    if isinstance(exc, QuotaExceededError | BillingError):
        return _result("quota_or_billing", code=code)
    if isinstance(exc, RateLimitError):
        return _result("rate_limited", code=code)
    if isinstance(exc, ServerError):
        return _result("provider_unavailable", code=code)
    return _result("provider_error", code=code)


def run_connection_test(
    conn: ConnectionConfig,
    credentials: CredentialService,
    *,
    model_id: str | None = None,
    resolver: Resolver = _default_resolver,
    http_transport: httpx.BaseTransport | None = None,
) -> ConnectionTestResult:
    """Verify the saved key and list models. Read-only: sends no prompt.

    Only providers with an adapter are called. Any other provider returns
    ``adapter_unavailable`` without any network activity.
    """
    spec = get_spec(conn.kind)
    if spec is None or not spec.adapter_available or conn.kind != OPENAI_KIND:
        return _result("adapter_unavailable")
    if conn.credential_ref is None:
        return _result("key_missing")
    try:
        adapter = OpenAIAdapter(
            conn,
            credentials=credentials,
            resolver=resolver,
            http_transport=http_transport,
        )
    except (UrlValidationError, ConfigError):
        return _result("configuration_invalid")
    try:
        models = adapter.list_models()
    except CredentialNotFoundError:
        return _result("key_missing")
    except CredentialError:
        return _result("key_unreadable")
    except DestinationPolicyError:
        return _result("destination_refused")
    except AuthError as exc:
        return _result("auth_failed", code=exc.status_code or 401)
    except ProviderTimeoutError:
        # Must precede ProviderError: TimeoutError is a ProviderError subclass.
        return _result("network_failed")
    except ProviderError as exc:
        # A bare 401/403 is ambiguous for failover, but for this read-only test
        # a 401/403 on the model list is still a rejected key.
        if exc.status_code in (401, 403):
            return _result("auth_failed", code=exc.status_code)
        return _from_provider_error(exc)
    finally:
        adapter.close()
    if model_id is not None and model_id not in models:
        return _result("model_unavailable", models)
    return ConnectionTestResult(status="ok", message=_MESSAGES["ok"], models=models)
