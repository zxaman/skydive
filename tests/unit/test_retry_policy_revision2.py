"""Retry policy, revision 2 (2026-12-30, proposed; OD-23 / Q-R1).

Documentation checks run now. The classifier checks are strict expected failures: they document
the gap between the approved-pending policy and the S2 Slice 1 code on this branch. When S2 is
corrected they start to pass, pytest reports XPASS(strict) and the marker must then be removed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pc_agent.providers.classifier import FailurePolicy, classify_http_status, policy_for

ROOT = Path(__file__).resolve().parents[2]
RETRY = ROOT / "docs" / "phase3" / "RETRY-SAFETY-PROPOSAL-OD-23.md"
CHECKLIST = ROOT / "docs" / "phase3" / "OWNER-APPROVAL-CHECKLIST.md"
BRIEF = ROOT / "docs" / "phase3" / "S1.1-IMPLEMENTATION-BRIEF.md"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_retry_revision2_halts_on_server_error_and_withdraws_the_5xx_retry() -> None:
    text = _flat(RETRY)
    assert "| `ServerError` (500, 502, 503, 504, 529) | **C** | **No. Halt** | 0 |" in text
    assert "Changed from revision 1" in text
    assert "`ServerError` (5xx, 529). Category C. Halted, not retried." in text
    assert "Revision 2 (2026-12-30) **withdraws the 5xx retry**" in text


def test_retry_revision2_states_three_delivery_categories_and_idempotency_status() -> None:
    text = _flat(RETRY)
    assert "**A. Safe pre-send retry**" in text
    assert "**B. Provider-confirmed idempotent retry**" in text
    assert "**C. Uncertain post-send**" in text
    assert "**None verified for Phase 3 chat endpoints**" in text
    assert "No Phase 3 adapter sends an `Idempotency-Key` header" in text


def test_retry_revision2_records_primary_source_evidence_without_overclaiming() -> None:
    text = _flat(RETRY)
    assert "contains **no `Idempotency-Key`**" in text
    assert "does **not** deduplicate or prevent charges" in text
    assert "Third-party gateways advertise idempotency keys" in text
    assert "**Not verified.** No category B path" in text


def test_retry_proposal_has_no_5xx_retry_test_left() -> None:
    text = _flat(RETRY)
    assert "RT-4 | **503 once**" in text
    assert "503 three times" not in text


def test_checklist_covers_every_od_and_open_question() -> None:
    text = CHECKLIST.read_text(encoding="utf-8")
    for n in range(1, 24):
        assert f"**OD-{n:02d}**" in text, f"OD-{n:02d} missing from the checklist"
    for qid in ("Q-R1", "Q-R1b", "Q-R2", "Q-R3", "Q-R4", "Q-R5", "Q-V1", "Q-V2", "Q-V3"):
        assert f"**{qid}**" in text, f"{qid} missing from the checklist"
    for cid in ("C-1", "C-2", "C-3", "C-4"):
        assert f"**{cid}**" in text, f"{cid} missing from the checklist"


def test_checklist_is_unapproved_and_has_blank_sign_off() -> None:
    text = _flat(CHECKLIST)
    assert "nothing on this page is approved" in text.lower()
    assert "Owner name and date: ______" in text
    assert "☐ Approve" in text


def test_s1_1_brief_flags_the_s0_gate_as_not_met() -> None:
    text = _flat(BRIEF)
    assert '**Not met.** S0 headers are "Draft"' in text
    assert "S1.1 does not start." in text
    assert "`providers/migration.py`" in text
    assert "`billing_consent` is **not** added in S1.1" in text


def test_s1_1_brief_does_not_touch_unrelated_role_enums() -> None:
    text = _flat(BRIEF)
    assert "`role` in `src/pc_agent/providers/checkpoint.py`" in text
    assert "`src/pc_agent/ui/application.py`" in text


@pytest.mark.xfail(
    strict=True,
    reason="S2 Slice 1 still retries 5xx and fails over (revision 1). Fix in S2 after Q-R1.",
)
def test_server_error_policy_halts_without_retry_or_failover() -> None:
    failure = classify_http_status(503)
    assert failure is not None
    policy = policy_for(failure.error)
    assert policy == FailurePolicy(
        retry_same=False, failover=False, refutes_capability=False, halts_logical_request=True
    )


def test_rate_limit_policy_is_unchanged_until_q_r1b_is_decided() -> None:
    # Pinned on purpose: a 429 keeps its bounded retry under revision 2 (category E).
    failure = classify_http_status(429)
    assert failure is not None
    assert policy_for(failure.error).retry_same is True
