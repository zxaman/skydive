"""Provider billing-status vocabulary (Phase 3, S1).

Implements the required status vocabulary of [S0-04 §6] — the exact
strings used in logs, status UI and events. The multiple-blockers
primary-status *selection* rule and the request-level eligibility
predicate consume this vocabulary from S5; S1 ships the vocabulary and
the blocked-set invariant only.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["BLOCKED_UNDER_FREE_ONLY", "BillingStatus"]


class BillingStatus(StrEnum):
    """Billing/eligibility status of a connection (S0-04 §6)."""

    FREE_VERIFIED = "free_verified"
    """Complete §4 eligibility passed — only this warrants a 'verified' message."""

    MODEL_FREE_ONLY = "model_free_only"
    """Model pricing verified free; account/request-level checks not
    established — blocked (model-level verification alone proves nothing
    about the account)."""

    FREE_UNVERIFIED = "free_unverified"
    """Unknown/stale model pricing — blocked; retained as a blocker reason
    (primary displayed status at the connection gate is
    ``billing_unverified``)."""

    BILLING_UNVERIFIED = "billing_unverified"
    """Request-level paid-charge safety unestablished (§4) — connection blocked."""

    FREE_UNREPORTABLE = "free_unreportable"
    """``cost_visibility=none`` and no qualifying proof — blocked. A cap
    alone, user attestation, or a positive/unenforceable limit never
    qualifies."""

    PAID_DETECTED = "paid_detected"
    """D1/D2 fired — connection frozen, persisted, survives restart, never
    clears automatically. D1 = confirmed cost event; D2 = billing/account
    safety event (no confirmed charge claimed)."""

    CONSENT_PAID = "consent_paid"
    """User opted in to paid usage."""


#: Statuses that block dispatch under ``free_only`` (S0-04 §6 meanings).
#: ``free_verified`` is the only fully-eligible state; ``consent_paid`` is
#: not a free-only state at all (it is a deliberate opt-in).
BLOCKED_UNDER_FREE_ONLY: frozenset[BillingStatus] = frozenset(
    {
        BillingStatus.MODEL_FREE_ONLY,
        BillingStatus.FREE_UNVERIFIED,
        BillingStatus.BILLING_UNVERIFIED,
        BillingStatus.FREE_UNREPORTABLE,
        BillingStatus.PAID_DETECTED,
    }
)
