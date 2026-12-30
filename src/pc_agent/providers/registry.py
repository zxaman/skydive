"""Adapter registry, kind validation and quarantine (Phase 3, S1 — S0-01 §3/§4).

Two-stage validation:

1. **Structural** (pydantic, in :mod:`pc_agent.providers.config`) —
   wrong types, duplicate ids/model ids, malformed slugs →
   ``ConfigError`` for the whole load.
2. **Adapter resolution** (this module) — unknown ``kind`` →
   **quarantine** (loaded, ``resolved=False``, excluded from selection,
   one ``provider_adapter_unknown`` warning event listing known kinds).
   No implicit fallback to a generic adapter: traffic fails closed for
   that connection only; the application shell is not bricked.

Known-kind rule violations (``openai-compat`` without ``base_url``,
foreign ``gemini`` ``base_url``, URL-policy rejections) raise
``ConfigError`` — they are user-fixable config errors, distinct from
unknown-kind quarantine. Built-ins self-register at import (S0-01 §3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

import structlog

from pc_agent.errors import ConfigError
from pc_agent.providers import urls as url_policy
from pc_agent.providers.capabilities import parse_capabilities
from pc_agent.providers.catalog import is_routable_kind
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig
from pc_agent.providers.errors import UrlValidationError

__all__ = [
    "AdapterRegistry",
    "BuiltinAdapterProfile",
    "ConnectionResolution",
    "ProviderAdapterFactory",
    "default_registry",
    "resolved_connections",
    "validate_providers",
]

logger = structlog.get_logger(__name__)

#: Google Generative Language API host — the only ``base_url`` accepted
#: for ``kind="gemini"`` (S0-01 §3: gemini rejects foreign base_url).
_GEMINI_ALLOWED_HOSTS: frozenset[str] = frozenset({"generativelanguage.googleapis.com"})


@runtime_checkable
class ProviderAdapterFactory(Protocol):
    """Adapter factory contract (S0-01 §3).

    Wire adapters (S2+) implement this; S1 ships kind validation and
    profile metadata only — no HTTP, no selection, no failover.
    """

    @property
    def kind(self) -> str:
        """Registry key this factory serves."""
        ...

    @property
    def cost_visibility(self) -> Literal["full", "none"]:
        """Profile-derived cost visibility (S0-04 §4) — never user-settable."""
        ...

    def validate_config(self, conn: ConnectionConfig) -> None:
        """Kind-specific rules; raise ``ConfigError`` on violation."""
        ...


@dataclass(frozen=True)
class BuiltinAdapterProfile:
    """S1 built-in kind descriptor implementing :class:`ProviderAdapterFactory`.

    ``cost_visibility`` is provider-profile-derived, never user-settable
    (S0-04 §4): ``full`` only where the provider actually returns
    per-response cost fields — OpenRouter (``usage.cost``); OpenAI,
    Groq, Gemini and the generic gateway report none today.
    """

    kind: str
    cost_visibility: Literal["full", "none"]
    requires_base_url: bool = False
    allowed_base_hosts: frozenset[str] | None = None

    def validate_config(self, conn: ConnectionConfig) -> None:
        if conn.kind != self.kind:
            raise ConfigError(
                f"connection {conn.id!r}: kind {conn.kind!r} != profile {self.kind!r}"
            )
        if self.requires_base_url and conn.base_url is None:
            raise ConfigError(f"connection {conn.id!r}: kind {self.kind!r} requires base_url")
        if conn.base_url is not None:
            try:
                validated = url_policy.validate_url(
                    conn.base_url,
                    allow_insecure_http=conn.allow_insecure_http,
                    allow_private_network=conn.allow_private_network,
                )
            except UrlValidationError as exc:
                raise ConfigError(f"connection {conn.id!r}: {exc}") from exc
            allowed_hosts = self.allowed_base_hosts
            if allowed_hosts is not None and validated.host not in allowed_hosts:
                allowed = ", ".join(sorted(allowed_hosts))
                raise ConfigError(
                    f"connection {conn.id!r}: foreign base_url rejected for kind "
                    f"{self.kind!r} (allowed host(s): {allowed})"
                )


class AdapterRegistry:
    """Registry keyed by adapter kind (ADR-008 D5)."""

    def __init__(self) -> None:
        self._factories: dict[str, ProviderAdapterFactory] = {}

    def register(self, kind: str, factory: ProviderAdapterFactory) -> None:
        """Register a factory; duplicates raise at import (fail fast)."""
        if kind in self._factories:
            raise ValueError(f"duplicate adapter kind registration: {kind!r}")
        if factory.kind != kind:
            raise ValueError(
                f"kind mismatch: registry key {kind!r} != factory kind {factory.kind!r}"
            )
        self._factories[kind] = factory

    def resolve(self, kind: str) -> ProviderAdapterFactory | None:
        return self._factories.get(kind)

    def known_kinds(self) -> list[str]:
        return sorted(self._factories)


_OPENAI_ALLOWED_HOSTS: frozenset[str] = frozenset({"api.openai.com"})


def _build_default_registry() -> AdapterRegistry:
    registry = AdapterRegistry()
    registry.register(
        "openai",
        BuiltinAdapterProfile(
            kind="openai",
            cost_visibility="none",
            allowed_base_hosts=_OPENAI_ALLOWED_HOSTS,
        ),
    )
    registry.register("groq", BuiltinAdapterProfile(kind="groq", cost_visibility="none"))
    registry.register(
        "openrouter", BuiltinAdapterProfile(kind="openrouter", cost_visibility="full")
    )
    registry.register(
        "gemini",
        BuiltinAdapterProfile(
            kind="gemini",
            cost_visibility="none",
            allowed_base_hosts=_GEMINI_ALLOWED_HOSTS,
        ),
    )
    registry.register(
        "openai-compat",
        BuiltinAdapterProfile(kind="openai-compat", cost_visibility="none", requires_base_url=True),
    )
    return registry


_DEFAULT_REGISTRY: AdapterRegistry = _build_default_registry()


def default_registry() -> AdapterRegistry:
    """The import-time registry with the five built-in kinds (S0-01 §3)."""
    return _DEFAULT_REGISTRY


_QUARANTINE_REASONS: frozenset[str] = frozenset({"adapter_unknown", "capability_unknown"})


@dataclass(frozen=True)
class ConnectionResolution:
    """Outcome of adapter resolution for one connection (S0-01 §4).

    ``connection`` is exposed for display (quarantine UI, diagnostics). Never
    bind an adapter or enter candidate selection from ``connection`` directly:
    use :func:`resolved_connections`, the single supported consumption path.
    A resolution is either resolved with no reason, or quarantined with exactly
    one reason; contradictory states cannot be constructed.
    """

    connection: ConnectionConfig
    resolved: bool
    reason: str | None = None  # "adapter_unknown" | "capability_unknown"

    def __post_init__(self) -> None:
        if self.resolved and self.reason is not None:
            raise ValueError("resolved connection cannot carry a quarantine reason")
        if not self.resolved and self.reason not in _QUARANTINE_REASONS:
            raise ValueError(f"quarantined connection needs a known reason, got {self.reason!r}")


def is_routable(connection: ConnectionConfig) -> bool:
    """True only when the connection's kind has an implemented adapter in this build.

    WI-6 gate: ``catalog.py`` is the single source of truth (``adapter_available``).
    The registry only reads it. A catalogued kind without an adapter (Gemini,
    Groq, OpenRouter) is not routable, and neither is a kind absent from the
    catalogue (Anthropic, A1-01). Routability is not inferred from prefixes.
    """
    return is_routable_kind(connection.kind)


def resolved_connections(
    resolutions: Sequence[ConnectionResolution],
) -> tuple[ConnectionConfig, ...]:
    """The only supported path to connections eligible for binding or selection.

    Quarantined connections (unknown kind or unknown capability) are excluded
    here by construction; S2 must consume resolutions through this function
    rather than iterating ``ConnectionResolution.connection`` directly.
    """
    return tuple(r.connection for r in resolutions if r.resolved)


def validate_providers(
    items: Sequence[ConnectionConfig], registry: AdapterRegistry | None = None
) -> list[ConnectionResolution]:
    """Resolve + validate every connection (load/save hook, S0-01 §4).

    - unknown ``kind`` → quarantined (no raise) + one aggregated
      ``provider_adapter_unknown`` warning event listing known kinds;
    - known-kind rule violations → ``ConfigError`` (whole load). These run
      *before* capability quarantine, so an invalid known provider is never
      masked by an unknown capability;
    - unknown capability strings → quarantined (``capability_unknown``)
      + one aggregated ``provider_capability_unknown`` warning event
      (S0-02 §2 forward-compat rule).
    """
    reg = registry if registry is not None else default_registry()
    resolutions: list[ConnectionResolution] = []
    quarantined_kinds: list[str] = []
    quarantined_caps: list[str] = []

    for conn in items:
        factory = reg.resolve(conn.kind)
        if factory is None:
            resolutions.append(ConnectionResolution(conn, False, "adapter_unknown"))
            quarantined_kinds.append(conn.id)
            continue
        factory.validate_config(conn)  # known-kind rules → ConfigError (never quarantined)
        unknown_caps: list[str] = []
        for model in conn.models:
            _, unknown = parse_capabilities(model.capabilities)
            unknown_caps.extend(unknown)
        if unknown_caps:
            resolutions.append(ConnectionResolution(conn, False, "capability_unknown"))
            quarantined_caps.append(f"{conn.id} ({', '.join(sorted(set(unknown_caps)))})")
            continue
        resolutions.append(ConnectionResolution(conn, True, None))

    if quarantined_kinds:
        logger.warning(
            "provider_adapter_unknown",
            quarantined=quarantined_kinds,
            known_kinds=reg.known_kinds(),
        )
    if quarantined_caps:
        logger.warning(
            "provider_capability_unknown",
            quarantined=quarantined_caps,
            detail="unknown capability strings quarantine the connection (S0-02 §2)",
        )
    return resolutions


def validate_providers_config(
    providers: ProvidersConfig, registry: AdapterRegistry | None = None
) -> list[ConnectionResolution]:
    """Convenience wrapper for a full :class:`ProvidersConfig`."""
    return validate_providers(providers.items, registry)
