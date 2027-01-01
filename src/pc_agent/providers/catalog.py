"""Provider catalogue and provider-specific key rules (MVP provider management).

Two different facts are kept apart on purpose:

- *known*: the provider appears in the Add Provider list (a product decision);
- *adapter_available*: a working adapter exists in this build (a code fact).

A provider is offered for configuration only when ``adapter_available`` is True.
Nothing here lets the UI call a provider that has no adapter.

Key rules are per provider. The shared checks (empty, whitespace, control or
hidden characters, length) apply to every key; the prefix rule is OpenAI's.
Messages are fixed text and never contain the key.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

__all__ = [
    "CATALOG",
    "KeyFormatError",
    "ProviderSpec",
    "get_spec",
    "validate_api_key",
]

_MAX_KEY_CHARS = 512
_MIN_OPENAI_KEY_CHARS = 20


class KeyFormatError(Exception):
    """A pasted key failed validation. The message is fixed text (never the key)."""


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    kind: str
    display_name: str
    adapter_available: bool
    #: Shown in the Add Provider list when no adapter exists yet.
    unavailable_reason: str
    #: Required prefix for keys of this provider, when the provider documents one.
    key_prefix: str | None = None

    @property
    def default_connection_id(self) -> str:
        return f"{self.kind}-default"


CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        kind="openai",
        display_name="OpenAI",
        adapter_available=True,
        unavailable_reason="",
        key_prefix="sk-",
    ),
    ProviderSpec(
        kind="gemini",
        display_name="Google Gemini",
        adapter_available=False,
        unavailable_reason="Adapter not implemented yet. Cannot be configured in this build.",
    ),
    ProviderSpec(
        kind="groq",
        display_name="Groq",
        adapter_available=False,
        unavailable_reason="Adapter not implemented yet. Cannot be configured in this build.",
    ),
    ProviderSpec(
        kind="openrouter",
        display_name="OpenRouter",
        adapter_available=False,
        unavailable_reason="Adapter not implemented yet. Cannot be configured in this build.",
    ),
)


def get_spec(kind: str) -> ProviderSpec | None:
    return next((spec for spec in CATALOG if spec.kind == kind), None)


def is_routable_kind(kind: str) -> bool:
    """True only for a catalogued kind whose adapter exists in this build."""
    spec = get_spec(kind)
    return spec is not None and spec.adapter_available


def _is_hidden(ch: str) -> bool:
    """Whitespace, control, or format characters (BOM, zero-width space, etc.)."""
    return ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf")


def validate_api_key(spec: ProviderSpec, raw: str) -> str:
    """Return the cleaned key, or raise :class:`KeyFormatError` with a fixed reason.

    Invisible characters at the start or end (for example a byte-order mark
    from the clipboard) are removed. Any hidden character inside the key is
    rejected, because a provider would refuse it anyway.
    """
    start, end = 0, len(raw)
    while start < end and _is_hidden(raw[start]):
        start += 1
    while end > start and _is_hidden(raw[end - 1]):
        end -= 1
    cleaned = raw[start:end]
    if not cleaned:
        raise KeyFormatError("The API key is empty.")
    if any(_is_hidden(ch) for ch in cleaned):
        raise KeyFormatError(
            "The API key contains a space, line break or hidden character. Paste only the key."
        )
    if len(cleaned) > _MAX_KEY_CHARS:
        raise KeyFormatError("The API key is too long.")
    if spec.kind == "openai":
        # Anthropic (sk-ant-…) and OpenRouter (sk-or-v1-…) keys also start with
        # "sk-". Name the other provider so the user is not misled. Anthropic is
        # not supported in this build (A1-01); OpenRouter has no adapter yet.
        if cleaned.startswith("sk-ant-"):
            raise KeyFormatError(
                "This looks like an Anthropic key, not an OpenAI key. "
                "Anthropic is not supported in this version of Skydive."
            )
        if cleaned.startswith("sk-or-"):
            raise KeyFormatError(
                "This looks like an OpenRouter key, not an OpenAI key. "
                "OpenRouter is not available in this version of Skydive yet."
            )
        if not cleaned.startswith("sk-"):
            raise KeyFormatError(
                "OpenAI API keys start with 'sk-'. Copy the key from the OpenAI platform page."
            )
        if len(cleaned) < _MIN_OPENAI_KEY_CHARS:
            raise KeyFormatError("The API key is too short for an OpenAI key.")
    return cleaned
