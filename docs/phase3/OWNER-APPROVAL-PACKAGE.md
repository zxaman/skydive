# Owner approval package — Phase 3 Amendment A1, D7 proposal and usage monitor

**Status: for owner review. Nothing in this package is approved.**
Updated 2026-12-30 on branch `arena/83f5be34-skydive`. No implementation code has been written. M3 has not
started. PR #18 is open and unmerged. `main` is unchanged.

Governing documents:
[Amendment A1](AMENDMENT-A1-multi-provider-failover.md) ·
[Implementation plan](IMPLEMENTATION-PLAN-A1.md) (§0 traceability of product requirements) ·
[ADR-008 D7 proposal](../adr/ADR-008-D7-amendment-proposal.md) ·
[Usage & Quota Monitor](USAGE-QUOTA-MONITOR.md) ·
[ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md) ·
[S0-09 sprint plan](S0-09-sprint-plan.md)

---

## 1. ADR-008 and the B2 record

- **D1–D10 (accepted architecture).** Accepted, as stated in the project's governing instructions. The original
  acceptance record and its scope are **not verifiable in this repository**. Nothing on this branch changes D1–D10.
- **B2 is a record, not a verified approval.** The only mention is a 2026-12-29 entry in `PROJECT_STATUS.md`, added by
  commit `34c9b05`. It is not in `main`. Its scope cannot be verified, so it is not used as the basis for any approval.
  The S0 document headers read "Draft — awaiting approval".
- **D7 amendment.** PROPOSED, NOT APPROVED. The accepted D7 text remains operative until you approve in writing.
- **Amendment A1.** Decisions marked APPROVED in the register were owner-reviewed on 2026-12-30. A1-11, A1-14,
  A1-15 and A1-21 are pending. The implementation plan awaits approval.

## 2. Complete decision table (OD-01 to OD-18)

"Blocks implementation" means the decision must be made before the named work starts.
"Changes accepted ADR or owner decision" means the item would change text that is already accepted or approved.
"Proposal only" means it changes a proposed document, not accepted text.

| # | Exact decision required | Recommended answer | Why this is appropriate | Implementation impact | Blocks implementation? | Changes an accepted ADR or owner decision? |
|---|---|---|---|---|---|---|
| **OD-01** | Approve the ADR-008 D7 amendment: replace the accepted D7 with the text in the proposal §4. This allows free and paid models, and requires explicit confirmation before any switch, with billing disclosed | **Approve**, after review | Matches your 2026-12-30 product decision. Keeps the no-silent-switch and `outcome_unknown` rules. The accepted D7 blocks paid candidates, which contradicts your decision | S4 billing gate becomes disclosure and confirmation. S5 failover becomes a proposal. Affects WI-8, WI-9, WI-18, usage §5, §7, §8.3 | **Yes**: S4 and S5 (billing and switching parts) | **Yes**: changes ADR-008 D7 (accepted) |
| **OD-02** | Meaning of `billing_consent` after OD-01: (A) display-only acknowledgement of paid use per connection, never skipping confirmation; (B) remove the field; (C) keep a hard gate that blocks paid switches unless acknowledged | **A** | Keeps the schema stable and gives a per-connection record without a second hard block. B removes that record. C reintroduces the block you asked to remove | S0-01 field description. WI-1 and WI-2 schema. B needs a migration step. C needs a block in S4 | Only if OD-01 is approved. Then S1.1 schema part | Yes, if OD-01 is approved (D7 field meaning). Otherwise no |
| **OD-03** | Allow a standing pre-approval for a named alternative (e.g. "always fall back to model X") | **No** for the MVP | Every switch stays visible. A standing approval recreates the silent path you ruled out | None before S5. If yes: a consent store, expiry rules and a revoke action | No. Decide before S5 exit | Proposal only (part of the D7 proposal, Q-D7-3). No accepted text changes |
| **OD-04** | With failover enabled, the engine proposes each switch and waits for the user. The alternative is pre-listed automatic advance | **Prompt for each switch** | Consistent with OD-01 and your directive. Also covers ADR-008 D6(b), the automatic selection mode, which otherwise selects a candidate without asking | S5 engine becomes "suggest and wait". WI-8. FO-1 and FO-2 wording. Decide D6(b) use with this | **Yes** for S5 design | **Yes**: changes approved A1-07 and A1-09 behaviour and the automatic mode in ADR-008 D6(b) |
| **OD-05** | Source of pricing labels: documented snapshots with date and expiry, plus user-entered prices marked as user-entered | **Documented snapshots**, each with a source and date | Labels must be traceable. The B2 record asks for the 24-hour pricing TTL to be checked against a confirmed source. A label older than its expiry must read "unknown" | Snapshot maintenance. WI-9 `billing.py`. Plan §11 item 1 | **Yes** for S4 labels | No accepted ADR text changes. Changes S0-04 §4 wording (Draft) |
| **OD-06** | Show a one-time notice the first time a paid model is used on a connection | **Yes** | Adds disclosure at low cost. Makes the paid use visible even when the user has already confirmed a switch once | One notice in S5 UI and one stored flag per connection | No | No. Part of the D7 proposal (Q-D7-6) |
| **OD-07** | Approve A1-21: user confirmation replaces automatic advance in A1 §6.3. This also changes the wording of FO-3, FO-11, A1-07, A1-17 and A1-19. Same product decision as OD-01, listed separately so it can be decided on its own | **Approve**, together with OD-01 | Your directive: never switch silently, and ask before any switch | S5 rewrite. FO-2 test rows change. A1-17 becomes a proposal | **Yes**: S5 | **Yes**: changes approved A1-07, A1-17 and A1-19 wording. Does not change ADR text |
| **OD-08** | Allow more than one account for the same provider (plan §11 item 2) | **Allow**, after a check of each provider's terms. I have not verified the terms | A1-03 already approved multiple connections. Each account has its own key. Gemini limits are per project, so two keys in one project share a quota. Warn the user about that | WI-2: a warning text for shared quota. Usage shown per connection | **Yes**: S1.2 (WI-2) | No. A1-03 already approved |
| **OD-09** | Allow custom model IDs on a connection (plan §11 item 3) | **Allow.** An unknown ID fails with `ModelUnavailableError` and no failover | Keeps the user in control of the model list. No silent substitution. Custom endpoints remain under ADR-008 D5 | WI-3 validation. Capability for an unknown model is "unknown" | **Yes**: S1.2 (WI-3) | No. A1-16 already approved. Custom endpoints still need D5 |
| **OD-10** | Branch and PR for implementation (plan §11 item 4) | **Continue on `arena/83f5be34-skydive`** | One history, and PR #18 stays open for review | Process only | No | No |
| **OD-11** | Owner-run live checks with your own key for each adapter, after it lands (plan §11 item 7) | **Yes** | Mock tests cannot show live provider behaviour. Your check is the only real evidence | An adapter is marked "available" only after your recorded result | No for code. **Yes** before an adapter is marked available | No |
| **OD-12** | Confirm the B2 scope in writing, or confirm S0 is not approved. Confirm the date and scope of ADR-008 acceptance (plan §11 item 6) | **Confirm in writing**, or keep S0 as Draft | The approval record must be accurate. The original B2 wording is not in the repository | Documentation status only | Blocks the plan's approval record. No code depends on it | **Yes**: the recorded status of ADR-008 D1–D10 and the S0 documents |
| **OD-13** | Usage monitor scope and sprints (usage §11 item 1) | **Approve** WI-12 to WI-16 in S2 and S4, WI-18 in S5, WI-19 in M5. Defer WI-17 | Adds monitoring without new credentials | Adds work in S2 and S4 | No. Only the usage work depends on it | No |
| **OD-14** | Admin key (OpenAI) and management key (OpenRouter balance) (usage §11 item 2) | **Not in the MVP.** Keep optional and deferred | No MVP feature needs them. The OpenAI admin key is a high-privilege secret | OpenAI spend and OpenRouter balance show UNAVAILABLE | No | No |
| **OD-15** | Usage thresholds 70 / 80 / 90 / 100, bounds 50–100, strictly increasing (usage §11 item 3) | **Approve** | Your proposed defaults. Bounds stop meaningless settings | WI-15 table tests | No. S4 only | No |
| **OD-16** | Usage record storage (usage §11 item 4): SQLite, or JSON-lines | **SQLite**, using the standard library `sqlite3` | No third-party package. Transactional writes. Simple retention queries | A new local file beside `config.json`. The config migration is unaffected | **Yes**: WI-12 (S2) | No. Standard library, not a new third-party dependency |
| **OD-17** | Gemini Cloud Monitoring as a usage source (usage §11 item 5) | **Out of the MVP** | Needs a Google Cloud project and service credentials, which is too heavy for an ordinary user | Gemini usage shows UNAVAILABLE | No | No |
| **OD-18** | Circuit-breaker values (A1-11): 3 consecutive transient failures, 60 s cooldown, one probe | **Keep PROVISIONAL.** Confirm with implementation tests before S5 exit | No evidence yet to fix the values | Constants with tests on a fake clock | No. S5 exit gate only | No. Changing the status to APPROVED would change a register entry |

**Additional question (not numbered, does not block Phase 3)**

| Q-A | Voice scope. Your requirements are multilingual Push-to-Talk voice input and written AI responses only. The Phase 8 roadmap lists STT, VAD, TTS and wake word | **First voice release: Push-to-Talk and multilingual speech-to-text, written responses only.** TTS, wake word and interruption deferred to a later release | Matches your requirements. Keeps any audio dependency out until Phase 8 is approved (dependencies need your approval first) | Phase 8 wording in README and PROJECT_STATUS. A later audio dependency decision | No. Nothing in Phase 3 depends on it | No accepted ADR text. ADR-008 D9 names voice as a future component. Roadmap wording would change |

## 3. Files and sections affected by each decision

| Decision | Files and sections |
|---|---|
| OD-01 | `docs/adr/ADR-008-…md` (D7); `docs/adr/ADR-008-D7-amendment-proposal.md` (§4); `docs/phase3/S0-03-selection-and-fallback.md` (§2, §4); `docs/phase3/S0-04-free-only-billing-threat-model.md` (§2 P3, §4, §8); `docs/phase3/S0-01-configuration-models.md` (`billing_consent`); `docs/phase3/S0-09-sprint-plan.md` (S4, S5 rows); `docs/phase3/IMPLEMENTATION-PLAN-A1.md` (constraints, WI-8, WI-9, WI-18, §3, §5, §11 item 1); `docs/phase3/USAGE-QUOTA-MONITOR.md` (§5, §7, §8.3) |
| OD-02 | `S0-01` (`billing_consent`); `IMPLEMENTATION-PLAN-A1.md` WI-1, WI-2 |
| OD-03 | D7 proposal §6 (Q-D7-3); WI-18 |
| OD-04 | `AMENDMENT-A1` §6.3, FO-1, FO-2, A1-07, A1-09; `ADR-008` D6(b); `IMPLEMENTATION-PLAN-A1.md` WI-8; `S0-03` §3 |
| OD-05 | `S0-04` §4; `IMPLEMENTATION-PLAN-A1.md` WI-9, §11 item 1; `USAGE-QUOTA-MONITOR.md` §5 |
| OD-06 | D7 proposal §6 (Q-D7-6); WI-18 |
| OD-07 | `AMENDMENT-A1` A1-21 (register), §6.3 note, FO-3, FO-11, A1-07, A1-17, A1-19 |
| OD-08 | `IMPLEMENTATION-PLAN-A1.md` §11 item 2, WI-2; `USAGE-QUOTA-MONITOR.md` §3.4 |
| OD-09 | `IMPLEMENTATION-PLAN-A1.md` §11 item 3, WI-3 |
| OD-10 | `IMPLEMENTATION-PLAN-A1.md` §11 item 4 |
| OD-11 | `IMPLEMENTATION-PLAN-A1.md` §10 step 7, §11 item 7 |
| OD-12 | `PROJECT_STATUS.md` (roadmap row, governance log); `docs/adr/ADR-008-…md` status; `docs/phase3/S0-*.md` headers; `docs/phase3/README.md`; plan §11 item 6; `AMENDMENT-A1` A1-14, A1-15 |
| OD-13 | `USAGE-QUOTA-MONITOR.md` §9, §11 item 1; `IMPLEMENTATION-PLAN-A1.md` §13 |
| OD-14 | `USAGE-QUOTA-MONITOR.md` §3.1, §3.2, §11 item 2 |
| OD-15 | `USAGE-QUOTA-MONITOR.md` §6, §11 item 3 |
| OD-16 | `USAGE-QUOTA-MONITOR.md` §2, §11 item 4; `IMPLEMENTATION-PLAN-A1.md` WI-12 |
| OD-17 | `USAGE-QUOTA-MONITOR.md` §3.4, §11 item 5 |
| OD-18 | `AMENDMENT-A1` A1-11; `IMPLEMENTATION-PLAN-A1.md` WI-8 |
| Q-A | `README.md` (Phase 8 description); `PROJECT_STATUS.md` (Phase 8 row); `IMPLEMENTATION-PLAN-A1.md` §0 (R5 to R7) |

## 4. Contradictions between the documents

| # | Documents | Contradiction | Resolution path |
|---|---|---|---|
| **K-1** | ADR-008 D7 vs your 2026-12-30 product decision | D7 excludes paid candidates and makes higher-consent failover an abort. You allow paid models with confirmation | OD-01 |
| **K-2** | A1 §6.3 automatic advance (`AuthError`, `ContextTooLargeError`, failover when enabled) vs "ask before switching" | Automatic advance is a silent switch | OD-07. §6.3 is marked "under owner review" |
| **K-3** | A1 FO-3 and A1-17 | Both assume automatic advance | OD-01, OD-07 |
| **K-4** | Plan §11 item 1 said the S4 block was free-only eligibility | Under the proposal, labels replace eligibility | Changed in the plan. Applies only if OD-01 is approved |
| **K-5** | S0 headers ("Draft"), `PROJECT_STATUS.md` ("S0 approved (B2)") and ADR-008 `Accepted` disagreed | Three sources, two claims | Headers and roadmap row corrected. Governance note marked as an unverified record. OD-12 confirms the rest |
| **K-6** | ADR-008 on `main`: `Proposed`. ADR-008 on this branch: `Accepted` | The status changed without a verifiable owner record in the repository | Status now separates D1–D10 from the D7 proposal. OD-12 confirms |
| **K-7** | Usage §5: a `free_documented` class alone is not sufficient under `free_only` | Consistent with accepted D7. Under the proposal, a class is only a label | OD-01, OD-05 |
| **K-8** | Usage §7 and §8.3 (confirmation before any switch) vs accepted D7 and A1 §6.3 | The usage design follows your directive, not the accepted text | OD-01, OD-07 |
| **K-9** | Amendment §10 check C2 ("no S0 header says Draft") | Inverted by the revert. The test is updated | Done |
| **K-10** | Plan §3 S4 row and WI-9 AC-9.1 (paid candidates excluded) vs the proposal | Same as K-1 | OD-01 |
| **K-11** | ADR-008 D6(b): automatic selection by capability, billing eligibility, health and priority, with no confirmation | Automatic selection can choose a candidate without asking | OD-04. Also needs a decision on whether D6(b) stays as a mode |
| **K-12** | Plan §0 R5 to R7 (voice input, written responses) vs Phase 8 roadmap (TTS, wake word) | The Phase 8 roadmap includes speech output that your requirement excludes for now | Q-A |

No other contradiction was found in this review. This was not a line-by-line review, so treat that as a finding to confirm.

## 5. Implementation sequence and dependencies

Work does not start until you approve the plan (plan §12). Each step's exit gate must pass before the next.

| Step | Sprint | Work | Depends on | Blocked by |
|---|---|---|---|---|
| 0 | — | Owner decisions OD-01 to OD-18 and Q-A | — | — |
| 1 | S1.1 | WI-1 migration with backup and rollback (A1-20); WI-5 catalogue; WI-6 routability gate. Schema change for `billing_consent` only after OD-02 | Plan approval | Plan approval. OD-02 for the schema part |
| 2 | S1.2 | WI-2 connections (OD-08); WI-3 models (OD-09); WI-4 primary and priority; WI-7 failover setting persistence; WI-9 key destination; WI-10 UI | S1.1 | OD-08, OD-09 |
| 3 | S2 | Transport and `outcome_unknown` (in progress). WI-12 usage records (OD-16); WI-13 header capture | S1.2 for WI-12 | OD-16 for WI-12 |
| 4 | S3 | WI-6 Gemini adapter, mock contract suite | S2, S1.2 | — |
| 5 | S4 | WI-6 Groq and OpenRouter adapters; WI-8 candidate pipeline; WI-9 billing labels and gates (OD-01, OD-05); WI-14 OpenRouter per-key reads; WI-15 thresholds (OD-15); WI-16 dashboard | S2, S3, OD-01, OD-05 | OD-01, OD-05 |
| 6 | S5 | WI-8 failover engine with confirmation (OD-07, OD-04); circuits (OD-18); WI-18 switching dialog (OD-06); FO-1 to FO-11 | S3, S4 | OD-01, OD-04, OD-07 |
| 7 | M5 | WI-19 orb indicator | WI-15 | — |
| — | Each adapter | Owner-run live check (OD-11) before the adapter is marked available | Adapter merged | OD-11 |

**Rules that do not change:** nothing in S1.2 depends on S3 or later; no adapter's catalogue flag changes without its
contract suite; the failover engine does not land before the gates; `outcome_unknown` halts the logical request; no key
is sent to an unselected provider; no switch happens without explicit confirmation once OD-01 and OD-07 are approved.

## 6. Approval requested

Please reply with one answer per OD item (approve, amend, or reject), and an answer to Q-A.
The shortest path to S1.1 is: approve the plan (§12) and OD-08, OD-09, OD-10, OD-11, OD-12. Decide OD-01 and OD-07
together. OD-02 is needed only if OD-01 is approved.

**No implementation code, no M3 and no PR merge until you approve.**
