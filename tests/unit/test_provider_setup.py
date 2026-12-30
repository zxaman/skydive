"""Provider configuration and connection-test logic (Qt-free). Offline only.

In-memory credentials and httpx.MockTransport. No live calls, no real keys:
the key below is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from pc_agent.providers.config import ConnectionConfig, ModelConfig, ProvidersConfig
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.errors import CredentialError
from pc_agent.providers.setup import (
    DEFAULT_OPENAI_CONNECTION_ID,
    SetupError,
    add_provider,
    remove_provider,
    run_connection_test,
    select_model,
    set_primary,
    store_api_key,
)

KEY = "sk-proj-SETUP-TEST-KEY-4242abcdef"
PUBLIC = "93.184.216.34"


def _resolver(addresses: list[str]) -> Callable[[str, int | None], Any]:
    return lambda host, port: [(2, 1, 6, "", (a, port or 443)) for a in addresses]


def _mock(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _openai(ref: str | None = None, **extra: Any) -> ConnectionConfig:
    return ConnectionConfig(
        id=DEFAULT_OPENAI_CONNECTION_ID,
        kind="openai",
        credential_ref=ref,
        models=[ModelConfig(model_id="gpt-test", capabilities=["text"])],
        **extra,
    )


def _with_openai() -> ProvidersConfig:
    return add_provider(ProvidersConfig(), "openai")


# -- adding providers and roles -----------------------------------------------


def test_first_added_provider_is_primary_by_priority() -> None:
    providers = add_provider(ProvidersConfig(), "openai")
    assert [(c.id, c.priority, c.enabled) for c in providers.items] == [
        (DEFAULT_OPENAI_CONNECTION_ID, 0, True)
    ]


def test_only_providers_with_an_adapter_can_be_added() -> None:
    for kind in ("gemini", "groq", "openrouter"):
        with pytest.raises(SetupError, match="no adapter"):
            add_provider(ProvidersConfig(), kind)


def test_anthropic_cannot_be_added_because_it_is_not_catalogued() -> None:
    # AC-5.2 / AC-5.3: a kind outside the catalogue is refused by add_provider.
    with pytest.raises(SetupError, match="unknown provider"):
        add_provider(ProvidersConfig(), "anthropic")


def test_unknown_provider_kind_is_refused() -> None:
    with pytest.raises(SetupError, match="unknown provider"):
        add_provider(ProvidersConfig(), "not-a-provider")


def test_a_provider_cannot_be_added_twice() -> None:
    with pytest.raises(SetupError, match="already configured"):
        add_provider(_with_openai(), "openai")


def test_set_primary_moves_the_connection_to_priority_zero() -> None:
    providers = _with_openai()
    assert [c.priority for c in providers.items] == [0]
    # Only OpenAI has an adapter, so the multi-connection case is built directly,
    # using the same validation as the public path.
    second = ConnectionConfig(id="openai-backup", kind="openai", models=[], enabled=True)
    both = ProvidersConfig.model_validate(
        {**providers.model_dump(), "items": [*providers.model_dump()["items"], second.model_dump()]}
    )
    assert [(c.id, c.priority) for c in both.items] == [
        (DEFAULT_OPENAI_CONNECTION_ID, 0),
        ("openai-backup", 1),
    ]
    moved = set_primary(both, "openai-backup")
    assert [(c.id, c.priority) for c in moved.items] == [
        (DEFAULT_OPENAI_CONNECTION_ID, 1),
        ("openai-backup", 0),
    ]


def test_a_disabled_provider_cannot_be_made_primary() -> None:
    providers = _with_openai()
    disabled = providers.items[0].model_copy(update={"enabled": False})
    data = providers.model_dump()
    data["items"] = [disabled.model_dump()]
    base = ProvidersConfig.model_validate(data)
    with pytest.raises(SetupError, match="disabled"):
        set_primary(base, DEFAULT_OPENAI_CONNECTION_ID)


def test_removing_the_primary_renumbers_so_the_next_provider_is_primary() -> None:
    providers = _with_openai()
    second = ConnectionConfig(id="openai-backup", kind="openai", models=[])
    data = providers.model_dump()
    data["items"] = [*data["items"], second.model_dump()]
    both = ProvidersConfig.model_validate(data)
    updated, ref = remove_provider(both, DEFAULT_OPENAI_CONNECTION_ID)
    assert ref is None
    assert [(c.id, c.priority) for c in updated.items] == [("openai-backup", 0)]


def test_removing_returns_the_credential_ref_to_delete() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    updated = store_api_key(_with_openai(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    ref = updated.items[0].credential_ref
    after, removed_ref = remove_provider(updated, DEFAULT_OPENAI_CONNECTION_ID)
    assert removed_ref == ref
    assert after.items == []


# -- key storage and provider-specific validation -------------------------------


def test_first_save_creates_a_ref_and_the_config_holds_only_the_ref() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    updated = store_api_key(_with_openai(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    conn = updated.items[0]
    assert conn.credential_ref is not None
    assert creds.preflight(conn.credential_ref) == KEY
    assert KEY not in updated.model_dump_json()


def test_rotation_keeps_the_same_ref_and_replaces_the_secret() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    first = store_api_key(_with_openai(), DEFAULT_OPENAI_CONNECTION_ID, KEY, creds)
    ref = first.items[0].credential_ref
    second = store_api_key(first, DEFAULT_OPENAI_CONNECTION_ID, KEY + "-2", creds)
    assert second.items[0].credential_ref == ref
    assert creds.preflight(ref) == KEY + "-2"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ("", "empty"),
        ("   \n\t ", "empty"),
        ("sk-proj-abc def ghijklmnopqrstu", "space"),
        ("Bearer sk-proj-abcdefghijklmnopqrstu", "space"),
        ("sk-proj-abcdefghijklmno\nqrstuvwxyz", "line break"),
        ("sk-\u200bproj-abcdefghijklmnopqrs", "hidden"),
        ("abc-" + "x" * 40, "start with 'sk-'"),
        ("sk-short", "too short"),
        ("sk-" + "a" * 600, "too long"),
    ],
)
def test_malformed_openai_keys_are_rejected_before_anything_is_stored(
    bad: str, reason: str
) -> None:
    creds = CredentialService(InMemoryCredentialStore())
    with pytest.raises(SetupError) as info:
        store_api_key(_with_openai(), DEFAULT_OPENAI_CONNECTION_ID, bad, creds)
    assert reason in str(info.value)
    assert creds.store.list_refs() == []


def test_invisible_edges_from_the_clipboard_are_removed_before_storing() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    updated = store_api_key(
        _with_openai(), DEFAULT_OPENAI_CONNECTION_ID, "\ufeff" + KEY + " \r\n", creds
    )
    ref = updated.items[0].credential_ref
    assert creds.preflight(ref) == KEY  # type: ignore[arg-type]


def test_store_failure_is_reported_as_setup_error_and_config_is_unchanged() -> None:
    class Failing(InMemoryCredentialStore):
        def store(self, ref: str, secret: str) -> None:
            raise CredentialError("store refused", ref=ref)

    providers = _with_openai()
    with pytest.raises(SetupError, match="could not be stored"):
        store_api_key(providers, DEFAULT_OPENAI_CONNECTION_ID, KEY, CredentialService(Failing()))
    assert providers.items[0].credential_ref is None


def test_saving_a_key_for_an_unknown_connection_is_refused() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    with pytest.raises(SetupError, match="unknown provider"):
        store_api_key(_with_openai(), "missing", KEY, creds)


# -- model selection --------------------------------------------------------


def test_selected_model_is_kept_per_connection() -> None:
    providers = _with_openai()
    chosen = select_model(providers, DEFAULT_OPENAI_CONNECTION_ID, "gpt-4o-mini")
    assert chosen.items[0].selected_model == "gpt-4o-mini"


@pytest.mark.parametrize("bad", ["", "bad model", "-leading", "a" * 129, "gpt;drop"])
def test_invalid_model_identifiers_are_rejected(bad: str) -> None:
    with pytest.raises(SetupError, match="invalid"):
        select_model(_with_openai(), DEFAULT_OPENAI_CONNECTION_ID, bad)


# -- connection test ------------------------------------------------------


def _stored(creds: CredentialService) -> str:
    return creds.create(KEY)


def test_successful_test_reports_models_and_message() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _openai(ref),
        creds,
        model_id="gpt-test",
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": [{"id": "gpt-test"}]})),
    )
    assert result.ok
    assert result.models == ("gpt-test",)
    assert result.http_status is None


def test_missing_model_is_reported_with_the_visible_list() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _openai(ref),
        creds,
        model_id="gpt-absent",
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": [{"id": "gpt-other"}]})),
    )
    assert result.status == "model_unavailable"
    assert result.models == ("gpt-other",)


@pytest.mark.parametrize(
    ("response", "status", "code"),
    [
        # Regression: a bare 401 on the model list is a rejected key, not "unexpected response".
        (httpx.Response(401, json={"error": {}}), "auth_failed", 401),
        (httpx.Response(401, json={"error": {"code": "invalid_api_key"}}), "auth_failed", 401),
        (httpx.Response(403, json={}), "auth_failed", 403),
        (
            httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
            "quota_or_billing",
            429,
        ),
        (httpx.Response(402, json={}), "quota_or_billing", 402),
        (httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}), "rate_limited", 429),
        (httpx.Response(500, json={}), "provider_unavailable", 500),
        (httpx.Response(302, headers={"Location": "https://x.example"}), "provider_error", 302),
    ],
)
def test_provider_statuses_map_to_fixed_results(
    response: httpx.Response, status: str, code: int
) -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    result = run_connection_test(
        _openai(ref),
        creds,
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _, r=response: r),
    )
    assert result.status == status
    assert result.http_status == code
    if status == "auth_failed":
        assert f"HTTP {code}" in result.message


def test_timeout_is_reported_as_network_failure_not_provider_error() -> None:
    # Regression: TimeoutError subclasses ProviderError, so the timeout branch must come first.
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)

    def timing_out(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    result = run_connection_test(
        _openai(ref), creds, resolver=_resolver([PUBLIC]), http_transport=_mock(timing_out)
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
        _openai(ref), creds, resolver=_resolver(["10.0.0.5"]), http_transport=_mock(record)
    )
    assert result.status == "destination_refused"
    assert calls == []


def test_unavailable_adapter_makes_no_network_call() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    calls: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"data": []})

    groq = ConnectionConfig(id="groq-default", kind="groq", credential_ref=ref, models=[])
    result = run_connection_test(
        groq, creds, resolver=_resolver([PUBLIC]), http_transport=_mock(record)
    )
    assert result.status == "adapter_unavailable"
    assert calls == []


def test_missing_key_and_missing_ref_are_distinct_fixed_results() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    no_ref = run_connection_test(_openai(None), creds, resolver=_resolver([PUBLIC]))
    assert no_ref.status == "key_missing"
    dangling = run_connection_test(
        _openai("cred_" + "0" * 32),
        creds,
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": []})),
    )
    assert dangling.status == "key_missing"


def test_unreadable_store_is_reported_without_detail() -> None:
    store = InMemoryCredentialStore(fail_next_reads=5)
    creds = CredentialService(store)
    ref = creds.create(KEY)
    result = run_connection_test(
        _openai(ref),
        creds,
        resolver=_resolver([PUBLIC]),
        http_transport=_mock(lambda _: httpx.Response(200, json={"data": []})),
    )
    assert result.status == "key_unreadable"
    assert KEY not in result.message


def test_the_key_never_reaches_any_result_field_even_if_the_provider_echoes_it() -> None:
    creds = CredentialService(InMemoryCredentialStore())
    ref = _stored(creds)
    for response in (
        httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}}),
        httpx.Response(500, text=f"upstream said {KEY}"),
        httpx.Response(200, json={"data": "not-a-list " + KEY}),
    ):
        result = run_connection_test(
            _openai(ref),
            creds,
            resolver=_resolver([PUBLIC]),
            http_transport=_mock(lambda _, r=response: r),
        )
        assert KEY not in repr(result)
        assert KEY not in result.message
