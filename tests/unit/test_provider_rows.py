"""AC-5.4 list rows and the non-raising catalogue lookup (Qt-free). Offline."""

from __future__ import annotations

from pc_agent.providers.catalog import CATALOG
from pc_agent.providers.config import ConnectionConfig
from pc_agent.ui.provider_rows import (
    UNAVAILABLE_IN_VERSION,
    build_provider_rows,
    find_spec,
    quarantined_connection,
)


def _conn(cid: str, kind: str, **extra: object) -> ConnectionConfig:
    return ConnectionConfig(id=cid, kind=kind, models=[], **extra)  # type: ignore[arg-type]


def test_find_spec_never_raises_for_an_unknown_kind() -> None:
    # Regression: the dialog's _spec used next(...) with no default and raised
    # StopIteration for a kind outside the catalogue.
    assert find_spec("anthropic") is None
    assert find_spec("no-such-kind") is None
    assert find_spec("openai") is not None


def test_a_quarantined_kind_gets_the_exact_status_row() -> None:
    items = [_conn("old-claude", "anthropic", label="Claude work")]
    rows = build_provider_rows(CATALOG, items)
    quarantined = [r for r in rows if r.quarantined]
    assert len(quarantined) == 1
    row = quarantined[0]
    assert row.kind == "anthropic"
    assert row.name == "Claude work"
    assert row.status == UNAVAILABLE_IN_VERSION == "not available in this version"


def test_quarantined_row_name_falls_back_to_the_kind() -> None:
    rows = build_provider_rows(CATALOG, [_conn("x", "anthropic")])
    assert [r.name for r in rows if r.quarantined] == ["anthropic"]


def test_one_row_per_quarantined_kind() -> None:
    items = [_conn("a1", "anthropic"), _conn("a2", "anthropic")]
    rows = [r for r in build_provider_rows(CATALOG, items) if r.quarantined]
    assert [r.kind for r in rows] == ["anthropic"]


def test_catalogue_rows_keep_their_status_and_order() -> None:
    items = [_conn("openai-default", "openai", priority=0)]
    rows = build_provider_rows(CATALOG, items)
    assert [(r.kind, r.status) for r in rows if not r.quarantined] == [
        ("openai", "primary"),
        ("gemini", "not available yet"),
        ("groq", "not available yet"),
        ("openrouter", "not available yet"),
    ]


def test_quarantined_rows_follow_the_catalogue_rows() -> None:
    rows = build_provider_rows(CATALOG, [_conn("old", "anthropic")])
    assert [r.quarantined for r in rows] == [False] * len(CATALOG) + [True]


def test_quarantined_connection_lookup_returns_the_saved_item() -> None:
    items = [_conn("openai-default", "openai"), _conn("old", "anthropic")]
    found = quarantined_connection(items, "anthropic")
    assert found is not None and found.id == "old"
    assert quarantined_connection(items, "openai") is None
    assert quarantined_connection(items, "unknown") is None


def test_a_quarantined_row_is_never_primary() -> None:
    # PR-3: a non-routable connection is never primary, so no catalogue row
    # is marked primary because of it.
    rows = build_provider_rows(CATALOG, [_conn("old", "anthropic", priority=0)])
    assert "primary" not in {r.status for r in rows}
