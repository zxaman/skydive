"""S1 — provider configuration import path strips privilege flags (S0-01 §7, S0-05 R6).

These tests drive the real import entry points (``import_providers_payload`` and
``import_providers_file``) and assert on their results. They do not call
``strip_privilege_flags`` directly.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from pc_agent.config import AppConfig
from pc_agent.errors import ConfigError
from pc_agent.providers.importer import import_providers_file, import_providers_payload

REF = "cred_" + "e" * 32


def _payload(**conn: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "acct",
        "kind": "openai-compat",
        "base_url": "https://gateway.example.com/v1",
        "credential_ref": REF,
        "models": [{"model_id": "m", "capabilities": ["text"]}],
    }
    base.update(conn)
    return {"version": 1, "items": [base]}


def test_both_privilege_flags_are_false_after_import_payload() -> None:
    result = import_providers_payload(
        _payload(allow_insecure_http=True, allow_private_network=True)
    )
    conn = result.providers.items[0]
    assert conn.allow_insecure_http is False
    assert conn.allow_private_network is False
    assert result.stripped_connection_ids == ("acct",)


def test_both_privilege_flags_are_false_after_import_file(tmp_path: Path) -> None:
    path = tmp_path / "providers.json"
    path.write_text(
        json.dumps(_payload(allow_insecure_http=True, allow_private_network=True)),
        encoding="utf-8",
    )
    result = import_providers_file(path)
    conn = result.providers.items[0]
    assert (conn.allow_insecure_http, conn.allow_private_network) == (False, False)
    assert result.stripped_connection_ids == ("acct",)


def test_stripping_happens_before_validation_private_endpoint_rejected() -> None:
    """A loopback endpoint that needed allow_private_network is rejected on import."""
    payload = _payload(base_url="http://127.0.0.1:1234/v1", allow_private_network=True)
    with pytest.raises(ConfigError, match="allow_private_network"):
        import_providers_payload(payload)


def test_stripping_happens_before_validation_plain_http_rejected() -> None:
    payload = _payload(base_url="http://gateway.example.com/v1", allow_insecure_http=True)
    with pytest.raises(ConfigError, match="allow_insecure_http"):
        import_providers_payload(payload)


def test_import_does_not_mutate_the_input_payload() -> None:
    payload = _payload(allow_insecure_http=True, allow_private_network=True)
    snapshot = copy.deepcopy(payload)
    import_providers_payload(payload)
    assert payload == snapshot


def test_control_app_config_load_keeps_local_privilege_flags(tmp_path: Path) -> None:
    """Only imports are stripped: the app's own config.json keeps deliberate local flags."""
    path = tmp_path / "config.json"
    local = _payload(
        base_url="http://127.0.0.1:1234/v1",
        allow_insecure_http=True,
        allow_private_network=True,
    )
    path.write_text(json.dumps({"providers": local}), encoding="utf-8")
    cfg = AppConfig.load(path)
    conn = cfg.providers.items[0]
    assert conn.allow_insecure_http is True
    assert conn.allow_private_network is True


def test_import_reports_custom_origin_with_explicit_port() -> None:
    result = import_providers_payload(_payload(base_url="https://gateway.example.com/v1"))
    assert result.custom_origins == ("https://gateway.example.com:443",)


def test_import_preserves_quarantine_results() -> None:
    payload = {
        "version": 1,
        "items": [
            {
                "id": "mystery",
                "kind": "not-a-real-kind",
                "models": [{"model_id": "m", "capabilities": ["text"]}],
            },
            {
                "id": "groq-ok",
                "kind": "groq",
                "credential_ref": REF,
                "models": [{"model_id": "m", "capabilities": ["text"]}],
            },
        ],
    }
    result = import_providers_payload(payload)
    by_id = {r.connection.id: r for r in result.resolutions}
    assert by_id["mystery"].resolved is False
    assert by_id["mystery"].reason == "adapter_unknown"
    assert by_id["groq-ok"].resolved is True


def test_structurally_invalid_import_is_rejected() -> None:
    with pytest.raises(ConfigError, match="invalid providers import"):
        import_providers_payload({"items": [{"id": "Bad ID", "kind": "groq", "models": []}]})


def test_import_file_rejects_non_object_and_bad_json(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        import_providers_file(bad_json)
    not_object = tmp_path / "list.json"
    not_object.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ConfigError, match="JSON object"):
        import_providers_file(not_object)


def test_import_file_missing_is_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        import_providers_file(tmp_path / "absent.json")
