"""OpenAI adapter (Phase 3 S2 — S0-08 §4). Offline only: httpx.MockTransport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from pc_agent.providers.canonical import (
    FinishReason,
    ImagePart,
    Message,
    ProviderRequest,
    Role,
    TextPart,
    ToolSchema,
)
from pc_agent.providers.config import ConnectionConfig, ModelConfig
from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.providers.errors import (
    AuthError,
    ContextTooLargeError,
    InvalidRequestError,
    ModelUnavailableError,
    ProviderError,
    QuotaExceededError,
    RateLimitError,
    ServerError,
    UnexpectedRedirectError,
)
from pc_agent.providers.openai_adapter import OPENAI_DEFAULT_BASE_URL, OpenAIAdapter

KEY = "sk-test-OPENAI-KEY-0000"


def _adapter(
    handler: Any,
) -> tuple[OpenAIAdapter, list[httpx.Request]]:
    service = CredentialService(InMemoryCredentialStore())
    ref = service.create(KEY)
    conn = ConnectionConfig(
        id="openai-main",
        kind="openai",
        credential_ref=ref,
        models=[ModelConfig(model_id="gpt-test", capabilities=["text", "tools"])],
    )
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    adapter = OpenAIAdapter(
        conn,
        credentials=service,
        resolver=lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 443))],
        http_transport=httpx.MockTransport(recording),
    )
    return adapter, seen


def _user(text: str) -> Message:
    return Message(role=Role.USER, content=(TextPart(text=text),))


def _completion(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": "gpt-test-2026",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Opening Notepad."},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 4},
    }
    body.update(overrides)
    return body


# --- request wire format ----------------------------------------------------


def test_request_targets_chat_completions_with_bearer_auth_and_json() -> None:
    adapter, seen = _adapter(lambda _: httpx.Response(200, json=_completion()))
    adapter.complete(ProviderRequest(messages=(_user("hi"),), trace_id="t-1"), model="gpt-test")
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{OPENAI_DEFAULT_BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body == {
        "model": "gpt-test",
        "messages": [{"role": "user", "content": "hi"}],
    }


def test_roles_tool_results_and_limits_are_mapped() -> None:
    adapter, seen = _adapter(lambda _: httpx.Response(200, json=_completion()))
    request = ProviderRequest(
        messages=(
            Message(role=Role.SYSTEM, content=(TextPart(text="be brief"),)),
            _user("open notepad"),
            Message(role=Role.ASSISTANT, content=(TextPart(text="calling tool"),)),
            Message(role=Role.TOOL, content=(TextPart(text="ok"),), tool_call_id="call-1"),
        ),
        max_tokens=256,
        trace_id="t-2",
    )
    adapter.complete(request, model="gpt-test")
    body = json.loads(seen[0].content)
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool"]
    assert body["messages"][3]["tool_call_id"] == "call-1"
    assert body["max_completion_tokens"] == 256
    assert "temperature" not in body


def test_temperature_is_sent_only_when_set() -> None:
    adapter, seen = _adapter(lambda _: httpx.Response(200, json=_completion()))
    adapter.complete(
        ProviderRequest(messages=(_user("x"),), temperature=0.2, trace_id="t"), model="m"
    )
    assert json.loads(seen[0].content)["temperature"] == 0.2


def test_tools_are_sent_as_function_schema_with_parameters_unchanged() -> None:
    params = {"type": "object", "properties": {"app": {"type": "string", "enum": ["a", "b"]}}}
    tool = ToolSchema(name="open_app", description="Open an app", parameters=params)
    adapter, seen = _adapter(lambda _: httpx.Response(200, json=_completion()))
    adapter.complete(
        ProviderRequest(messages=(_user("x"),), tools=(tool,), trace_id="t"), model="m"
    )
    body = json.loads(seen[0].content)
    assert body["tools"] == [
        {
            "type": "function",
            "function": {"name": "open_app", "description": "Open an app", "parameters": params},
        }
    ]


def test_image_input_is_refused_before_any_network_call() -> None:
    adapter, seen = _adapter(lambda _: httpx.Response(200, json=_completion()))
    image = ImagePart(source="url", data="https://example.com/a.png", mime="image/png")
    request = ProviderRequest(messages=(Message(role=Role.USER, content=(image,)),), trace_id="t")
    with pytest.raises(InvalidRequestError):
        adapter.complete(request, model="m")
    assert seen == []


# --- response parsing -------------------------------------------------------


def test_text_response_is_parsed_into_canonical_form() -> None:
    adapter, _ = _adapter(lambda _: httpx.Response(200, json=_completion()))
    response = adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert response.text == "Opening Notepad."
    assert response.finish_reason is FinishReason.STOP
    assert response.usage is not None
    assert (response.usage.input_tokens, response.usage.output_tokens) == (12, 4)
    assert response.raw_meta == {"model": "gpt-test-2026"}
    assert response.tool_calls == ()


def test_tool_call_arguments_are_kept_as_the_exact_string() -> None:
    args = '{ "app" : "notepad" }'  # spacing preserved: never re-serialised
    body = _completion()
    body["choices"][0] = {
        "message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "open_app", "arguments": args},
                }
            ],
        },
        "finish_reason": "tool_calls",
    }
    adapter, _ = _adapter(lambda _: httpx.Response(200, json=body))
    response = adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert response.finish_reason is FinishReason.TOOL_CALLS
    assert response.text is None
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0].id == "call_1"
    assert response.tool_calls[0].name == "open_app"
    assert response.tool_calls[0].arguments_json == args


def test_content_filter_finish_is_a_response_not_a_success_disguise() -> None:
    body = _completion()
    body["choices"][0]["finish_reason"] = "content_filter"
    adapter, _ = _adapter(lambda _: httpx.Response(200, json=body))
    response = adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert response.finish_reason is FinishReason.CONTENT_FILTER


def test_unknown_finish_reason_maps_to_other() -> None:
    body = _completion()
    body["choices"][0]["finish_reason"] = "something_new"
    adapter, _ = _adapter(lambda _: httpx.Response(200, json=body))
    response = adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert response.finish_reason is FinishReason.OTHER


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.pop("choices"),
        lambda b: b.update(choices=[]),
        lambda b: b["choices"][0].update(message="not-a-dict"),
        lambda b: b["choices"][0].update(
            message={"role": "assistant", "content": None, "tool_calls": [{"id": 7}]}
        ),
        lambda b: b["choices"][0].update(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c", "function": {"name": "n", "arguments": {"not": "a string"}}}
                ],
            }
        ),
    ],
)
def test_malformed_success_bodies_are_refused(mutate: Any) -> None:
    body = _completion()
    mutate(body)
    adapter, _ = _adapter(lambda _: httpx.Response(200, json=body))
    with pytest.raises(ProviderError) as info:
        adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert str(info.value) == "malformed provider response"


def test_non_json_success_body_is_refused() -> None:
    adapter, _ = _adapter(lambda _: httpx.Response(200, content=b"<html>not json</html>"))
    with pytest.raises(ProviderError):
        adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")


# --- error classification through the real wire path ------------------------


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"code": "invalid_api_key"}}, AuthError),
        (401, {"error": {"message": "no code here"}}, ProviderError),
        (403, {}, ProviderError),
        (404, {"error": {"code": "model_not_found"}}, ModelUnavailableError),
        (429, {"error": {"code": "insufficient_quota"}}, QuotaExceededError),
        (429, {"error": {"code": "rate_limit_exceeded"}}, RateLimitError),
        (400, {"error": {"code": "context_length_exceeded"}}, ContextTooLargeError),
        (500, {}, ServerError),
        (503, {}, ServerError),
        (302, None, UnexpectedRedirectError),
    ],
)
def test_error_statuses_map_to_their_classes(status: int, body: Any, expected: type) -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status, headers={"Location": "https://x.example"})
        return httpx.Response(status, json=body)

    adapter, _ = _adapter(respond)
    with pytest.raises(ProviderError) as info:
        adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert type(info.value) is expected


def test_bare_401_is_not_an_auth_error() -> None:
    """Only invalid_api_key/UNAUTHENTICATED justify AuthError (Slice 1 correction A4)."""
    adapter, _ = _adapter(lambda _: httpx.Response(401, json={"error": {}}))
    with pytest.raises(ProviderError) as info:
        adapter.list_models()
    assert type(info.value) is ProviderError


def test_provider_supplied_free_text_code_is_dropped_not_surfaced() -> None:
    adapter, _ = _adapter(
        lambda _: httpx.Response(400, json={"error": {"code": "your prompt included secret text"}})
    )
    with pytest.raises(InvalidRequestError) as info:
        adapter.complete(ProviderRequest(messages=(_user("x"),), trace_id="t"), model="m")
    assert info.value.error_code is None


# --- model discovery (connection test) --------------------------------------


def test_list_models_and_availability_check() -> None:
    adapter, seen = _adapter(
        lambda _: httpx.Response(
            200, json={"object": "list", "data": [{"id": "gpt-a"}, {"id": "gpt-b"}, {"noid": 1}]}
        )
    )
    assert adapter.list_models() == ("gpt-a", "gpt-b")
    assert adapter.model_available("gpt-b") is True
    assert adapter.model_available("gpt-missing") is False
    assert seen[0].method == "GET"
    assert str(seen[0].url) == f"{OPENAI_DEFAULT_BASE_URL}/models"


def test_list_models_refuses_a_malformed_list() -> None:
    adapter, _ = _adapter(lambda _: httpx.Response(200, json={"data": "nope"}))
    with pytest.raises(ProviderError):
        adapter.list_models()


def test_error_text_never_contains_the_key() -> None:
    adapter, _ = _adapter(
        lambda _: httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": KEY}})
    )
    with pytest.raises(AuthError) as info:
        adapter.list_models()
    assert KEY not in repr(info.value)
    assert KEY not in str(info.value)
