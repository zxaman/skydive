"""Primary selection after the ``role`` removal (C-2, S1.1 WI-1). Offline.

The six behaviours of the former ``role`` tests, restated on priority and
``routing_models``. Priority is the single ordering source (A1 §5.2).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pc_agent.providers.config import ProvidersConfig, primary_connection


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
    primary = primary_connection(cfg.items)
    assert primary is not None and primary.id == "openai-default"
    assert primary.priority == 0
    assert primary.routing_models == ["gpt-x"]
    assert primary.selected_model == "gpt-x"


def test_the_first_enabled_provider_by_priority_is_primary() -> None:
    cfg = ProvidersConfig.model_validate(
        {"items": [_conn("a", priority=5), _conn("b", priority=1)]}
    )
    primary = primary_connection(cfg.items)
    assert primary is not None and primary.id == "b"


def test_a_disabled_provider_is_never_primary() -> None:
    cfg = ProvidersConfig.model_validate(
        {"items": [_conn("a", enabled=False, priority=0), _conn("b", priority=1)]}
    )
    primary = primary_connection(cfg.items)
    assert primary is not None and primary.id == "b"


def test_two_legacy_primaries_load_and_the_first_in_file_order_wins() -> None:
    # Legacy ``role`` no longer exists. Migration demotes the extra primary
    # through priority, so this is not an error any more (A1 §7.3 step 5).
    from pc_agent.providers.migration import migrate_providers_payload

    raw = {
        "items": [
            {**_conn("a"), "role": "primary"},
            {**_conn("b"), "role": "primary"},
        ]
    }
    migrated, report = migrate_providers_payload(raw)
    assert [r for r in report] and "'b'" in report[0]
    cfg = ProvidersConfig.model_validate(raw)
    primary = primary_connection(cfg.items)
    assert primary is not None and primary.id == "a"
    assert [c.priority for c in cfg.items] == [0, 1]
    assert migrated["items"][1]["priority"] == 1


def test_routing_models_is_optional_and_bounded() -> None:
    cfg = ProvidersConfig.model_validate({"items": [_conn("a")]})
    assert cfg.items[0].routing_models == []
    assert cfg.items[0].selected_model is None
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"items": [_conn("a", routing_models=[""])]})
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"items": [_conn("a", routing_models=["m", "m"])]})


def test_unknown_keys_are_still_rejected() -> None:
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"items": [], "surprise": True})


def test_a_role_key_is_removed_not_accepted_as_a_field() -> None:
    # Re-adding ``role`` as a field must fail the strict schema (AC-1.9).
    from pc_agent.providers.config import ConnectionConfig

    assert "role" not in ConnectionConfig.model_fields
