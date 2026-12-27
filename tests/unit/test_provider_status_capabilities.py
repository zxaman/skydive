"""S1 — billing status vocabulary (S0-04 §6) and capability records (S0-02)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from pc_agent.providers.capabilities import (
    REFUTATION_TTL,
    Capability,
    CapabilityEvidence,
    CapabilityRegistry,
    SuspectState,
    parse_capabilities,
    preflight_filter,
)
from pc_agent.providers.status import BLOCKED_UNDER_FREE_ONLY, BillingStatus

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
KEY_A: tuple[str, str] = ("groq-personal", "llama")
KEY_V: tuple[str, str] = ("groq-personal", "video-model")


# --- Billing status vocabulary (S0-04 §6) ------------------------------------


def test_status_strings_match_spec_exactly() -> None:
    assert {s.value for s in BillingStatus} == {
        "free_verified",
        "model_free_only",
        "free_unverified",
        "billing_unverified",
        "free_unreportable",
        "paid_detected",
        "consent_paid",
    }


def test_only_free_verified_is_fully_eligible() -> None:
    eligible = set(BillingStatus) - BLOCKED_UNDER_FREE_ONLY
    assert eligible == {BillingStatus.FREE_VERIFIED, BillingStatus.CONSENT_PAID}


def test_every_blocking_status_is_in_blocked_set() -> None:
    for status in (
        BillingStatus.MODEL_FREE_ONLY,
        BillingStatus.FREE_UNVERIFIED,
        BillingStatus.BILLING_UNVERIFIED,
        BillingStatus.FREE_UNREPORTABLE,
        BillingStatus.PAID_DETECTED,
    ):
        assert status in BLOCKED_UNDER_FREE_ONLY


# --- Capability enum and forward-compat parsing (S0-02 §2) -------------------


def test_capability_enum_matches_spec() -> None:
    assert {c.value for c in Capability} == {
        "text",
        "vision",
        "tools",
        "speech_in",
        "speech_out",
        "image_gen",
        "video_gen",
    }


def test_unknown_capability_strings_are_reported_not_raised() -> None:
    known, unknown = parse_capabilities(["text", "hologram", "tools"])
    assert known == frozenset({Capability.TEXT, Capability.TOOLS})
    assert unknown == ["hologram"]


# --- Evidence model: persistent vs transient (S0-02 §3) ----------------------


def test_evidence_is_strict_and_round_trips_iso_timestamp() -> None:
    ev = CapabilityEvidence.model_validate_json(
        '{"capability": "text", "status": "supported", "source": "declared",'
        ' "at": "2026-12-19T00:00:00+00:00"}'
    )
    assert ev.at.year == 2026
    # Persistence is JSON: strict mode accepts enum/datetime from JSON input.
    assert CapabilityEvidence.model_validate_json(ev.model_dump_json()) == ev


def test_evidence_rejects_suspect_status() -> None:
    """Suspect is transient — it can never be a persisted evidence status."""
    with pytest.raises(ValidationError):
        CapabilityEvidence.model_validate(
            {"capability": "vision", "status": "suspect", "source": "observed", "at": NOW}
        )


def test_suspect_state_is_not_evidence() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT})
    registry.mark_suspect(KEY_A, Capability.TEXT, now=NOW)
    assert isinstance(registry.suspects_for(KEY_A)[Capability.TEXT], SuspectState)
    assert registry.evidence_for(KEY_A) == []  # suspect never leaks into evidence


def test_suspect_excludes_from_effective_set_and_clears() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT, Capability.TOOLS})
    registry.mark_suspect(KEY_A, Capability.TOOLS, now=NOW)
    assert registry.effective(KEY_A, now=NOW) == {Capability.TEXT}
    registry.clear_suspect(KEY_A, Capability.TOOLS)
    assert registry.effective(KEY_A, now=NOW) == {Capability.TEXT, Capability.TOOLS}


def test_effective_set_union_minus_refuted_minus_suspect() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT})
    registry.add_discovered(KEY_A, {Capability.VISION})
    registry.add_evidence(
        KEY_A,
        CapabilityEvidence(
            capability=Capability.VISION,
            status="refuted",
            source="observed",
            at=NOW,
        ),
    )
    assert registry.effective(KEY_A, now=NOW) == {Capability.TEXT}


def test_refutation_expires_after_ttl() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.VISION})
    registry.add_evidence(
        KEY_A,
        CapabilityEvidence(
            capability=Capability.VISION,
            status="refuted",
            source="observed",
            at=NOW - REFUTATION_TTL - timedelta(seconds=1),
        ),
    )
    # Past TTL → restored (re-probe bound), not sticky forever.
    assert registry.effective(KEY_A, now=NOW) == {Capability.VISION}


def test_refutation_within_ttl_still_excludes() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.VISION})
    registry.add_evidence(
        KEY_A,
        CapabilityEvidence(
            capability=Capability.VISION,
            status="refuted",
            source="observed",
            at=NOW - timedelta(days=1),
        ),
    )
    assert registry.effective(KEY_A, now=NOW) == set()


def test_capabilities_are_per_model_never_inherited_from_kind() -> None:
    """S0-02 §1: two models on one connection differ; no kind-level inheritance."""
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT, Capability.TOOLS})
    registry.set_declared(KEY_V, {Capability.VIDEO_GEN})
    assert registry.effective(KEY_V, now=NOW) == {Capability.VIDEO_GEN}
    assert Capability.TEXT not in registry.effective(KEY_V, now=NOW)


def test_wrong_modality_never_selected_for_text() -> None:
    """S0-02 §8: video-only model + TEXT-required request → never selected."""
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT})
    registry.set_declared(KEY_V, {Capability.VIDEO_GEN})
    survivors = preflight_filter([KEY_A, KEY_V], [Capability.TEXT], registry, now=NOW)
    assert survivors == [KEY_A]


def test_preflight_all_missing_returns_empty_not_downgrade() -> None:
    """S0-02 §6: no candidate → empty (caller raises NoCandidateError)."""
    registry = CapabilityRegistry()
    registry.set_declared(KEY_V, {Capability.VIDEO_GEN})
    assert preflight_filter([KEY_V], [Capability.TEXT], registry, now=NOW) == []


def test_inverted_index_maps_capability_to_model_keys() -> None:
    registry = CapabilityRegistry()
    registry.set_declared(KEY_A, {Capability.TEXT})
    registry.set_declared(KEY_V, {Capability.VIDEO_GEN})
    index = registry.inverted_index(now=NOW)
    assert index[Capability.TEXT] == {KEY_A}
    assert index[Capability.VIDEO_GEN] == {KEY_V}


def test_mark_suspect_increments_hits_without_duplicating() -> None:
    registry = CapabilityRegistry()
    first = registry.mark_suspect(KEY_A, Capability.TOOLS, now=NOW)
    second = registry.mark_suspect(KEY_A, Capability.TOOLS, now=NOW)
    assert first is second
    assert second.hits == 2
