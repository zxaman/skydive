"""Architecture consistency checks between ADR-008, the S0 set, Amendment A1 and code (offline).

These tests stop documents and code drifting apart. They check the approved state
recorded in Amendment A1 (owner-reviewed 2026-12-30). They do not decide open items:
items still awaiting confirmation are checked for being recorded, not for their answer.
"""

from __future__ import annotations

import re
from pathlib import Path

from pc_agent.providers.catalog import CATALOG
from pc_agent.providers.errors import TimeoutError as ProviderTimeoutError

ROOT = Path(__file__).resolve().parents[2]
ADR_008 = ROOT / "docs" / "adr" / "ADR-008-cloud-first-multi-provider-llm-architecture.md"
S0_DIR = ROOT / "docs" / "phase3"
S0_01 = S0_DIR / "S0-01-configuration-models.md"
S0_03 = S0_DIR / "S0-03-selection-and-fallback.md"
S0_09 = S0_DIR / "S0-09-sprint-plan.md"
AMENDMENT = S0_DIR / "AMENDMENT-A1-multi-provider-failover.md"
PROJECT_STATUS = ROOT / "PROJECT_STATUS.md"
OPENAI_ADAPTER = ROOT / "src" / "pc_agent" / "providers" / "openai_adapter.py"
PYPROJECT = ROOT / "pyproject.toml"

#: Provider kinds excluded from Phase 3 by owner decision A1-01. These must not
#: appear in the catalogue at all (removed in S1.1 WI-5).
OUT_OF_SCOPE_KINDS = {"anthropic"}

VALID_REGISTER_STATUSES = ("APPROVED", "PROVISIONAL", "CLARIFIED", "APPLIED", "PENDING", "REVERTED")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(path: Path) -> str:
    """Whitespace-normalised text, for phrases that a Markdown line wrap may split."""
    return " ".join(_read(path).split())


def _d4_text() -> str:
    text = _read(ADR_008)
    match = re.search(r"\*\*D4 —.*?(?=\*\*D5 —)", text, re.S)
    assert match, "ADR-008 D4 heading not found"
    return match.group(0)


def _register_rows() -> list[list[str]]:
    rows = []
    for line in _read(AMENDMENT).splitlines():
        if re.match(r"^\| A1-\d\d[a-z]? \|", line):
            # GFM tables allow an escaped pipe inside a code span;
            # split only on unescaped pipes.
            cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
            rows.append([cell.strip().replace("\\|", "|") for cell in cells])
    return rows


# --- ADR-008 and its decisions --------------------------------------------------


def test_adr_008_status_is_still_accepted() -> None:
    text = _read(ADR_008)
    assert "- **Status:** Two separate items." in text
    assert "D1\u2013D10 (the accepted architecture):** Accepted" in text


def test_adr_008_decisions_d1_to_d10_are_all_present() -> None:
    text = _read(ADR_008)
    for n in range(1, 11):
        assert re.search(rf"\*\*D{n} —", text), f"D{n} heading missing from ADR-008"


def test_adr_008_points_to_amendment_a1_without_changing_decisions() -> None:
    text = _flat(ADR_008)
    assert "owner-reviewed on 2026-12-30" in text
    assert "docs/phase3/AMENDMENT-A1-multi-provider-failover.md" in text


# --- S0 documents ------------------------------------------------------------------


def test_no_s0_document_claims_approval() -> None:
    # S0 status is pending owner confirmation (A1-14). Every S0 header must read Draft,
    # and none may claim the unconfirmed "Approved (decision B2" wording.
    s0_files = sorted(S0_DIR.glob("S0-*.md"))
    assert len(s0_files) == 10, [p.name for p in s0_files]
    missing = [p.name for p in s0_files if "Draft — awaiting approval" not in _read(p)]
    claimed = [p.name for p in s0_files if "Approved (decision B2" in _read(p)]
    assert missing == [], missing
    assert claimed == [], claimed


def test_sprint_plan_row_s0_matches_adr_status() -> None:
    row = next(line for line in _read(S0_09).splitlines() if line.startswith("| **S0**"))
    assert "ADR-008 (`Accepted`" in row, row
    assert "`Proposed`" not in row, row


def test_sprint_plan_keeps_failover_engine_in_s5() -> None:
    # A1-09: the engine is S5. The S5 row must name it.
    row = next(line for line in _read(S0_09).splitlines() if line.startswith("| **S5**"))
    assert "Failover engine" in row, row


def test_user_cancellation_is_an_approved_failure_row() -> None:
    # C3 / A1-10: UserCancelled is a table row now that the owner approved it.
    rows = [
        line
        for line in _read(S0_03).splitlines()
        if line.startswith("|") and "UserCancelled" in line
    ]
    assert len(rows) == 1, rows
    assert "abort immediately" in rows[0]
    assert "Proposed" not in _read(S0_03)


def test_context_overflow_rule_matches_between_s0_03_and_s0_08() -> None:
    # A1-17: both documents say "advance only to a larger known window".
    assert "larger known context window" in _flat(S0_03)
    assert "larger known context window" in _flat(
        ROOT / "docs" / "phase3" / "S0-08-api-normalization.md"
    )


def test_auth_failure_stays_blocked_until_replaced_or_revalidated() -> None:
    # A1-11b: an AuthError circuit is not timer-based.
    text = _flat(S0_03)
    assert "until the credential is replaced or explicitly revalidated" in text


def test_s0_01_failover_defaults_to_disabled_and_has_no_role_field() -> None:
    # C10 / A1-05, A1-07: the approved schema in the S0-01 block.
    text = _read(S0_01)
    match = re.search(r"class FailoverConfig\(BaseModel\):\n(    .*\n)+", text)
    assert match, "FailoverConfig block not found in S0-01"
    assert "enabled: bool = False" in match.group(0)
    assert "role" not in text.split("class ConnectionConfig")[1].split("class SelectionConfig")[0]


def test_s0_01_connection_priority_is_the_only_ordering_field() -> None:
    text = _read(S0_01)
    assert "priority: int = 100" in text
    assert "routing_models" in text


def test_failover_setting_is_described_as_stored_only_until_s5() -> None:
    assert "until then the setting is stored only" in _flat(S0_03)


# --- Provider set and catalogue ----------------------------------------------------


def test_implemented_adapters_are_named_in_adr_d4() -> None:
    # C4: an adapter may exist only for a planned provider.
    d4 = _d4_text().lower()
    for spec in CATALOG:
        if spec.adapter_available:
            assert spec.kind in d4, f"{spec.kind} has an adapter but is not in ADR-008 D4"


def test_catalogue_kinds_are_in_d4_or_explicitly_out_of_scope() -> None:
    # C7 / A1-01: out-of-scope kinds must not appear in the catalogue. Any other
    # catalogue kind must be named in ADR-008 D4 (or it has no adapter at all).
    d4 = _d4_text().lower()
    catalogued = {spec.kind for spec in CATALOG}
    assert not (catalogued & OUT_OF_SCOPE_KINDS), (
        f"out-of-scope kinds must not be catalogued: {sorted(catalogued & OUT_OF_SCOPE_KINDS)}"
    )
    for spec in CATALOG:
        if spec.kind not in d4:
            assert spec.adapter_available is False, (
                f"{spec.kind} is not in D4 and must not have an adapter"
            )


def test_anthropic_is_recorded_as_out_of_scope_in_the_amendment() -> None:
    text = _flat(AMENDMENT)
    assert "| Anthropic | **No — excluded from Phase 3 (A1-01)**" in text
    assert "A1-01" in text


def test_only_openai_is_marked_as_having_an_adapter_in_the_amendment() -> None:
    # Owner rule: never report a provider as supported merely because it is catalogued.
    text = _read(AMENDMENT)
    status_rows = [
        line
        for line in text.splitlines()
        if line.startswith("| Google Gemini")
        or line.startswith("| Groq")
        or line.startswith("| OpenRouter")
    ]
    assert status_rows, "provider status rows missing"
    for row in status_rows:
        assert "No (S" in row or "No |" in row, row


def test_timeout_error_exposes_outcome_unknown() -> None:
    assert ProviderTimeoutError(outcome_unknown=True).outcome_unknown is True
    assert ProviderTimeoutError(outcome_unknown=False).outcome_unknown is False


def test_halt_rule_text_is_present_in_adr_and_failover_spec() -> None:
    phrase = "no automatic cross-provider failover"
    assert phrase in _flat(ADR_008)
    assert phrase in _flat(S0_03)


# --- Amendment A1 register and status log -----------------------------------------


def test_register_rows_all_have_a_valid_status() -> None:
    # C9: every decision row carries one of the defined status words.
    rows = _register_rows()
    assert len(rows) >= 20, f"expected the full register, found {len(rows)} rows"
    for row in rows:
        status = row[3]
        assert any(word in status for word in VALID_REGISTER_STATUSES), row


def test_register_records_the_owner_approvals() -> None:
    by_id = {row[0]: row for row in _register_rows()}
    approved = (
        "A1-01", "A1-05", "A1-06", "A1-07", "A1-09", "A1-10", "A1-12", "A1-13",
        "A1-16", "A1-17", "A1-18", "A1-19", "A1-20",
    )  # fmt: skip
    for item in approved:
        assert "APPROVED" in by_id[item][3], item
    assert "PROVISIONAL" in by_id["A1-11"][3]


def test_final_decisions_are_recorded_not_pending() -> None:
    # C12: no decision row may still say "clarified" or "pending confirmation".
    for row in _register_rows():
        assert "CLARIFIED" not in row[3], row
    text = _flat(AMENDMENT)
    assert "pending confirmation" not in text
    assert "NEEDS OWNER APPROVAL" not in text


def test_openrouter_fallback_field_is_recorded_as_verified() -> None:
    # C13: A1-18 rests on an official-page fact; the amendment must record it.
    text = _flat(AMENDMENT)
    assert "provider.allow_fallbacks" in text
    assert "provider-selection" in text


def test_implementation_plan_exists_and_is_plan_only() -> None:
    # C14: the plan exists, covers all work items, and states nothing is implemented.
    plan = S0_DIR / "IMPLEMENTATION-PLAN-A1.md"
    text = _read(plan)
    assert "PLAN ONLY" in text
    assert "No implementation code has been written" in text
    for item in range(1, 12):
        assert f"### WI-{item} " in text, f"WI-{item} missing from the plan"
    for sub_step in ("S1.1", "S1.2"):
        assert sub_step in text


def test_provisional_circuit_values_are_not_marked_approved() -> None:
    row = {r[0]: r for r in _register_rows()}["A1-11"]
    assert "APPROVED" not in row[3]


def test_project_status_has_the_2026_12_30_amendment_entry() -> None:
    text = _read(PROJECT_STATUS)
    assert "- **2026-12-30** — Phase 3 **Amendment A1 finalised" in text
    assert "2026-12-19** — Phase 3 **architecture amendment A1" not in text
    assert "**Updated:** 2026-12-30" in text


# --- Provider Usage & Quota Monitor (PROPOSED, C15) -------------------------------

USAGE_MONITOR = S0_DIR / "USAGE-QUOTA-MONITOR.md"


def test_usage_monitor_is_proposed_and_states_the_data_states() -> None:
    # C15: the design is marked PROPOSED and keeps the three data states and the
    # no-combined-percentage rule. Thresholds are listed as the proposed defaults.
    text = _read(USAGE_MONITOR)
    assert "PROPOSED" in text
    assert "Not approved" in text or "not approved" in text
    for state in ("VERIFIED", "ESTIMATED", "UNAVAILABLE"):
        assert state in text, state
    assert "Never combine" in text or "never combine" in text.lower()
    for threshold in ("70", "80", "90", "100"):
        assert threshold in text, threshold


def test_usage_monitor_is_linked_from_the_plan_and_amendment() -> None:
    assert "USAGE-QUOTA-MONITOR.md" in _read(AMENDMENT)
    plan = S0_DIR / "IMPLEMENTATION-PLAN-A1.md"
    assert "USAGE-QUOTA-MONITOR.md" in _read(plan)
    assert "## 13. Usage & Quota Monitor work items (proposed)" in _read(plan)


# --- ADR-008 D7 proposal and owner approval package (A1-21, A1-14, A1-15) ----------

D7_PROPOSAL = ROOT / "docs" / "adr" / "ADR-008-D7-amendment-proposal.md"
OWNER_PACKAGE = S0_DIR / "OWNER-APPROVAL-PACKAGE.md"


def test_d7_proposal_is_marked_proposed_not_approved() -> None:
    text = _read(D7_PROPOSAL)
    assert "**Status: PROPOSED. NOT APPROVED.**" in text
    assert "Status: Approved" not in text
    assert "Ask for explicit user confirmation" not in text or "never" in text.lower()


def test_d7_proposal_keeps_outcome_unknown_halt_and_no_silent_switch() -> None:
    text = _read(D7_PROPOSAL)
    assert "`outcome_unknown` never triggers a retry, a switch or a failover" in text
    assert "There is no automatic acceptance" in text
    assert "The default action is **Stop**" in text


def test_adr_008_status_separates_d1_to_d10_from_the_d7_proposal() -> None:
    # Owner instruction (2026-12-30): do not infer approval from B2 when its scope is unverifiable.
    text = _read(ROOT / "docs" / "adr" / "ADR-008-cloud-first-multi-provider-llm-architecture.md")
    status_block = text.split("- **Date:**")[0]
    assert "D1\u2013D10 (the accepted architecture)" in status_block
    assert "not verifiable in this repository" in status_block
    assert "is an unverified record" in status_block
    assert "**not** used here as the basis for any approval" in status_block
    assert "**D6(b) and D7 amendment:** **PROPOSED, NOT APPROVED.**" in status_block
    assert "ADR-008-D7-amendment-proposal.md" in status_block
    # The unverified B2 record is named, but it is not presented as the approval basis.
    assert "B2" in status_block and "not** used here as the basis" in status_block


def test_a1_21_is_pending_and_section_6_3_is_under_review() -> None:
    row = {r[0]: r for r in _register_rows()}["A1-21"]
    assert "PENDING" in row[3], row
    assert "APPROVED" not in row[3], row
    text = _flat(AMENDMENT)
    assert "Under owner review (A1-21, not approved)" in text


def test_owner_package_lists_each_decision_and_approves_nothing() -> None:
    text = _read(OWNER_PACKAGE)
    assert "Nothing in this package is approved." in text
    for n in range(1, 24):
        assert f"**OD-{n:02d}**" in text, f"OD-{n:02d} missing"
    assert "No implementation code" in text


def test_plan_points_to_the_d7_proposal_and_keeps_plan_only_status() -> None:
    plan = _read(S0_DIR / "IMPLEMENTATION-PLAN-A1.md")
    assert "PLAN ONLY" in plan
    assert "ADR-008-D7-amendment-proposal.md" in plan


def test_plan_traceability_covers_every_product_requirement() -> None:
    # Owner instruction (2026-12-30): confirm the plan preserves each product requirement.
    plan = _read(S0_DIR / "IMPLEMENTATION-PLAN-A1.md")
    assert "## 0. Product requirement traceability" in plan
    for n in range(1, 21):
        assert f"| R{n} |" in plan, f"R{n} missing from the plan traceability table"
    for phrase in ("Push-to-Talk", "multilingual", "Written AI responses only", "outcome_unknown"):
        assert phrase.lower() in plan.lower(), phrase


def test_owner_package_has_complete_decision_table() -> None:
    text = _read(OWNER_PACKAGE)
    rows = [line for line in text.splitlines() if line.startswith("| **OD-")]
    assert len(rows) == 23, len(rows)
    for line in rows:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == 7, (len(cells), line[:80])
        assert all(cells[1:]), line[:80]
    assert "**Q-A**" in text


# --- D6(b), voice and roadmap proposals (2026-12-30; all PROPOSED) -----------------

VOICE_PROPOSAL = ROOT / "docs" / "roadmap" / "VOICE-PUSH-TO-TALK-PROPOSAL.md"
README = ROOT / "README.md"


def test_voice_proposal_is_proposed_and_excludes_tts_and_continuous_listening() -> None:
    text = _flat(VOICE_PROPOSAL)
    assert "**Status: PROPOSED. NOT APPROVED.**" in text
    assert "**No TTS**" in text
    assert "**No continuous microphone listening.**" in text
    assert "**No automatic reopening**" in text
    assert "Capture stops before any AI processing" in text


def test_voice_proposal_places_push_to_talk_in_m5b_between_m5_and_m6() -> None:
    text = _flat(VOICE_PROPOSAL)
    assert "M5b — Voice input (Push-to-Talk)" in text
    assert "between **M5**" in text and "**M6**" in text


def test_readme_shows_voice_as_a_proposal_and_drops_tts_from_the_phase_tree() -> None:
    text = _flat(README)
    assert "voice/             # STT/VAD/TTS (Phase 8)" not in text
    assert "**Proposed, not approved:** a voice input milestone, **M5b" in text


def test_project_status_marks_m5b_as_not_approved() -> None:
    text = _read(PROJECT_STATUS)
    assert "Proposed M5b" in text
    assert "Proposed — not approved (OD-19 to OD-21)" in text


def test_selected_model_stays_active_rule_is_in_the_d6b_proposal() -> None:
    text = _flat(D7_PROPOSAL)
    assert "The user-selected connection and model remain active" in text
    assert "Mode (b) never changes the active model, connection or provider" in text
    assert "The request does not continue on a candidate until the user confirms" in text


def test_amendment_failover_rows_are_proposals_not_automatic_advances() -> None:
    text = _flat(AMENDMENT)
    assert "**Propose** another configured connection; the user confirms (A1-21)" in text
    assert "**Propose** only a candidate with a larger known window" in text
    assert "FO-12" in text and "FO-13" in text


def test_usage_storage_is_recorded_as_a_proposed_sqlite_decision() -> None:
    text = _read(S0_DIR / "USAGE-QUOTA-MONITOR.md")
    assert "Local SQLite" in text
    assert "proposed decision OD-16" in text
    assert "open item" not in text


# --- Final review round (2026-12-30): OD-21 speech evaluation, OD-23 retries, final wording ---

SPEECH_EVAL = ROOT / "docs" / "roadmap" / "SPEECH-ENGINE-EVALUATION.md"
RETRY_OD23 = ROOT / "docs" / "phase3" / "RETRY-SAFETY-PROPOSAL-OD-23.md"
FINAL_REVIEW = ROOT / "docs" / "phase3" / "FINAL-ARCHITECTURE-REVIEW.md"


def test_speech_evaluation_selects_nothing_and_adds_no_dependency() -> None:
    text = _flat(SPEECH_EVAL)
    assert "**Status: EVALUATION ONLY. NOTHING SELECTED OR INSTALLED.**" in text
    assert (
        "**Status: PENDING OWNER APPROVAL. Nothing is selected, installed or downloaded.**" in text
    )
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    for name in (
        "faster-whisper",
        "faster_whisper",
        "whisper",
        "vosk",
        "ctranslate2",
        "sounddevice",
        "pyaudio",
    ):
        assert name not in pyproject, f"speech dependency {name} must not be added before approval"


def test_speech_evaluation_covers_every_owner_criterion_and_excludes_cloud() -> None:
    text = _flat(SPEECH_EVAL)
    for criterion in (
        "Windows compatibility",
        "Hindi accuracy",
        "Hinglish",
        "CPU requirements",
        "Model download size",
        "Licence",
        "Offline operation",
        "Integration complexity",
    ):
        assert criterion in text, criterion
    assert "Excluded before comparison: cloud speech APIs" in text


def test_retry_proposal_never_retries_outcome_unknown_or_auth_or_cancel() -> None:
    text = _flat(RETRY_OD23)
    assert (
        "Any outcome with `outcome_unknown = True`, in either mode, "
        "including category C. **Absolute.**" in text
    )
    assert "`AuthError` (401 and 403)" in text
    assert "`UserCancelled`, and `CredentialNotFoundError`." in text
    assert "to another connection" in text and "without confirmation" in text


def test_retry_proposal_limits_match_the_approved_config_defaults() -> None:
    text = _flat(RETRY_OD23)
    assert "3 (1 + 2 retries)" in text
    assert "`FailoverConfig.max_attempts` (S0-01 default 4)" in text
    assert "`retry_budget_s` (total wait" in text and "| 30 s |" in text
    assert "`backoff_base_s` = 0.5 s" in text
    s01 = (ROOT / "docs" / "phase3" / "S0-01-configuration-models.md").read_text(encoding="utf-8")
    assert "max_attempts: int = 4" in s01 and "retry_budget_s: float = 30.0" in s01


def test_retry_placement_is_s2_for_same_connection_and_s5_for_failover() -> None:
    text = _flat(RETRY_OD23)
    assert "**S2** (transport and OpenAI adapter, S0-09)" in text
    assert "**S5** | Failover engine is S5" in text or "**S5** | Failover engine" in text
    package = _read(ROOT / "docs" / "phase3" / "OWNER-APPROVAL-PACKAGE.md")
    od23 = next(line for line in package.splitlines() if line.startswith("| **OD-23**"))
    assert "S2 call path; S5 proposals" in od23
    assert "| S5 retry budget |" not in od23


def test_od21_row_records_recommendation_without_selection() -> None:
    package = _read(ROOT / "docs" / "phase3" / "OWNER-APPROVAL-PACKAGE.md")
    od21 = next(line for line in package.splitlines() if line.startswith("| **OD-21**"))
    assert "Not chosen" in od21
    assert "recommendation: faster-whisper" in od21
    assert "No package, no model download, no install until you approve" in od21


def _quoted_block(path: Path, start_marker: str) -> str:
    """Return the blockquote that begins with start_marker, with the quote markers removed."""
    lines = _read(path).splitlines()
    for i, line in enumerate(lines):
        if start_marker in line and line.lstrip().startswith(">"):
            block = []
            for candidate in lines[i:]:
                if not candidate.lstrip().startswith(">"):
                    break
                block.append(candidate.lstrip()[1:].strip())
            return " ".join(part for part in block if part)
    raise AssertionError(f"{start_marker!r} not found in {path}")


def test_final_review_wording_matches_the_proposal_for_d6b_and_d7() -> None:
    proposal = ROOT / "docs" / "adr" / "ADR-008-D7-amendment-proposal.md"
    d6_prop = _quoted_block(proposal, "D6 (proposed amendment of mode (b))")
    d7_prop = _quoted_block(proposal, "D7 (proposed) — Explicit confirmation")
    d6_rev = _quoted_block(FINAL_REVIEW, "D6 (proposed amendment of mode (b))")
    d7_rev = _quoted_block(FINAL_REVIEW, "D7 (proposed) — Explicit confirmation")
    assert _flat_text(d6_rev) == _flat_text(d6_prop)
    assert _flat_text(d7_rev) == _flat_text(d7_prop)


def _flat_text(s: str) -> str:
    return " ".join(s.split())


# --- Stage 3 documentation corrections (owner-approved, 2026-12-30) ------------
# Each test guards one correction so the stale wording cannot return unnoticed.


def test_a1_header_does_not_claim_all_decisions_are_approved() -> None:
    head = _flat(AMENDMENT)[:1200]
    assert "All A1 decisions are now APPROVED" not in _flat(AMENDMENT)
    assert "PENDING OWNER (A1-14, A1-15 and A1-21)" in head
    assert "PROVISIONAL (A1-11)" in head
    assert "S1.1 is implemented on the feature branch under limited owner authorisation" in head


def test_a1_section_8_and_c2_are_accurate() -> None:
    text = _flat(AMENDMENT)
    assert "No implementation has started." not in text
    assert "S1.1 is implemented on the feature branch" in text
    assert "No S0 header says Draft" not in text
    assert 'Every S0 header reads "Draft — awaiting approval"' in text


def test_adr_008_marks_a1_11_provisional_and_keeps_d1_to_d10_status() -> None:
    text = _read(ADR_008)
    assert "A1-11, A1-14, A1-15 and A1-21 are pending." not in text
    assert "A1-11 is PROVISIONAL. A1-14, A1-15 and A1-21 are pending owner approval." in text
    # Required substring for the S0 status check, and D1-D10 status unchanged.
    assert "- **Status:** Two separate items." in text
    assert "D1\u2013D10 (the accepted architecture):** Accepted" in text


def test_adr_008_d6b_clarification_does_not_authorise_automatic_switching() -> None:
    text = _flat(ADR_008)
    assert "does not decide whether an active user selection may change automatically" in text
    assert "does not authorise any automatic change to an active selection" in text
    # The accepted D6 text is kept verbatim.
    assert "(b) automatic selection by capability match, billing eligibility, health and" in text


def test_adr_008_d4_text_is_unchanged_and_implementation_status_is_noted() -> None:
    text = _flat(ADR_008).replace("> ", "")  # blockquote markers split the note
    assert "All four ship in Phase 3." in text
    assert "OpenAI is currently the only implemented adapter" in text


def test_adr_008_repository_facts_match_current_state() -> None:
    text = _flat(ADR_008)
    assert "Its current docstring names" not in text
    assert "No HTTP or LLM library exists anywhere in the" not in text
    assert "`httpx>=0.27,<1` is implemented" in text
    assert "No LLM SDK is a dependency." in text


def test_usage_monitor_describes_switching_decisions_as_pending() -> None:
    text = _flat(USAGE_MONITOR)
    assert "are now decided" not in text
    assert "Both are proposed and pending owner approval; neither is approved." in text
    assert "This describes the proposal, not approved behaviour." in text


def test_s0_09_has_a_correction_log_and_httpx_status_is_accurate() -> None:
    text = _read(S0_09)
    assert "## 6. S1-start correction log" in text
    assert "added at S2 with an ADR-003 addendum" not in text
    assert "owner-approved and implemented" in text
    assert "No ADR-003 httpx addendum is recorded in the repository." in text
    # Required substring for the S0 status check.
    row = next(line for line in text.splitlines() if line.startswith("| **S0**"))
    assert "ADR-008 (`Accepted`" in row and "`Proposed`" not in row


def test_project_status_reports_owner_windows_results_as_owner_reported() -> None:
    text = _flat(PROJECT_STATUS)
    assert "not Windows-verified" not in text
    assert "S2 Slice 2 (httpx dependency) not approved (B3)" not in text
    assert "owner-reported, not executed by Arena" in text
    assert "1676 passed, 19 skipped, 1 xfailed, 0 failed" in text
    assert "httpx `>=0.27,<1` is owner-approved and implemented" in text


def test_openai_adapter_docstring_names_no_local_models() -> None:
    text = _read(OPENAI_ADAPTER)
    doc = text.split('"""')[1]
    assert "Ollama" not in doc
    assert "Nemotron" not in doc
    assert "Local models are out of scope (ADR-008 D1)." in doc


def test_httpx_dependency_is_unchanged_and_no_llm_sdk_is_declared() -> None:
    text = _read(PYPROJECT)
    assert '"httpx>=0.27,<1",' in text
    for sdk in ("openai", "anthropic", "litellm", "google-generativeai"):
        assert f'"{sdk}' not in text, sdk
