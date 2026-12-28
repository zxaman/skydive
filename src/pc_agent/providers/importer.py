"""Provider configuration import path (Phase 3, S1 — S0-01 §4/§7, S0-05 R6, S0-06 §6).

An import is configuration that arrived from *outside* the local machine
(a shared file, a backup from another computer). It is therefore treated as
untrusted for privilege purposes:

1. the payload is parsed by the strict ``ProvidersConfig`` schema;
2. **both privilege flags are stripped to ``False``** on every connection
   (``allow_insecure_http`` and ``allow_private_network``, S0-05 R6);
3. the stripped configuration is validated, so a connection that needed a
   flag fails here with ``ConfigError`` rather than passing silently;
4. adapter resolution runs (unknown kinds and capabilities are quarantined).

Stripping happens *before* validation on purpose: a private or plain-HTTP
endpoint in an import is rejected unless the user re-enables it through a
deliberate local action. The app's own ``config.json`` is loaded by
``AppConfig.load`` and keeps its flags; only imports are stripped.

Nothing here writes to disk or performs network I/O.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pc_agent.errors import ConfigError
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig
from pc_agent.providers.registry import (
    AdapterRegistry,
    ConnectionResolution,
    resolved_connections,
    validate_providers,
)
from pc_agent.providers.urls import custom_endpoint_origins, strip_privilege_flags_all

__all__ = ["ProvidersImport", "import_providers_file", "import_providers_payload"]


@dataclass(frozen=True)
class ProvidersImport:
    """Result of an import, ready for the S0-05 R7 visibility interstitial."""

    providers: ProvidersConfig
    """Stripped, validated configuration (privilege flags are all ``False``)."""

    resolutions: tuple[ConnectionResolution, ...]
    """Adapter-resolution outcome per connection (quarantine state)."""

    stripped_connection_ids: tuple[str, ...]
    """Connections whose privilege flags were ``True`` in the payload."""

    custom_origins: tuple[str, ...]
    """Effective ``scheme://host:port`` of custom endpoints, for the interstitial."""

    @property
    def resolved_connections(self) -> tuple[ConnectionConfig, ...]:
        """Connections eligible for binding or selection (quarantine excluded)."""
        return resolved_connections(self.resolutions)


def _format_validation(exc: ValidationError) -> str:
    details: list[str] = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "<root>"
        details.append(f"{location}: {err['msg']}")
    return "; ".join(details)


def import_providers_payload(
    payload: Mapping[str, Any], registry: AdapterRegistry | None = None
) -> ProvidersImport:
    """Import a ``providers`` section given as a mapping.

    Raises:
        ConfigError: the payload is structurally invalid, or a connection
            fails a known-kind rule after its privilege flags were stripped.
    """
    try:
        parsed = ProvidersConfig.model_validate(payload)
    except ValidationError as exc:
        raise ConfigError(f"invalid providers import: {_format_validation(exc)}") from exc

    stripped_ids = tuple(
        conn.id for conn in parsed.items if conn.allow_insecure_http or conn.allow_private_network
    )
    stripped_items = strip_privilege_flags_all(parsed.items)
    stripped = parsed.model_copy(update={"items": stripped_items})

    resolutions = validate_providers(stripped.items, registry)
    return ProvidersImport(
        providers=stripped,
        resolutions=tuple(resolutions),
        stripped_connection_ids=stripped_ids,
        custom_origins=tuple(custom_endpoint_origins(stripped.items)),
    )


def import_providers_file(path: Path, registry: AdapterRegistry | None = None) -> ProvidersImport:
    """Import a ``providers`` section from a JSON file. Read-only."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read providers import: {exc.strerror or exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"providers import is not valid JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ConfigError("providers import must be a JSON object")
    return import_providers_payload(payload, registry)
