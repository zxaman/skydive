"""Secret redaction for structured logging (Phase 3, S1 — S0-06 §5).

The processor is installed in the structlog chain **ahead of**
``format_exc_info`` (S0-06 §5.1 / S0-05 §4) so unscrubbed kwargs and
exception text never render. Scrubbing rules:

1. **Key-based:** dict keys matching
   ``secret|api_key|authorization|token|password|credential``
   (case-insensitive) have their values replaced wholesale with
   :data:`REDACTED` — including nested dicts/lists. (Opaque
   ``credential_ref`` values match the ``credential`` key rule and are
   therefore redacted too; refs are content-safe but the spec pattern is
   applied literally.)
2. **Value-based:** every remaining string (structured fields, nested
   data, exception ``args``) is scrubbed for secret shapes —
   ``sk-…`` keys, ``Bearer …`` tokens, and
   ``name=value`` pairs for secret-ish names.
3. **Exceptions:** the ``exc_info`` chain (``__cause__`` /
   ``__context__``) has string ``args`` sanitized *before*
   ``format_exc_info`` renders the traceback.
"""

from __future__ import annotations

import re
import sys
import traceback
from collections.abc import MutableMapping
from typing import Any

__all__ = ["REDACTED", "SECRET_KEY_RE", "redaction_processor", "sanitize_text"]

#: Replacement token used everywhere (S0-06 §5.1).
REDACTED = "***REDACTED***"

#: Key pattern exactly as specified in S0-06 §5.1.
SECRET_KEY_RE: re.Pattern[str] = re.compile(
    r"secret|api_key|authorization|token|password|credential", re.IGNORECASE
)

_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Provider API keys (OpenAI/Groq/OpenRouter/Gemini style).
    re.compile(r"\bsk-[A-Za-z0-9_\-]{4,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{8,}"),
    # Authorization header material.
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"),
    # name=value / name: value pairs with a secret-ish name.
    re.compile(
        r"(?i)\b(api[_-]?key|apikey|token|password|secret|authorization)"
        r"\b\s*[=:]\s*[^\s;,&\"']+"
    ),
)


def sanitize_text(value: str) -> str:
    """Scrub secret-shaped substrings from *value* (never raises)."""
    for pattern in _SECRET_VALUE_PATTERNS:
        value = pattern.sub(REDACTED, value)
    return value


def _scrub(value: Any) -> Any:
    """Recursively scrub strings inside dicts/lists/tuples."""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        return {
            key: (REDACTED if isinstance(key, str) and SECRET_KEY_RE.search(key) else _scrub(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub(item) for item in value)
    return value


def _exc_triple(exc_info: Any) -> tuple[type[BaseException], BaseException, Any] | None:
    """Normalize ``exc_info`` (True / exception / 3-tuple) to a 3-tuple.

    Never mutates the exception. ``True`` resolves to the exception currently
    being handled, exactly as structlog's ``format_exc_info`` would.
    """
    if isinstance(exc_info, BaseException):
        return (type(exc_info), exc_info, exc_info.__traceback__)
    if exc_info is True:
        current = sys.exc_info()
        if current[1] is not None:
            return (current[0], current[1], current[2])
        return None
    if (
        isinstance(exc_info, tuple)
        and len(exc_info) == 3
        and isinstance(exc_info[1], BaseException)
    ):
        return exc_info
    return None


def render_sanitized_exception(exc_info: Any) -> str | None:
    """Render the traceback, cause and context chain as text with secrets scrubbed.

    Copy-based by construction: ``traceback`` reads the live exception but
    returns a new string, so the original exception object, its ``args``,
    ``__cause__`` and ``__context__`` are left exactly as they were.
    """
    triple = _exc_triple(exc_info)
    if triple is None:
        return None
    rendered = "".join(traceback.format_exception(*triple))
    return sanitize_text(rendered)


def redaction_processor(
    logger: object, method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: scrub secrets from the event dict and exceptions.

    Exceptions are replaced by a sanitized rendered copy under the
    ``exception`` key and the raw ``exc_info`` is removed, so the downstream
    ``format_exc_info`` step has nothing unscrubbed to render. The live
    exception object is never modified.
    """
    exc_info = event_dict.pop("exc_info", None)
    rendered = render_sanitized_exception(exc_info) if exc_info else None

    for key in list(event_dict):
        if isinstance(key, str) and SECRET_KEY_RE.search(key):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = _scrub(event_dict[key])

    if rendered is not None:
        event_dict["exception"] = rendered
    return event_dict
