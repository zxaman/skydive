"""Safe HTTP transport (Phase 3 S2 — S0-05). Offline only: httpx.MockTransport, no DNS.

Every test injects a resolver, so no real name is looked up and no socket
is opened. The key used is a fake value that is asserted never to appear
in any error surface.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest

from pc_agent.errors import ConfigError
from pc_agent.providers.canonical import Message, ProviderRequest, Role, TextPart
from pc_agent.providers.config import ConnectionConfig, ModelConfig
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.errors import (
    AuthError,
    ProviderError,
    ServerError,
    UnexpectedRedirectError,
)
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError
from pc_agent.providers.openai_adapter import OpenAIAdapter
from pc_agent.providers.transport import DEFAULT_MAX_RESPONSE_BYTES
from pc_agent.providers.urls import DestinationPolicyError, UrlValidationError

SECRET = "sk-test-DO-NOT-LEAK-7f3a9c"
PUBLIC_IP = "93.184.216.34"


def _resolver(addresses: Sequence[str]) -> Callable[[str, int | None], Any]:
    def resolve(host: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", (addr, port or 443)) for addr in addresses]

    return resolve


class _Recorder:
    """Records every resolver call so a test can prove none happened."""

    def __init__(self, addresses: Sequence[str] = (PUBLIC_IP,)) -> None:
        self.addresses = list(addresses)
        self.calls: list[str] = []

    def __call__(self, host: str, port: int | None) -> list[tuple]:
        self.calls.append(host)
        return _resolver(self.addresses)(host, port)


def _credentials(secret: str = SECRET) -> tuple[CredentialService, str]:
    service = CredentialService(InMemoryCredentialStore())
    return service, service.create(secret)


def _conn(
    conn_id: str = "openai-main",
    *,
    ref: str,
    base_url: str | None = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> ConnectionConfig:
    return ConnectionConfig(
        id=conn_id,
        kind="openai",
        credential_ref=ref,
        base_url=base_url,
        allow_insecure_http=allow_insecure_http,
        allow_private_network=allow_private_network,
        models=[ModelConfig(model_id="gpt-test", capabilities=["text"])],
    )


def _request() -> ProviderRequest:
    return ProviderRequest(
        messages=(Message(role=Role.USER, content=(TextPart(text="hi"),)),),
        trace_id="t-1",
    )


def _adapter(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    conn: ConnectionConfig | None = None,
    creds: tuple[CredentialService, str] | None = None,
    resolver: Callable[[str, int | None], Any] | None = None,
    max_response_bytes: int | None = None,
) -> tuple[OpenAIAdapter, list[httpx.Request]]:
    service, ref = creds or _credentials()
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    adapter = OpenAIAdapter(
        conn or _conn(ref=ref),
        credentials=service,
        resolver=resolver or _resolver([PUBLIC_IP]),
        http_transport=httpx.MockTransport(recording),
        max_response_bytes=max_response_bytes or DEFAULT_MAX_RESPONSE_BYTES,
    )
    return adapter, seen


def _ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"id": "gpt-test"}]})


# --- R2: connection-scoped authentication ----------------------------------


def test_each_connection_sends_only_its_own_key() -> None:
    service, ref_a = _credentials("sk-test-KEY-A")
    ref_b = service.create("sk-test-KEY-B")
    adapter_a, seen_a = _adapter(_ok, conn=_conn("conn-a", ref=ref_a), creds=(service, ref_a))
    adapter_b, seen_b = _adapter(_ok, conn=_conn("conn-b", ref=ref_b), creds=(service, ref_b))
    adapter_a.list_models()
    adapter_b.list_models()
    assert seen_a[0].headers["Authorization"] == "Bearer sk-test-KEY-A"
    assert seen_b[0].headers["Authorization"] == "Bearer sk-test-KEY-B"
    assert "KEY-B" not in seen_a[0].headers["Authorization"]


# --- R1: redirects are never followed --------------------------------------


def test_redirect_is_returned_and_never_followed() -> None:
    calls: list[str] = []

    def redirecting(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    adapter, seen = _adapter(redirecting)
    with pytest.raises(UnexpectedRedirectError):
        adapter.list_models()
    assert len(seen) == 1
    assert all("evil.example" not in url for url in calls)


# --- R3 / R4: URL validation ------------------------------------------------


def test_userinfo_in_base_url_is_rejected() -> None:
    service, ref = _credentials()
    with pytest.raises(UrlValidationError):
        OpenAIAdapter(
            _conn(ref=ref, base_url="https://user:pw@api.openai.com/v1"),
            credentials=service,
            resolver=_resolver([PUBLIC_IP]),
        )


def test_public_plain_http_requires_the_insecure_flag() -> None:
    service, ref = _credentials()
    with pytest.raises(UrlValidationError):
        OpenAIAdapter(
            _conn(ref=ref, base_url="http://api.openai.com/v1"),
            credentials=service,
            resolver=_resolver([PUBLIC_IP]),
        )


def test_foreign_base_host_is_refused_by_the_adapter_itself() -> None:
    service, ref = _credentials()
    with pytest.raises(ConfigError):
        OpenAIAdapter(
            _conn(ref=ref, base_url="https://attacker.example/v1"),
            credentials=service,
            resolver=_resolver([PUBLIC_IP]),
        )


# --- R5: connect-time destination policy -------------------------------------


def test_metadata_hostname_is_refused_before_resolution_or_http() -> None:
    service, ref = _credentials()
    recorder = _Recorder()
    # Refused by URL validation at construction: no resolution, no HTTP.
    with pytest.raises(UrlValidationError):
        _adapter(
            _ok,
            conn=_conn(ref=ref, base_url="https://metadata.google.internal/v1"),
            creds=(service, ref),
            resolver=recorder,
        )
    assert recorder.calls == []


def test_metadata_ip_is_refused_even_when_private_network_is_allowed() -> None:
    service, ref = _credentials()
    recorder = _Recorder(["169.254.169.254"])
    adapter, seen = _adapter(
        _ok,
        conn=_conn(
            ref=ref,
            base_url="https://api.openai.com/v1",
            allow_private_network=True,
        ),
        creds=(service, ref),
        resolver=recorder,
    )
    with pytest.raises(DestinationPolicyError):
        adapter.list_models()
    assert seen == []


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "192.168.1.9", "::1"])
def test_private_resolution_is_refused_without_the_flag(address: str) -> None:
    service, ref = _credentials()
    adapter, seen = _adapter(_ok, creds=(service, ref), resolver=_resolver([address]))
    with pytest.raises(DestinationPolicyError):
        adapter.list_models()
    assert seen == []


def test_one_private_address_in_a_mixed_set_rejects_the_whole_set() -> None:
    """All-or-nothing (S0-05 §3): a single private answer blocks the connection."""
    service, ref = _credentials()
    adapter, seen = _adapter(_ok, creds=(service, ref), resolver=_resolver([PUBLIC_IP, "10.0.0.5"]))
    with pytest.raises(DestinationPolicyError):
        adapter.list_models()
    assert seen == []


# --- timeouts and delivery knowledge ----------------------------------------


@pytest.mark.parametrize(
    ("exc", "outcome_unknown"),
    [
        (httpx.ConnectTimeout("connect"), False),
        (httpx.ConnectError("connect"), False),
        (httpx.PoolTimeout("pool"), True),
        (httpx.WriteTimeout("write"), True),
        (httpx.WriteError("write"), True),
        (httpx.ReadTimeout("read"), True),
        (httpx.ReadError("read"), True),
        (httpx.RemoteProtocolError("protocol"), True),
    ],
)
def test_transport_exceptions_map_to_delivery_knowledge(
    exc: httpx.HTTPError, outcome_unknown: bool
) -> None:
    def raising(_: httpx.Request) -> httpx.Response:
        raise exc

    adapter, _ = _adapter(raising)
    with pytest.raises(ProviderTimeoutError) as info:
        adapter.list_models()
    assert info.value.outcome_unknown is outcome_unknown


def test_uncertain_delivery_is_never_retryable_or_failover_eligible() -> None:
    from pc_agent.providers.classifier import policy_for

    def raising(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read")

    adapter, _ = _adapter(raising)
    with pytest.raises(ProviderTimeoutError) as info:
        adapter.complete(_request(), model="gpt-test")
    policy = policy_for(info.value)
    assert policy.retry_same is False
    assert policy.failover is False
    assert policy.halts_logical_request is True


# --- size cap ------------------------------------------------------------------


def test_oversized_response_is_refused_without_echoing_it() -> None:
    body = b'{"data": "' + b"A" * 4096 + b'"}'

    def big(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    adapter, _ = _adapter(big, max_response_bytes=1024)
    with pytest.raises(ProviderError) as info:
        adapter.list_models()
    assert "exceeded the size limit" in str(info.value)
    assert "AAAA" not in str(info.value)


# --- secrets never reach an error surface -----------------------------------


def test_key_never_appears_in_errors_even_when_the_provider_echoes_it() -> None:
    def echoing(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": f"bad key {SECRET}"}})

    adapter, _ = _adapter(echoing)
    with pytest.raises(ServerError) as info:
        adapter.list_models()
    surfaces = [str(info.value), repr(info.value), str(info.value.args), str(info.value.error_code)]
    for surface in surfaces:
        assert SECRET not in surface


def test_key_never_appears_in_transport_error_chain() -> None:
    """A transport exception may carry request detail; it must not be chained."""

    def raising(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timed out for {request.headers.get('Authorization')}")

    adapter, _ = _adapter(raising)
    with pytest.raises(ProviderTimeoutError) as info:
        adapter.list_models()
    assert info.value.__context__ is None
    assert info.value.__cause__ is None
    assert SECRET not in str(info.value)


def test_auth_failure_error_never_contains_the_key() -> None:
    def denied(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": SECRET}})

    adapter, _ = _adapter(denied)
    with pytest.raises(AuthError) as info:
        adapter.list_models()
    assert SECRET not in repr(info.value)
