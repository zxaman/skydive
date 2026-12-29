"""S1 — provider configuration models, AppConfig integration and quarantine (S0-01)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pc_agent.config import AppConfig
from pc_agent.errors import ConfigError
from pc_agent.providers.config import (
    ConnectionConfig,
    ModelConfig,
    PricingClaim,
    ProvidersConfig,
)
from pc_agent.providers.registry import AdapterRegistry, BuiltinAdapterProfile, validate_providers
from pc_agent.providers.urls import strip_privilege_flags_all

REF_A = "cred_" + "a" * 32
REF_B = "cred_" + "b" * 32


def _model(model_id: str = "m1", capabilities: list[str] | None = None) -> dict[str, object]:
    return {"model_id": model_id, "capabilities": capabilities or ["text"]}


def _conn(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "groq-personal",
        "kind": "groq",
        "credential_ref": REF_A,
        "models": [_model()],
    }
    base.update(overrides)
    return base


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


# --- Regression: Phase 1/2 configuration keeps loading unchanged -------------


def test_phase1_config_without_providers_section_loads(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(path, {"logging": {"level": "DEBUG"}, "environment": "production"})
    cfg = AppConfig.load(path)
    assert cfg.logging.level == "DEBUG"
    assert cfg.environment == "production"
    assert cfg.providers.version == 1
    assert cfg.providers.items == []
    assert cfg.providers.selection.mode == "priority"


def test_empty_config_file_still_defaults(tmp_path: Path) -> None:
    cfg = AppConfig.load(tmp_path / "missing.json")
    assert cfg.providers == ProvidersConfig()


def test_unknown_top_level_key_still_rejected_with_providers_present(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(path, {"providers": {"items": []}, "typo_key": 1})
    with pytest.raises(ConfigError, match="typo_key"):
        AppConfig.load(path)


def test_providers_section_round_trips_through_save(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        {
            "providers": {
                "items": [
                    _conn(
                        models=[
                            {
                                "model_id": "llama",
                                "capabilities": ["text", "tools"],
                                "pricing": {
                                    "tier": "free",
                                    "source": "provider_metadata",
                                    "verified_at": "2026-12-19T00:00:00Z",
                                },
                            }
                        ]
                    )
                ]
            }
        },
    )
    cfg = AppConfig.load(path)
    out = tmp_path / "out.json"
    cfg.save(out)
    reloaded = AppConfig.load(out)
    assert reloaded.providers == cfg.providers
    assert reloaded.providers.items[0].models[0].pricing.verified_at is not None


# --- Structural validation (ConfigError, whole load) -------------------------


def test_malformed_connection_id_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(path, {"providers": {"items": [_conn(id="Bad ID!")]}})
    with pytest.raises(ConfigError, match="providers"):
        AppConfig.load(path)


def test_duplicate_connection_id_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(path, {"providers": {"items": [_conn(), _conn()]}})
    with pytest.raises(ConfigError, match="duplicate connection id"):
        AppConfig.load(path)


def test_duplicate_model_id_within_one_connection_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        {"providers": {"items": [_conn(models=[_model("m1"), _model("m1")])]}},
    )
    with pytest.raises(ConfigError, match="duplicate model_id"):
        AppConfig.load(path)


def test_same_model_id_on_two_connections_is_legal_multi_account() -> None:
    cfg = ProvidersConfig.model_validate(
        {
            "items": [
                _conn(id="groq-one", credential_ref=REF_A),
                _conn(id="groq-two", credential_ref=REF_B),
            ]
        }
    )
    assert {c.id for c in cfg.items} == {"groq-one", "groq-two"}


def test_credential_ref_must_match_opaque_pattern() -> None:
    with pytest.raises(ValidationError):
        ConnectionConfig.model_validate(_conn(credential_ref="sk-live-abc"))


def test_secret_material_has_no_config_field() -> None:
    with pytest.raises(ValidationError):
        ConnectionConfig.model_validate(_conn(api_key="sk-canary-123"))


def test_strict_schema_rejects_unknown_fields_on_models() -> None:
    with pytest.raises(ValidationError):
        ModelConfig.model_validate({"model_id": "m", "capabilities": [], "bogus": 1})


def test_pricing_claim_defaults_to_unknown_user_attestation() -> None:
    model = ModelConfig.model_validate(_model())
    assert model.pricing == PricingClaim(
        tier="unknown", source="user_attestation", verified_at=None
    )


def test_billing_consent_defaults_to_free_only() -> None:
    assert ConnectionConfig.model_validate(_conn()).billing_consent == "free_only"


def test_privilege_flags_default_false() -> None:
    conn = ConnectionConfig.model_validate(_conn())
    assert conn.allow_insecure_http is False
    assert conn.allow_private_network is False


# --- Adapter resolution / quarantine (S0-01 §4) -------------------------------


def test_unknown_kind_is_quarantined_not_fatal(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        {
            "providers": {
                "items": [
                    _conn(id="mystery", kind="mystery-cloud"),
                    _conn(id="groq-ok"),
                ]
            }
        },
    )
    cfg = AppConfig.load(path)  # must not raise
    resolutions = {r.connection.id: r for r in validate_providers(cfg.providers.items)}
    assert resolutions["mystery"].resolved is False
    assert resolutions["mystery"].reason == "adapter_unknown"
    assert resolutions["groq-ok"].resolved is True


def test_quarantined_connection_is_never_a_candidate() -> None:
    items = [
        ConnectionConfig.model_validate(_conn(id="mystery", kind="unknown-x")),
        ConnectionConfig.model_validate(_conn(id="groq-ok")),
    ]
    candidates = [r.connection.id for r in validate_providers(items) if r.resolved]
    assert candidates == ["groq-ok"]
    assert "mystery" not in candidates


def test_unknown_capability_quarantines_item_only() -> None:
    items = [
        ConnectionConfig.model_validate(
            _conn(id="future", models=[_model("m", ["text", "hologram"])])
        ),
        ConnectionConfig.model_validate(_conn(id="ok")),
    ]
    resolutions = {r.connection.id: r for r in validate_providers(items)}
    assert resolutions["future"].resolved is False
    assert resolutions["future"].reason == "capability_unknown"
    assert resolutions["ok"].resolved is True


def test_openai_compat_without_base_url_is_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(path, {"providers": {"items": [_conn(id="custom", kind="openai-compat")]}})
    with pytest.raises(ConfigError, match="requires base_url"):
        AppConfig.load(path)


def test_openai_compat_plain_http_public_requires_flag(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write(
        path,
        {
            "providers": {
                "items": [
                    _conn(id="custom", kind="openai-compat", base_url="http://example.com/v1")
                ]
            }
        },
    )
    with pytest.raises(ConfigError, match="allow_insecure_http"):
        AppConfig.load(path)


def test_gemini_rejects_foreign_base_url() -> None:
    conn = ConnectionConfig.model_validate(
        _conn(id="gem", kind="gemini", base_url="https://evil.example.com/v1")
    )
    with pytest.raises(ConfigError, match="foreign base_url"):
        validate_providers([conn])


def test_gemini_accepts_official_host() -> None:
    conn = ConnectionConfig.model_validate(
        _conn(id="gem", kind="gemini", base_url="https://generativelanguage.googleapis.com/v1beta")
    )
    assert validate_providers([conn])[0].resolved is True


def test_duplicate_adapter_registration_fails_fast() -> None:
    registry = AdapterRegistry()
    profile = BuiltinAdapterProfile(kind="openai", cost_visibility="none")
    registry.register("openai", profile)
    with pytest.raises(ValueError, match="duplicate"):
        registry.register("openai", profile)


def test_adapter_registry_kind_mismatch_rejected() -> None:
    registry = AdapterRegistry()
    with pytest.raises(ValueError, match="kind mismatch"):
        registry.register("groq", BuiltinAdapterProfile(kind="openai", cost_visibility="none"))


def test_cost_visibility_is_profile_derived_not_config() -> None:
    conn_fields = ConnectionConfig.model_fields
    assert "cost_visibility" not in conn_fields
    from pc_agent.providers.registry import default_registry

    registry = default_registry()
    assert registry.resolve("openrouter").cost_visibility == "full"  # type: ignore[union-attr]
    assert registry.resolve("openai-compat").cost_visibility == "none"  # type: ignore[union-attr]
    assert registry.known_kinds() == ["gemini", "groq", "openai", "openai-compat", "openrouter"]


# --- Privilege-flag stripping on import (S0-05 R6) ----------------------------


def test_import_strips_both_privilege_flags() -> None:
    items = [
        ConnectionConfig.model_validate(
            _conn(
                id="local",
                kind="openai-compat",
                base_url="http://127.0.0.1:1234/v1",
                allow_insecure_http=True,
                allow_private_network=True,
            )
        )
    ]
    stripped = strip_privilege_flags_all(items)
    assert stripped[0].allow_insecure_http is False
    assert stripped[0].allow_private_network is False
    # Original object is untouched (copy semantics).
    assert items[0].allow_private_network is True


def test_app_config_defaults_do_not_include_secrets() -> None:
    dumped = json.dumps(AppConfig().model_dump(mode="json"))
    assert "cred_" not in dumped
    assert "sk-" not in dumped


def test_providers_config_rejects_bad_retry_type() -> None:
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate({"failover": {"max_attempts": "four"}})
