"""Bounded client-pool interfaces and lifecycle state machine (Phase 3, S1 — S0-05 §5).

S1 defines the **interfaces only**: validated limits and the per-connection
lifecycle transitions. No HTTP client is created here — ``httpx`` arrives in
S2 with ``SafeHTTPTransport`` (S0-09 §2 item 5). Unlimited saved connections
never imply unlimited clients or in-flight requests (S0-05 §5 invariant).

Shutdown policy (S0-05 §5.4 item 2, §5.6): ``shutdown()`` stops new checkouts
immediately, lets outstanding checkouts finish within a bounded grace period,
and only then reaches ``CLOSED``. The state machine never closes a client while
a checkout is still outstanding, unless the grace period has expired (see
:meth:`ClientLifecycle.expire_grace`). Nothing in this module blocks: the
caller (S2 transport) polls ``expire_grace()`` from its own bounded wait.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.errors import PcAgentError
from pc_agent.providers.errors import ConcurrencyBusyError

__all__ = [
    "ClientLifecycle",
    "ClientState",
    "IllegalLifecycleTransitionError",
    "TransportLimits",
]


#: Explicit shutdown policy limit (seconds), documented in S0-05 §5.4. It is
#: deliberately independent of ``TransportLimits.concurrency_wait_s``, which
#: governs checkout waits. S2 must pass a value in ``(0, MAX_SHUTDOWN_GRACE_S]``.
MAX_SHUTDOWN_GRACE_S: float = 30.0


class TransportLimits(BaseModel):
    """Validated pool and concurrency limits (S0-05 §5.2-5.5, proposed defaults)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    max_active_clients: int = Field(default=8, ge=1)
    idle_client_ttl_s: float = Field(default=300.0, gt=0)
    global_in_flight: int = Field(default=4, ge=1)
    per_connection_in_flight: int = Field(default=2, ge=1)
    concurrency_wait_s: float = Field(default=30.0, gt=0)


class ClientState(StrEnum):
    """Per-connection client lifecycle states (S0-05 §5.6)."""

    ABSENT = "absent"
    CHECKED_OUT = "checked_out"
    IDLE = "idle"
    EVICTED = "evicted"
    DRAINING = "draining"
    CLOSED = "closed"


class IllegalLifecycleTransitionError(PcAgentError):
    """A lifecycle transition outside the S0-05 §5.6 state machine."""


_ALLOWED: dict[ClientState, frozenset[ClientState]] = {
    ClientState.ABSENT: frozenset({ClientState.CHECKED_OUT, ClientState.DRAINING}),
    ClientState.CHECKED_OUT: frozenset({ClientState.IDLE, ClientState.DRAINING}),
    ClientState.IDLE: frozenset(
        {ClientState.CHECKED_OUT, ClientState.EVICTED, ClientState.DRAINING}
    ),
    ClientState.EVICTED: frozenset({ClientState.CHECKED_OUT, ClientState.DRAINING}),
    ClientState.DRAINING: frozenset({ClientState.CLOSED}),
    ClientState.CLOSED: frozenset(),  # terminal: no silent recreate after shutdown
}


class ClientLifecycle:
    """Enforces the per-connection state machine. Busy clients are never evicted.

    ``clock`` is injectable so grace-period behaviour is tested deterministically.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        per_connection_limit: int | None = None,
    ) -> None:
        """``per_connection_limit`` caps simultaneous checkouts of this connection
        (S0-05 §5.5). ``None`` takes the validated default from
        :class:`TransportLimits`."""
        if per_connection_limit is None:
            per_connection_limit = TransportLimits().per_connection_in_flight
        if isinstance(per_connection_limit, bool) or per_connection_limit < 1:
            raise ValueError("per_connection_limit must be an integer >= 1")
        self._state = ClientState.ABSENT
        self._in_flight = 0
        self._limit = per_connection_limit
        self._clock = clock
        self._drain_deadline: float | None = None

    @property
    def per_connection_limit(self) -> int:
        return self._limit

    @property
    def state(self) -> ClientState:
        return self._state

    @property
    def in_flight(self) -> int:
        """Outstanding checkouts. After a forced close this counts abandoned ones."""
        return self._in_flight

    def transition(self, target: ClientState) -> None:
        if target not in _ALLOWED[self._state]:
            raise IllegalLifecycleTransitionError(
                f"illegal client transition {self._state.value} -> {target.value}"
            )
        self._state = target

    def checkout(self) -> None:
        """Take one checkout. Several may be outstanding at once, up to
        ``per_connection_limit``; the next one over the limit raises
        :class:`ConcurrencyBusyError` (S0-05 §5.5). The S2 transport waits for a
        slot within its own bounded deadline; this method never blocks.

        After shutdown begins this is rejected, never a recreate.
        """
        if self._state in (ClientState.DRAINING, ClientState.CLOSED):
            raise IllegalLifecycleTransitionError(
                f"checkout rejected: client is {self._state.value}; "
                "no new checkouts after shutdown begins"
            )
        if self._in_flight >= self._limit:
            raise ConcurrencyBusyError(
                f"per-connection in-flight limit {self._limit} reached; wait for a checkin"
            )
        if self._state is not ClientState.CHECKED_OUT:
            # ABSENT, IDLE or EVICTED: enter CHECKED_OUT. Already CHECKED_OUT
            # means another checkout joins the existing one (no transition).
            self.transition(ClientState.CHECKED_OUT)
        self._in_flight += 1

    def checkin(self) -> None:
        """Return one checkout; leaving the checkout scope always runs (no leaks).

        - A partial return (other checkouts still outstanding) leaves the state
          unchanged. In particular, a ``CHECKED_OUT`` client does not go ``IDLE``
          while any checkout remains.
        - The final return moves ``CHECKED_OUT`` → ``IDLE``, or completes a drain
          (``DRAINING`` → ``CLOSED``).
        - After a forced close (``CLOSED``), a late return of an abandoned
          checkout is accepted without a state change.
        """
        if self._in_flight <= 0:
            raise IllegalLifecycleTransitionError("checkin without a matching checkout")
        if self._state not in (
            ClientState.CHECKED_OUT,
            ClientState.DRAINING,
            ClientState.CLOSED,
        ):
            # Unreachable by construction: in_flight > 0 only in these states.
            raise IllegalLifecycleTransitionError(
                f"checkin in state {self._state.value} with outstanding checkouts"
            )
        self._in_flight -= 1
        if self._in_flight > 0:
            return  # partial check-in: state is unchanged
        if self._state is ClientState.CHECKED_OUT:
            self.transition(ClientState.IDLE)
        elif self._state is ClientState.DRAINING:
            self.transition(ClientState.CLOSED)  # final return completes the drain

    def evict_if_idle(self) -> bool:
        """Evict only idle clients; busy clients skip eviction (S0-05 §5.3)."""
        if self._state is ClientState.IDLE and self._in_flight == 0:
            self.transition(ClientState.EVICTED)
            return True
        return False

    def shutdown(self, *, grace_s: float) -> None:
        """Begin shutdown with a bounded grace period for outstanding checkouts.

        - New checkouts are rejected from this point on.
        - With no outstanding checkouts the lifecycle reaches ``CLOSED`` now.
        - Otherwise it stays ``DRAINING`` until the last checkout is returned
          (``checkin``) or the grace period expires (``expire_grace``).

        Idempotent: a repeated call while draining or closed is a no-op and
        does not extend the deadline set by the first call.
        """
        # Bounded and finite: NaN fails the comparison and is refused too.
        if not (0 < grace_s <= MAX_SHUTDOWN_GRACE_S):
            raise ValueError(f"shutdown grace_s must be in (0, {MAX_SHUTDOWN_GRACE_S}] seconds")
        if self._state in (ClientState.DRAINING, ClientState.CLOSED):
            return
        self.transition(ClientState.DRAINING)
        self._drain_deadline = self._clock() + grace_s
        if self._in_flight == 0:
            self.transition(ClientState.CLOSED)

    def expire_grace(self) -> bool:
        """Apply the bounded-grace policy: force ``CLOSED`` once the deadline passes.

        Returns True when this call performed the forced close. Outstanding
        checkouts at that point are abandoned; their late ``checkin`` calls are
        accepted without error.
        """
        if self._state is not ClientState.DRAINING or self._drain_deadline is None:
            return False
        if self._clock() < self._drain_deadline:
            return False
        self.transition(ClientState.CLOSED)
        return True
