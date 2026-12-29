"""Canonical provider types (S2 Slice 1, S0-08 §3). Offline only."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from pc_agent.providers.canonical import (
    DoneChunk,
    FinishReason,
    ImagePart,
    Message,
    ProviderChunk,
    ProviderRequest,
    ProviderResponse,
    Role,
    TextDelta,
    TextPart,
    ToolCall,
    ToolCallDelta,
    ToolSchema,
    Usage,
    UsageChunk,
)
from pc_agent.providers.capabilities import Capability


def _user(text: str = "hello") -> Message:
    return Message(role=Role.USER, content=(TextPart(text=text),))


def _request(**overrides: object) -> ProviderRequest:
    base: dict[str, object] = {"messages": (_user(),), "trace_id": "t-1"}
    base.update(overrides)
    return ProviderRequest(**base)  # type: ignore[arg-type]


# --- request -----------------------------------------------------------------


def test_request_defaults_require_text_capability() -> None:
    req = _request()
    assert req.required_capabilities == frozenset({Capability.TEXT})
    assert req.tools is None
    assert req.max_tokens is None


def test_request_needs_at_least_one_message() -> None:
    with pytest.raises(ValidationError):
        _request(messages=())


def test_request_rejects_non_positive_max_tokens() -> None:
    with pytest.raises(ValidationError):
        _request(max_tokens=0)


def test_request_temperature_is_bounded() -> None:
    with pytest.raises(ValidationError):
        _request(temperature=2.5)


def test_request_trace_id_is_required_and_nonempty() -> None:
    with pytest.raises(ValidationError):
        _request(trace_id="")


def test_request_is_immutable() -> None:
    req = _request()
    with pytest.raises(ValidationError):
        req.max_tokens = 10  # type: ignore[misc]


def test_request_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        _request(provider_specific_secret="x")


def test_request_tools_use_canonical_schema() -> None:
    tool = ToolSchema(
        name="open_app",
        description="Open an application",
        parameters={"type": "object", "properties": {"app": {"type": "string"}}},
    )
    req = _request(tools=(tool,))
    assert req.tools is not None
    assert req.tools[0].name == "open_app"


# --- messages and parts ------------------------------------------------------


def test_tool_message_requires_tool_call_id() -> None:
    with pytest.raises(ValidationError):
        Message(role=Role.TOOL, content=(TextPart(text="result"),))


def test_tool_message_with_id_is_valid() -> None:
    msg = Message(role=Role.TOOL, content=(TextPart(text="ok"),), tool_call_id="call-1")
    assert msg.tool_call_id == "call-1"


def test_image_part_accepts_b64_and_url_only() -> None:
    assert ImagePart(source="b64", data="AAAA", mime="image/png").source == "b64"
    assert (
        ImagePart(source="url", data="https://x.example/a.png", mime="image/jpeg").source == "url"
    )
    with pytest.raises(ValidationError):
        ImagePart(source="file", data="x", mime="image/png")  # type: ignore[arg-type]


def test_image_part_requires_image_mime() -> None:
    with pytest.raises(ValidationError):
        ImagePart(source="b64", data="AAAA", mime="text/plain")


def test_message_content_parts_are_discriminated() -> None:
    msg = Message.model_validate(
        {
            "role": "user",
            "content": [
                {"kind": "text", "text": "look at this"},
                {
                    "kind": "image",
                    "source": "url",
                    "data": "https://x.example/a.png",
                    "mime": "image/png",
                },
            ],
        }
    )
    assert isinstance(msg.content[0], TextPart)
    assert isinstance(msg.content[1], ImagePart)


# --- tool calls stay opaque ---------------------------------------------------


def test_tool_call_arguments_are_kept_as_opaque_string() -> None:
    # Not valid JSON on purpose: the canonical layer must not parse or repair it.
    raw = '{"app": "notepad", '
    call = ToolCall(id="c1", name="open_app", arguments_json=raw)
    assert call.arguments_json == raw


def test_tool_call_arguments_must_be_a_string() -> None:
    with pytest.raises(ValidationError):
        ToolCall(id="c1", name="open_app", arguments_json={"app": "notepad"})  # type: ignore[arg-type]


# --- usage and response ------------------------------------------------------


def test_usage_rejects_negative_counts() -> None:
    with pytest.raises(ValidationError):
        Usage(input_tokens=-1)


def test_usage_cost_is_optional_decimal() -> None:
    from decimal import Decimal

    assert Usage(input_tokens=3).cost is None
    assert Usage(cost=Decimal("0.00")).cost == Decimal("0.00")


def test_response_raw_meta_accepts_scalars_only() -> None:
    resp = ProviderResponse(
        text="hi",
        finish_reason=FinishReason.STOP,
        raw_meta={"provider_id": "resp_1", "latency_ms": 12, "cached": False, "x": None},
    )
    assert resp.raw_meta["latency_ms"] == 12


@pytest.mark.parametrize("payload", [{"nested": {"a": 1}}, {"items": [1, 2]}])
def test_response_raw_meta_rejects_payloads(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ProviderResponse(text="hi", finish_reason=FinishReason.STOP, raw_meta=payload)


def test_response_round_trips_through_json() -> None:
    resp = ProviderResponse(
        text=None,
        tool_calls=(ToolCall(id="c1", name="open_app", arguments_json="{}"),),
        finish_reason=FinishReason.TOOL_CALLS,
        usage=Usage(input_tokens=5, output_tokens=2),
        raw_meta={"model": "m1"},
    )
    again = ProviderResponse.model_validate_json(resp.model_dump_json())
    assert again == resp


# --- streaming chunks ---------------------------------------------------------

_CHUNK_ADAPTER: TypeAdapter[ProviderChunk] = TypeAdapter(ProviderChunk)


def test_stream_chunks_are_discriminated() -> None:
    assert isinstance(
        _CHUNK_ADAPTER.validate_python({"kind": "text_delta", "text": "a"}), TextDelta
    )
    assert isinstance(
        _CHUNK_ADAPTER.validate_python(
            {"kind": "tool_call_delta", "index": 0, "arguments_fragment": "{"}
        ),
        ToolCallDelta,
    )
    assert isinstance(_CHUNK_ADAPTER.validate_python({"kind": "usage", "usage": {}}), UsageChunk)
    done = _CHUNK_ADAPTER.validate_python({"kind": "done", "finish_reason": "stop"})
    assert isinstance(done, DoneChunk)
    assert done.finish_reason is FinishReason.STOP


def test_tool_call_delta_index_is_non_negative() -> None:
    with pytest.raises(ValidationError):
        ToolCallDelta(index=-1)
