"""Bounded client-pool interfaces and lifecycle state machine (Phase 3, S1 — S0-05 §5).

S1 defines the **interfaces only**: validated limits and the per-connection
lifecycle transitions. No HTTP client is created here — ``httpx`` arrives in
S2 with ``SafeHTTPTransport`` (S0-09 §2 item 5). Unlimited saved connections
never imply unlimited clients or in-flight requests (S0-05 §5 invariant).
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from pc_agent.errors import PcAgentError

__all__ = [
    "ClientLifecycle",
    "ClientState",
    "IllegalLifecycleTransitionError",
    "TransportLimits",
]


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
    """Enforces the per-connection state machine. Busy clients are never evicted."""

    def __init__(self) -> None:
        self._state = ClientState.ABSENT
        self._in_flight = 0

    @property
    def state(self) -> ClientState:
        return self._state

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def transition(self, target: ClientState) -> None:
        if target not in _ALLOWED[self._state]:
            raise IllegalLifecycleTransitionError(
                f"illegal client transition {self._state.value} -> {target.value}"
            )
        self._state = target

    def checkout(self) -> None:
        """Lazy create / reuse. After shutdown this is an error, never a recreate."""
        self.transition(ClientState.CHECKED_OUT)
        self._in_flight += 1

    def checkin(self) -> None:
        """Return a client; leaving the checkout scope always runs (no leaks)."""
        if self._state is not ClientState.CHECKED_OUT or self._in_flight <= 0:
            raise IllegalLifecycleTransitionError("checkin without a matching checkout")
        self._in_flight -= 1
        if self._in_flight == 0:
            self.transition(ClientState.IDLE)

    def evict_if_idle(self) -> bool:
        """Evict only idle clients; busy clients skip eviction (S0-05 §5.3)."""
        if self._state is ClientState.IDLE and self._in_flight == 0:
            self.transition(ClientState.EVICTED)
            return True
        return False

    def shutdown(self) -> None:
        """Idempotent: a second call on a closed client is a no-op."""
        if self._state is ClientState.CLOSED:
            return
        if self._state is not ClientState.DRAINING:
            self.transition(ClientState.DRAINING)
        self.transition(ClientState.CLOSED)
