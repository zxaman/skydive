"""Provider list rows for the Settings dialog (Qt-free, offline-testable).

The dialog renders these rows and nothing else. Keeping the decisions here lets
them be tested without a display.

AC-5.4: a configured connection whose kind is absent from the catalogue is kept
in the file and is shown as "not available in this version". It is never
discarded, and it cannot be configured, tested or made primary.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pc_agent.providers.catalog import ProviderSpec, get_spec
from pc_agent.providers.config import ConnectionConfig, primary_connection

__all__ = [
    "UNAVAILABLE_IN_VERSION",
    "ProviderRow",
    "build_provider_rows",
    "find_spec",
    "quarantined_connection",
]

#: Exact status text required by AC-5.4.
UNAVAILABLE_IN_VERSION = "not available in this version"


@dataclass(frozen=True)
class ProviderRow:
    """One line of the provider list."""

    kind: str
    name: str
    status: str
    quarantined: bool


def find_spec(kind: str) -> ProviderSpec | None:
    """Catalogue lookup that never raises. ``None`` means not catalogued."""
    return get_spec(kind)


def quarantined_connection(items: Sequence[ConnectionConfig], kind: str) -> ConnectionConfig | None:
    """The first configured connection of *kind* that is absent from the catalogue."""
    if find_spec(kind) is not None:
        return None
    return next((c for c in items if c.kind == kind), None)


def build_provider_rows(
    catalog: Sequence[ProviderSpec], items: Sequence[ConnectionConfig]
) -> list[ProviderRow]:
    """Catalogue rows in catalogue order, then one row per quarantined kind."""
    primary = primary_connection(items)
    primary_kinds = {primary.kind} if primary is not None else set()
    configured = {c.kind for c in items}
    rows: list[ProviderRow] = []
    catalogued: set[str] = set()
    for spec in catalog:
        catalogued.add(spec.kind)
        if not spec.adapter_available:
            status = "not available yet"
        elif spec.kind in primary_kinds:
            status = "primary"
        elif spec.kind in configured:
            status = "secondary"
        else:
            status = "not added"
        rows.append(ProviderRow(spec.kind, spec.display_name, status, quarantined=False))
    seen: set[str] = set()
    for conn in items:
        if conn.kind in catalogued or conn.kind in seen:
            continue
        seen.add(conn.kind)
        rows.append(
            ProviderRow(
                conn.kind,
                conn.label or conn.kind,
                UNAVAILABLE_IN_VERSION,
                quarantined=True,
            )
        )
    return rows
