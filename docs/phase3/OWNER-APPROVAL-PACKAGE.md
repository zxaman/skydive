# Owner approval package — Phase 3 Amendment A1, D7 proposal and usage monitor

**Status: for owner review. Nothing in this package is approved.**
Prepared 2026-12-30 on branch `arena/83f5be34-skydive`. No implementation code has been written. M3 has not
started. PR #18 is open and unmerged.

Governing documents:
[Amendment A1](AMENDMENT-A1-multi-provider-failover.md) ·
[Implementation plan](IMPLEMENTATION-PLAN-A1.md) ·
[ADR-008 D7 proposal](../adr/ADR-008-D7-amendment-proposal.md) ·
[Usage & Quota Monitor](USAGE-QUOTA-MONITOR.md) ·
[ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md) ·
[S0-09 sprint plan](S0-09-sprint-plan.md)

---

## 1. Status of the S0 documents and the B2 record (corrected this round)

- **B2 is a record, not a document.** The only place "decision B2" appears is `PROJECT_STATUS.md`, in the
  2026-12-29 governance entry, added by commit `34c9b05` (Phase 3 S2 Slice 1). `main` (`fd2b38c`) does not
  contain it. The original owner wording is not in this repository.
- **What the record says:** "B2 approved: S0 set and ADR-008 Accepted; numeric defaults accepted as tunable
  initial values; the 24-hour pricing-claim TTL must be checked against a confirmed provider pricing source
  before use in free-only decisions."
- **What I changed in error:** on 2026-12-30 I set the headers of S0-01 to S0-08, S0-09, S0-10 and the phase3
  README to "Approved (decision B2, 2026-12-29)" without owner acknowledgement. This round they were reverted to
  their `main` wording, "Draft — awaiting approval". The roadmap row and the governance log now say that S0
  document status is pending owner confirmation.
- **ADR-008 status.** The ADR reads `Accepted`, per your standing constraint. Its status line now states that
  the acceptance is recorded as B2 and that its scope is pending confirmation. On `main` it reads `Proposed`.

## 2. Unresolved owner decisions (one numbered list)

| # | Decision | Recommendation | Blocks |
|---|---|---|---|
| **OD-01** | Approve the ADR-008 D7 amendment (replacement text in the D7 proposal §4), in place of the accepted D7 | **Approve** after review | S4 (billing and switching gates), S5 (failover), WI-8, WI-9, WI-18 |
| **OD-02** | Meaning of `billing_consent` after the change (Q-D7-2: A display-only acknowledgement, B remove the field, C hard gate) | **A** | S1.1 schema, but only if OD-01 is approved |
| **OD-03** | Standing pre-approval for a named alternative (Q-D7-3) | **No** in MVP | Nothing before S5. Decide before S5 exit |
| **OD-04** | With failover enabled, prompt for each switch (Q-D7-4) | **Prompt for each switch** | S5 design (WI-8 engine) |
| **OD-05** | Source of pricing labels: documented snapshots with date and expiry, plus user-entered prices marked as such (Q-D7-5) | **Documented snapshots** | S4 labels (WI-9 `billing.py`) |
| **OD-06** | One-time notice when a paid model is first used on a connection (Q-D7-6) | **Yes** | S5 UI, not S4 |
| **OD-07** | Approve A1-21: replace automatic advance in A1 §6.3 (and A1-07, A1-17, A1-19 wording) with user confirmation. Same decision as OD-01 for the failover rows; listed separately so it can be decided on its own | **Approve** | S5 |
| **OD-08** | Multiple accounts for one provider (plan §11.2, WI-2). Each needs its own key. Gemini quota is per project, so two keys in one project share a pool | **Allow**, with a provider-terms check and a warning about shared quota | S1.2 (WI-2) |
| **OD-09** | Custom model IDs on a connection (plan §11.3, WI-3). Unknown IDs fail with `ModelUnavailableError` and no failover | **Allow**, as proposed | S1.2 (WI-3) |
| **OD-10** | Branch and PR for implementation (plan §11.4): continue on `arena/83f5be34-skydive`, or a new branch and PR for S1.1. PR #18 stays unmerged either way | **Continue on the current branch** unless you want a clean S1.1 PR | Git process only. Not technical |
| **OD-11** | Owner-run live checks with your own key, per adapter, after it lands (plan §11.7 and §10) | **Yes** | An adapter may not be marked available without it |
| **OD-12** | S0 document status and B2 scope (plan §11.6). Confirm B2 as recorded, or confirm S0 is not approved. Confirm ADR-008 acceptance date and scope | **Confirm** B2 scope in writing, or mark S0 as Draft | Approval record for the plan. No code dependency |
| **OD-13** | Usage monitor scope and sprints (usage §11.1): WI-12 to WI-16 in S2 and S4, WI-18 in S5, WI-19 in M5, WI-17 deferred | **Approve as proposed** | S2 and S4 usage work only |
| **OD-14** | Admin key (OpenAI) and management key (OpenRouter balance) (usage §11.2) | **Not in MVP**; keep optional and deferred | WI-17 only |
| **OD-15** | Usage thresholds 70 / 80 / 90 / 100, bounds 50–100, strictly increasing (usage §11.3) | **Approve** | WI-15 (S4) |
| **OD-16** | Storage format for usage records (usage §11.4): SQLite via stdlib `sqlite3` (no new dependency) or JSON-lines | **SQLite** (stdlib, not a new dependency) | WI-12 (S2) |
| **OD-17** | Gemini Cloud Monitoring path (usage §11.5) | **Out of MVP** | Gemini usage is UNAVAILABLE in the MVP |
| **OD-18** | Circuit-breaker values (A1-11, PROVISIONAL: 3 failures, 60 s, one probe) | **Keep provisional**; confirm by implementation tests before S5 exit | S5 exit gate only |

Notes:
- OD-01 and OD-07 are the same product decision seen from two documents. Decide them together.
- OD-02 is only needed if OD-01 is approved. If OD-01 is rejected, the accepted `billing_consent` meaning stays.
- Nothing in S1.1 depends on OD-01 unless OD-02 changes the schema. Keep the schema change out of S1.1 until
  OD-01 and OD-02 are decided.

## 3. Files and sections affected by each decision

| Decision | Files and sections |
|---|---|
| OD-01 | `docs/adr/ADR-008-…md` (D7); `docs/adr/ADR-008-D7-amendment-proposal.md` (§4); `docs/phase3/S0-03-selection-and-fallback.md` (§2, §4); `docs/phase3/S0-04-free-only-billing-threat-model.md` (§2 P3, §4, §8); `docs/phase3/S0-01-configuration-models.md` (`billing_consent`); `docs/phase3/S0-09-sprint-plan.md` (S4, S5 rows); `docs/phase3/IMPLEMENTATION-PLAN-A1.md` (constraints, WI-8, WI-9, WI-18, §3, §5, §11.1); `docs/phase3/USAGE-QUOTA-MONITOR.md` (§5, §7, §8.3) |
| OD-02 | `S0-01` `billing_consent`; `IMPLEMENTATION-PLAN-A1.md` WI-1 and WI-2 |
| OD-03 to OD-06 | D7 proposal §6; WI-8, WI-18; usage §8.3 |
| OD-07 | `AMENDMENT-A1-multi-provider-failover.md` A1-21 (register), §6.3 "Under owner review" note, FO-3, FO-11, A1-07, A1-17, A1-19 wording |
| OD-08 | `IMPLEMENTATION-PLAN-A1.md` §11.2, WI-2; `USAGE-QUOTA-MONITOR.md` §3.4 (Gemini project scope) |
| OD-09 | `IMPLEMENTATION-PLAN-A1.md` §11.3, WI-3 |
| OD-10 | `IMPLEMENTATION-PLAN-A1.md` §11.4 |
| OD-11 | `IMPLEMENTATION-PLAN-A1.md` §10 step 7, §11.7 |
| OD-12 | `PROJECT_STATUS.md` (roadmap row, governance log); `docs/adr/ADR-008-…md` status line; `docs/phase3/S0-*.md` headers; `docs/phase3/README.md`; `IMPLEMENTATION-PLAN-A1.md` §11.6; `AMENDMENT-A1` A1-14, A1-15 |
| OD-13 | `USAGE-QUOTA-MONITOR.md` §9, §11.1; `IMPLEMENTATION-PLAN-A1.md` §13 |
| OD-14 | `USAGE-QUOTA-MONITOR.md` §3.1, §3.2, §11.2 |
| OD-15 | `USAGE-QUOTA-MONITOR.md` §6, §11.3 |
| OD-16 | `USAGE-QUOTA-MONITOR.md` §2, §11.4; `IMPLEMENTATION-PLAN-A1.md` WI-12 |
| OD-17 | `USAGE-QUOTA-MONITOR.md` §3.4, §11.5 |
| OD-18 | `AMENDMENT-A1` A1-11; `IMPLEMENTATION-PLAN-A1.md` WI-8 |

## 4. Contradictions between the documents

| # | Documents | Contradiction | Resolution path |
|---|---|---|---|
| **K-1** | ADR-008 D7 vs owner's 2026-12-30 product decision | D7 excludes paid candidates before scoring and makes higher-consent failover an abort. The owner allows paid models with confirmation | OD-01. Not resolved by documents alone |
| **K-2** | Amendment A1 §6.3 (automatic advance on `AuthError`, `ContextTooLargeError`, and failover when enabled) vs the owner's "ask before switching" | Automatic advance is a silent switch | OD-07. §6.3 is marked "under owner review" |
| **K-3** | A1 FO-3 (no failover to a billing-gated candidate), A1-17 (automatic advance on context overflow) | Both assume automatic advance | OD-01, OD-07 |
| **K-4** | Plan §11 item 1 said the S4 block was free-only eligibility | Under the proposal, pricing labels replace eligibility, so the block changes | Changed in the plan. Applies only if OD-01 is approved |
| **K-5** | S0 headers ("Draft — awaiting approval") vs `PROJECT_STATUS.md` ("S0 approved (B2)") vs ADR-008 `Accepted` | Two sources disagreed about S0 status | Corrected this round. Headers reverted to Draft, roadmap row and governance note changed. OD-12 confirms the rest |
| **K-6** | ADR-008 on `main`: `Proposed`. ADR-008 in the branch: `Accepted` | The status changed without a recorded owner decision in this repository | Kept as `Accepted` per the standing constraint. Confirm with OD-12 |
| **K-7** | Usage §5 says a `free_documented` class alone is not sufficient under `free_only` | Consistent with accepted D7. Under the proposal, a class is a label | Resolved by OD-01 and OD-05 |
| **K-8** | Usage §7 and §8.3 (confirmation before any switch) vs accepted D7 and A1 §6.3 (automatic advance when enabled) | The usage design follows the owner's directive, not the accepted text | Resolved by OD-01 and OD-07 |
| **K-9** | Amendment §10 C2 ("No S0 header says Draft") | Inverted by the revert this round | C2 test updated this round (see §6) |
| **K-10** | Plan §3 S4 row and WI-9 AC-9.1 (paid candidates excluded) vs proposal | Same as K-1 | OD-01 |

This review did not find a contradiction between ADR-008 D1–D6 and D8–D10 and the current A1 text. It was not a line-by-line review, so treat that as a finding to confirm, not a guarantee. The Ollama and local-LLM
exclusion, the microphone deferral and the Anthropic exclusion are consistent across the documents.

## 5. Implementation sequence and dependencies

Work does not start until you approve the plan (plan §12). Each step's exit gate must pass before the next.

| Step | Sprint | Work | Depends on | Blocked by |
|---|---|---|---|---|
| 0 | — | Owner decisions OD-01 to OD-18 | — | — |
| 1 | S1.1 | WI-1 migration with backup and rollback (A1-20); WI-5 catalogue; WI-6 routability gate. Schema change for `billing_consent` only after OD-02 | Plan approval | Plan approval. OD-02 for the schema part |
| 2 | S1.2 | WI-2 connections (OD-08); WI-3 models (OD-09); WI-4 primary and priority; WI-7 failover setting persistence; WI-9 key destination; WI-10 UI | S1.1 | OD-08, OD-09 |
| 3 | S2 | Transport and `outcome_unknown` (in progress). WI-12 usage records (OD-16); WI-13 header capture | S1.2 for WI-12 | OD-16 for WI-12 |
| 4 | S3 | WI-6 Gemini adapter, mock contract suite | S2, S1.2 | — |
| 5 | S4 | WI-6 Groq and OpenRouter adapters; WI-8 candidate pipeline; WI-9 billing labels and gates (OD-01, OD-05); WI-14 OpenRouter per-key reads; WI-15 thresholds (OD-15); WI-16 dashboard | S2, S3, OD-01, OD-05 | OD-01, OD-05 |
| 6 | S5 | WI-8 failover engine with confirmation (OD-07, OD-04); circuits (OD-18); WI-18 switching dialog (OD-06); FO-1 to FO-11 | S3, S4 | OD-01, OD-04, OD-07 |
| 7 | M5 | WI-19 orb indicator | WI-15 | — |
| — | Each adapter | Owner-run live check (OD-11) before the adapter is marked available | Adapter merged | OD-11 |

**Rules that do not change:** nothing in S1.2 depends on S3 or later; no adapter's catalogue flag changes
without its contract suite; the failover engine does not land before the gates; `outcome_unknown` halts the
logical request; no key is sent to an unselected provider.

## 6. What changed in this round (documentation only)

- Reverted the S0 headers and the phase3 README banner to their `main` wording (Draft).
- Changed the S0-09 row to `ADR-008 (Accepted)`, without the B2 label.
- Rewrote the ADR-008 status line to record the B2 provenance and its pending status. The D1–D10 text is unchanged.
- Changed `PROJECT_STATUS.md`: roadmap row and governance note.
- Amendment A1: A1-14 and A1-15 corrected. Added A1-21 (PENDING OWNER) and a note in §6.3.
- Added `docs/adr/ADR-008-D7-amendment-proposal.md` (PROPOSED).
- Plan: constraints, WI-9, §11 (items 1 to 7), §12.
- Usage monitor: §7, §11 (five remaining decisions; the paid and failover items are now in the D7 proposal).
- Tests: updated the S0-status test to the reverted state and added tests for the D7 proposal (see the commit).

## 7. Approval requested

Please reply with one answer per OD item (approve, amend, or reject). The shortest path to S1.1 is:

1. Approve the plan (§12 of the plan) and OD-08, OD-09, OD-10, OD-11, OD-12.
2. Decide OD-01 and OD-07 together. If you do not approve them, S1.1 can still start without the schema change.
3. Everything else can be decided later, in the sprint where it is needed.

**No implementation code, no M3 and no PR merge until you approve.**
