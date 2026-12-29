"""Provider error taxonomy (Phase 3, S1).

Implements the classification *classes* of [S0-08 §6] and the billing /
credential error types referenced by S0-03…S0-07. Classification itself
(status/body/message matching, confidence) lands with the classifier in
S2/S5; only the taxonomy is defined here.

Rules (S0-06 §5.2, S0-08 §6):

- Every :class:`ProviderError` message is built from **classified
  metadata only** — status codes, error codes, connection/provider ids.
  Never raw response bodies, never headers.
- No exception raised from this module may chain an exception that
  carries the ``Authorization`` header (no ``raise ... from`` of a raw
  transport exception that contains request headers).
- Refutation is reserved for exactly one class:
  :class:`UnsupportedCapabilityError` (:attr:`refutes_capability`).
"""

from __future__ import annotations

from typing import ClassVar

from pc_agent.errors import PcAgentError

__all__ = [
    "AuthError",
    "BillingError",
    "ConcurrencyBusyError",
    "ContentFilterError",
    "ContextTooLargeError",
    "CredentialError",
    "CredentialNotFoundError",
    "CredentialReadError",
    "CredentialStoreError",
    "CredentialStoreUnavailableError",
    "CreditSpendDisabledError",
    "DestinationPolicyError",
    "InvalidRequestError",
    "ModelUnavailableError",
    "NoCandidateError",
    "PaidFeatureDisabledError",
    "ProviderError",
    "QuotaExceededError",
    "RateLimitError",
    "ServerError",
    "TimeoutError",
    "UnexpectedRedirectError",
    "UnsupportedCapabilityError",
    "UrlValidationError",
]


class ProviderError(PcAgentError):
    """Base class for provider-facing errors.

    Carries classified metadata only (S0-06 §5.2). Subclasses set
    :attr:`refutes_capability` — ``True`` for exactly one class
    (S0-02 §5 / S0-08 §6: only genuine unsupported-capability errors may
    ever reach the refutation gate).
    """

    refutes_capability: ClassVar[bool] = False

    def __init__(
        self,
        message: str,
        *,
        connection_id: str | None = None,
        provider_kind: str | None = None,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.connection_id = connection_id
        self.provider_kind = provider_kind
        self.status_code = status_code
        self.error_code = error_code


class TimeoutError(ProviderError):
    """Transport timeout with explicit delivery knowledge (S0-07 §3).

    ``outcome_unknown=True`` (delivery not proven) halts the entire
    logical request — no automatic same-provider retry, no automatic
    cross-provider failover. ``outcome_unknown=False`` (non-delivery
    proven) may be retried subject to the applicable safety and
    eligibility checks. Shadows the builtin only where explicitly
    imported from this module.
    """

    def __init__(
        self,
        outcome_unknown: bool,
        message: str | None = None,
        *,
        connection_id: str | None = None,
        provider_kind: str | None = None,
    ) -> None:
        super().__init__(
            message
            if message is not None
            else (
                "delivery of request not proven (outcome unknown)"
                if outcome_unknown
                else "request not delivered (non-delivery proven)"
            ),
            connection_id=connection_id,
            provider_kind=provider_kind,
        )
        self.outcome_unknown = outcome_unknown


class UnexpectedRedirectError(ProviderError):
    """3xx response — non-retryable, surfaced (S0-05 R1)."""

    def __init__(
        self,
        message: str = "unexpected redirect (redirects are disabled)",
        *,
        connection_id: str | None = None,
        provider_kind: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            connection_id=connection_id,
            provider_kind=provider_kind,
            status_code=status_code,
        )


class AuthError(ProviderError):
    """Invalid API key / authentication failure (S0-08 §6, 401/403)."""


class RateLimitError(ProviderError):
    """Transient rate limit (S0-08 §6, 429) — bounded retry permitted."""


class QuotaExceededError(ProviderError):
    """Free-tier quota exhausted (S0-04 §5, P6 cool-down)."""


class ServerError(ProviderError):
    """Temporary server failure (S0-08 §6, 5xx/529)."""


class InvalidRequestError(ProviderError):
    """Invalid request schema / ambiguous 4xx (S0-08 §6, conservative)."""


class UnsupportedCapabilityError(ProviderError):
    """Model lacks a required capability (S0-08 §6/§7).

    The **only** class permitted to refute a capability — and only under
    the four-condition gate of S0-02 §5 (classifier-enforced, S5).
    """

    refutes_capability = True


class ContextTooLargeError(ProviderError):
    """Context/window overflow (S0-08 §6) — advance candidate, never refutes."""


class ContentFilterError(ProviderError):
    """Content filter / safety refusal (S0-08 §6) — never refutes."""


class ModelUnavailableError(ProviderError):
    """Model not found / unavailable (S0-08 §6, 404 model_not_found)."""


class NoCandidateError(ProviderError):
    """No candidate satisfies the hard gates (S0-03 §1, S0-02 §6)."""


class ConcurrencyBusyError(ProviderError):
    """Concurrency deadline passed at a pool limit (S0-05 §5.5)."""


class PaidFeatureDisabledError(ProviderError):
    """Pre-send egress assert (S0-04 P4): paid candidate under ``free_only``.

    Raised *before any byte is sent*; never carries request content.
    """


class BillingError(ProviderError):
    """Billing-lane base class (S0-04 D2 / S0-08 §6 billing row).

    A billing/account safety event — it does **not** prove a charge
    occurred (D2 messaging rule).
    """


class CreditSpendDisabledError(BillingError):
    """Paid-credit consumption blocked by consent (S0-04 §5)."""


class CredentialError(PcAgentError):
    """Base class for credential-store failures (S0-06 §7)."""

    def __init__(self, message: str, *, ref: str | None = None) -> None:
        super().__init__(message)
        self.ref = ref


class CredentialNotFoundError(CredentialError):
    """Credential genuinely absent from the store (S0-06 §7).

    Pre-flight, before any HTTP. Connection → ``credential_missing``,
    excluded from selection; clears only on explicit re-entry
    (``store()``).
    """


class CredentialReadError(CredentialError):
    """Transient store read failure (locked profile, I/O, busy — S0-06 §7).

    Pre-flight, before any HTTP. Retry with backoff; **not** marked
    ``credential_missing``; no re-entry prompt.
    """


class CredentialStoreUnavailableError(CredentialReadError):
    """N consecutive transient read failures (S0-06 §7).

    Distinct from ``credential_missing`` — nothing is missing; the store
    itself is unavailable. Clears on the next successful read.
    """


class CredentialStoreError(CredentialError):
    """Credential store unusable in this environment (S0-06 §3 gating)."""


class UrlValidationError(PcAgentError):
    """URL policy violation (S0-05 R3/R4) at save or validation time."""


class DestinationPolicyError(ProviderError):
    """Resolved-address set violates the destination policy (S0-05 R5).

    All-or-nothing: if any address in the set is non-global and the
    connection lacks ``allow_private_network``, the entire set is
    rejected — never filtered down to a passing subset.
    """
