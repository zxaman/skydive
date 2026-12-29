"""S1 targeted review round 5: regression tests for accepted corrections.

Covers: query-key redaction (one test per added name), token-counter
preservation, resolution retention (mutable config cannot widen the usable set),
and LDH/IDN hostname handling. Pure unit tests; no network.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pc_agent.providers.config import ProvidersConfig
from pc_agent.providers.urls import redact_query, redact_url
from pc_agent.redaction import REDACTED, SECRET_QUERY_KEYS, sanitize_text

# ------------------------------------------------------- query-key redaction

_S0_05_KEYS = ("key", "token", "api_key")
_ADDED_KEYS = (
    "access_token",
    "refresh_token",
    "apikey",
    "client_secret",
    "password",
    "authorization",
    "auth",
    "auth_token",
    "id_token",
    "secret",
    "passwd",
    "api-key",
)


def test_shared_key_set_contains_s0_05_and_added_names() -> None:
    assert set(_S0_05_KEYS) <= SECRET_QUERY_KEYS
    assert set(_ADDED_KEYS) <= SECRET_QUERY_KEYS


@pytest.mark.parametrize("name", _S0_05_KEYS + _ADDED_KEYS)
def test_structured_url_redacts_each_key(name: str) -> None:
    out = redact_url(f"https://api.example.com/v1?{name}=SUPERSECRET123&model=m")
    assert "SUPERSECRET123" not in out
    assert "model=m" in out


@pytest.mark.parametrize("name", _S0_05_KEYS + _ADDED_KEYS)
def test_free_text_redacts_each_key(name: str) -> None:
    out = sanitize_text(f"request failed: https://api.example.com/v1?{name}=SUPERSECRET123&x=1")
    assert "SUPERSECRET123" not in out
    assert REDACTED in out
    assert "x=1" in out


@pytest.mark.parametrize("name", _ADDED_KEYS)
def test_query_key_match_is_case_insensitive_in_structured_path(name: str) -> None:
    out = redact_query(f"{name.upper()}=SUPERSECRET123")
    assert "SUPERSECRET123" not in out


@pytest.mark.parametrize(
    "name", ["max_tokens", "input_tokens", "output_tokens", "total_tokens", "tokens_used"]
)
def test_token_counters_are_not_redacted(name: str) -> None:
    """Billing diagnostics must stay readable (user's redaction exception)."""
    url = f"https://api.example.com/v1?{name}=512&model=m"
    assert f"{name}=512" in redact_url(url)
    assert f"{name}=512" in sanitize_text(f"usage {name}=512 model=m")


# ------------------------------------------------- resolution retention


def _conn(cid: str, kind: str = "groq") -> dict:
    return {
        "id": cid,
        "kind": kind,
        "credential_ref": "cred_" + "a" * 32,
        "models": [{"model_id": "m", "capabilities": ["text"]}],
    }


def _app_config(*items: dict):
    from pc_agent.config.settings import AppConfig

    return AppConfig(providers=ProvidersConfig.model_validate({"items": list(items)}))


def test_removed_connection_leaves_usable_set_after_mutation() -> None:
    cfg = _app_config(_conn("keep"), _conn("gone"))
    assert [c.id for c in cfg.resolved_providers] == ["keep", "gone"]
    cfg.providers.items.pop(1)
    assert [c.id for c in cfg.resolved_providers] == ["keep"]


def test_appended_unknown_kind_is_not_usable_after_mutation() -> None:
    cfg = _app_config(_conn("keep"))
    extra = ProvidersConfig.model_validate({"items": [_conn("sneaky", kind="no-such-kind")]}).items[
        0
    ]
    cfg.providers.items.append(extra)
    assert [c.id for c in cfg.resolved_providers] == ["keep"]


def test_unresolved_connection_never_appears_in_usable_set() -> None:
    """S2 contract: candidates come only from resolved_providers. A connection
    with an unknown kind must not reach that set, even when it was loaded."""
    cfg = _app_config(_conn("good"), _conn("bad", kind="no-such-kind"))
    ids = [c.id for c in cfg.resolved_providers]
    assert ids == ["good"]
    assert "bad" not in ids


def test_resolution_cache_reused_when_config_unchanged() -> None:
    cfg = _app_config(_conn("keep"))
    first = cfg.provider_resolutions
    assert cfg.provider_resolutions is first


# ------------------------------------------- refutation scope (S0-02 §5, approved)


def test_success_restores_only_the_exercised_capability() -> None:
    from datetime import timedelta

    from pc_agent.providers.capabilities import Capability, CapabilityEvidence, CapabilityRegistry

    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    key = ("groq", "llama")
    reg = CapabilityRegistry()
    reg.set_declared(key, {Capability.TOOLS, Capability.TEXT})
    reg.add_evidence(
        key,
        CapabilityEvidence(
            capability=Capability.TOOLS, status="refuted", source="observed", at=now
        ),
    )
    reg.add_evidence(
        key,
        CapabilityEvidence(capability=Capability.TEXT, status="refuted", source="observed", at=now),
    )
    # Only TEXT was exercised successfully.
    reg.record_success(key, Capability.TEXT, now=now + timedelta(minutes=1))
    eff = reg.effective(key, now=now + timedelta(minutes=2))
    assert Capability.TEXT in eff
    assert Capability.TOOLS not in eff


def test_passive_declaration_never_overrides_unexpired_refutation() -> None:
    from datetime import timedelta

    from pc_agent.providers.capabilities import Capability, CapabilityEvidence, CapabilityRegistry

    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    key = ("groq", "llama")
    reg = CapabilityRegistry()
    reg.set_declared(key, {Capability.TOOLS})
    reg.add_evidence(
        key,
        CapabilityEvidence(
            capability=Capability.TOOLS, status="refuted", source="observed", at=now
        ),
    )
    reg.add_evidence(
        key,
        CapabilityEvidence(
            capability=Capability.TOOLS,
            status="supported",
            source="declared",
            at=now + timedelta(hours=1),
        ),
    )
    assert Capability.TOOLS not in reg.effective(key, now=now + timedelta(hours=2))


def test_grace_ceiling_is_independent_of_concurrency_wait() -> None:
    from pc_agent.providers.pool import MAX_SHUTDOWN_GRACE_S, TransportLimits

    assert MAX_SHUTDOWN_GRACE_S == 30.0
    # Changing the checkout wait must not move the shutdown ceiling.
    assert TransportLimits(concurrency_wait_s=5.0).concurrency_wait_s == 5.0
    assert MAX_SHUTDOWN_GRACE_S == 30.0
