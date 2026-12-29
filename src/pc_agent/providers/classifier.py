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


class TransportPhase(StrEnum):
    """Where a transport failure happened, relative to sending the request."""

    CONNECT = "connect"
    POOL = "pool"
    WRITE = "write"
    SEND = "send"
    READ = "read"


@dataclass(frozen=True, slots=True)
class TransportFailure:
    """A transport-level failure with its delivery knowledge.

    ``non_delivery_proven`` is only meaningful for ``WRITE`` and ``SEND``: it
    must be ``True`` only when the transport can prove that no bytes reached
    the peer. Connect-phase failures are always non-delivery by definition.
    Pool, read, and unproven write or send failures are treated as
    ``outcome_unknown`` (S0-08 §6, conservative).
    """

    phase: TransportPhase
    non_delivery_proven: bool = False

    def __post_init__(self) -> None:
        if self.non_delivery_proven and self.phase not in (
            TransportPhase.CONNECT,
            TransportPhase.WRITE,
            TransportPhase.SEND,
        ):
            raise ValueError(f"non-delivery cannot be proven in phase {self.phase.value!r}")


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

    Connect-phase failures and send-phase failures with proof of non-delivery
    give ``outcome_unknown=False``. Everything else gives ``outcome_unknown=True``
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
        return make(AuthError, "authentication failed")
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
        if error_code is None:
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
