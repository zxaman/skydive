"""Failure classifier skeleton (S2 Slice 1, S0-08 §6, S0-07 §3). Offline only.

Each table row of S0-08 §6 that Slice 1 covers has at least one case here.
Rows that need the message allowlist or the S5 refutation gate are out of
scope for this slice and are asserted as *not produced*.
"""

from __future__ import annotations

import pytest

from pc_agent.providers.canonical import FinishReason
from pc_agent.providers.classifier import (
    FailurePolicy,
    TransportFailure,
    TransportPhase,
    classify_finish_reason,
    classify_http_status,
    classify_transport_failure,
    policy_for,
)
from pc_agent.providers.errors import (
    AuthError,
    BillingError,
    ContentFilterError,
    ContextTooLargeError,
    InvalidRequestError,
    ModelUnavailableError,
    ProviderError,
    QuotaExceededError,
    RateLimitError,
    ServerError,
    UnexpectedRedirectError,
    UnsupportedCapabilityError,
)
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError

# --- transport layer (S0-08 §6 rows 1-2 of the transport family) -------------


@pytest.mark.parametrize(
    ("failure", "outcome_unknown"),
    [
        # Connect-phase failure: request never left the process.
        (TransportFailure(TransportPhase.CONNECT), False),
        # Send-phase failure with proof that no bytes were delivered.
        (TransportFailure(TransportPhase.SEND, non_delivery_proven=True), False),
        (TransportFailure(TransportPhase.WRITE, non_delivery_proven=True), False),
        # Send-phase failure without proof: delivery unknown, halt.
        (TransportFailure(TransportPhase.SEND), True),
        (TransportFailure(TransportPhase.WRITE), True),
        # After-send read, and pool, are uncertain per S0-08 §6.
        (TransportFailure(TransportPhase.READ), True),
        (TransportFailure(TransportPhase.POOL), True),
    ],
)
def test_transport_failure_outcome_matrix(failure: TransportFailure, outcome_unknown: bool) -> None:
    error = classify_transport_failure(failure)
    assert isinstance(error, ProviderTimeoutError)
    assert error.outcome_unknown is outcome_unknown


def test_non_delivery_cannot_be_claimed_for_read_or_pool() -> None:
    with pytest.raises(ValueError):
        TransportFailure(TransportPhase.READ, non_delivery_proven=True)
    with pytest.raises(ValueError):
        TransportFailure(TransportPhase.POOL, non_delivery_proven=True)


# --- status layer (S0-08 §6) --------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "expected_cls", "ambiguous"),
    [
        (401, None, AuthError, False),
        (403, "invalid_api_key", AuthError, False),
        (402, None, BillingError, False),
        (400, "insufficient_balance", BillingError, False),
        (404, "model_not_found", ModelUnavailableError, False),
        (404, None, InvalidRequestError, True),
        (400, "context_length_exceeded", ContextTooLargeError, False),
        (422, "max_tokens_too_large", ContextTooLargeError, False),
        (400, None, InvalidRequestError, True),  # ambiguous 4xx, no discriminating code
        (400, "invalid_request_error", InvalidRequestError, False),  # schema problem
        (429, None, RateLimitError, False),
        (429, "insufficient_quota", QuotaExceededError, False),
        (429, "quota_exceeded", QuotaExceededError, False),
        (500, None, ServerError, False),
        (503, None, ServerError, False),
        (529, None, ServerError, False),
    ],
)
def test_http_status_matrix(
    status: int, code: str | None, expected_cls: type[ProviderError], ambiguous: bool
) -> None:
    result = classify_http_status(status, error_code=code)
    assert result is not None
    assert type(result.error) is expected_cls
    assert result.ambiguous is ambiguous


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirects_are_unexpected_and_never_followed(status: int) -> None:
    result = classify_http_status(status)
    assert result is not None
    assert isinstance(result.error, UnexpectedRedirectError)
    assert policy_for(result.error) == FailurePolicy(False, False, False, False)


@pytest.mark.parametrize("status", [200, 201, 204, 299])
def test_success_statuses_are_not_classified(status: int) -> None:
    assert classify_http_status(status) is None


def test_unlisted_status_is_surfaced_not_retried() -> None:
    result = classify_http_status(418)
    assert result is not None
    assert result.ambiguous is True
    assert policy_for(result.error) == FailurePolicy(False, False, False, False)


def test_status_error_carries_only_classified_metadata() -> None:
    result = classify_http_status(
        429, error_code="quota_exceeded", connection_id="c1", provider_kind="openai"
    )
    assert result is not None
    err = result.error
    assert (err.status_code, err.error_code, err.connection_id, err.provider_kind) == (
        429,
        "quota_exceeded",
        "c1",
        "openai",
    )


def test_content_filter_finish_is_a_classified_refusal() -> None:
    result = classify_finish_reason(FinishReason.CONTENT_FILTER, connection_id="c1")
    assert result is not None
    assert isinstance(result.error, ContentFilterError)
    assert classify_finish_reason(FinishReason.STOP) is None


# --- policy table (S0-08 §6 columns: retry / failover / refutes) --------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ProviderTimeoutError(outcome_unknown=False), FailurePolicy(True, True, False, False)),
        (ProviderTimeoutError(outcome_unknown=True), FailurePolicy(False, False, False, True)),
        (UnsupportedCapabilityError("x"), FailurePolicy(False, True, True, False)),
        (InvalidRequestError("x"), FailurePolicy(False, False, False, False)),
        (ContextTooLargeError("x"), FailurePolicy(False, True, False, False)),
        (ContentFilterError("x"), FailurePolicy(False, False, False, False)),
        (AuthError("x"), FailurePolicy(False, True, False, False)),
        (RateLimitError("x"), FailurePolicy(True, True, False, False)),
        (QuotaExceededError("x"), FailurePolicy(False, True, False, False)),
        (ServerError("x"), FailurePolicy(True, True, False, False)),
        (ModelUnavailableError("x"), FailurePolicy(False, False, False, False)),
        (BillingError("x"), FailurePolicy(False, False, False, False)),
        (UnexpectedRedirectError(), FailurePolicy(False, False, False, False)),
    ],
)
def test_policy_matches_table(error: ProviderError, expected: FailurePolicy) -> None:
    assert policy_for(error) == expected


def test_post_send_timeout_never_retries_never_fails_over_and_halts() -> None:
    """Mutation anchor (S0-07 §3): delivery not proven halts the logical request."""
    policy = policy_for(ProviderTimeoutError(outcome_unknown=True))
    assert policy.retry_same is False
    assert policy.failover is False
    assert policy.halts_logical_request is True


def test_only_unsupported_capability_can_refute() -> None:
    """S0-02 §5 / S0-08 §6: refutation is reserved for one class."""
    refuting = [
        cls
        for cls in (
            UnsupportedCapabilityError,
            ProviderError,
            ProviderTimeoutError,
            InvalidRequestError,
            ContextTooLargeError,
            ContentFilterError,
            AuthError,
            RateLimitError,
            QuotaExceededError,
            ServerError,
            ModelUnavailableError,
            BillingError,
            UnexpectedRedirectError,
        )
        if policy_for(_sample(cls)).refutes_capability
    ]
    assert refuting == [UnsupportedCapabilityError]


def test_slice_one_never_produces_unsupported_capability() -> None:
    """Refutation needs the S5 four-condition gate; no status maps to it here."""
    for status in range(100, 600):
        for code in (None, "model_not_found", "context_length_exceeded", "insufficient_quota"):
            result = classify_http_status(status, error_code=code)
            if result is not None:
                assert not isinstance(result.error, UnsupportedCapabilityError)


def test_classifier_messages_are_fixed_strings_without_provider_content() -> None:
    """The classifier receives only metadata, so messages cannot echo bodies."""
    secret = "sk-test-DO-NOT-LEAK"
    for status in (400, 401, 404, 429, 500):
        result = classify_http_status(status, error_code=None)
        assert result is not None
        assert secret not in str(result.error)


def _sample(cls: type[ProviderError]) -> ProviderError:
    if cls is ProviderTimeoutError:
        return ProviderTimeoutError(outcome_unknown=True)
    if cls is UnexpectedRedirectError:
        return UnexpectedRedirectError()
    return cls("sample")
