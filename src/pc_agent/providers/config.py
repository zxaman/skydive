"""Provider, connection, account and model configuration (Phase 3, S1 — S0-01).

Strict, versioned schema (``ConfigDict(strict=True, extra="forbid")``,
OrbState pattern). All models are pure data: adding a model never
requires adapter code changes; adapter kinds are registry keys, not
closed literals (ADR-008 D5).

Secrets never appear here — only opaque ``credential_ref`` values
(S0-06 §2). Privilege flags (``allow_insecure_http``,
``allow_private_network``) default to ``False`` and are stripped to
``False`` on any config import (S0-05 R6).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pc_agent.providers.catalog import is_routable_kind
from pc_agent.providers.migration import migrate_providers_payload

__all__ = [
    "SLUG_PATTERN",
    "Candidate",
    "ConnectionConfig",
    "FailoverConfig",
    "ModelConfig",
    "PricingClaim",
    "ProvidersConfig",
    "SelectionConfig",
    "primary_connection",
    "renumber_routable",
    "routable_order",
]

#: Immutable connection id (S0-01 §1) — generated once, never derived
#: from mutable fields, unique across ``items``.
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"

_CRED_REF_PATTERN = re.compile(r"^cred_[0-9a-f]{32}$")


class Candidate(NamedTuple):
    """Unit of selection/failover: ``(connection_id, model_id)`` (S0-01 §1)."""

    connection_id: str
    model_id: str


def _coerce_datetime(value: object) -> object:
    """Accept ISO-8601 strings on JSON round-trips inside strict models."""
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise TypeError("expected datetime or ISO-8601 string")


class PricingClaim(BaseModel):
    """Pricing evidence with TTL — stale demotes to ``unknown`` (S0-04 §4)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    tier: Literal["free", "paid", "unknown"]
    source: Literal["provider_metadata", "user_attestation", "provider_side_cap", "observed_cost"]
    verified_at: datetime | None = None

    @field_validator("verified_at", mode="before")
    @classmethod
    def _verified_at_coerce(cls, value: object) -> object:
        return _coerce_datetime(value)


class ModelConfig(BaseModel):
    """Pure data attached to a connection (S0-01 §2).

    ``capabilities`` is deliberately ``list[str]`` rather than the
    literal ``list[Capability]`` sketch: config values not in the enum
    must survive load so the *item* can be quarantined instead of
    failing the whole load (S0-02 §2 forward-compat rule). Known strings
    are converted via :func:`pc_agent.providers.capabilities.parse_capabilities`.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    model_id: str = Field(min_length=1)
    display_name: str = ""
    capabilities: list[str]
    pricing: PricingClaim = Field(
        default_factory=lambda: PricingClaim(
            tier="unknown", source="user_attestation", verified_at=None
        )
    )
    context_window: int | None = None
    max_output_tokens: int | None = None
    enabled: bool = True


class ConnectionConfig(BaseModel):
    """One configured account endpoint; multiple accounts = multiple
    connections sharing a kind (S0-01 §1)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    id: str = Field(pattern=SLUG_PATTERN)
    kind: str = Field(min_length=1)
    label: str = ""
    base_url: str | None = None
    credential_ref: str | None = None
    allow_insecure_http: bool = False
    allow_private_network: bool = False
    billing_consent: Literal["free_only", "allow_credits", "allow_paid"] = "free_only"
    priority: int = 100
    enabled: bool = True
    #: Ordered model ids the user routes through this connection (A1-16). The
    #: first entry is the model the user selected. Stored list, not a choice.
    routing_models: list[str] = Field(default_factory=list)
    models: list[ModelConfig]

    @property
    def selected_model(self) -> str | None:
        """The model the user selected: ``routing_models[0]``, or ``None``.

        Read-only. ``selected_model`` is no longer stored (A1 §7.3); the value
        lives in ``routing_models``.
        """
        return self.routing_models[0] if self.routing_models else None

    @field_validator("routing_models")
    @classmethod
    def _routing_models_shape(cls, value: list[str]) -> list[str]:
        for model_id in value:
            if not 1 <= len(model_id) <= 128:
                raise ValueError("routing_models entries must be 1 to 128 characters")
        if len(set(value)) != len(value):
            raise ValueError("routing_models must not repeat a model id")
        return value

    @field_validator("credential_ref")
    @classmethod
    def _credential_ref_format(cls, value: str | None) -> str | None:
        """Opaque refs must match the S0-06 §2 pattern when present."""
        if value is not None and not _CRED_REF_PATTERN.fullmatch(value):
            raise ValueError("credential_ref must match ^cred_[0-9a-f]{32}$")
        return value


class SelectionConfig(BaseModel):
    """Selection mode (S0-01 §2); hard gates run before scoring in both modes."""

    model_config = ConfigDict(strict=True, extra="forbid")

    mode: Literal["priority", "auto"] = "priority"


class FailoverConfig(BaseModel):
    """Attempt-chain budget (S0-01 §2) — defaults are the recorded S0 proposals.

    ``enabled`` defaults to ``False`` (A1-19). Failover itself is S5.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    enabled: bool = False
    max_attempts: int = 4
    retry_budget_s: float = 30.0
    backoff_base_s: float = 0.5


class ProvidersConfig(BaseModel):
    """Root of the additive ``AppConfig.providers`` section (S0-01 §2)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    version: Literal[1] = 1
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    failover: FailoverConfig = Field(default_factory=FailoverConfig)
    items: list[ConnectionConfig] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_payload(cls, data: object) -> object:
        """Run the A1 §7.3 migration in memory, before strict validation (A1-20).

        Pure: nothing is written here. The file changes only on an explicit save.
        Load, import and save all pass through this validator.
        """
        if not isinstance(data, dict):
            return data
        migrated, _report = migrate_providers_payload(data)
        return migrated

    @model_validator(mode="after")
    def _unique_routable_priorities(self) -> ProvidersConfig:
        """PR-5: enabled routable connections never share a priority.

        Priority is the single ordering source (A1 §5.2), so a tie would make
        the primary ambiguous.
        """
        seen: dict[int, str] = {}
        for conn in self.items:
            if not (conn.enabled and is_routable_kind(conn.kind)):
                continue
            if conn.priority in seen:
                raise ValueError(
                    f"connections {seen[conn.priority]!r} and {conn.id!r} share priority "
                    f"{conn.priority}"
                )
            seen[conn.priority] = conn.id
        return self

    @model_validator(mode="after")
    def _unique_ids_and_models(self) -> ProvidersConfig:
        """Structural uniqueness (S0-01 §4): duplicate ``id`` across items and
        duplicate ``model_id`` within one connection are whole-load
        ``ConfigError``s; the same ``model_id`` on *different* connections
        is legal (multi-account)."""
        seen_ids: set[str] = set()
        for conn in self.items:
            if conn.id in seen_ids:
                raise ValueError(f"duplicate connection id: {conn.id!r}")
            seen_ids.add(conn.id)
            seen_models: set[str] = set()
            for model in conn.models:
                if model.model_id in seen_models:
                    raise ValueError(
                        f"duplicate model_id {model.model_id!r} in connection {conn.id!r}"
                    )
                seen_models.add(model.model_id)
        return self


def routable_order(items: Sequence[ConnectionConfig]) -> list[ConnectionConfig]:
    """Enabled routable connections in candidate order: priority, then id (A1-06)."""
    candidates = [c for c in items if c.enabled and is_routable_kind(c.kind)]
    return sorted(candidates, key=lambda c: (c.priority, c.id))


def primary_connection(items: Sequence[ConnectionConfig]) -> ConnectionConfig | None:
    """The primary: the first routable candidate (A1 §5.2). ``None`` if none exists."""
    order = routable_order(items)
    return order[0] if order else None


def renumber_routable(
    items: Sequence[ConnectionConfig], first_id: str | None = None
) -> list[ConnectionConfig]:
    """Renumber enabled routable connections ``0..n-1`` (PR-5).

    *first_id*, when given, is placed first; the rest keep their relative order.
    Disabled and quarantined connections keep their priority values.
    """
    order = routable_order(items)
    if first_id is not None:
        order = [c for c in order if c.id == first_id] + [c for c in order if c.id != first_id]
    index = {conn.id: position for position, conn in enumerate(order)}
    return [
        item.model_copy(update={"priority": index[item.id]}) if item.id in index else item
        for item in items
    ]
