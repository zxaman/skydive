"""Provider setup logic (MVP M2). Offline only: in-memory credentials and httpx.MockTransport."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from pc_agent.providers.config import ConnectionConfig, ModelConfig, ProvidersConfig
from pc_agent.providers.credentials import (
    CredentialReadError,
    CredentialService,
    InMemoryCredentialStore,
)
from pc_agent.providers.openai_adapter import OPENAI_DEFAULT_BASE_URL
from pc_agent.providers.setup import (
    DEFAULT_OPENAI_CONNECTION_ID,
    SetupError,
    ensure_openai_connection,
    run_connection_test,
    select_model,
    store_api_key,
)

KEY = "sk-test-SETUP-KEY-4242"
PUBLIC = "93.184.216.34"


def _resolver(addresses: list[str]) -> Callable[[str, int | None], Any]:
    return lambda host, port: [(2, 1, 6, "", (a, port or 443)) for a in addresses]


def _providers() -> ProvidersConfig:
    return ensure_openai_connection(ProvidersConfig())


def _mock(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


# --- key storage: the key lives only in the credential store -----------------


def test_first_save_creates_a_ref_and_the_config_holds_only_the_ref() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    updated = store_api_key(_providers(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    conn = updated.items[0]
    assert conn.credential_ref is not None
    assert creds.preflight(conn.credential_ref) == KEY


def test_config_serialisation_never_contains_the_key() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    updated = store_api_key(_providers(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    dumped = updated.model_dump_json()
    assert KEY not in dumped
    assert KEY not in json.dumps(updated.model_dump(mode="json"))
    assert "sk-" not in dumped


def test_rotation_keeps_the_same_ref() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    first = store_api_key(_providers(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    ref = first.items[0].credential_ref
    second = store_api_key(first, DEFAULT_OPENAI_CONNECTION_ID, "sk-test-ROTATED-9", creds)
    assert second.items[0].credential_ref == ref
    assert creds.preflight(ref) == "sk-test-ROTATED-9"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad", ["", "   ", "sk-with space", "sk-line\nbreak", "x" * 600, "sk\x00bad"]
)
def test_malformed_keys_are_rejected_without_echoing_them(bad: str) -> None:
    creds = CredentialService(InMemoryCredentialStore())
    with pytest.raises(SetupError) as info:
        store_api_key(_providers(), DEFAULT_OPENAI_CONNECTION_ID, bad, creds)
    assert str(info.value) == "the API key format is invalid"
    assert KEY not in str(info.value)


def test_store_failure_is_reported_as_setup_error_and_leaves_config_unchanged() -> None:
    class Failing(InMemoryCredentialStore):
        def store(self, ref: str, secret: str) -> None:
            raise CredentialReadError("store down", ref=ref)

    creds = CredentialService(Failing())
    providers = _providers()
    with pytest.raises(SetupError):
        store_api_key(providers, DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    assert providers.items[0].credential_ref is None


def test_saving_a_key_for_an_unknown_connection_is_refused() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    with pytest.raises(SetupError):
        store_api_key(_providers(), "no-such-conn", KEY, creds)


# --- default connection and model selection ----------------------------------


def test_ensure_openai_connection_is_idempotent() -> None:
    once = _providers()
    twice = ensure_openai_connection(once)
    assert [c.id for c in twice.items] == [DEFAULT_OPENAI_CONNECTION_ID]


def test_select_model_adds_it_and_sets_the_active_selection() -> None:
    updated = select_model(_providers(), DEFAULT_OPENAI_CONNECTION_ID, "gpt-test")
    assert updated.active is not None
    assert updated.active.model_id == "gpt-test"
    assert [m.model_id for m in updated.items[0].models] == ["gpt-test"]


def test_selecting_an_existing_model_does_not_duplicate_it() -> None:
    once = select_model(_providers(), DEFAULT_OPENAI_CONNECTION_ID, "gpt-test")
    twice = select_model(once, DEFAULT_OPENAI_CONNECTION_ID, "gpt-test")
    assert len(twice.items[0].models) == 1


@pytest.mark.parametrize("bad", ["", "../etc", "gpt test", "x" * 200, "gpt;rm"])
def test_invalid_model_identifiers_are_rejected(bad: str) -> None:
    with pytest.raises(SetupError):
        select_model(_providers(), DEFAULT_OPENAI_CONNECTION_ID, bad)


def test_active_selection_must_name_a_configured_enabled_model() -> None:
    base = select_model(_providers(), DEFAULT_OPENAI_CONNECTION_ID, "gpt-test")
    data = base.model_dump(mode="python")
    data["active"] = {"connection_id": DEFAULT_OPENAI_CONNECTION_ID, "model_id": "not-configured"}
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate(data)
    data["active"] = {"connection_id": "missing-conn", "model_id": "gpt-test"}
    with pytest.raises(ValidationError):
        ProvidersConfig.model_validate(data)


def test_configs_without_an_active_selection_still_load() -> None:
    """Additive field: an older providers section (no ``active``) remains valid."""
    loaded = ProvidersConfig.model_validate({"version": 1, "items": []})
    assert loaded.active is None


# --- connection test: fixed statuses through the real adapter path -----------


def _conn(ref: str | None, **extra: Any) -> ConnectionConfig:
    return ConnectionConfig(
        id=DEFAULT_OPENAI_CONNECTION_ID,
        kind="openai",
        credential_ref=ref,
        models=[ModelConfig(model_id="gpt-test", capabilities=["text"])],
        **extra,
    )


def _stored(creds: CredentialService) -> str:
    return creds.create(KEY)


def test_successful_test_reports_models_and_message() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _conn(ref),
        creds,
        model_id="gpt-test",
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": [{"id": "gpt-test"}]})),
    )
    assert result.ok
    assert result.status == "ok"
    assert result.models == ("gpt-test",)


def test_missing_model_is_reported_with_the_visible_list() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _conn(ref),
        creds,
        model_id="gpt-absent",
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": [{"id": "gpt-other"}]})),
    )
    assert result.status == "model_unavailable"
    assert result.models == ("gpt-other",)


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (httpx.Response(401, json={"error": {"code": "invalid_api_key"}}), "auth_failed"),
        (httpx.Response(401, json={"error": {}}), "provider_error"),
        (httpx.Response(429, json={"error": {"code": "insufficient_quota"}}), "quota_or_billing"),
        (httpx.Response(402, json={}), "quota_or_billing"),
        (httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}), "rate_limited"),
        (httpx.Response(500, json={}), "provider_unavailable"),
        (httpx.Response(302, headers={"Location": "https://x.example"}), "provider_error"),
    ],
)
def test_provider_statuses_map_to_fixed_results(response: httpx.Response, status: str) -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _conn(ref),
        creds,
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: response),
    )
    assert result.status == status


def test_timeout_is_reported_as_network_failure() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)

    def timing_out(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    result = run_connection_test(
        _conn(ref), creds, resolver=_resolver([PUBLIC]), http_transport=_mock(timing_out)
    )
    assert result.status == "network_failed"


def test_private_destination_is_refused_before_any_request() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    calls: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"data": []})

    result = run_connection_test(
        _conn(ref), creds, resolver=_resolver(["10.0.0.9"]), http_transport=_mock(record)
    )
    assert result.status == "destination_refused"
    assert calls == []


def test_missing_key_and_missing_ref_are_distinct_fixed_results() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    assert run_connection_test(_conn(None), creds).status == "key_missing"
    # A ref with no stored secret is also "key missing", not a crash.
    assert run_connection_test(_conn("cred_" + "a" * 32), creds).status == "key_missing"


def test_unreadable_store_is_reported_without_detail() -> None:
    class Unreadable(InMemoryCredentialStore):
        def load(self, ref: str) -> str | None:
            raise CredentialReadError("secret detail", ref=ref)

    creds = CredentialService(Unreadable())
    ref = creds.create(KEY)
    result = run_connection_test(_conn(ref), creds, resolver=_resolver([PUBLIC]))
    assert result.status == "key_unreadable"
    assert "secret detail" not in result.message


def test_the_key_never_reaches_any_result_field_even_if_echoed() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)

    def echoing(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": KEY}})

    result = run_connection_test(
        _conn(ref), creds, resolver=_resolver([PUBLIC]), http_transport=_mock(echoing)
    )
    assert KEY not in repr(result)
    assert KEY not in result.message


def test_default_base_url_is_the_only_openai_origin_used() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    seen: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"data": []})

    run_connection_test(
        _conn(ref), creds, resolver=_resolver([PUBLIC]), http_transport=_mock(record)
    )
    assert seen == [f"{OPENAI_DEFAULT_BASE_URL}/models"]
