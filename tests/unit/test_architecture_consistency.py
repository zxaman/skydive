"""Architecture consistency checks between ADR-008, the S0 set, and code (offline).

These tests guard against documents and code drifting apart. They do not decide
open questions: where a question is still open (Amendment A1), the test checks that
the open item is recorded, not what the answer is.
"""

from __future__ import annotations

import re
from pathlib import Path

from pc_agent.providers.catalog import CATALOG
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError

ROOT = Path(__file__).resolve().parents[2]
ADR_008 = ROOT / "docs" / "adr" / "ADR-008-cloud-first-multi-provider-llm-architecture.md"
S0_DIR = ROOT / "docs" / "phase3"
S0_09 = S0_DIR / "S0-09-sprint-plan.md"
S0_03 = S0_DIR / "S0-03-selection-and-fallback.md"
AMENDMENT = S0_DIR / "AMENDMENT-A1-multi-provider-failover.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(path: Path) -> str:
    return " ".join(_read(path).split())


def _d4_text() -> str:
    text = _read(ADR_008)
    match = re.search(r"\*\*D4 —.*?(?=\*\*D5 —)", text, re.S)
    assert match, "ADR-008 D4 heading not found"
    return match.group(0)


def test_adr_008_status_is_still_accepted() -> None:
    # C1: the amendment must not change the ADR status.
    assert "- **Status:** Accepted" in _read(ADR_008)


def test_adr_008_decisions_d1_to_d10_are_all_present() -> None:
    # C1: the amendment adds a pointer only; decision headings must remain.
    text = _read(ADR_008)
    for n in range(1, 11):
        assert re.search(rf"\*\*D{n} —", text), f"D{n} heading missing from ADR-008"


def test_no_s0_document_still_claims_draft() -> None:
    # C2: the README and the B2 record say the S0 set is approved.
    offenders = [
        p.name for p in sorted(S0_DIR.glob("S0-*.md")) if "Draft — awaiting approval" in _read(p)
    ]
    assert offenders == [], offenders


def test_sprint_plan_row_s0_matches_adr_status() -> None:
    # C6: S0-09 must not describe ADR-008 as Proposed.
    row = next(line for line in _read(S0_09).splitlines() if line.startswith("| **S0**"))
    assert "ADR-008 (`Accepted`" in row, row
    assert "`Proposed`" not in row, row


def test_implemented_adapters_are_named_in_adr_d4() -> None:
    # C4: a provider is supported only if it has an adapter and is a planned provider.
    d4 = _d4_text().lower()
    for spec in CATALOG:
        if spec.adapter_available:
            assert spec.kind in d4, f"{spec.kind} has an adapter but is not in ADR-008 D4"


def test_every_catalogue_kind_is_in_d4_or_an_open_item() -> None:
    # C7: the provider set is an open owner decision (A1-01). Each catalogue
    # entry must either appear in D4 or be recorded in the amendment.
    d4 = _d4_text().lower()
    amendment = _read(AMENDMENT).lower()
    for spec in CATALOG:
        assert spec.kind in d4 or spec.kind in amendment, spec.kind


def test_amendment_records_open_provider_set_question() -> None:
    # A1-01 must stay visible until the owner decides.
    assert "A1-01" in _read(AMENDMENT)
    assert "NEEDS OWNER APPROVAL" in _read(AMENDMENT)


def test_timeout_error_exposes_outcome_unknown() -> None:
    # C5: the halt rule (S0-03 §5, S0-07 §3) needs a code anchor.
    assert ProviderTimeoutError(outcome_unknown=True).outcome_unknown is True
    assert ProviderTimeoutError(outcome_unknown=False).outcome_unknown is False


def test_halt_rule_text_is_present_in_adr_and_failover_spec() -> None:
    # outcome_unknown halts the whole logical request: no cross-provider failover.
    # The ADR wraps this phrase across lines, so compare normalised whitespace.
    phrase = "no automatic cross-provider failover"
    assert phrase in _flat(ADR_008)
    assert phrase in _flat(S0_03)


def test_user_cancellation_is_only_a_proposal_until_approved() -> None:
    # A1-10: the row must be marked as proposed, not silently added to the table.
    text = _read(S0_03)
    assert "UserCancelled" in text
    line = next(line for line in text.splitlines() if "UserCancelled" in line)
    assert "Proposed" in line, line
    table_rows = [
        line for line in text.splitlines() if line.startswith("|") and "UserCancelled" in line
    ]
    assert table_rows == [], "UserCancelled must not be a table row until approved"
