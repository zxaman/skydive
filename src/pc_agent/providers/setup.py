"""Provider configuration logic for Settings (Qt-free, offline-testable).

Every function that changes configuration takes a :class:`ProvidersConfig`
and returns a new, re-validated one. The input is never mutated.

- Keys go only to the credential store (S0-06). Configuration keeps the
  opaque ``credential_ref`` and nothing else.
- Each provider has its own key rules (:mod:`pc_agent.providers.catalog`)
  and its own model selection (``ConnectionConfig.selected_model``).
- Priority is the only ordering source (A1 §5.2). The primary is the first
  enabled routable connection by priority. Adding a provider puts it last.
  Setting a primary moves it to priority 0. There is no automatic failover.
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
    is_routable_kind,
    validate_api_key,
)
from pc_agent.providers.config import (
    ConnectionConfig,
    ProvidersConfig,
    renumber_routable,
)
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

    The new connection gets the next priority after the enabled routable ones.
    """
    spec = get_spec(kind)
    if spec is None:
        raise SetupError("unknown provider")
    if not spec.adapter_available:
        raise SetupError("this provider has no adapter in this build")
    if any(item.kind == kind for item in providers.items):
        raise SetupError("this provider is already configured")
    ordered = [c.priority for c in providers.items if c.enabled and is_routable_kind(c.kind)]
    new = ConnectionConfig(
        id=spec.default_connection_id,
        kind=kind,
        label=spec.display_name,
        enabled=True,
        priority=max(ordered) + 1 if ordered else 0,
        models=[],
    )
    return _revalidate(providers, [*providers.items, new])


def set_primary(providers: ProvidersConfig, connection_id: str) -> ProvidersConfig:
    """Make *connection_id* the primary: priority 0, the others renumbered 1..n.

    It must be enabled and routable. Other connections keep their relative order.
    """
    target = _find(providers, connection_id)
    if not target.enabled:
        raise SetupError("a disabled provider cannot be primary")
    if not is_routable_kind(target.kind):
        raise SetupError("this provider is not available in this build")
    return _revalidate(providers, renumber_routable(providers.items, first_id=connection_id))


def remove_provider(
    providers: ProvidersConfig, connection_id: str
) -> tuple[ProvidersConfig, str | None]:
    """Remove a provider. Returns the new config and the credential ref to delete.

    The remaining enabled providers are renumbered, so the next one by priority
    becomes primary. The caller saves the config first, then deletes the key.
    """
    target = _find(providers, connection_id)
    remaining = [item for item in providers.items if item.id != connection_id]
    return _revalidate(providers, renumber_routable(remaining)), target.credential_ref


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
    others = [m for m in conn.routing_models if m != cleaned]
    updated = conn.model_copy(update={"routing_models": [cleaned, *others]})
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
