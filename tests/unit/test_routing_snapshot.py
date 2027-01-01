"""No-routing-change regression snapshot for the S1.1 migration (offline).

The snapshot is the effective routing order: the primary first, then the rest,
as ``(connection id, selected model)`` pairs. For each legacy fixture the
expected value is written by hand from the pre-A1 (M2) behaviour, so the test
does not compare the migration with itself.

Pre-A1 behaviour used as the reference:
- primary = the enabled connection with ``role == "primary"``; with none, the
  first enabled connection; a disabled connection is never primary;
- the routed model = ``selected_model``; ``active`` sets both primary and model.

Intended differences, recorded here so they are not silent:
- a file with two ``role=primary`` entries was refused by M2 validation; A1
  keeps the first in file order and demotes the other (A1 §7.3 step 5);
- the order of non-primary connections follows ``(priority, id)``, which M2
  never used because M2 had no failover.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pc_agent.config.settings import AppConfig, save_provider_items
from pc_agent.providers.config import ProvidersConfig, primary_connection, routable_order


def _conn(cid: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": cid,
        "kind": "openai",
        "credential_ref": None,
        "models": [],
    }
    base.update(extra)
    return base


def _snapshot(items: Any) -> list[tuple[str, str | None]]:
    return [(c.id, c.selected_model) for c in routable_order(items)]


# (name, legacy providers section, expected effective routing before any save)
FIXTURES: list[tuple[str, dict[str, Any], list[tuple[str, str | None]]]] = [
    (
        "one_primary",
        {"items": [_conn("openai-default", role="primary", selected_model="gpt-a")]},
        [("openai-default", "gpt-a")],
    ),
    (
        "primary_second_of_three",
        {
            "items": [
                _conn("a", role="secondary", selected_model="m-a"),
                _conn("b", role="primary", selected_model="m-b"),
                _conn("c", role="secondary", selected_model="m-c"),
            ]
        },
        [("b", "m-b"), ("a", "m-a"), ("c", "m-c")],
    ),
    (
        "primary_disabled_first_enabled_takes_over",
        {
            "items": [
                _conn("a", role="primary", enabled=False, selected_model="m-a"),
                _conn("b", role="secondary", selected_model="m-b"),
            ]
        },
        [("b", "m-b")],
    ),
    (
        "two_role_primaries_first_in_file_wins",
        {
            "items": [
                _conn("a", role="primary", selected_model="m-a"),
                _conn("b", role="primary", selected_model="m-b"),
            ]
        },
        [("a", "m-a"), ("b", "m-b")],
    ),
    (
        "selected_model_alone",
        {"items": [_conn("a", selected_model="gpt-x")]},
        [("a", "gpt-x")],
    ),
    (
        "selected_model_already_in_routing_models",
        {"items": [_conn("a", selected_model="y", routing_models=["y", "x"])]},
        [("a", "y")],
    ),
    (
        "selected_model_prepended_to_routing_models",
        {"items": [_conn("a", selected_model="y", routing_models=["x"])]},
        [("a", "y")],
    ),
    (
        "legacy_active_sets_primary_and_model",
        {
            "items": [_conn("a"), _conn("b")],
            "active": {"connection_id": "b", "model_id": "gpt-x"},
        },
        [("b", "gpt-x"), ("a", None)],
    ),
    (
        "no_failover_key_changes_nothing_routed",
        {"items": [_conn("a", role="primary", selected_model="m")]},
        [("a", "m")],
    ),
]


def _write(path: Path, providers: dict[str, Any]) -> None:
    path.write_text(json.dumps({"providers": providers}, indent=2) + "\n", encoding="utf-8")


@pytest.mark.parametrize(("name", "legacy", "expected"), FIXTURES, ids=[f[0] for f in FIXTURES])
def test_effective_routing_is_unchanged_by_the_migration(
    tmp_path: Path, name: str, legacy: dict[str, Any], expected: list[tuple[str, str | None]]
) -> None:
    path = tmp_path / "config.json"
    _write(path, legacy)
    assert _snapshot(AppConfig.load(path).providers.items) == expected


@pytest.mark.parametrize(("name", "legacy", "expected"), FIXTURES, ids=[f[0] for f in FIXTURES])
def test_the_snapshot_survives_a_migrating_save_and_reload(
    tmp_path: Path, name: str, legacy: dict[str, Any], expected: list[tuple[str, str | None]]
) -> None:
    path = tmp_path / "config.json"
    _write(path, legacy)
    save_provider_items(AppConfig.load(path).providers.items, path)
    assert _snapshot(AppConfig.load(path).providers.items) == expected


def test_the_primary_keeps_priority_zero_and_the_selected_model() -> None:
    # Priority semantics are unchanged: the primary is at priority 0 and its
    # selected model is routing_models[0]. Nothing new is routed.
    raw = {"items": [_conn("b", role="primary", selected_model="m-b")]}
    primary = primary_connection(ProvidersConfig.model_validate(raw).items)
    assert primary is not None
    assert (primary.id, primary.priority, primary.routing_models) == ("b", 0, ["m-b"])
