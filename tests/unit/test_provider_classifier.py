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
    TransportAttempt,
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

# --- transport layer (S0-08 §6, S0-07 §3) ------------------------------------


def _failure_in(phase: TransportPhase, *, non_delivery_proven: bool = False) -> TransportFailure:
    """Drive a real attempt to *phase* and fail it there."""
    order = (
        TransportPhase.POOL,
        TransportPhase.CONNECT,
        TransportPhase.WRITE,
        TransportPhase.SEND,
        TransportPhase.READ,
    )
    attempt = TransportAttempt()
    for step in order[: order.index(phase) + 1]:
        attempt.enter(step)
    return attempt.fail(non_delivery_proven=non_delivery_proven)


@pytest.mark.parametrize(
    ("phase", "proven", "outcome_unknown"),
    [
        # Connect-phase failure: request never left the process.
        (TransportPhase.CONNECT, False, False),
        # Send-phase failure with proof that no bytes were delivered.
        (TransportPhase.SEND, True, False),
        (TransportPhase.WRITE, True, False),
        # Send-phase failure without proof: delivery unknown, halt.
        (TransportPhase.SEND, False, True),
        (TransportPhase.WRITE, False, True),
        # After-send read, and pool, are uncertain per S0-08 §6.
        (TransportPhase.READ, False, True),
        (TransportPhase.POOL, False, True),
    ],
)
def test_transport_failure_outcome_matrix(
    phase: TransportPhase, proven: bool, outcome_unknown: bool
) -> None:
    error = classify_transport_failure(_failure_in(phase, non_delivery_proven=proven))
    assert isinstance(error, ProviderTimeoutError)
    assert error.outcome_unknown is outcome_unknown


def test_non_delivery_cannot_be_claimed_for_read_or_pool() -> None:
    for phase in (TransportPhase.READ, TransportPhase.POOL):
        with pytest.raises(ValueError):
            _failure_in(phase, non_delivery_proven=True)


def test_transport_failure_cannot_be_constructed_by_callers() -> None:
    """A caller cannot label a failure as CONNECT to make it retryable."""
    with pytest.raises(TypeError):
        TransportFailure(TransportPhase.CONNECT, False, _token=None)


def test_phase_is_derived_from_attempt_state_not_from_caller() -> None:
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.CONNECT)
    attempt.enter(TransportPhase.WRITE)
    attempt.enter(TransportPhase.SEND)
    attempt.enter(TransportPhase.READ)
    failure = attempt.fail()
    assert failure.phase is TransportPhase.READ
    assert failure.non_delivery_proven is False
    assert classify_transport_failure(failure).outcome_unknown is True


def test_post_send_failure_is_never_retryable_or_failover_eligible() -> None:
    """Uncertain delivery halts: no retry, no failover, no refutation."""
    for phase in (TransportPhase.SEND, TransportPhase.READ, TransportPhase.POOL):
        error = classify_transport_failure(_failure_in(phase))
        policy = policy_for(error)
        assert policy == FailurePolicy(False, False, False, True), phase


def test_attempt_phases_move_forward_only() -> None:
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.CONNECT)
    attempt.enter(TransportPhase.SEND)
    with pytest.raises(RuntimeError):
        attempt.enter(TransportPhase.CONNECT)
    with pytest.raises(RuntimeError):
        attempt.enter(TransportPhase.SEND)


def test_attempt_cannot_fail_before_a_phase_is_entered() -> None:
    with pytest.raises(RuntimeError):
        TransportAttempt().fail()


def test_closed_attempt_cannot_be_reused() -> None:
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.CONNECT)
    attempt.fail()
    assert attempt.closed is True
    with pytest.raises(RuntimeError):
        attempt.fail()
    with pytest.raises(RuntimeError):
        attempt.enter(TransportPhase.READ)


def test_success_requires_a_completed_read() -> None:
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.SEND)
    with pytest.raises(RuntimeError):
        attempt.succeed()
    attempt.enter(TransportPhase.READ)
    attempt.succeed()
    assert attempt.closed is True


# --- status layer (S0-08 §6) --------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "expected_cls", "ambiguous"),
    [
        (403, "invalid_api_key", AuthError, False),
        (401, "UNAUTHENTICATED", AuthError, False),
        (401, None, ProviderError, True),  # bare 401: not proof of a bad key
        (403, None, ProviderError, True),  # bare 403: permissions, not auth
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


def test_provider_supplied_error_code_never_reaches_the_error() -> None:
    """Real leak path: a hostile code in the response must not reach any surface.

    The classifier copies ``error_code`` into the exception. Only allowlisted
    codes may survive, so a secret or free text placed in that field is dropped
    (S0-05 R3, S0-06 §5.2).
    """
    secret = "sk-live-DO-NOT-LEAK-0123456789"
    hostile = f"invalid key {secret} for user@example.com"
    for status in (400, 401, 403, 404, 429, 500):
        result = classify_http_status(status, error_code=hostile)
        assert result is not None
        err = result.error
        assert err.error_code is None
        for surface in (str(err), repr(err), str(err.args)):
            assert secret not in surface
            assert "user@example.com" not in surface


def test_hostile_code_does_not_change_classification_of_bare_auth_status() -> None:
    """An unrecognised code must not promote 401/403 to AuthError."""
    for status in (401, 403):
        result = classify_http_status(status, error_code="this is not a real code")
        assert result is not None
        assert type(result.error) is ProviderError
        assert result.ambiguous is True
        assert policy_for(result.error) == FailurePolicy(False, False, False, False)


def test_allowlisted_codes_are_kept_verbatim() -> None:
    result = classify_http_status(429, error_code="quota_exceeded")
    assert result is not None
    assert result.error.error_code == "quota_exceeded"


# --- TransportAttempt state machine: no backward moves, no false proof -------

_ALL_PHASES = (
    TransportPhase.POOL,
    TransportPhase.CONNECT,
    TransportPhase.WRITE,
    TransportPhase.SEND,
    TransportPhase.READ,
)


def test_attempt_rejects_backward_and_repeated_phases() -> None:
    for earlier_index, earlier in enumerate(_ALL_PHASES):
        for later in _ALL_PHASES[: earlier_index + 1]:
            attempt = TransportAttempt()
            attempt.enter(earlier)
            with pytest.raises(RuntimeError):
                attempt.enter(later)


def test_attempt_cannot_be_advanced_or_failed_after_close() -> None:
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.READ)
    attempt.succeed()
    with pytest.raises(RuntimeError):
        attempt.enter(TransportPhase.READ)
    with pytest.raises(RuntimeError):
        attempt.succeed()
    with pytest.raises(RuntimeError):
        attempt.fail()


def test_success_cannot_close_before_read() -> None:
    for phase in _ALL_PHASES[:-1]:
        attempt = TransportAttempt()
        attempt.enter(phase)
        with pytest.raises(RuntimeError):
            attempt.succeed()


def test_proof_is_refused_in_read_and_pool_for_every_path() -> None:
    """Exhaustive: no path that ends in READ or POOL can claim non-delivery."""
    for end in (TransportPhase.POOL, TransportPhase.READ):
        attempt = TransportAttempt()
        attempt.enter(end)
        with pytest.raises(ValueError):
            attempt.fail(non_delivery_proven=True)


def test_send_proof_requires_write_to_have_been_entered() -> None:
    """Skipping WRITE (CONNECT straight to SEND) cannot support a SEND proof."""
    skipped = TransportAttempt()
    skipped.enter(TransportPhase.CONNECT)
    skipped.enter(TransportPhase.SEND)
    with pytest.raises(ValueError):
        skipped.fail(non_delivery_proven=True)
    # The same claim after a real WRITE is accepted.
    walked = TransportAttempt()
    walked.enter(TransportPhase.CONNECT)
    walked.enter(TransportPhase.WRITE)
    walked.enter(TransportPhase.SEND)
    failure = walked.fail(non_delivery_proven=True)
    assert failure.non_delivery_proven is True


def test_skipped_states_never_add_proof_by_themselves() -> None:
    """A forward skip is allowed, but without an explicit transport claim the
    failure stays uncertain; the state machine never invents proof."""
    attempt = TransportAttempt()
    attempt.enter(TransportPhase.SEND)  # skips POOL, CONNECT, WRITE
    failure = attempt.fail()
    assert failure.non_delivery_proven is False
    assert classify_transport_failure(failure).outcome_unknown is True


def test_exhaustive_paths_only_accept_proof_on_legal_states() -> None:
    """Every increasing path and every failing phase: proof accepted iff legal.

    Legal means CONNECT or WRITE, or SEND with WRITE on the path. Anything
    else must be refused, and an accepted failure is never outcome-unknown
    unless it is POOL, READ, or an unproven WRITE/SEND.
    """
    import itertools

    for size in range(1, len(_ALL_PHASES) + 1):
        for path in itertools.combinations(_ALL_PHASES, size):
            last = path[-1]
            attempt = TransportAttempt()
            for step in path:
                attempt.enter(step)
            legal = last in (TransportPhase.CONNECT, TransportPhase.WRITE) or (
                last is TransportPhase.SEND and TransportPhase.WRITE in path
            )
            try:
                failure = attempt.fail(non_delivery_proven=True)
            except ValueError:
                assert not legal, path
                continue
            assert legal, path
            error = classify_transport_failure(failure)
            expected_unknown = (
                last not in (TransportPhase.CONNECT,) and not failure.non_delivery_proven
            )
            assert error.outcome_unknown is expected_unknown, path


# --- ambiguous 404: explicit policy (Slice 1 decision) -----------------------


@pytest.mark.parametrize("code", [None, "invalid_request_error", "insufficient_quota"])
def test_404_without_model_code_is_ambiguous_and_conservative(code: str | None) -> None:
    """Policy: a 404 without model_not_found is ambiguous.

    Restrictions asserted: no retry, no failover, and no capability refutation.
    """
    result = classify_http_status(404, error_code=code)
    assert result is not None
    assert type(result.error) is InvalidRequestError
    assert result.ambiguous is True
    policy = policy_for(result.error)
    assert policy.retry_same is False
    assert policy.failover is False
    assert policy.refutes_capability is False


def test_404_with_model_not_found_is_model_unavailable_without_refutation() -> None:
    """Policy: even the recognised code does not refute in Slice 1.

    Refutation needs the S5 four-condition gate, so a 404 with model_not_found
    maps to ModelUnavailableError, which carries no retry, no failover, and
    no refutation.
    """
    result = classify_http_status(404, error_code="model_not_found")
    assert result is not None
    assert type(result.error) is ModelUnavailableError
    assert result.ambiguous is False
    policy = policy_for(result.error)
    assert policy.retry_same is False
    assert policy.failover is False
    assert policy.refutes_capability is False


def _sample(cls: type[ProviderError]) -> ProviderError:
    if cls is ProviderTimeoutError:
        return ProviderTimeoutError(outcome_unknown=True)
    if cls is UnexpectedRedirectError:
        return UnexpectedRedirectError()
    return cls("sample")
