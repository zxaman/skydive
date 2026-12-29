"""Provider catalogue: adapter availability and per-provider key rules (offline)."""

from __future__ import annotations

import pytest

from pc_agent.providers.catalog import (
    CATALOG,
    KeyFormatError,
    get_spec,
    validate_api_key,
)


def test_only_openai_has_a_working_adapter_in_this_build() -> None:
    available = {spec.kind for spec in CATALOG if spec.adapter_available}
    assert available == {"openai"}


@pytest.mark.parametrize("kind", ["gemini", "anthropic", "groq"])
def test_unimplemented_providers_are_listed_but_marked_unavailable(kind: str) -> None:
    spec = get_spec(kind)
    assert spec is not None
    assert spec.adapter_available is False
    assert "not implemented" in spec.unavailable_reason


def test_openai_key_rule_requires_the_documented_prefix() -> None:
    spec = get_spec("openai")
    assert spec is not None and spec.key_prefix == "sk-"
    assert validate_api_key(spec, "sk-proj-" + "a" * 30) == "sk-proj-" + "a" * 30
    with pytest.raises(KeyFormatError, match="start with 'sk-'"):
        validate_api_key(spec, "AIza" + "a" * 35)  # a Google-style key is not an OpenAI key


def test_key_rules_are_provider_specific_not_shared() -> None:
    # The shared checks apply to every provider; the sk- prefix is OpenAI-only.
    generic = get_spec("groq")
    assert generic is not None and generic.key_prefix is None
    assert validate_api_key(generic, "gsk_" + "a" * 30) == "gsk_" + "a" * 30


def test_shared_checks_still_apply_to_every_provider() -> None:
    generic = get_spec("groq")
    assert generic is not None
    with pytest.raises(KeyFormatError, match="space"):
        validate_api_key(generic, "gsk_ abc")
    with pytest.raises(KeyFormatError, match="too long"):
        validate_api_key(generic, "a" * 600)


def test_rejection_messages_never_contain_the_key() -> None:
    spec = get_spec("openai")
    assert spec is not None
    secret = "Bearer sk-proj-SECRET-TOKEN-XYZ"
    with pytest.raises(KeyFormatError) as info:
        validate_api_key(spec, secret)
    assert "SECRET" not in str(info.value)
