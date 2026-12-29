"""Primary/secondary rules and per-connection model choice in the configuration (offline)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pc_agent.providers.config import ProvidersConfig


def _conn(cid: str, **extra: object) -> dict[str, object]:
    base: dict[str, object] = {"id": cid, "kind": "openai", "models": []}
    base.update(extra)
    return base


def test_legacy_active_selection_becomes_the_primary_with_its_model() -> None:
    cfg = ProvidersConfig.model_validate(
        {
            "items": [_conn("openai-default")],
            "active": {"connection_id": "openai-default", "model_id": "gpt-x"},
        }
    )
    assert cfg.items[0].role == "primary"
    assert cfg.items[0].selected_model == "gpt-x"


def test_with_no_primary_the_first_enabled_provider_is_promoted() -> None:
    cfg = ProvidersConfig.model_validate({"items": [_conn("a"), _conn("b", role="secondary")]})
    assert [c.role for c in cfg.items] == ["primary", "secondary"]


def test_a_disabled_provider_is_never_primary() -> None:
    cfg = ProvidersConfig.model_validate(
        {"items": [_conn("a", enabled=False, role="primary"), _conn("b")]}
    )
    assert [(c.id, c.role) for c in cfg.items] == [("a", "secondary"), ("b", "primary")]


def test_two_enabled_primaries_are_an_error_not_silently_repaired() -> None:
    with pytest.raises(ValidationError, match="more than one primary"):
        ProvidersConfig.model_validate(
            {"items": [_conn("a", role="primary"), _conn("b", role="primary")]}
        )


def test_selected_model_is_optional_and_bounded() -> None:
    assert ProvidersConfig.model_validate({"items": [_conn("a")]}).items[0].selected_model is None
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"items": [_conn("a", selected_model="")]})


def test_unknown_keys_are_still_rejected() -> None:
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"items": [], "surprise": True})
