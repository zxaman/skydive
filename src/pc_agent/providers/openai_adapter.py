"""OpenAI provider adapter (Phase 3, S2 — S0-08 §4 OpenAI profile).

Implements the OpenAI Chat Completions wire format on top of
:class:`SafeHTTPTransport`. Everything provider-specific lives here. The
Brain and memory layers only see the canonical types, so other providers
(other cloud providers approved under ADR-008) can be added later without
changing them. Local models are out of scope (ADR-008 D1).

Slice limits (documented, not hidden):

- Text and tool-schema requests only. Image parts are rejected before any
  network call.
- Assistant tool-call *history* is not representable yet (canonical
  ``Message`` gets ``tool_calls`` in the Slice 3 step). Assistant messages
  therefore carry text only.
- ``temperature`` is sent only when the caller sets it, because some OpenAI
  models reject it.
- Streaming is not implemented. Non-streaming completions only.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from pc_agent.errors import ConfigError
from pc_agent.providers.canonical import (
    FinishReason,
    ImagePart,
    ProviderRequest,
    ProviderResponse,
    Role,
    TextPart,
    ToolCall,
    Usage,
)
from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.credentials import CredentialService
from pc_agent.providers.errors import InvalidRequestError, ProviderError
from pc_agent.providers.transport import (
    DEFAULT_MAX_RESPONSE_BYTES,
    SafeHTTPTransport,
    TransportResponse,
    TransportTimeouts,
    check_status,
)
from pc_agent.providers.urls import Resolver, _default_resolver, validate_url

__all__ = ["OPENAI_ALLOWED_HOSTS", "OPENAI_DEFAULT_BASE_URL", "OPENAI_KIND", "OpenAIAdapter"]

OPENAI_KIND = "openai"
#: Built-in default. Its host is the only one the openai profile accepts.
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
OPENAI_ALLOWED_HOSTS: frozenset[str] = frozenset({"api.openai.com"})

_ROLE_NAMES: Mapping[Role, str] = {
    Role.SYSTEM: "system",
    Role.USER: "user",
    Role.ASSISTANT: "assistant",
    Role.TOOL: "tool",
}

_FINISH_REASONS: Mapping[str, FinishReason] = {
    "stop": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "tool_calls": FinishReason.TOOL_CALLS,
    "function_call": FinishReason.TOOL_CALLS,
    "content_filter": FinishReason.CONTENT_FILTER,
}


class OpenAIAdapter:
    """One OpenAI connection. Bound to a single ``ConnectionConfig`` (S0-05 R2)."""

    kind = OPENAI_KIND

    def __init__(
        self,
        conn: ConnectionConfig,
        *,
        credentials: CredentialService,
        resolver: Resolver = _default_resolver,
        http_transport: httpx.BaseTransport | None = None,
        timeouts: TransportTimeouts | None = None,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        if conn.kind != OPENAI_KIND:
            raise ValueError(f"OpenAIAdapter cannot serve kind {conn.kind!r}")
        if conn.base_url is not None:
            # Defence in depth: the registry profile enforces this at config
            # validation; the adapter refuses a foreign origin on its own too.
            validated = validate_url(
                conn.base_url,
                allow_insecure_http=conn.allow_insecure_http,
                allow_private_network=conn.allow_private_network,
            )
            if validated.host not in OPENAI_ALLOWED_HOSTS:
                raise ConfigError(
                    f"connection {conn.id!r}: foreign base_url rejected for kind 'openai'"
                )
        self._conn = conn
        self._transport = SafeHTTPTransport(
            conn,
            default_base_url=OPENAI_DEFAULT_BASE_URL,
            credentials=credentials,
            resolver=resolver,
            http_transport=http_transport,
            timeouts=timeouts,
            max_response_bytes=max_response_bytes,
        )

    @property
    def connection_id(self) -> str:
        return self._conn.id

    def close(self) -> None:
        self._transport.close()

    # -- public operations --------------------------------------------------

    def list_models(self) -> tuple[str, ...]:
        """Model ids the account can see (``GET /models``). Used for the connection test."""
        response = self._send("GET", "models")
        data = _json_object(response, self._conn)
        items = data.get("data")
        if not isinstance(items, list):
            raise self._malformed()
        ids = [
            item["id"]
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        return tuple(ids)

    def model_available(self, model_id: str) -> bool:
        """True when *model_id* appears in the account's model list."""
        return model_id in self.list_models()

    def complete(self, request: ProviderRequest, *, model: str) -> ProviderResponse:
        """Run one non-streaming chat completion and return the canonical response."""
        body = _build_body(request, model=model, conn=self._conn)
        response = self._send("POST", "chat/completions", json_body=body)
        data = _json_object(response, self._conn)
        return _parse_completion(data, conn=self._conn)

    # -- internals ----------------------------------------------------------

    def _send(
        self, method: str, path: str, *, json_body: Mapping[str, Any] | None = None
    ) -> TransportResponse:
        response = self._transport.request(method, path, json_body=json_body)
        check_status(
            response,
            error_code=_error_code(response),
            connection_id=self._conn.id,
            provider_kind=self._conn.kind,
        )
        return response

    def _malformed(self) -> ProviderError:
        return ProviderError(
            "malformed provider response",
            connection_id=self._conn.id,
            provider_kind=self._conn.kind,
        )


# -- wire helpers (module-level, pure, testable without a network) -----------


def _error_code(response: TransportResponse) -> str | None:
    """Return only ``error.code`` from a non-2xx body. Never the message text.

    The classifier drops any code outside its allowlist, so a provider cannot
    smuggle free text through this field.
    """
    if 200 <= response.status_code < 300:
        return None
    data = response.json_or_none()
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    return code if isinstance(code, str) else None


def _json_object(response: TransportResponse, conn: ConnectionConfig) -> dict[str, Any]:
    data = response.json_or_none()
    if not isinstance(data, dict):
        raise ProviderError(
            "malformed provider response",
            connection_id=conn.id,
            provider_kind=conn.kind,
        )
    return data


def _message_text(parts: tuple[Any, ...], conn: ConnectionConfig) -> str:
    chunks: list[str] = []
    for part in parts:
        if isinstance(part, ImagePart):
            raise InvalidRequestError(
                "image input is not supported by this adapter yet",
                connection_id=conn.id,
                provider_kind=conn.kind,
            )
        if isinstance(part, TextPart):
            chunks.append(part.text)
    return "".join(chunks)


def _build_body(request: ProviderRequest, *, model: str, conn: ConnectionConfig) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    for message in request.messages:
        entry: dict[str, Any] = {
            "role": _ROLE_NAMES[message.role],
            "content": _message_text(message.content, conn),
        }
        if message.role is Role.TOOL:
            entry["tool_call_id"] = message.tool_call_id
        messages.append(entry)

    body: dict[str, Any] = {"model": model, "messages": messages}
    if request.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": dumped["name"],
                    "description": dumped["description"],
                    "parameters": dumped["parameters"],
                },
            }
            for dumped in (tool.model_dump(mode="json") for tool in request.tools)
        ]
    if request.max_tokens is not None:
        # Newer OpenAI models take max_completion_tokens (S0-08 §4).
        body["max_completion_tokens"] = request.max_tokens
    if request.temperature is not None:
        body["temperature"] = request.temperature
    return body


def _parse_completion(data: dict[str, Any], *, conn: ConnectionConfig) -> ProviderResponse:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError(
            "malformed provider response", connection_id=conn.id, provider_kind=conn.kind
        )
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ProviderError(
            "malformed provider response", connection_id=conn.id, provider_kind=conn.kind
        )

    text = message.get("content")
    if not isinstance(text, str):
        text = None

    tool_calls: list[ToolCall] = []
    raw_calls = message.get("tool_calls") or []
    if not isinstance(raw_calls, list):
        raise ProviderError(
            "malformed provider response", connection_id=conn.id, provider_kind=conn.kind
        )
    for raw in raw_calls:
        function = raw.get("function") if isinstance(raw, dict) else None
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("id"), str)
            or not isinstance(function, dict)
            or not isinstance(function.get("name"), str)
            or not isinstance(function.get("arguments"), str)
        ):
            raise ProviderError(
                "malformed provider response", connection_id=conn.id, provider_kind=conn.kind
            )
        tool_calls.append(
            ToolCall(id=raw["id"], name=function["name"], arguments_json=function["arguments"])
        )

    finish_raw = choice.get("finish_reason")
    finish = (
        _FINISH_REASONS.get(finish_raw, FinishReason.OTHER)
        if isinstance(finish_raw, str)
        else FinishReason.OTHER
    )

    usage = None
    raw_usage = data.get("usage")
    if isinstance(raw_usage, dict):
        prompt = raw_usage.get("prompt_tokens")
        completion = raw_usage.get("completion_tokens")
        usage = Usage(
            input_tokens=prompt if isinstance(prompt, int) and prompt >= 0 else None,
            output_tokens=completion if isinstance(completion, int) and completion >= 0 else None,
        )

    raw_meta: dict[str, str | int | float | bool | None] = {}
    model_name = data.get("model")
    if isinstance(model_name, str):
        raw_meta["model"] = model_name

    return ProviderResponse(
        text=text,
        tool_calls=tuple(tool_calls),
        finish_reason=finish,
        usage=usage,
        raw_meta=raw_meta,
    )
