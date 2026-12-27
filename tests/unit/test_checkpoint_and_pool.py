"""S1 — RequestCheckpoint invariants (S0-07 §2-§7) and pool interfaces (S0-05 §5)."""

from __future__ import annotations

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


def _checkpoint() -> RequestCheckpoint:
    return RequestCheckpoint(base_messages=(SYSTEM, USER))


# --- I1 / I2 / I4 -------------------------------------------------------------


def test_nothing_committed_until_finish_reason() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="partial"))
    assert cp.committed_messages == ()
    assert cp.staged_deltas[0].text == "partial"  # staged, not committed


def test_mid_stream_death_discards_entire_turn_including_text_prefix() -> None:
    """S0-07 §4: text prefix without its tool calls is never committed."""
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="I will call a tool"))
    cp.discard_staging()
    assert cp.staged_deltas == ()
    assert cp.committed_messages == ()
    with pytest.raises(CheckpointError, match="mid-stream death"):
        cp.commit_turn(finish_reason=None, assistant_text="I will call a tool")


def test_tool_call_turn_commits_only_with_tool_calls_finish() -> None:
    cp = _checkpoint()
    cp.stage_delta(Chunk(index=0, text="calling"))
    committed = cp.commit_turn(finish_reason="tool_calls", assistant_text="calling")
    assert committed.role == "assistant"
    assert cp.committed_messages == (committed,)
    assert cp.staged_deltas == ()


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
    lifecycle.shutdown()
    lifecycle.shutdown()  # second call is a no-op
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
