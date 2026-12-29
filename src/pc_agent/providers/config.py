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
from datetime import datetime
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "SLUG_PATTERN",
    "Candidate",
    "ConnectionConfig",
    "FailoverConfig",
    "ModelConfig",
    "PricingClaim",
    "ProvidersConfig",
    "SelectionConfig",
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
    #: Exactly one enabled connection is primary; the rest are secondary.
    #: Enforced by ProvidersConfig (MVP provider management, no failover yet).
    role: Literal["primary", "secondary"] = "secondary"
    #: The model the user chose for this provider (kept per connection).
    selected_model: str | None = Field(default=None, min_length=1, max_length=128)
    models: list[ModelConfig]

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
    """Attempt-chain budget (S0-01 §2) — defaults are the recorded S0 proposals."""

    model_config = ConfigDict(strict=True, extra="forbid")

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
    def _migrate_and_heal_roles(cls, data: object) -> object:
        """Upgrade the MVP M2 ``active`` field and repair primary election.

        - Legacy ``active: {connection_id, model_id}`` becomes that connection's
          ``role="primary"`` and ``selected_model``. The key is then removed, so
          files written by M2 keep loading and are rewritten in the new shape.
        - Disabled connections are never primary.
        - When enabled connections exist but none is primary, the first enabled
          one is promoted. This repairs a file edited by hand; it is not failover.
        """
        if not isinstance(data, dict):
            return data
        data = dict(data)
        legacy = data.pop("active", None)
        items = data.get("items")
        if not isinstance(items, list):
            return data
        items = [dict(item) if isinstance(item, dict) else item for item in items]
        data["items"] = items
        if isinstance(legacy, dict):
            for item in items:
                if isinstance(item, dict) and item.get("id") == legacy.get("connection_id"):
                    item["role"] = "primary"
                    item["selected_model"] = legacy.get("model_id")
        for item in items:
            if isinstance(item, dict) and item.get("enabled", True) is False:
                item["role"] = "secondary"
        enabled = [item for item in items if isinstance(item, dict) and item.get("enabled", True)]
        if enabled and not any(item.get("role") == "primary" for item in enabled):
            enabled[0]["role"] = "primary"
        return data

    @model_validator(mode="after")
    def _single_primary(self) -> ProvidersConfig:
        """At most one enabled connection may be primary (ambiguity is an error)."""
        primaries = [c.id for c in self.items if c.enabled and c.role == "primary"]
        if len(primaries) > 1:
            raise ValueError(f"more than one primary provider: {primaries!r}")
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
