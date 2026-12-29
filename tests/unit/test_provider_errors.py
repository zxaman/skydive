"""S1 — provider error taxonomy (S0-08 §6, S0-07 §3, S0-04 §5)."""

from __future__ import annotations

import inspect

import pytest

from pc_agent.errors import PcAgentError
from pc_agent.providers import errors as provider_errors
from pc_agent.providers.errors import (
    AuthError,
    ContentFilterError,
    ContextTooLargeError,
    CredentialError,
    CredentialNotFoundError,
    CredentialReadError,
    CredentialStoreUnavailableError,
    CreditSpendDisabledError,
    InvalidRequestError,
    ModelUnavailableError,
    PaidFeatureDisabledError,
    ProviderError,
    QuotaExceededError,
    RateLimitError,
    ServerError,
    TimeoutError,
    UnexpectedRedirectError,
    UnsupportedCapabilityError,
)


def _provider_subclasses() -> list[type[ProviderError]]:
    found: list[type[ProviderError]] = []
    for _, obj in inspect.getmembers(provider_errors, inspect.isclass):
        if issubclass(obj, ProviderError):
            found.append(obj)
    return found


def test_hierarchy_roots_at_pc_agent_error() -> None:
    assert issubclass(ProviderError, PcAgentError)
    assert issubclass(CredentialError, PcAgentError)
    assert issubclass(CredentialNotFoundError, CredentialError)


def test_only_unsupported_capability_refutes() -> None:
    """S0-08 §6: 'Refutes capability? Yes — only class'."""
    refuting = [cls for cls in _provider_subclasses() if cls.refutes_capability]
    assert refuting == [UnsupportedCapabilityError]


@pytest.mark.parametrize(
    "cls",
    [
        RateLimitError,
        QuotaExceededError,
        ServerError,
        AuthError,
        InvalidRequestError,
        ContextTooLargeError,
        ContentFilterError,
        ModelUnavailableError,
        UnexpectedRedirectError,
        PaidFeatureDisabledError,
        CreditSpendDisabledError,
    ],
)
def test_non_capability_classes_never_refute(cls: type[ProviderError]) -> None:
    assert cls.refutes_capability is False


def test_timeout_outcome_unknown_flag_is_explicit() -> None:
    uncertain = TimeoutError(outcome_unknown=True)
    proven = TimeoutError(outcome_unknown=False)
    assert uncertain.outcome_unknown is True
    assert proven.outcome_unknown is False
    assert "outcome unknown" in str(uncertain)
    assert "non-delivery proven" in str(proven)


def test_provider_error_carries_metadata_not_bodies() -> None:
    err = RateLimitError(
        "rate limited",
        connection_id="groq-personal",
        provider_kind="groq",
        status_code=429,
        error_code="rate_limit_exceeded",
    )
    assert err.connection_id == "groq-personal"
    assert err.status_code == 429
    assert err.error_code == "rate_limit_exceeded"
    assert not hasattr(err, "body")
    assert not hasattr(err, "headers")


def test_redirect_default_message_is_static() -> None:
    err = UnexpectedRedirectError(status_code=302, connection_id="c1")
    assert str(err) == "unexpected redirect (redirects are disabled)"


def test_credential_error_carries_ref_only() -> None:
    err = CredentialNotFoundError("credential not found", ref="cred_" + "c" * 32)
    assert err.ref == "cred_" + "c" * 32
    assert "cred_" + "c" * 32 not in str(err)  # ref is metadata, not in the message


def test_store_unavailable_is_distinct_from_missing() -> None:
    """S0-06 §7: unavailable is a read failure, not a missing credential."""
    assert issubclass(CredentialStoreUnavailableError, CredentialReadError)
    assert not issubclass(CredentialStoreUnavailableError, CredentialNotFoundError)
    assert not issubclass(CredentialReadError, CredentialNotFoundError)


def test_paid_feature_and_credit_errors_are_distinct_from_quota() -> None:
    """S0-04 §5: quota and credit errors are separate classes."""
    assert not issubclass(QuotaExceededError, CreditSpendDisabledError)
    assert not issubclass(CreditSpendDisabledError, QuotaExceededError)
    assert issubclass(CreditSpendDisabledError, ProviderError)
    assert issubclass(PaidFeatureDisabledError, ProviderError)
