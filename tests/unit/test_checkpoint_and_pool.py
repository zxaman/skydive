"""S1 — RequestCheckpoint invariants (S0-07 §2-§7) and pool interfaces (S0-05 §5)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from pc_agent.providers.capabilities import Capability
from pc_agent.providers.checkpoint import (
    AttemptRecord,
    CheckpointError,
    Chunk,
    HaltedRequestError,
    Message,
    RequestCheckpoint,
)
from pc_agent.providers.pool import (
    ClientLifecycle,
    ClientState,
    IllegalLifecycleTransitionError,
    TransportLimits,
)

SYSTEM = Message(role="system", content="be brief")
USER = Message(role="user", content="hello")


@pytest.fixture(autouse=True)
def _isolated_halt_ledger() -> Iterator[None]:
    """The halt ledger is process-global; every test starts and ends with it empty."""
    from pc_agent.providers.checkpoint import _reset_halt_ledger_for_tests

    _reset_halt_ledger_for_tests()
    yield
    _reset_halt_ledger_for_tests()


def _checkpoint() -> RequestCheckpoint:
    return RequestCheckpoint(base_messages=(SYSTEM, USER))


# --- I1 / I2 / I4 -------------------------------------------------------------


def test_nothing_committed_until_finish_reason() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="partial"))
    assert cp.committed_messages == ()
    assert cp.pending_request().messages == (SYSTEM, USER)  # staged text not sent


def test_mid_stream_death_discards_entire_turn_including_text_prefix() -> None:
    """S0-07 §4: text prefix without its tool calls is never committed."""
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="I will call a tool"))
    cp.discard_staging()
    assert cp.committed_messages == ()
    with pytest.raises(CheckpointError, match="mid-stream death"):
        cp.commit_turn(finish_reason=None, assistant_text="I will call a tool")


def test_tool_call_turn_commits_only_with_tool_calls_finish() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="calling"))
    committed = cp.commit_turn(finish_reason="tool_calls", assistant_text="calling")
    assert committed.role == "assistant"
    assert cp.committed_messages == (committed,)


@pytest.mark.parametrize("reason", ["length", "content_filter", "other"])
def test_non_committable_finish_reasons_refused(reason: str) -> None:
    cp = _checkpoint()
    with pytest.raises(CheckpointError, match="not committable"):
        cp.commit_turn(finish_reason=reason, assistant_text="x")  # type: ignore[arg-type]
    assert cp.committed_messages == ()


def test_single_commit_per_turn_i4() -> None:
    cp = _checkpoint()
    cp.commit_turn(finish_reason="stop", assistant_text="one")
    with pytest.raises(CheckpointError, match="single commit"):
        cp.commit_turn(finish_reason="stop", assistant_text="two")
    assert len(cp.committed_messages) == 1


def test_next_turn_requires_prior_commit() -> None:
    cp = _checkpoint()
    with pytest.raises(CheckpointError):
        cp.start_next_turn()
    cp.commit_turn(finish_reason="stop", assistant_text="one")
    cp.start_next_turn()
    cp.commit_turn(finish_reason="stop", assistant_text="two")
    assert [m.content for m in cp.committed_messages] == ["one", "two"]


def test_committed_messages_is_a_copy() -> None:
    cp = _checkpoint()
    cp.commit_turn(finish_reason="stop", assistant_text="one")
    snapshot = cp.committed_messages
    assert isinstance(snapshot, tuple)
    with pytest.raises(AttributeError):
        snapshot.append(USER)  # type: ignore[attr-defined]


# --- I3 attempt purity --------------------------------------------------------


def test_committed_context_digest_identical_across_failed_attempts() -> None:
    """Failover context integrity: hash(committed) equal across all attempts."""
    cp = _checkpoint()
    cp.commit_turn(finish_reason="stop", assistant_text="earlier turn")
    cp.start_next_turn()
    before = cp.committed_digest()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    cp.stage_delta(Chunk(index=0, text="garbage"))
    cp.discard_staging()
    cp.record_attempt(AttemptRecord("c2", "m2", outcome="committed"))
    assert cp.committed_digest() == before


def test_pending_request_is_rebuilt_from_committed_only() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="never sent"))
    request = cp.pending_request(required=frozenset({Capability.TEXT, Capability.TOOLS}))
    assert request.messages == (SYSTEM, USER)
    assert "never sent" not in repr(request)
    assert request.required_capabilities == {Capability.TEXT, Capability.TOOLS}


def test_digest_changes_only_when_committed_content_changes() -> None:
    a = _checkpoint()
    b = _checkpoint()
    assert a.committed_digest() == b.committed_digest()
    a.commit_turn(finish_reason="stop", assistant_text="x")
    assert a.committed_digest() != b.committed_digest()


# --- outcome_unknown halt (S0-07 §3) ------------------------------------------


def test_outcome_unknown_halts_automatic_continuation() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    assert cp.halted is True
    assert cp.may_continue_automatically() is False


def test_proven_non_delivery_does_not_halt() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    assert cp.halted is False
    assert cp.may_continue_automatically() is True


@pytest.mark.parametrize("outcome", ["committed", "failed", "aborted"])
def test_only_outcome_unknown_sets_the_uncertainty_flag(outcome: str) -> None:
    record = AttemptRecord("c1", "m1", outcome=outcome)  # type: ignore[arg-type]
    assert record.outcome_unknown is False


def test_outcome_unknown_flag_is_derived_true() -> None:
    assert AttemptRecord("c1", "m1", outcome="outcome_unknown").outcome_unknown is True


def test_contradictory_flag_cannot_be_constructed() -> None:
    """outcome='failed' with outcome_unknown=True: the field no longer exists."""
    with pytest.raises(TypeError):
        AttemptRecord("c1", "m1", outcome="failed", outcome_unknown=True)  # type: ignore[call-arg]


def test_contradictory_false_flag_cannot_be_constructed() -> None:
    """outcome='outcome_unknown' with outcome_unknown=False: also rejected."""
    with pytest.raises(TypeError):
        AttemptRecord(  # type: ignore[call-arg]
            "c1", "m1", outcome="outcome_unknown", outcome_unknown=False
        )


@pytest.mark.parametrize("position", ["first", "middle", "last"])
def test_outcome_unknown_anywhere_in_ledger_halts(position: str) -> None:
    """A later success cannot clear an earlier uncertain outcome."""
    cp = _checkpoint()
    unknown = AttemptRecord("c1", "m1", outcome="outcome_unknown")
    ok = AttemptRecord("c2", "m2", outcome="committed")
    order = {
        "first": [unknown, ok, ok],
        "middle": [ok, unknown, ok],
        "last": [ok, ok, unknown],
    }[position]
    for record in order:
        cp.record_attempt(record)
    assert cp.halted is True
    assert cp.may_continue_automatically() is False


def test_ledger_is_read_only_copy() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    assert isinstance(cp.attempt_ledger, tuple)
    assert len(cp.attempt_ledger) == 1


# --- Pool limits (S0-05 §5.2-5.5) ---------------------------------------------


def test_default_limits_match_proposed_s0_values() -> None:
    limits = TransportLimits()
    assert limits.max_active_clients == 8
    assert limits.idle_client_ttl_s == 300.0
    assert limits.global_in_flight == 4
    assert limits.per_connection_in_flight == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_active_clients", 0),
        ("global_in_flight", 0),
        ("per_connection_in_flight", 0),
        ("idle_client_ttl_s", 0),
    ],
)
def test_limits_reject_out_of_range(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        TransportLimits.model_validate({field: value})


def test_limits_are_strict() -> None:
    with pytest.raises(ValidationError):
        TransportLimits.model_validate({"max_active_clients": "8"})


# --- Client lifecycle state machine (S0-05 §5.6) ------------------------------


def test_lazy_creation_zero_clients_before_first_checkout() -> None:
    lifecycle = ClientLifecycle()
    assert lifecycle.state is ClientState.ABSENT
    lifecycle.checkout()
    assert lifecycle.state is ClientState.CHECKED_OUT


def test_checkin_returns_to_idle_and_reuses() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkin()
    assert lifecycle.state is ClientState.IDLE
    lifecycle.checkout()
    assert lifecycle.state is ClientState.CHECKED_OUT


def test_busy_client_is_never_evicted() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    assert lifecycle.evict_if_idle() is False
    assert lifecycle.state is ClientState.CHECKED_OUT


def test_idle_client_evicts() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkin()
    assert lifecycle.evict_if_idle() is True
    assert lifecycle.state is ClientState.EVICTED


def test_shutdown_is_idempotent_and_terminal() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkin()
    lifecycle.shutdown(grace_s=5.0)
    lifecycle.shutdown(grace_s=5.0)  # second call is a no-op
    assert lifecycle.state is ClientState.CLOSED
    with pytest.raises(IllegalLifecycleTransitionError):
        lifecycle.checkout()  # post-shutdown dispatch is an error, never a recreate


def test_checkin_without_checkout_is_rejected() -> None:
    with pytest.raises(IllegalLifecycleTransitionError):
        ClientLifecycle().checkin()


# --- S0-07 §3 dispatch gate: outcome_unknown halts automatic dispatch ---------


def test_gate_allows_automatic_attempt_when_not_halted() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    cp.authorize_automatic_attempt()  # must not raise


def test_gate_refuses_automatic_attempt_after_outcome_unknown() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_gate_error_is_a_checkpoint_error() -> None:
    assert issubclass(HaltedRequestError, CheckpointError)


def test_gate_stays_closed_after_later_success_on_another_connection() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    cp.record_attempt(AttemptRecord("c2", "m2", outcome="committed"))
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_diagnostic_recording_remains_allowed_while_halted() -> None:
    """Recording results is not dispatch: the uncertain outcome and later
    diagnostics can still be written, and the request stays halted."""
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="aborted"))
    assert cp.halted is True
    assert [a.outcome for a in cp.attempt_ledger] == ["outcome_unknown", "aborted"]
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_halted_gate_does_not_mutate_ledger() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    before = cp.attempt_ledger
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()
    assert cp.attempt_ledger == before


def test_gate_allows_automatic_attempt_after_committed_outcome() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="committed"))
    assert cp.halted is False
    cp.authorize_automatic_attempt()  # must not raise


def test_gate_allows_automatic_attempt_after_aborted_outcome() -> None:
    cp = _checkpoint()
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="aborted"))
    assert cp.halted is False
    cp.authorize_automatic_attempt()  # must not raise


# --- Staging isolation (S0-07 I2) ---------------------------------------------


def test_staged_deltas_has_no_public_accessor() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="partial"))
    assert not hasattr(cp, "staged_deltas")
    assert "staged_deltas" not in dir(RequestCheckpoint)


def test_staged_text_absent_from_every_public_view() -> None:
    cp = _checkpoint()
    before = cp.committed_digest()
    cp.stage_delta(Chunk(index=0, text="SECRET-PARTIAL"))
    assert "SECRET-PARTIAL" not in repr(cp)
    assert "SECRET-PARTIAL" not in repr(cp.committed_messages)
    assert "SECRET-PARTIAL" not in repr(cp.pending_request())
    assert "SECRET-PARTIAL" not in repr(cp.attempt_ledger)
    assert cp.committed_digest() == before
    assert cp.committed_messages == ()


def test_verified_stream_commits_exactly_its_staged_text() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="Hel"))
    cp.stage_delta(Chunk(index=1, text="lo"))
    committed = cp.commit_turn(finish_reason="stop", assistant_text="Hello")
    assert committed.content == "Hello"
    assert [m.content for m in cp.committed_messages] == ["Hello"]


def test_commit_text_must_match_staged_stream() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="partial"))
    with pytest.raises(CheckpointError, match="does not match"):
        cp.commit_turn(finish_reason="stop", assistant_text="something else")
    assert cp.committed_messages == ()


def test_aborted_stream_cannot_be_committed() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="half a reply"))
    cp.discard_staging()
    with pytest.raises(CheckpointError, match="discarded"):
        cp.commit_turn(finish_reason="stop", assistant_text="half a reply")
    assert cp.committed_messages == ()


def test_retry_after_discard_commits_only_the_retry_stream() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="bad attempt"))
    cp.discard_staging()
    cp.stage_delta(Chunk(index=0, text="good"))
    committed = cp.commit_turn(finish_reason="stop", assistant_text="good")
    assert committed.content == "good"
    assert "bad attempt" not in repr(cp.committed_messages)


# --- Pool shutdown lifecycle (S0-05 §5.4, §5.6) -------------------------------


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_shutdown_with_idle_client_closes_immediately() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkin()
    lifecycle.shutdown(grace_s=5.0)
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 0


def test_shutdown_with_active_checkout_drains_without_closing() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    assert lifecycle.state is ClientState.DRAINING
    assert lifecycle.in_flight == 1


def test_new_checkout_rejected_while_draining() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    with pytest.raises(IllegalLifecycleTransitionError, match="no new checkouts"):
        lifecycle.checkout()
    assert lifecycle.state is ClientState.DRAINING
    assert lifecycle.in_flight == 1


def test_checkin_completes_drain_and_closes() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    lifecycle.checkin()
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 0


def test_drain_waits_for_every_outstanding_checkout() -> None:
    """Checkin during draining must not close while other checkouts remain."""
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.checkin()
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    assert lifecycle.in_flight == 1
    lifecycle.checkin()
    assert lifecycle.state is ClientState.CLOSED


def test_grace_not_expired_keeps_draining() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=10.0)
    clock.advance(9.9)
    assert lifecycle.expire_grace() is False
    assert lifecycle.state is ClientState.DRAINING


def test_grace_expiry_forces_close_and_abandons_checkout() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=10.0)
    clock.advance(10.0)
    assert lifecycle.expire_grace() is True
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 1  # abandoned checkout is still counted


def test_late_checkin_after_forced_close_is_accepted() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=10.0)
    clock.advance(10.0)
    lifecycle.expire_grace()
    lifecycle.checkin()  # must not raise
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 0
    with pytest.raises(IllegalLifecycleTransitionError):
        lifecycle.checkin()  # nothing outstanding any more


def test_expire_grace_is_noop_when_not_draining() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    clock.advance(1000.0)
    assert lifecycle.expire_grace() is False
    assert lifecycle.state is ClientState.CHECKED_OUT


def test_repeated_shutdown_does_not_extend_deadline() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=10.0)
    clock.advance(5.0)
    lifecycle.shutdown(grace_s=20.0)  # idempotent: first deadline stands
    assert lifecycle.state is ClientState.DRAINING
    clock.advance(5.0)
    assert lifecycle.expire_grace() is True
    assert lifecycle.state is ClientState.CLOSED


def test_repeated_shutdown_after_close_is_noop() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.shutdown(grace_s=5.0)
    lifecycle.shutdown(grace_s=5.0)
    assert lifecycle.state is ClientState.CLOSED


def test_shutdown_rejects_non_positive_grace() -> None:
    with pytest.raises(ValueError, match="grace_s"):
        ClientLifecycle().shutdown(grace_s=0)


def test_no_path_reaches_idle_or_checked_out_after_shutdown() -> None:
    """Draining is one-way: only CLOSED follows DRAINING."""
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    with pytest.raises(IllegalLifecycleTransitionError):
        lifecycle.transition(ClientState.IDLE)
    with pytest.raises(IllegalLifecycleTransitionError):
        lifecycle.transition(ClientState.CHECKED_OUT)
    assert lifecycle.state is ClientState.DRAINING


def test_staging_into_a_committed_turn_is_refused() -> None:
    """Late chunks after commit cannot be staged into the committed turn (I2/I4)."""
    cp = _checkpoint()
    cp.commit_turn(finish_reason="stop", assistant_text="done")
    with pytest.raises(CheckpointError, match="already committed"):
        cp.stage_delta(Chunk(index=0, text="late"))
    assert [m.content for m in cp.committed_messages] == ["done"]


# --- S0-05 §5.5/§5.6 review round 6: simultaneous checkouts and drain -------


def test_two_simultaneous_checkouts_succeed_within_default_limit() -> None:
    lifecycle = ClientLifecycle()
    assert lifecycle.per_connection_limit == 2
    lifecycle.checkout()
    lifecycle.checkout()
    assert lifecycle.state is ClientState.CHECKED_OUT
    assert lifecycle.in_flight == 2


def test_partial_checkin_keeps_client_checked_out_not_idle() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.checkin()
    assert lifecycle.state is ClientState.CHECKED_OUT
    assert lifecycle.in_flight == 1
    assert lifecycle.evict_if_idle() is False  # still busy
    lifecycle.checkin()
    assert lifecycle.state is ClientState.IDLE
    assert lifecycle.in_flight == 0


def test_checkout_beyond_configured_limit_raises_busy_and_changes_nothing() -> None:
    from pc_agent.providers.errors import ConcurrencyBusyError

    lifecycle = ClientLifecycle(per_connection_limit=2)
    lifecycle.checkout()
    lifecycle.checkout()
    with pytest.raises(ConcurrencyBusyError, match="limit 2"):
        lifecycle.checkout()
    assert lifecycle.in_flight == 2
    assert lifecycle.state is ClientState.CHECKED_OUT


def test_slot_freed_by_checkin_is_reusable_up_to_limit() -> None:
    from pc_agent.providers.errors import ConcurrencyBusyError

    lifecycle = ClientLifecycle(per_connection_limit=2)
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.checkin()
    lifecycle.checkout()  # back to the limit, allowed
    with pytest.raises(ConcurrencyBusyError):
        lifecycle.checkout()
    assert lifecycle.in_flight == 2


def test_limit_one_restores_single_checkout_behaviour() -> None:
    from pc_agent.providers.errors import ConcurrencyBusyError

    lifecycle = ClientLifecycle(per_connection_limit=1)
    lifecycle.checkout()
    with pytest.raises(ConcurrencyBusyError):
        lifecycle.checkout()


@pytest.mark.parametrize("bad", [0, -1, True])
def test_per_connection_limit_must_be_positive_integer(bad: object) -> None:
    with pytest.raises(ValueError, match="per_connection_limit"):
        ClientLifecycle(per_connection_limit=bad)  # type: ignore[arg-type]


def test_shutdown_with_multiple_active_checkouts_drains_until_last_return() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    assert lifecycle.state is ClientState.DRAINING
    lifecycle.checkin()  # partial: still draining
    assert lifecycle.state is ClientState.DRAINING
    assert lifecycle.in_flight == 1
    lifecycle.checkin()  # final return completes the drain
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 0


def test_no_new_checkout_while_draining_with_multiple_active() -> None:
    lifecycle = ClientLifecycle(clock=_FakeClock())
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=5.0)
    with pytest.raises(IllegalLifecycleTransitionError, match="no new checkouts"):
        lifecycle.checkout()
    assert lifecycle.in_flight == 2


def test_grace_expiry_with_multiple_checkouts_abandons_all_and_accepts_late_returns() -> None:
    clock = _FakeClock()
    lifecycle = ClientLifecycle(clock=clock)
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.shutdown(grace_s=10.0)
    clock.advance(9.0)
    assert lifecycle.expire_grace() is False
    clock.advance(1.0)
    assert lifecycle.expire_grace() is True
    assert lifecycle.state is ClientState.CLOSED
    assert lifecycle.in_flight == 2  # both abandoned, still counted
    lifecycle.checkin()  # late return 1: accepted, no state change
    assert lifecycle.state is ClientState.CLOSED
    lifecycle.checkin()  # late return 2: accepted
    assert lifecycle.in_flight == 0
    with pytest.raises(IllegalLifecycleTransitionError):
        lifecycle.checkin()  # no third outstanding checkout exists


def test_multiple_checkouts_block_eviction_until_all_returned() -> None:
    lifecycle = ClientLifecycle()
    lifecycle.checkout()
    lifecycle.checkout()
    lifecycle.checkin()
    assert lifecycle.evict_if_idle() is False
    lifecycle.checkin()
    assert lifecycle.evict_if_idle() is True
