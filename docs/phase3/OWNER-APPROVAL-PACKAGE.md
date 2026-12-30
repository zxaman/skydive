# Owner approval package — Phase 3 Amendment A1, D6(b)/D7 proposal, usage monitor and voice roadmap

**Status: for owner review. Nothing in this package is approved.**
Updated 2026-12-30 on branch `arena/83f5be34-skydive`. No implementation code has been written. M3 has not started.
PR #18 is open and unmerged. `main` is unchanged.

**How to read the "Proposed decision" column.** The owner's recommended answers from 2026-12-30 are recorded here
as **proposed decisions**. They are not final approvals. Each becomes final only when the owner approves the
implementation plan in writing (§6).

Governing documents:
[Amendment A1](AMENDMENT-A1-multi-provider-failover.md) ·
[Implementation plan](IMPLEMENTATION-PLAN-A1.md) (§0 traceability) ·
[ADR-008 D6(b) and D7 proposal](../adr/ADR-008-D7-amendment-proposal.md) ·
[Usage & Quota Monitor](USAGE-QUOTA-MONITOR.md) ·
[Voice roadmap proposal](../roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md) ·
[ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md)

---

## 1. ADR-008 and the B2 record

- **D1–D10 (accepted architecture).** Accepted, as stated in the project's governing instructions. The original acceptance
  record and its scope are **not verifiable in this repository**. Nothing on this branch changes D1–D10.
- **B2 is a record, not a verified approval.** The only mention is a 2026-12-29 entry in `PROJECT_STATUS.md`, added by
  commit `34c9b05`. It is not in `main`. Its scope cannot be verified, so it is **not** used as the basis for any approval.
- **S0 documents.** Headers read "Draft — awaiting approval" and stay that way until the owner confirms their scope (OD-12).
- **D6(b) and D7.** PROPOSED, NOT APPROVED. The accepted text remains operative until the owner approves in writing.
- **Amendment A1.** Decisions marked APPROVED in the register were owner-reviewed on 2026-12-30. A1-11, A1-14, A1-15
  and A1-21 are pending.

## 2. Decision table (OD-01 to OD-23)

"Blocks implementation" means the decision must be made before the named work starts.
"Changes an accepted ADR or owner decision" means the item would change text that is already accepted or approved.

| # | Exact decision required | Proposed decision (owner direction 2026-12-30; not final approval) | Why this is appropriate | Implementation impact | Blocks implementation? | Changes an accepted ADR or owner decision? |
|---|---|---|---|---|---|---|
| **OD-01** | Approve the ADR-008 D6(b) and D7 amendment wording (proposal §4 and §5) | **Approve after final wording review** | Matches your product decision. Keeps the no-silent-switch and `outcome_unknown` rules. The accepted D7 blocks paid candidates, which contradicts your decision | S4 billing gate becomes disclosure and confirmation. S5 failover and D6(b) become proposals. WI-8, WI-9, WI-18; usage §5, §7, §8.3 | **Yes**: S4 and S5 | **Yes**: changes ADR-008 D6(b) and D7 |
| **OD-02** | Meaning of `billing_consent` (Q-D7-2) | **Option A**: display-only acknowledgement of paid use per connection. Never skips confirmation | Stable schema and a per-connection record, with no second hard block | S0-01 wording. WI-1, WI-2. (B would need a migration; C would need an S4 block) | Only if OD-01 is approved. S1.1 schema part | Yes, if OD-01 is approved (D7 field meaning) |
| **OD-03** | Standing pre-approval for a named alternative (Q-D7-3) | **No standing pre-approval in the MVP** | Keeps every switch visible | None before S5. If later allowed: consent store, expiry, revoke | No. Decide before S5 exit | Proposal only |
| **OD-04** | Selection and failover behaviour: D6(b) automatic selection and failover when enabled | **Proposal only.** The selected model stays active. Ranked alternatives are presented. The user confirms the exact candidate. Stop is the default. Automatic failover cannot bypass confirmation | Matches your rule. Also covers D6(b), which otherwise chooses without asking | S5 engine proposes and waits. WI-8. FO-12, FO-13 added | **Yes**: S5 design | **Yes**: changes A1-07 and A1-09 behaviour and ADR-008 D6(b) |
| **OD-05** | Source of pricing labels (Q-D7-5) | **Dated, sourced pricing snapshots with expiry.** User-entered prices marked as user-entered | Labels must be traceable. An expired label reads "unknown". The B2 record asks for the 24-hour TTL to be checked against a confirmed source | Snapshot maintenance. WI-9 `billing.py` | **Yes**: S4 labels | No accepted ADR text. Changes S0-04 §4 (Draft) |
| **OD-06** | First-paid-use notice (Q-D7-6) | **Yes**, once per connection | Disclosure at low cost | One S5 notice and one flag per connection | No | No (proposal only) |
| **OD-07** | Approve A1-21: user confirmation replaces automatic advance in A1 §6.3 (and the wording of A1-07, A1-17, A1-19, FO-3, FO-11) | **Approve, together with OD-01** | Your directive: never switch silently | S5 rewrite. FO-2 rows change. New FO-12, FO-13 | **Yes**: S5 | **Yes**: changes approved A1-07, A1-17 and A1-19 wording |
| **OD-08** | More than one account for one provider (plan §11) | **Allow, subject to verified provider terms.** I have not verified any provider's terms | A1-03 already approved. Each account has its own key. Gemini limits are per project, so the UI must warn about shared quota | WI-2 warning text. Usage shown per connection | **Yes, before WI-2 ships**: terms verified | No (A1-03 already approved) |
| **OD-09** | Custom model IDs on a connection (plan §11) | **Allow.** An unavailable ID fails with a clear `ModelUnavailableError` and no failover | Keeps the user in control of the model list. No silent substitution. Custom endpoints stay under ADR-008 D5 | WI-3 validation. Capability for an unknown model is "unknown" | **Yes**: S1.2 (WI-3) | No (A1-16 approved) |
| **OD-10** | Branch and PR for implementation | **Continue on `arena/83f5be34-skydive`** | One history. PR #18 stays open for review | Process only | No | No |
| **OD-11** | Owner-run live check for each adapter, with your own key | **Required for every adapter** before it is marked available | Mock tests cannot show live provider behaviour | An adapter is marked "available" only after your recorded result | No for code. **Yes** before an adapter is marked available | No |
| **OD-12** | Confirm the B2 scope and ADR-008 acceptance scope (plan §11) | **Keep S0 Draft** until its approval scope is explicitly confirmed. **Do not infer B2 approval** | The original B2 wording is not in the repository | Documentation status only | Blocks the plan's approval record. No code depends on it | Yes: recorded status of ADR-008 D1–D10 and the S0 documents |
| **OD-13** | Usage monitor scope and sprints (usage §11) | **Accept the proposed scope**: WI-12 to WI-16 in S2 and S4, WI-18 in S5, WI-19 in M5, WI-17 deferred | Adds monitoring without new credentials | Adds S2 and S4 usage work | No. Usage work only | No |
| **OD-14** | Admin key (OpenAI) and management key (OpenRouter balance) | **Defer.** Optional and not needed for the MVP | No MVP feature needs them. The OpenAI admin key is a high-privilege secret | OpenAI spend and OpenRouter balance show UNAVAILABLE | No | No |
| **OD-15** | Warning thresholds 70 / 80 / 90 / 100 | **Accept.** Bounds 50–100, strictly increasing | Your proposed defaults. Bounds stop meaningless settings | WI-15 table tests | No. S4 only | No |
| **OD-16** | Storage of usage records | **Local SQLite**, via Python's standard-library `sqlite3` | No third-party package. Transactional writes. Simple retention queries | A new local file beside `config.json`. Config migration unaffected | **Yes**: decide before WI-12 (S2) | No (standard library, no new dependency) |
| **OD-17** | Gemini Cloud Monitoring as a usage source | **Defer.** Out of the MVP | Needs a Google Cloud project and service credentials | Gemini usage shows UNAVAILABLE | No | No |
| **OD-18** | Circuit-breaker values (A1-11) | **Keep PROVISIONAL.** Confirm with implementation tests before S5 exit | No evidence yet to fix the values | Constants tested on a fake clock | No. S5 exit only | No. Changing the status would change a register entry |
| **OD-19** | Voice milestone placement: add **M5b — Voice input (Push-to-Talk)** between M5 (panel) and M6 (safe desktop actions), after M4 (Brain) | **Accept as proposed** | Your intent. Voice adds input only, with no desktop actions. Keeps voice out of the core until the Brain and UI exist | README and PROJECT_STATUS roadmap rows. Milestone order | No for Phase 3. **Yes** before M5b starts | **Yes**: changes an earlier owner decision that placed the microphone in Phase 8 (conflicts with the phase boundary) |
| **OD-20** | First voice release scope: Push-to-Talk; multilingual speech-to-text (English, Hindi, Hinglish); written responses only. No TTS, spoken responses, continuous listening, wake word, interruption, or automatic microphone reopening | **Accept** | Your stated product scope | Voice proposal §1, §3, §4, §8 | No for Phase 3. **Yes** before M5b starts | Changes Phase 8 scope in the roadmap. No ADR text changes |
| **OD-21** | Audio dependency and speech engine | **Not chosen. Evaluation complete; recommendation: faster-whisper (MIT), with `small` as the CPU default and `large-v3-turbo` as an option after the owner's Windows benchmark.** No package, no model download, no install until you approve | Dependency needs your approval. Hinglish accuracy not measured for any engine. The recommended model download is a new outbound host (Q-V3) | [Speech evaluation](../roadmap/SPEECH-ENGINE-EVALUATION.md) §4–§5, §8; voice proposal §5, §6, V7 | **Yes**, before M5b implementation | No accepted ADR. Project dependency rule |
| **OD-22** | Phase 8 narrowing: remove TTS, wake word, interruption and VAD from product scope. Phase 8 keeps only separately approved voice-quality work | **Accept** | Matches the written-responses rule. VAD is not needed for Push-to-Talk, which ends on release | README and PROJECT_STATUS Phase 8 rows. Voice proposal §2 | No | Changes the existing Phase 8 roadmap text. No ADR text changes. ADR-008 D9 names voice as a future component and is unchanged |
| **OD-23** | Same-connection retries (A1-19, Q-D6-1). Exact conditions, limits and classes | **Proposed:** retry only the classes in [RETRY-SAFETY §3](RETRY-SAFETY-PROPOSAL-OD-23.md) (429 without quota codes, bounded 5xx, proven non-delivery timeout, transient credential read). Limit 2 retries per connection (3 attempts). Budget 30 s. **Never** after `outcome_unknown`, cancellation, a streamed byte, or to another connection | Retries stay on one connection, so no switch confirmation is needed. Numeric limits are provisional | Retry proposal §2–§6, §8: **S2** for same-connection retry, **S5** for the failover budget and proposals. Earlier "S5 only" placement corrected | No (S2 and S5) | No. A1-19 is approved and unchanged. Q-R1 (5xx) and Q-R3 (Retry-After) need your answer |

**Q-A** (voice scope) is now covered by OD-19 to OD-22.

## 3. Files and sections affected by each decision

| Decision | Files and sections |
|---|---|
| OD-01 | `docs/adr/ADR-008-…md` (D6, D7); `docs/adr/ADR-008-D7-amendment-proposal.md` (§4, §5); `S0-03` (§2, §4); `S0-04` (§2 P3, §4, §8); `S0-01` (`billing_consent`); `S0-09` (S4, S5); plan constraints, WI-8, WI-9, WI-18, §0 R15–R18, §11; usage §5, §7, §8.3 |
| OD-02 | `S0-01` (`billing_consent`); plan WI-1, WI-2 |
| OD-03 | D6/D7 proposal §6; WI-18 |
| OD-04 | `AMENDMENT-A1` §6.3 and its enabled-mode rule, A1-07, A1-09, FO-12, FO-13; ADR-008 D6(b) (proposal §4); plan WI-8; `S0-03` §2 |
| OD-05 | `S0-04` §4; plan WI-9, §11; usage §5 |
| OD-06 | D7 proposal §6; WI-18 |
| OD-07 | `AMENDMENT-A1` A1-21, §6.3, FO-2, FO-3, FO-11, A1-07, A1-17, A1-19 |
| OD-08 | Plan WI-2 and §11; usage §3.4 |
| OD-09 | Plan WI-3 and §11 |
| OD-10 | Plan §11 |
| OD-11 | Plan §10 step 7 and §11 |
| OD-12 | `PROJECT_STATUS.md` (roadmap row, governance log); ADR-008 status; `S0-*` headers; `docs/phase3/README.md`; `AMENDMENT-A1` A1-14, A1-15; plan §11 |
| OD-13 | Usage §9, §11; plan §13 |
| OD-14 | Usage §3.1, §3.2, §11 |
| OD-15 | Usage §6, §11 |
| OD-16 | Usage §2, §11; plan WI-12 |
| OD-17 | Usage §3.4, §11 |
| OD-18 | `AMENDMENT-A1` A1-11; plan WI-8 |
| OD-19 | `README.md` (roadmap table, phase tree comment); `PROJECT_STATUS.md` (roadmap rows); `docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md` §2; plan §0 R5, R6; `AMENDMENT-A1` §9; `REPORT-B-microphone.md` §2 |
| OD-20 | Voice proposal §1, §3, §4, §8; plan §0 R5–R7, R19, R20 |
| OD-21 | Voice proposal §5, §6; `pyproject.toml` (no change until approved) |
| OD-22 | `README.md` and `PROJECT_STATUS.md` Phase 8 rows; voice proposal §2 |
| OD-23 | `AMENDMENT-A1` A1-19; plan WI-8; D6/D7 proposal §5 item 10 |

## 4. Contradictions between the documents

| # | Documents | Contradiction | Resolution path |
|---|---|---|---|
| **K-1** | ADR-008 D7 vs your 2026-12-30 product decision | D7 excludes paid candidates and makes higher-consent failover an abort. You allow paid models with confirmation | OD-01 (proposal written; pending approval) |
| **K-2** | A1 §6.3 automatic advance vs "ask before switching" | Automatic advance is a silent switch | OD-07. §6.3 is marked "under owner review" and now shows the proposed wording |
| **K-3** | A1 FO-3 and A1-17 | Both assumed automatic advance | OD-01, OD-07 (FO-3 and FO-11 reworded as proposals) |
| **K-4** | Plan §11 earlier said the S4 block was free-only eligibility | Under the proposal, labels replace eligibility | Changed in the plan. Applies only if OD-01 is approved |
| **K-5** | S0 headers, `PROJECT_STATUS.md` ("S0 approved (B2)") and ADR-008 `Accepted` | Three sources, two claims | Headers reverted to Draft. Governance note marked as an unverified record. OD-12 |
| **K-6** | ADR-008 on `main`: `Proposed`. On this branch: `Accepted` | Status changed without a verifiable owner record here | Status separates D1–D10 from the proposals. OD-12 |
| **K-7** | Usage §5: a `free_documented` class alone is not sufficient under `free_only` | Consistent with accepted D7. Under the proposal, a class is only a label | OD-01, OD-05 |
| **K-8** | Usage §7 and §8.3 vs accepted D7 and A1 §6.3 | The usage design follows your directive, not the accepted text | OD-01, OD-04, OD-07 |
| **K-9** | Amendment check C2 ("no S0 header says Draft") | Inverted by the revert | Test updated |
| **K-10** | Plan S4 row and WI-9 AC-9.1 (paid candidates excluded) | Same as K-1 | OD-01 |
| **K-11** | ADR-008 D6(b): automatic selection by health and priority, with no confirmation | Automatic selection can change the active candidate without a user step | OD-04. Proposal text written (proposal §4). Pending approval |
| **K-12** | Plan §0 R5–R7 earlier said voice is Phase 8 only | Your intent is an earlier milestone | OD-19, OD-20 |
| **K-13** | Earlier owner decision (2026-12-30, as recorded in this branch): microphone stays disabled and in Phase 8 | Proposed M5b places voice before M6 | OD-19. The earlier decision is changed only if you approve OD-19 |
| **K-14** | Phase 8 roadmap (TTS, wake word, interruption, VAD) vs the written-responses rule and PTT scope | Phase 8 contains speech output and listening modes your scope excludes | OD-22 |
| **K-15** | ADR-008 D9 names microphone capture as a future component in Phases 5–8 | Proposed M5b falls between M5 and M6, so the phase numbers in D9 would need to change | OD-19. D9 text is unchanged. If OD-19 is approved, a D9 wording amendment is needed |

This was not a line-by-line review. Treat that as a finding to confirm, not a guarantee.

## 5. Implementation sequence and dependencies

Work does not start until you approve the plan in writing (plan §12). Each step's exit gate must pass before the next.

| Step | Sprint or milestone | Work | Depends on | Blocked by |
|---|---|---|---|---|
| 0 | — | Owner decisions OD-01 to OD-23 | — | — |
| 1 | S1.1 | WI-1 migration with backup and rollback (A1-20); WI-5 catalogue; WI-6 routability gate. Schema change for `billing_consent` only after OD-02 | Plan approval | Plan approval. OD-02 for the schema part |
| 2 | S1.2 | WI-2 connections (OD-08 terms check); WI-3 models (OD-09); WI-4 primary and priority; WI-7 failover setting; WI-9 key destination; WI-10 UI | S1.1 | OD-08 (before WI-2 ships), OD-09 |
| 3 | S2 | Transport and `outcome_unknown` (in progress). WI-12 usage records (OD-16); WI-13 header capture | S1.2 for WI-12 | OD-16 for WI-12 |
| 4 | S3 | WI-6 Gemini adapter, mock contract suite | S2, S1.2 | — |
| 5 | S4 | WI-6 Groq and OpenRouter adapters; WI-8 candidate pipeline (proposal form); WI-9 billing labels and gates (OD-01, OD-05); WI-14; WI-15 (OD-15); WI-16 | S2, S3, OD-01, OD-05 | OD-01, OD-05 |
| 6 | S5 | WI-8 failover and automatic selection as proposals (OD-04, OD-07); circuits (OD-18); WI-18 switching dialog (OD-06); FO-1 to FO-13; OD-23 retries | S3, S4 | OD-01, OD-04, OD-07 |
| 7 | M5 | WI-19 orb indicator (usage); panel integration | WI-15 | — |
| 8 | **M5b (proposed)** | Push-to-Talk: capture state machine, local speech-to-text, text to Brain, V1–V8 | M4 Brain accepts text; M5 panel; OD-19, OD-20, OD-21 | OD-19, OD-20, OD-21 |
| 9 | M6 | Safe desktop actions, with its own approval | M5b | Separate approval |
| — | Each adapter | Owner-run live check (OD-11) before the adapter is marked available | Adapter merged | OD-11 |

**Rules that do not change:** nothing in S1.2 depends on S3 or later; no adapter's catalogue flag changes without its
contract suite; the failover engine does not land before the gates; `outcome_unknown` halts the logical request;
no key is sent to an unselected provider; the active selection never changes without confirmation once OD-01, OD-04
and OD-07 are approved; microphone capture never runs without a press.

## 6. Final review: exact changes made in this round

- **D6(b), automatic selection.** Accepted text unchanged. Proposal (ADR-008 D6(b) and D7 proposal, §4):
  mode (b) ranks alternatives and presents them; it never changes the active selection. Triggers are classified
  permitted failures, VERIFIED quota exhaustion, and an explicit user request. ESTIMATED usage never triggers.
- **D7, free and paid policy.** Accepted text unchanged. Proposal (§5): a request goes only to the selected model,
  connection and provider. Every switch needs confirmation, free or paid. Unknown pricing is shown as "may incur charges".
  Default action: Stop. No standing pre-approval in the MVP.
- **A1 failover behaviour.** §6.3 advance rows now read "propose". Enabled-mode rule added (proposed). FO-3 and FO-11
  reworded. FO-12 and FO-13 added. A1-21 updated to cover D6(b).
- **Voice roadmap and Phase 8.** New proposal `docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md`: milestone M5b, capture
  state machine, privacy, language acceptance, Windows behaviour, V1–V8. Phase 8 narrowing proposed (OD-22). README and
  PROJECT_STATUS roadmap rows updated to show the proposal, not an approved change.
- **Usage monitor.** Storage (SQLite), thresholds, admin and management keys (deferred), Gemini (deferred) recorded as
  proposed decisions. Usage §11 rewritten.
- **Product requirement traceability.** Plan §0: R5–R7 updated; R15–R16 updated; R17–R20 added (selection, confirmation,
  microphone, audio locality).
- **ADR-008.** Status line now separates the D6(b) and D7 proposal. No accepted text changed.
- **PR #18.** Title and body updated earlier. No change this round.

## 7. Approval requested

Please reply with one answer per decision (approve, amend or reject):

1. **OD-01 to OD-23**, or the subset you want to change. Decide **OD-01 and OD-07 together**, and **OD-04** with them.
2. **Q-D6-1 and OD-23**: confirm same-connection retries, including Q-R1 (5xx retries), Q-R2 (provisional limits) and Q-R3 (Retry-After beyond budget).
3. **Voice**: OD-19 to OD-22. OD-21 needs a separate dependency approval before M5b starts.
4. **Plan approval** (plan §12), with the answers above.

The shortest path to S1.1 is: approve the plan and OD-08 (terms check before WI-2 ships), OD-09, OD-10, OD-11, OD-12.
OD-01 and OD-07 decide whether the D7 and failover text is used.

**No implementation code, no M3 and no PR merge until you approve in writing.**
