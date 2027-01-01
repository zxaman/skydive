"""Canonical provider request/response types (Phase 3, S2 Slice 1).

Implements the shapes of [S0-08 §3]. Adapters translate to and from these
types; nothing outside an adapter sees a provider-native payload.

Rules (S0-08 §3):

- ``ToolCall.arguments_json`` is an **opaque string**. It is never parsed
  here: premature parsing commits to a parse the provider never guaranteed.
  Validation belongs to Phase 4.
- Models are immutable (``frozen``) and reject unknown fields, so a
  canonical object cannot be mutated or silently widened after validation.
- ``trace_id`` is a correlation id only. It must never carry prompt or
  response content (S0-08 §3).
- ``raw_meta`` holds safe metadata only: scalar values, no nested payloads
  and no raw provider bodies.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from pc_agent.providers.capabilities import Capability

__all__ = [
    "ContentPart",
    "DoneChunk",
    "FinishReason",
    "ImagePart",
    "Message",
    "ProviderChunk",
    "ProviderRequest",
    "ProviderResponse",
    "Role",
    "TextDelta",
    "TextPart",
    "ToolCall",
    "ToolCallDelta",
    "ToolSchema",
    "Usage",
    "UsageChunk",
]

_FROZEN = ConfigDict(frozen=True, extra="forbid")


_JSON_SCALARS = (str, int, float, bool, type(None))


def _deep_freeze(value: object, path: str) -> object:
    """Recursively freeze a JSON-shaped value: dicts become mappingproxies and lists become tuples.

    Anything that is not a JSON scalar, object or array is rejected, so a frozen
    value always round-trips through JSON.
    """
    if isinstance(value, Mapping):
        frozen: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path}: object keys must be strings")
            frozen[key] = _deep_freeze(item, f"{path}.{key}")
        return MappingProxyType(frozen)
    if isinstance(value, list | tuple):
        return tuple(_deep_freeze(item, f"{path}[]") for item in value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{path}: non-finite numbers are not JSON")
    if isinstance(value, _JSON_SCALARS):
        return value
    raise ValueError(f"{path}: {type(value).__name__} is not JSON-serialisable")


def _thaw(value: object) -> object:
    """Convert a frozen JSON-shaped value back to plain dicts and lists for output."""
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_thaw(item) for item in value]
    return value


class Role(StrEnum):
    """Message roles (S0-08 §3)."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class FinishReason(StrEnum):
    """Why generation stopped (S0-08 §3)."""

    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"
    OTHER = "other"


class TextPart(BaseModel):
    """Text content part."""

    model_config = _FROZEN

    kind: Literal["text"] = "text"
    text: str


class ImagePart(BaseModel):
    """Image content part: ``{kind: image, data: b64|url, mime}`` (S0-08 §3).

    ``source`` says whether ``data`` is base64 bytes or a URL. Adapters
    convert to provider dialects and only send images when the target model
    has the ``vision`` capability (S0-08 §3, §7).
    """

    model_config = _FROZEN

    kind: Literal["image"] = "image"
    source: Literal["b64", "url"]
    data: str
    mime: str

    @field_validator("mime")
    @classmethod
    def _mime_is_image(cls, value: str) -> str:
        if not value.startswith("image/"):
            raise ValueError("image part mime must start with 'image/'")
        return value


ContentPart = Annotated[TextPart | ImagePart, Field(discriminator="kind")]


class Message(BaseModel):
    """One conversation message. ``content`` is an ordered tuple of parts."""

    model_config = _FROZEN

    role: Role
    content: tuple[ContentPart, ...] = ()
    tool_call_id: str | None = None

    @model_validator(mode="after")
    def _tool_result_needs_id(self) -> Message:
        if self.role is Role.TOOL and not self.tool_call_id:
            raise ValueError("tool messages require tool_call_id")
        return self


class ToolSchema(BaseModel):
    """Tool declaration in the canonical OpenAI JSON-schema dialect (S0-08 §3).

    ``parameters`` is deeply immutable: nested objects are ``MappingProxyType``
    and arrays are tuples, so no caller can mutate a validated schema. The
    annotation is ``object`` on purpose: a ``dict[...]`` annotation makes
    pydantic copy the value back into a mutable dict.
    """

    model_config = _FROZEN

    name: str = Field(min_length=1)
    description: str = ""
    parameters: object = Field(default_factory=lambda: MappingProxyType({}))

    @field_validator("parameters", mode="before")
    @classmethod
    def _freeze_parameters(cls, value: object) -> object:
        if not isinstance(value, Mapping):
            raise ValueError("tool parameters must be a JSON object")
        return _deep_freeze(value, "parameters")

    @field_serializer("parameters")
    def _serialize_parameters(self, value: object) -> object:
        return _thaw(value)


class ToolCall(BaseModel):
    """A tool call requested by the model. ``arguments_json`` stays opaque."""

    model_config = _FROZEN

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments_json: str


class Usage(BaseModel):
    """Token counts, plus cost when the provider exposes it (S0-08 §3)."""

    model_config = _FROZEN

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost: Decimal | None = Field(default=None, ge=0)


class ProviderRequest(BaseModel):
    """Canonical request (S0-08 §3)."""

    model_config = _FROZEN

    messages: tuple[Message, ...]
    tools: tuple[ToolSchema, ...] | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, gt=0)
    required_capabilities: frozenset[Capability] = frozenset({Capability.TEXT})
    trace_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _has_messages(self) -> ProviderRequest:
        if not self.messages:
            raise ValueError("a request needs at least one message")
        return self


_SafeScalar = str | int | float | bool | None


class ProviderResponse(BaseModel):
    """Canonical non-streaming response (S0-08 §3)."""

    model_config = _FROZEN

    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: FinishReason
    usage: Usage | None = None
    raw_meta: dict[str, _SafeScalar] = Field(default_factory=dict)

    @field_validator("raw_meta", mode="before")
    @classmethod
    def _scalars_only(cls, value: Mapping[str, object]) -> Mapping[str, object]:
        for key, item in value.items():
            if not isinstance(item, str | int | float | bool | type(None)):
                raise ValueError(f"raw_meta[{key!r}] must be a scalar, not a payload")
        return value


class TextDelta(BaseModel):
    """Streaming text fragment."""

    model_config = _FROZEN

    kind: Literal["text_delta"] = "text_delta"
    text: str


class ToolCallDelta(BaseModel):
    """Index-scoped streaming tool-call fragment (S0-08 §3)."""

    model_config = _FROZEN

    kind: Literal["tool_call_delta"] = "tool_call_delta"
    index: int = Field(ge=0)
    id: str | None = None
    name: str | None = None
    arguments_fragment: str = ""


class UsageChunk(BaseModel):
    """Streaming usage report."""

    model_config = _FROZEN

    kind: Literal["usage"] = "usage"
    usage: Usage


class DoneChunk(BaseModel):
    """Stream terminator carrying the finish reason."""

    model_config = _FROZEN

    kind: Literal["done"] = "done"
    finish_reason: FinishReason


ProviderChunk = Annotated[
    TextDelta | ToolCallDelta | UsageChunk | DoneChunk,
    Field(discriminator="kind"),
]
