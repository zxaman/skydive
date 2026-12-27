"""RequestCheckpoint types and invariants (Phase 3, S1 types / S5 engine — S0-07).

Phase 3 owns **request-level continuity only** (S0-07 §1). The checkpoint
keeps committed turns, the pending request, streaming staging and the
attempt ledger. Crash recovery is explicitly **not** provided here: restart
safety comes solely from the durable billing-safety state (ADR-009).

Invariants enforced by this module:

- **I1 Atomic commit** — a turn enters ``committed_messages`` only after a
  ``finish_reason`` arrives (``stop`` or ``tool_calls``).
- **I2 Staging isolation** — staged deltas are never exposed; discard drops
  them wholesale.
- **I3 Attempt purity** — ``pending_request`` is rebuilt from committed
  messages only; ``committed_digest()`` is identical across attempts.
- **I4 Single commit per turn** — one committed message per turn, even after
  retries.
- **outcome_unknown halt** — once any attempt carries ``outcome_unknown``,
  the logical request may not continue automatically (S0-07 §3).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Literal

from pc_agent.errors import PcAgentError
from pc_agent.providers.capabilities import Capability

__all__ = [
    "AttemptRecord",
    "CheckpointError",
    "Chunk",
    "FinishReason",
    "Message",
    "Request",
    "RequestCheckpoint",
]

Role = Literal["system", "user", "assistant", "tool"]
#: Canonical finish reasons (S0-08 §3).
FinishReason = Literal["stop", "length", "tool_calls", "content_filter", "other"]

#: Finish reasons that make a turn committable (S0-07 §3 I1 / §4).
_COMMITTABLE_FINISH: frozenset[str] = frozenset({"stop", "tool_calls"})


class CheckpointError(PcAgentError):
    """Violation of a RequestCheckpoint invariant (programming or protocol error)."""


class HaltedRequestError(CheckpointError):
    """Automatic continuation refused: the logical request is halted (S0-07 §3)."""


@dataclass(frozen=True)
class Message:
    """Committed conversation message. Content is opaque text in S1."""

    role: Role
    content: str


@dataclass(frozen=True)
class Request:
    """The turn being attempted (S0-07 §2 ``pending_request``)."""

    messages: tuple[Message, ...]
    required_capabilities: frozenset[Capability] = frozenset({Capability.TEXT})
    trace_id: str = ""


@dataclass(frozen=True)
class Chunk:
    """One streamed delta, staged until commit (S0-07 §4)."""

    index: int
    text: str = ""


@dataclass(frozen=True)
class AttemptRecord:
    """Per-candidate attempt result kept in the in-memory ledger (S0-07 §2).

    The uncertainty flag is **derived** from ``outcome``, not stored
    separately, so the two can never contradict each other. Only
    ``outcome="outcome_unknown"`` means delivery was not proven (S0-07 §3),
    and only that outcome halts the whole logical request. The ledger is
    in-memory only and provides no crash recovery.
    """

    connection_id: str
    model_id: str
    outcome: Literal["committed", "failed", "outcome_unknown", "aborted"]

    @property
    def outcome_unknown(self) -> bool:
        """True exactly when delivery is not proven (derived from ``outcome``)."""
        return self.outcome == "outcome_unknown"


@dataclass
class RequestCheckpoint:
    """Opaque-to-callers checkpoint for one logical request chain."""

    base_messages: tuple[Message, ...]
    _committed: list[Message] = field(default_factory=list)
    _staged: list[Chunk] = field(default_factory=list)
    _attempts: list[AttemptRecord] = field(default_factory=list)
    _turn_committed: bool = False

    @property
    def committed_messages(self) -> tuple[Message, ...]:
        """Verified-complete turns only (copy — callers cannot mutate state)."""
        return tuple(self._committed)

    @property
    def staged_deltas(self) -> tuple[Chunk, ...]:
        """Streaming accumulation. Exposed for the engine/tests only; S0-07 I2
        forbids surfacing it to callers before commit (the engine enforces)."""
        return tuple(self._staged)

    @property
    def attempt_ledger(self) -> tuple[AttemptRecord, ...]:
        return tuple(self._attempts)

    @property
    def halted(self) -> bool:
        """True once any attempt is ``outcome_unknown`` (S0-07 §3)."""
        return any(a.outcome_unknown for a in self._attempts)

    def may_continue_automatically(self) -> bool:
        """Automatic retry or cross-provider failover is permitted only when
        the logical request is not halted."""
        return not self.halted

    def pending_request(
        self, *, required: frozenset[Capability] | None = None, trace_id: str = ""
    ) -> Request:
        """Rebuild the pending request from committed context only (I3)."""
        messages = self.base_messages + self.committed_messages
        return Request(
            messages=messages,
            required_capabilities=required
            if required is not None
            else frozenset({Capability.TEXT}),
            trace_id=trace_id,
        )

    def committed_digest(self) -> str:
        """Stable hash of committed context — equal across attempts (I3)."""
        payload = [
            {"role": m.role, "content": m.content}
            for m in self.base_messages + self.committed_messages
        ]
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()

    def stage_delta(self, chunk: Chunk) -> None:
        """Accumulate a streamed delta. Never visible to callers before commit."""
        if self._turn_committed:
            raise CheckpointError("cannot stage into a turn that is already committed")
        self._staged.append(chunk)

    def discard_staging(self) -> None:
        """I2: drop all staged content wholesale (classified failure / mid-stream death)."""
        self._staged.clear()

    def commit_turn(self, *, finish_reason: FinishReason | None, assistant_text: str) -> Message:
        """I1/I4: commit exactly one assistant message per turn.

        Refuses to commit without a committable ``finish_reason`` (mid-stream
        death has none → discard instead). The whole assistant turn — text
        *and* tool calls — commits atomically; a text prefix is never committed
        alone (S0-07 §4).
        """
        if finish_reason is None:
            raise CheckpointError("no finish_reason: mid-stream death must discard, not commit")
        if finish_reason not in _COMMITTABLE_FINISH:
            raise CheckpointError(f"finish_reason {finish_reason!r} is not committable")
        if self._turn_committed:
            raise CheckpointError("turn already committed (I4: single commit per turn)")
        message = Message(role="assistant", content=assistant_text)
        self._committed.append(message)
        self._staged.clear()
        self._turn_committed = True
        return message

    def start_next_turn(self) -> None:
        """Open the next turn after a commit (required before another commit)."""
        if not self._turn_committed:
            raise CheckpointError("previous turn not committed")
        self._turn_committed = False

    def authorize_automatic_attempt(self) -> None:
        """Dispatch gate for any automatic retry or cross-provider attempt.

        Raises :class:`HaltedRequestError` once the ledger holds an
        ``outcome_unknown`` record (S0-07 §3, S0-08). Recording results via
        :meth:`record_attempt` remains allowed, so diagnostic and receipt
        entries can still be written while the request is halted.
        """
        if self.halted:
            raise HaltedRequestError(
                "logical request halted: an attempt has outcome_unknown (S0-07 §3)"
            )

    def record_attempt(self, record: AttemptRecord) -> None:
        """Append an attempt result. Always permitted, including after a halt,
        so the uncertain outcome itself is never lost from the ledger."""
        self._attempts.append(record)
