"""WI-6 routability gate: only an implemented adapter is routable (S1.1). Offline."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pc_agent.providers.config import ConnectionConfig, ProvidersConfig, primary_connection
from pc_agent.providers.registry import is_routable


def _conn(kind: str, cid: str = "c1", **extra: object) -> ConnectionConfig:
    return ConnectionConfig(id=cid, kind=kind, models=[], **extra)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("openai", True),
        ("gemini", False),
        ("groq", False),
        ("openrouter", False),
        ("anthropic", False),  # not catalogued (A1-01)
        ("openai-compat", False),  # registry profile only, not catalogued
        ("not-a-provider", False),
    ],
)
def test_only_openai_is_routable(kind: str, expected: bool) -> None:
    assert is_routable(_conn(kind)) is expected


def test_a_non_routable_connection_is_never_the_primary() -> None:
    # PR-3: a disabled or non-routable connection never appears as primary.
    cfg = ProvidersConfig.model_validate(
        {
            "items": [
                {"id": "g", "kind": "gemini", "models": [], "priority": 0},
                {"id": "o", "kind": "openai", "models": [], "priority": 5},
            ]
        }
    )
    primary = primary_connection(cfg.items)
    assert primary is not None and primary.id == "o"


def test_routability_reads_the_catalogue(monkeypatch: pytest.MonkeyPatch) -> None:
    # Single source of truth: flipping the catalogue flag flips the gate.
    from pc_agent.providers import catalog

    original = catalog.CATALOG
    flipped = tuple(
        replace(spec, adapter_available=True) if spec.kind == "groq" else spec for spec in original
    )
    monkeypatch.setattr(catalog, "CATALOG", flipped)
    assert is_routable(_conn("groq")) is True
