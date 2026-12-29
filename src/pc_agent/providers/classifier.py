"""Failure classifier skeleton (Phase 3, S2 Slice 1).

Implements the transport and status layers of the conservative taxonomy in
[S0-08 §6], the ``outcome_unknown`` rule of [S0-07 §3], and the per-class
failover policy from the same table. Slice 1 is deliberately a skeleton:

- **Not built here:** body-code and message-allowlist matching, the
  ``confidence`` ladder, and any production of
  :class:`UnsupportedCapabilityError`. Refutation needs the four-condition
  gate of S0-02 §5, which lands in S5. Until then, an ambiguous 400 is
  classified as ``InvalidRequestError`` with ``ambiguous=True`` and never
  refutes anything.
- **Input is metadata only.** The classifier takes a status code, a
  classified error code, and a transport phase. It never receives a
  response body or headers, so it cannot put provider content into an
  error message.

Layering (S0-08 §6): transport → status → classified error code.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pc_agent.providers.canonical import FinishReason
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
from pc_agent.providers.errors import (
    TimeoutError as ProviderTimeoutError,
)

__all__ = [
    "ClassifiedFailure",
    "FailurePolicy",
    "TransportAttempt",
    "TransportFailure",
    "TransportPhase",
    "classify_finish_reason",
    "classify_http_status",
    "classify_transport_failure",
    "policy_for",
]

#: Classified error codes that map to a specific class (metadata only).
_CONTEXT_CODES = frozenset({"context_length_exceeded", "max_tokens_too_large"})
_QUOTA_CODES = frozenset({"insufficient_quota", "quota_exceeded"})
_BILLING_CODES = frozenset({"insufficient_balance"})
_MODEL_MISSING_CODE = "model_not_found"
_AUTH_CODES = frozenset({"invalid_api_key", "UNAUTHENTICATED"})
_BAD_REQUEST_CODE = "invalid_request_error"

#: Every error code the classifier recognises. Any other code is dropped before
#: it can reach an exception, so provider-supplied text never becomes metadata
#: (S0-05 R3, S0-06 §5.2). Extend only together with the matching rule above.
_KNOWN_ERROR_CODES = frozenset(
    _CONTEXT_CODES
    | _QUOTA_CODES
    | _BILLING_CODES
    | _AUTH_CODES
    | {_MODEL_MISSING_CODE, _BAD_REQUEST_CODE}
)


class TransportPhase(StrEnum):
    """Where a transport failure happened, relative to sending the request."""

    POOL = "pool"
    CONNECT = "connect"
    WRITE = "write"
    SEND = "send"
    READ = "read"


#: Forward-only order of transport phases within one attempt.
_PHASE_ORDER: tuple[TransportPhase, ...] = (
    TransportPhase.POOL,
    TransportPhase.CONNECT,
    TransportPhase.WRITE,
    TransportPhase.SEND,
    TransportPhase.READ,
)

#: Phases in which the transport may prove that no bytes reached the peer.
_NON_DELIVERY_PROVABLE = frozenset(
    {TransportPhase.CONNECT, TransportPhase.WRITE, TransportPhase.SEND}
)

_TRACKER_TOKEN = object()


class TransportFailure:
    """A transport failure with its delivery knowledge.

    Can only be created by :meth:`TransportAttempt.fail`, so the phase always
    reflects the state the attempt actually reached. Callers cannot construct
    one directly, and cannot relabel a post-send failure as ``CONNECT``.

    ``non_delivery_proven`` is ``True`` only when the transport proved that no
    bytes reached the peer, and only in CONNECT, WRITE, or SEND. Pool and read
    failures are always uncertain (S0-08 §6, conservative).
    """

    __slots__ = ("_non_delivery_proven", "_phase")

    def __init__(self, phase: TransportPhase, non_delivery_proven: bool, *, _token: object) -> None:
        if _token is not _TRACKER_TOKEN:
            raise TypeError("TransportFailure is created only by TransportAttempt.fail()")
        self._phase = phase
        self._non_delivery_proven = non_delivery_proven

    @property
    def phase(self) -> TransportPhase:
        return self._phase

    @property
    def non_delivery_proven(self) -> bool:
        return self._non_delivery_proven

    def __repr__(self) -> str:
        return (
            f"TransportFailure(phase={self._phase.value!r}, "
            f"non_delivery_proven={self._non_delivery_proven!r})"
        )


class TransportAttempt:
    """Tracks one send attempt and derives the transport phase from its state.

    Phases move forward only (POOL → CONNECT → WRITE → SEND → READ). Entering
    a phase is the only way to advance, and :meth:`fail` takes the phase from
    the current state, so the phase cannot be chosen by the caller. A finished
    or failed attempt cannot be reused.

    Forward skips are allowed (a pooled connection skips CONNECT). They do not
    create proof: ``non_delivery_proven`` is still the transport's claim, and a
    SEND-phase claim additionally requires that WRITE was entered in this
    attempt. A skipped WRITE therefore cannot support a SEND-phase proof.
    """

    def __init__(self) -> None:
        self._phase: TransportPhase | None = None
        self._entered: set[TransportPhase] = set()
        self._closed = False

    @property
    def phase(self) -> TransportPhase | None:
        """The most recently entered phase, or ``None`` before the first."""
        return self._phase

    @property
    def closed(self) -> bool:
        return self._closed

    def enter(self, phase: TransportPhase) -> None:
        """Advance to *phase*. Raises if the attempt is closed or the move is not forward."""
        if self._closed:
            raise RuntimeError("transport attempt is already closed")
        if self._phase is not None and _PHASE_ORDER.index(phase) <= _PHASE_ORDER.index(self._phase):
            raise RuntimeError(
                f"transport phase cannot move from {self._phase.value!r} to {phase.value!r}"
            )
        self._phase = phase
        self._entered.add(phase)

    def succeed(self) -> None:
        """Close the attempt after the response was read completely."""
        if self._closed:
            raise RuntimeError("transport attempt is already closed")
        if self._phase is not TransportPhase.READ:
            raise RuntimeError("only a completed read can close a successful attempt")
        self._closed = True

    def fail(self, *, non_delivery_proven: bool = False) -> TransportFailure:
        """Close the attempt as failed, recording the phase it actually reached."""
        if self._closed:
            raise RuntimeError("transport attempt is already closed")
        if self._phase is None:
            raise RuntimeError("cannot fail before a transport phase is entered")
        if non_delivery_proven and self._phase not in _NON_DELIVERY_PROVABLE:
            raise ValueError(f"non-delivery cannot be proven in phase {self._phase.value!r}")
        if (
            non_delivery_proven
            and self._phase is TransportPhase.SEND
            and TransportPhase.WRITE not in self._entered
        ):
            raise ValueError("non-delivery at SEND requires that WRITE was entered")
        self._closed = True
        return TransportFailure(self._phase, non_delivery_proven, _token=_TRACKER_TOKEN)


@dataclass(frozen=True, slots=True)
class ClassifiedFailure:
    """A classified error and whether the classification was ambiguous."""

    error: ProviderError
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class FailurePolicy:
    """What the failover engine may do with a classified error (S0-08 §6)."""

    retry_same: bool
    failover: bool
    refutes_capability: bool
    halts_logical_request: bool


def classify_transport_failure(
    failure: TransportFailure,
    *,
    connection_id: str | None = None,
    provider_kind: str | None = None,
) -> ProviderTimeoutError:
    """Map a transport failure to a ``TimeoutError`` with delivery knowledge.

    Only a CONNECT failure or a SEND/WRITE failure with proof of non-delivery
    gives ``outcome_unknown=False``. Everything else gives ``outcome_unknown=True``
    and halts the logical request.
    """
    proven_not_sent = failure.phase is TransportPhase.CONNECT or failure.non_delivery_proven
    return ProviderTimeoutError(
        outcome_unknown=not proven_not_sent,
        connection_id=connection_id,
        provider_kind=provider_kind,
    )


def _build(
    cls: type[ProviderError],
    message: str,
    *,
    status_code: int | None,
    error_code: str | None,
    connection_id: str | None,
    provider_kind: str | None,
) -> ProviderError:
    return cls(
        message,
        connection_id=connection_id,
        provider_kind=provider_kind,
        status_code=status_code,
        error_code=error_code,
    )


def classify_http_status(
    status_code: int,
    *,
    error_code: str | None = None,
    connection_id: str | None = None,
    provider_kind: str | None = None,
) -> ClassifiedFailure | None:
    """Classify an HTTP status (and optional classified error code).

    Returns ``None`` for 2xx. ``error_code`` must already be a classified
    code from the allowlist above; raw body text must never be passed in.
    """

    def make(cls: type[ProviderError], message: str, ambiguous: bool = False) -> ClassifiedFailure:
        error = _build(
            cls,
            message,
            status_code=status_code,
            error_code=error_code,
            connection_id=connection_id,
            provider_kind=provider_kind,
        )
        return ClassifiedFailure(error, ambiguous)

    # Drop unrecognised codes before classification: they never reach an exception.
    if error_code is not None and error_code not in _KNOWN_ERROR_CODES:
        error_code = None

    if 200 <= status_code < 300:
        return None
    if 300 <= status_code < 400:
        return ClassifiedFailure(
            UnexpectedRedirectError(
                connection_id=connection_id,
                provider_kind=provider_kind,
                status_code=status_code,
            )
        )
    if status_code in (401, 403):
        if error_code in _AUTH_CODES:
            return make(AuthError, "authentication failed")
        # Bare 401/403 is not proof of a bad key (could be permissions, org, or
        # a proxy). Surface conservatively: no retry, no account failover.
        return make(ProviderError, "unclassified authorisation failure", ambiguous=True)
    if status_code == 402 or error_code in _BILLING_CODES:
        return make(BillingError, "billing or balance safety event")
    if status_code == 404:
        if error_code == _MODEL_MISSING_CODE:
            return make(ModelUnavailableError, "model not found")
        # Not-found without the model code: conservative, no refutation.
        return make(InvalidRequestError, "ambiguous not-found response", ambiguous=True)
    if status_code in (400, 422):
        if error_code in _CONTEXT_CODES:
            return make(ContextTooLargeError, "context or output size too large")
        if error_code != _BAD_REQUEST_CODE:
            # Ambiguous 4xx with no discriminating code: conservative, no refutation.
            return make(InvalidRequestError, "ambiguous bad request", ambiguous=True)
        return make(InvalidRequestError, "invalid request")
    if status_code == 429:
        if error_code in _QUOTA_CODES:
            return make(QuotaExceededError, "free-tier quota exhausted")
        return make(RateLimitError, "rate limited")
    if 500 <= status_code < 600:
        return make(ServerError, "temporary server failure")
    # Any other status: surface without retry, failover, or refutation.
    return make(ProviderError, "unclassified HTTP status", ambiguous=True)


def classify_finish_reason(
    finish_reason: FinishReason,
    *,
    connection_id: str | None = None,
    provider_kind: str | None = None,
) -> ClassifiedFailure | None:
    """A ``content_filter`` finish is a classified refusal, not a success."""
    if finish_reason is FinishReason.CONTENT_FILTER:
        return ClassifiedFailure(
            ContentFilterError(
                "content filter refusal",
                connection_id=connection_id,
                provider_kind=provider_kind,
            )
        )
    return None


def policy_for(error: ProviderError) -> FailurePolicy:
    """Return the S0-08 §6 policy for a classified error.

    Any class not listed here gets the most conservative policy: no retry,
    no failover, no refutation, no halt.
    """
    if isinstance(error, ProviderTimeoutError):
        if error.outcome_unknown:
            # Delivery not proven: halt the whole logical request (S0-07 §3).
            return FailurePolicy(False, False, False, True)
        return FailurePolicy(True, True, False, False)
    if isinstance(error, UnsupportedCapabilityError):
        return FailurePolicy(False, True, True, False)
    if isinstance(error, ContextTooLargeError | AuthError):
        # Size is not capability (never refutes); auth advances to other accounts.
        return FailurePolicy(False, True, False, False)
    if isinstance(error, ContentFilterError):
        # Safety refusal: do not hammer, do not fail over (S0-08 §6).
        return FailurePolicy(False, False, False, False)
    if isinstance(error, RateLimitError | ServerError):
        # Bounded retry-same first; failover after the retry budget (S0-08 §6).
        return FailurePolicy(True, True, False, False)
    if isinstance(error, QuotaExceededError):
        return FailurePolicy(False, True, False, False)
    if isinstance(error, ModelUnavailableError):
        # Model-level: circuit the connection/model, do not fail over here.
        return FailurePolicy(False, False, False, False)
    if isinstance(error, InvalidRequestError | BillingError | UnexpectedRedirectError):
        return FailurePolicy(False, False, False, False)
    # Unlisted classes: most conservative policy.
    return FailurePolicy(False, False, False, False)
