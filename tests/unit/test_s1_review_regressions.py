"""S1 review corrections — regression tests (provider quarantine, checkpoint,
redaction, credential read errors). Runs on every platform; no network, no
Windows API, no real credential store.
"""

from __future__ import annotations

import ctypes
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import structlog

from pc_agent.errors import ConfigError
from pc_agent.providers import credentials as cred_mod
from pc_agent.providers.capabilities import (
    REFUTATION_TTL,
    Capability,
    CapabilityEvidence,
    CapabilityRegistry,
    evidence_expired,
)
from pc_agent.providers.checkpoint import (
    AttemptRecord,
    CheckpointError,
    Chunk,
    HaltedRequestError,
    Message,
    RequestCheckpoint,
)
from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.errors import CredentialReadError
from pc_agent.providers.importer import import_providers_payload
from pc_agent.providers.registry import (
    ConnectionResolution,
    resolved_connections,
    validate_providers,
)
from pc_agent.redaction import REDACTED, redaction_processor, sanitize_text

SYSTEM = Message(role="system", content="sys")
USER = Message(role="user", content="hi")


REF_A = "cred_" + "a" * 32


@pytest.fixture(autouse=True)
def _isolated_halt_ledger() -> Iterator[None]:
    """The halt ledger is process-global; every test starts and ends with it empty."""
    from pc_agent.providers.checkpoint import _reset_halt_ledger_for_tests

    _reset_halt_ledger_for_tests()
    yield
    _reset_halt_ledger_for_tests()


_NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _registry_with_refutation() -> tuple[CapabilityRegistry, Any, datetime]:
    """Registry where ``tools`` is refuted at ``_NOW`` (S0-02 §5 fixtures)."""
    reg = CapabilityRegistry()
    key = ("groq", "llama")
    now = _NOW
    reg.set_declared(key, {Capability.TOOLS, Capability.TEXT})
    reg.add_evidence(
        key,
        CapabilityEvidence(
            capability=Capability.TOOLS, status="refuted", source="observed", at=now
        ),
    )
    return reg, key, now


def _conn(**overrides: Any) -> ConnectionConfig:
    base: dict[str, Any] = {
        "id": "groq-ok",
        "kind": "groq",
        "credential_ref": REF_A,
        "models": [{"model_id": "m1", "capabilities": ["text"]}],
    }
    base.update(overrides)
    return ConnectionConfig.model_validate(base)


# ---------------------------------------------------------------- 1. quarantine


def test_known_kind_invalid_config_is_config_error_even_with_unknown_capability() -> None:
    """An invalid known provider must not be masked as quarantine."""
    # openai-compat requires base_url (known-kind rule); the unknown capability
    # must not mask that ConfigError as a quarantine.
    bad = _conn(
        id="bad",
        kind="openai-compat",
        models=[{"model_id": "m", "capabilities": ["hologram"]}],
    )
    with pytest.raises(ConfigError):
        validate_providers([bad])


def test_import_payload_with_invalid_known_provider_fails_whole_load() -> None:
    payload = {
        "items": [
            _conn(id="ok").model_dump(mode="json"),
            _conn(
                id="bad",
                kind="openai-compat",
                models=[{"model_id": "m", "capabilities": ["hologram"]}],
            ).model_dump(mode="json"),
        ]
    }
    with pytest.raises(ConfigError):
        import_providers_payload(payload)


def test_resolved_connections_excludes_every_quarantined_item() -> None:
    items = [
        _conn(id="mystery", kind="unknown-x"),
        _conn(id="odd-cap", models=[{"model_id": "m", "capabilities": ["hologram"]}]),
        _conn(id="groq-ok"),
    ]
    resolutions = validate_providers(items)
    assert [c.id for c in resolved_connections(resolutions)] == ["groq-ok"]


def test_import_result_exposes_only_resolved_connections() -> None:
    payload = {
        "items": [
            _conn(id="mystery", kind="unknown-x").model_dump(mode="json"),
            _conn(id="groq-ok").model_dump(mode="json"),
        ]
    }
    result = import_providers_payload(payload)
    assert [c.id for c in result.resolved_connections] == ["groq-ok"]


def test_quarantined_connection_cannot_be_bound_to_a_generic_adapter() -> None:
    """Quarantined resolutions never reach the adapter factory."""
    calls: list[str] = []

    class _Factory:
        kind = "unknown-x"

        def validate_config(self, conn: ConnectionConfig) -> None:
            calls.append(conn.id)

    resolutions = validate_providers([_conn(id="mystery", kind="unknown-x")])
    for conn in resolved_connections(resolutions):
        _Factory().validate_config(conn)
    assert calls == []


def test_resolution_rejects_contradictory_states() -> None:
    conn = _conn()
    with pytest.raises(ValueError):
        ConnectionResolution(conn, True, "adapter_unknown")
    with pytest.raises(ValueError):
        ConnectionResolution(conn, False, None)
    with pytest.raises(ValueError):
        ConnectionResolution(conn, False, "made-up")


# ------------------------------------------------------------ 4. checkpoint


@pytest.mark.parametrize("typo", ["outcome-unknown", "Outcome_Unknown", "unknown", ""])
def test_attempt_outcome_typo_is_rejected_not_silently_non_halting(typo: str) -> None:
    with pytest.raises(CheckpointError):
        AttemptRecord("c", "m", outcome=typo)  # type: ignore[arg-type]


def test_forged_committed_history_cannot_be_passed_to_constructor() -> None:
    with pytest.raises(TypeError):
        RequestCheckpoint(base_messages=(SYSTEM,), _committed=[USER])  # type: ignore[call-arg]


def test_forged_attempts_or_turn_flag_cannot_be_passed_to_constructor() -> None:
    with pytest.raises(TypeError):
        RequestCheckpoint(base_messages=(), _attempts=[])  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        RequestCheckpoint(base_messages=(), _turn_committed=True)  # type: ignore[call-arg]


def test_outcome_unknown_blocks_automatic_retry() -> None:
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    assert cp.halted
    assert not cp.may_continue_automatically()
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_diagnostics_can_be_recorded_after_halt() -> None:
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="aborted"))
    assert len(cp.attempt_ledger) == 2
    assert cp.halted


def test_committed_and_aborted_outcomes_do_not_halt() -> None:
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="aborted"))
    assert not cp.halted
    cp.authorize_automatic_attempt()  # no raise


def test_stage_and_commit_are_refused_after_halt() -> None:
    """A halted request must not change its transcript (identity would move)."""
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()
    with pytest.raises(HaltedRequestError):
        cp.stage_delta(Chunk(index=0, text="x"))
    with pytest.raises(HaltedRequestError):
        cp.commit_turn(finish_reason="stop", assistant_text="x")
    assert cp.halted
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_fresh_checkpoint_from_halted_transcript_inherits_halt_in_process() -> None:
    """Demonstrates the in-process boundary: an identical transcript rebuilt in the
    same process cannot be retried automatically (the halt ledger is keyed by
    transcript content)."""
    halted = RequestCheckpoint(base_messages=(SYSTEM, USER))
    halted.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    fresh = RequestCheckpoint(base_messages=(SYSTEM, USER))  # same committed transcript
    assert fresh.halted
    with pytest.raises(HaltedRequestError):
        fresh.authorize_automatic_attempt()
    with pytest.raises(HaltedRequestError):
        fresh.pending_request()


def test_fresh_checkpoint_from_different_transcript_is_not_halted() -> None:
    """The ledger is keyed by content: a different transcript is a different request."""
    halted = RequestCheckpoint(base_messages=(SYSTEM, USER))
    halted.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    other = RequestCheckpoint(base_messages=(SYSTEM, Message("user", "different")))
    assert not other.halted


def test_halt_ledger_is_empty_after_process_restart_simulation() -> None:
    """S1 boundary: the halt ledger is in memory only. A restart (simulated by
    clearing it) removes inheritance, so S1 does NOT claim a durable halt. Durable
    identity is S5 / ADR-009."""
    from pc_agent.providers.checkpoint import _reset_halt_ledger_for_tests

    halted = RequestCheckpoint(base_messages=(SYSTEM, USER))
    halted.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    _reset_halt_ledger_for_tests()
    restarted = RequestCheckpoint(base_messages=(SYSTEM, USER))
    assert not restarted.halted


# -------------------------------------------------------------- 3. redaction


def test_basic_authorization_credential_is_redacted() -> None:
    out = sanitize_text("Authorization: Basic dXNlcjpwYXNzd29yZA==")
    assert "dXNlcjpwYXNzd29yZA" not in out
    assert REDACTED in out


def test_bearer_authorization_credential_is_redacted() -> None:
    out = sanitize_text("Authorization: Bearer abc.def-123")
    assert "abc.def-123" not in out


def test_exception_object_in_event_field_is_scrubbed() -> None:
    event: dict[str, Any] = {"event": "x", "error": ValueError("boom sk-live-SECRET123")}
    out = redaction_processor(None, "info", event)
    assert "SECRET123" not in str(out["error"])
    assert REDACTED in str(out["error"])


def test_exception_object_in_nested_structure_is_scrubbed() -> None:
    event: dict[str, Any] = {"event": "x", "nested": {"items": [RuntimeError("sk-live-SECRET123")]}}
    out = redaction_processor(None, "info", event)
    assert "SECRET123" not in str(out)


def test_original_exception_is_not_mutated_by_redaction() -> None:
    try:
        raise ValueError("sk-live-SECRET123 leaked")
    except ValueError as exc:
        original_args = exc.args
        event: dict[str, Any] = {"event": "x", "exc_info": exc}
        out = redaction_processor(None, "info", event)
        assert exc.args == original_args
        assert "SECRET123" in str(exc)  # the live object is untouched
        assert "SECRET123" not in out["exception"]


# ----------------------------------------------------- 3. credential read path


class _FakeAPI:
    """Stands in for advapi32 on Linux; returns a fixed blob for CredReadW."""

    def __init__(self, blob: bytes) -> None:
        self._blob = blob
        self.freed = False
        self._buf = ctypes.create_string_buffer(blob, len(blob) or 1)

    def CredReadW(self, *_args: Any) -> bool:
        return True

    def CredFree(self, _pointer: Any) -> None:
        self.freed = True


def _load_with_blob(monkeypatch: pytest.MonkeyPatch, blob: bytes) -> tuple[Any, Any]:
    fake = _FakeAPI(blob)
    monkeypatch.setattr(cred_mod, "_require_windows", lambda: None)
    monkeypatch.setattr(cred_mod, "_cred_api", lambda: fake)
    monkeypatch.setattr(cred_mod, "_last_error", lambda: 0)

    struct = SimpleNamespace(
        CredentialBlobSize=len(blob),
        CredentialBlob=ctypes.addressof(fake._buf),
    )
    monkeypatch.setattr(
        ctypes,
        "cast",
        lambda *_a, **_k: SimpleNamespace(contents=struct),
    )
    mgr = cred_mod.WindowsCredentialManager.__new__(cred_mod.WindowsCredentialManager)
    return mgr, fake


def test_non_utf8_blob_is_read_error_not_raw_unicode_error(monkeypatch: pytest.MonkeyPatch) -> None:
    mgr, fake = _load_with_blob(monkeypatch, b"\xff\xfe\x80secret-bytes")
    with pytest.raises(CredentialReadError) as info:
        mgr.load(REF_A)
    assert fake.freed, "credential buffer must be freed even on decode failure"
    assert info.value.__cause__ is None  # no chained decode exception
    assert "secret" not in str(info.value)


def test_valid_utf8_blob_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    mgr, fake = _load_with_blob(monkeypatch, b"sk-test-value")
    assert mgr.load(REF_A) == "sk-test-value"
    assert fake.freed


# ---------------------------------------------------- structlog wiring sanity


def test_live_structlog_chain_runs_redaction_before_format_exc_info(tmp_path: Path) -> None:
    """Checks the processor chain setup_logging actually installed (not source text)."""
    from pc_agent.config import LoggingConfig
    from pc_agent.logging_setup import setup_logging

    setup_logging(LoggingConfig(console=False, level="DEBUG"), log_dir=tmp_path)
    chain = list(structlog.get_config()["processors"])
    exc_renderer = structlog.processors.format_exc_info
    assert redaction_processor in chain
    assert exc_renderer in chain
    assert chain.index(redaction_processor) < chain.index(exc_renderer)


# --- S1 independent review: checkpoint staging isolation and replay gate -----


def test_asdict_never_exposes_staged_uncommitted_text() -> None:
    """dataclasses.asdict is a common serializer path; staged text must not appear."""
    import dataclasses

    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.stage_delta(Chunk(index=0, text="SECRET-DRAFT-TEXT"))
    dumped = repr(dataclasses.asdict(cp))
    assert "SECRET-DRAFT-TEXT" not in dumped
    assert set(dataclasses.asdict(cp)) == {"base_messages"}


def test_asdict_does_not_expose_committed_history_or_attempts_either() -> None:
    import dataclasses

    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.stage_delta(Chunk(index=0, text="done"))
    cp.commit_turn(finish_reason="stop", assistant_text="done")
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="failed"))
    assert set(dataclasses.asdict(cp)) == {"base_messages"}


def test_pending_request_refused_after_outcome_unknown_halt() -> None:
    """S0-07 §3: the replay path must not rebuild a request after a halt."""
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    with pytest.raises(HaltedRequestError):
        cp.pending_request()


def test_pending_request_still_available_before_halt_and_after_committed_outcome() -> None:
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="aborted"))
    assert cp.pending_request().messages == (SYSTEM, USER)


def test_halted_checkpoint_cannot_rebuild_then_dispatch() -> None:
    """Retry/failover path: rebuild (pending_request) and gate both refuse."""
    cp = RequestCheckpoint(base_messages=(SYSTEM, USER))
    cp.record_attempt(AttemptRecord("c1", "m1", outcome="outcome_unknown"))
    with pytest.raises(HaltedRequestError):
        cp.pending_request()
    with pytest.raises(HaltedRequestError):
        cp.authorize_automatic_attempt()


def test_message_role_is_validated_at_runtime() -> None:
    with pytest.raises(CheckpointError):
        Message(role="bogus", content="x")  # type: ignore[arg-type]


def test_message_content_must_be_text() -> None:
    with pytest.raises(CheckpointError):
        Message(role="user", content=123)  # type: ignore[arg-type]


# --- S1 independent review: provider quarantine integration (S2 contract) ----


def _write_config(path: Path, items: list[ConnectionConfig]) -> Path:
    import json

    payload = {"providers": {"items": [c.model_dump(mode="json") for c in items]}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_retains_resolutions_for_downstream_consumers(tmp_path: Path) -> None:
    from pc_agent.config.settings import AppConfig

    path = _write_config(
        tmp_path / "config.json",
        [_conn(id="mystery", kind="unknown-x"), _conn(id="groq-ok")],
    )
    cfg = AppConfig.load(path)
    reasons = {r.connection.id: r.reason for r in cfg.provider_resolutions}
    assert reasons == {"mystery": "adapter_unknown", "groq-ok": None}


def test_resolved_providers_is_the_s2_contract_and_excludes_quarantine(tmp_path: Path) -> None:
    from pc_agent.config.settings import AppConfig

    path = _write_config(
        tmp_path / "config.json",
        [
            _conn(id="mystery", kind="unknown-x"),
            _conn(id="odd-cap", models=[{"model_id": "m", "capabilities": ["hologram"]}]),
            _conn(id="groq-ok"),
        ],
    )
    cfg = AppConfig.load(path)
    assert [c.id for c in cfg.resolved_providers] == ["groq-ok"]


def test_items_keep_quarantined_entries_so_save_does_not_drop_them(tmp_path: Path) -> None:
    """Quarantine is an eligibility decision, not a deletion from the user's file."""
    from pc_agent.config.settings import AppConfig

    path = _write_config(tmp_path / "config.json", [_conn(id="mystery", kind="unknown-x")])
    cfg = AppConfig.load(path)
    assert [c.id for c in cfg.providers.items] == ["mystery"]
    assert cfg.resolved_providers == ()


def test_direct_construction_is_validated_lazily_and_excludes_quarantine() -> None:
    """An AppConfig not produced by load() must not expose providers unvalidated."""
    from pc_agent.config.settings import AppConfig
    from pc_agent.providers.config import ProvidersConfig

    cfg = AppConfig(
        providers=ProvidersConfig.model_validate(
            {
                "items": [
                    _conn(id="mystery", kind="unknown-x").model_dump(mode="json"),
                    _conn(id="groq-ok").model_dump(mode="json"),
                ]
            }
        )
    )
    assert [c.id for c in cfg.resolved_providers] == ["groq-ok"]


def test_direct_construction_known_kind_violation_fails_closed() -> None:
    from pc_agent.config.settings import AppConfig
    from pc_agent.providers.config import ProvidersConfig

    cfg = AppConfig(
        providers=ProvidersConfig.model_validate(
            {"items": [_conn(id="bad", kind="openai-compat").model_dump(mode="json")]}
        )
    )
    with pytest.raises(ConfigError):
        _ = cfg.resolved_providers


def test_load_known_kind_violation_fails_closed(tmp_path: Path) -> None:
    from pc_agent.config.settings import AppConfig

    path = _write_config(tmp_path / "config.json", [_conn(id="bad", kind="openai-compat")])
    with pytest.raises(ConfigError):
        AppConfig.load(path)


def test_unknown_capability_string_stays_quarantined_through_load(tmp_path: Path) -> None:
    from pc_agent.config.settings import AppConfig

    path = _write_config(
        tmp_path / "config.json",
        [_conn(id="odd-cap", models=[{"model_id": "m", "capabilities": ["hologram"]}])],
    )
    cfg = AppConfig.load(path)
    assert cfg.provider_resolutions[0].reason == "capability_unknown"
    assert cfg.resolved_providers == ()


# --- S1 independent review: capability evidence lifecycle -------------------

_KEY = ("groq-ok", "m1")


def _ev(status: str, at: datetime, cap: Capability = Capability.TOOLS) -> CapabilityEvidence:
    return CapabilityEvidence(capability=cap, status=status, source="observed", at=at)  # type: ignore[arg-type]


def test_naive_evidence_timestamp_is_refused_not_guessed() -> None:
    with pytest.raises(ValueError):
        _ev("refuted", datetime(2026, 12, 19, 12, 0))


def test_naive_now_is_refused_not_guessed() -> None:
    with pytest.raises(ValueError):
        evidence_expired(_ev("refuted", _NOW), now=datetime(2026, 12, 19, 12, 0))


def test_refutation_ttl_boundary_is_inclusive_at_exact_expiry() -> None:
    at = _NOW - REFUTATION_TTL
    assert evidence_expired(_ev("refuted", at), now=_NOW) is True


def test_refutation_one_microsecond_before_expiry_is_still_active() -> None:
    at = _NOW - REFUTATION_TTL + timedelta(microseconds=1)
    assert evidence_expired(_ev("refuted", at), now=_NOW) is False


def test_refutation_with_future_timestamp_stays_active() -> None:
    """Clock skew: a refutation stamped ahead of local time is not expired."""
    assert evidence_expired(_ev("refuted", _NOW + timedelta(hours=1)), now=_NOW) is False


def test_supported_evidence_never_expires() -> None:
    old = _NOW - REFUTATION_TTL - timedelta(days=365)
    assert evidence_expired(_ev("supported", old), now=_NOW) is False


def test_expired_refutation_restores_capability_in_effective_set() -> None:
    reg = CapabilityRegistry()
    reg.set_declared(_KEY, {Capability.TOOLS})
    reg.add_evidence(_KEY, _ev("refuted", _NOW - REFUTATION_TTL))
    assert Capability.TOOLS in reg.effective(_KEY, now=_NOW)


def test_unexpired_refutation_excludes_even_with_later_supported_observation() -> None:
    """A passive supported declaration does not restore (S0-02 §5 needs a re-probe)."""
    reg, key, now = _registry_with_refutation()
    reg.add_evidence(
        key,
        CapabilityEvidence(
            capability=Capability.TOOLS,
            status="supported",
            source="declared",
            at=now + timedelta(minutes=1),
        ),
    )
    assert Capability.TOOLS not in reg.effective(key, now=now + timedelta(minutes=2))


def test_successful_reprobe_restores_refuted_capability() -> None:
    reg, key, now = _registry_with_refutation()
    reg.record_success(key, Capability.TOOLS, now=now + timedelta(minutes=5))
    assert Capability.TOOLS in reg.effective(key, now=now + timedelta(minutes=6))


def test_success_at_same_instant_as_refutation_does_not_restore() -> None:
    reg, key, now = _registry_with_refutation()
    reg.record_success(key, Capability.TOOLS, now=now)
    assert Capability.TOOLS not in reg.effective(key, now=now + timedelta(minutes=1))


def test_success_before_refutation_does_not_restore() -> None:
    reg, key, now = _registry_with_refutation()
    reg.record_success(key, Capability.TOOLS, now=now - timedelta(minutes=5))
    assert Capability.TOOLS not in reg.effective(key, now=now + timedelta(minutes=1))


def test_success_clears_suspect_marker() -> None:
    reg, key, now = _registry_with_refutation()
    reg.mark_suspect(key, Capability.TOOLS, now=now)
    assert Capability.TOOLS not in reg.effective(key, now=now + timedelta(seconds=1))
    reg.record_success(key, Capability.TOOLS, now=now + timedelta(minutes=1))
    assert Capability.TOOLS in reg.effective(key, now=now + timedelta(minutes=2))


def test_refutation_expires_after_ttl_and_restores() -> None:
    reg, key, now = _registry_with_refutation()
    later = now + REFUTATION_TTL
    assert Capability.TOOLS in reg.effective(key, now=later)


def test_refuted_wins_over_declared_and_discovered() -> None:
    reg = CapabilityRegistry()
    reg.set_declared(_KEY, {Capability.TOOLS})
    reg.add_discovered(_KEY, {Capability.TOOLS})
    reg.add_evidence(_KEY, _ev("refuted", _NOW))
    assert Capability.TOOLS not in reg.effective(_KEY, now=_NOW)


def test_clearing_suspect_does_not_restore_a_refuted_capability() -> None:
    reg = CapabilityRegistry()
    reg.set_declared(_KEY, {Capability.TOOLS})
    reg.add_evidence(_KEY, _ev("refuted", _NOW))
    reg.mark_suspect(_KEY, Capability.TOOLS, now=_NOW)
    reg.clear_suspect(_KEY, Capability.TOOLS)
    assert Capability.TOOLS not in reg.effective(_KEY, now=_NOW)


def test_suspect_excludes_without_any_persisted_evidence() -> None:
    reg = CapabilityRegistry()
    reg.set_declared(_KEY, {Capability.TOOLS})
    reg.mark_suspect(_KEY, Capability.TOOLS, now=_NOW)
    assert Capability.TOOLS not in reg.effective(_KEY, now=_NOW)
    assert reg.evidence_for(_KEY) == []


def test_in_memory_state_is_not_restored_by_a_new_registry() -> None:
    """Restart persistence is NOT implemented in S1. A fresh registry starts with
    no evidence and no suspects, so nothing is carried across a restart."""
    reg = CapabilityRegistry()
    reg.add_evidence(_KEY, _ev("refuted", _NOW))
    reg.mark_suspect(_KEY, Capability.VISION, now=_NOW)
    fresh = CapabilityRegistry()
    assert fresh.evidence_for(_KEY) == []
    assert fresh.suspects_for(_KEY) == {}


def test_registry_exposes_no_persistence_api_in_s1() -> None:
    """Documents the deferred scope: no save/load on the registry in S1."""
    for name in ("save", "load", "to_json", "from_json", "dump", "restore"):
        assert not hasattr(CapabilityRegistry, name)


# --- S1 independent review: realistic secret-leak shapes (redaction) --------


@pytest.mark.parametrize(
    "text",
    [
        "{'api_key': 'abc123SECRET'}",
        "payload={'token': 'tok_SECRETVAL'}",
        '{"api_key": "abc123SECRET"}',
        '{"password": "hunter2SECRET"}',
        "GET https://x.test/v1?key=SECRETQ&model=m",
        "GET https://x.test/v1?access_token=SECRETQ&x=1",
        "url https://x.test/?token=SECRETQ#frag",
        "SECRET_KEY=SECRETENV",
        "x-api-key: SECRETHDR",
        "password: hunter2SECRET",
        "upstream said Bearer SECRETTOKEN123",
        "key sk-proj-SECRETabc123",
        "gemini AIzaSECRETKEY123456",
        "Authorization: Basic dXNlcjpTRUNSRVQ=",
    ],
)
def test_realistic_secret_shapes_are_redacted(text: str) -> None:
    out = sanitize_text(text)
    assert "SECRET" not in out and "hunter2" not in out and "abc123" not in out
    assert REDACTED in out


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens=512 input_tokens=40 output_tokens=12",
        "model=llama-3 status=429 retry_after=2",
    ],
)
def test_usage_counters_and_benign_fields_are_not_over_redacted(text: str) -> None:
    """Phase 4 billing diagnostics need token counters; they must stay visible."""
    assert sanitize_text(text) == text


def test_structlog_chain_redacts_chained_exception_and_dict_repr_end_to_end() -> None:
    """Through the real processor order: redaction, then format_exc_info."""
    try:
        try:
            raise ConnectionError("upstream rejected {'api_key': 'abc123SECRET'}")
        except ConnectionError as cause:
            raise RuntimeError("wrapper failed: sk-live-SECRETCHAIN") from cause
    except RuntimeError:
        event: dict[str, Any] = {"event": "call_failed", "exc_info": True}
        event = redaction_processor(None, "error", event)
        event = structlog.processors.format_exc_info(None, "error", event)
    rendered = repr(event)
    assert "SECRETCHAIN" not in rendered
    assert "abc123SECRET" not in rendered
    assert REDACTED in rendered


def test_redaction_does_not_mutate_application_owned_nested_data() -> None:
    payload = {"request": {"headers": {"Authorization": "Bearer SECRETHDR"}, "tags": ["x"]}}
    event: dict[str, Any] = {"event": "x", "payload": payload}
    out = redaction_processor(None, "info", event)
    assert "SECRETHDR" in repr(payload)  # the caller's object is untouched
    assert "SECRETHDR" not in repr(out)  # the emitted copy is scrubbed
