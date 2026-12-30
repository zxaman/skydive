# Owner approval checklist — OD-01 to OD-23, Q-R, Q-V, and sprint gates

- **Date:** 2026-12-30. **Branch:** `arena/83f5be34-skydive`. **Status:** nothing on this page is approved. Every
  recommendation is a **proposal**. Tick one option per row and return the page.
- **Read with:** [owner approval package](OWNER-APPROVAL-PACKAGE.md) (full text),
  [retry proposal (revision 2)](RETRY-SAFETY-PROPOSAL-OD-23.md), [speech evaluation](../roadmap/SPEECH-ENGINE-EVALUATION.md),
  [S1.1 brief](S1.1-IMPLEMENTATION-BRIEF.md), [final architecture review](FINAL-ARCHITECTURE-REVIEW.md).
- **Key:** "Blocks" means the decision must be made before the named work starts. "Changes accepted text" means it
  changes text that is already accepted or approved.

## Part 1 — Architecture and policy decisions (OD-01 to OD-07)

| ID | Decision | Recommendation | Blocks | Changes accepted text? | Your answer |
|---|---|---|---|---|---|
| **OD-01** | Approve the ADR-008 D6(b) and D7 amendment wording | Approve after final review | S4, S5 | **Yes**: D6(b), D7 | ☐ Approve ☐ Amend ☐ Reject |
| **OD-02** | `billing_consent` meaning (Q-D7-2) | Option A: display-only acknowledgement of paid use per connection. Never skips confirmation | S1.1 schema part, only if OD-01 is approved | Yes, only with OD-01 | ☐ A ☐ Other ☐ Reject |
| **OD-03** | Standing pre-approval for a named alternative (Q-D7-3) | No standing pre-approval in the MVP | Before S5 exit | No | ☐ Accept ☐ Amend |
| **OD-04** | Selection and failover behaviour (Q-D7-4) | Prompt per switch; selected model stays active; ranked alternatives shown | S5 design | Yes, with OD-01 | ☐ Approve ☐ Amend ☐ Reject |
| **OD-05** | Pricing label source (Q-D7-5) | Dated, sourced snapshots with expiry; user-entered prices marked | S4 labels | No | ☐ Accept ☐ Amend |
| **OD-06** | First-paid-use notice (Q-D7-6) | Yes, once per connection | S5 UI | No | ☐ Accept ☐ No |
| **OD-07** | Approve A1-21: user confirmation replaces automatic advance in A1 §6.3 | Approve together with OD-01 and OD-04 | S5 | **Yes**: A1-07, A1-17, A1-21 wording | ☐ Approve ☐ Amend ☐ Reject |

## Part 2 — Configuration, accounts and selection (OD-08 to OD-12)

| ID | Decision | Recommendation | Blocks | Changes accepted text? | Your answer |
|---|---|---|---|---|---|
| **OD-08** | More than one account per provider | Allow, **subject to provider terms verified first** (not yet verified) | S1.2 WI-2 (terms must be verified) | No | ☐ Accept ☐ Amend |
| **OD-09** | Custom model IDs on a connection | Allow. An unavailable ID fails with `ModelUnavailableError` and no failover | S1.2 WI-3 | No | ☐ Accept ☐ Amend |
| **OD-10** | Branch and PR for implementation | Continue on `arena/83f5be34-skydive` | No | No | ☐ Accept ☐ Amend |
| **OD-11** | Owner live check per adapter with the owner's key | Required for every adapter before it is marked available | Marking an adapter available. Not code | No | ☐ Accept ☐ Amend |
| **OD-12** | B2 scope and ADR-008 acceptance scope | Keep S0 "Draft". Do not infer B2 approval. Owner states the approval scope | Plan approval record. See C-3 | No | ☐ Confirm Draft ☐ Approve scope ☐ Other |

## Part 3 — Usage monitor (OD-13 to OD-18)

| ID | Decision | Recommendation | Blocks | Changes accepted text? | Your answer |
|---|---|---|---|---|---|
| **OD-13** | Usage monitor scope and sprints | Accept WI-12 to WI-16 in S2 and S4; WI-18 in S5; WI-19 in M5; WI-17 deferred | Usage work only | No | ☐ Accept ☐ Amend |
| **OD-14** | Admin key (OpenAI) and management key (OpenRouter balance) | Defer. Optional, not needed for MVP | No | No | ☐ Accept ☐ Amend |
| **OD-15** | Warning thresholds | 70 / 80 / 90 / 100. Bounds 50–100, strictly increasing | S4 only | No | ☐ Accept ☐ Amend |
| **OD-16** | Usage record storage | Local SQLite via standard-library `sqlite3` | WI-12 in S2 | No | ☐ Accept ☐ Other |
| **OD-17** | Gemini Cloud Monitoring as a usage source | Defer. Out of MVP | No | No | ☐ Accept ☐ Amend |
| **OD-18** | Circuit-breaker values | Keep PROVISIONAL. Confirm with implementation tests before S5 exit | S5 exit | No | ☐ Accept ☐ Amend |

## Part 4 — Retry and uncertain outcomes (OD-23 and Q-R)

| ID | Decision | Recommendation | Blocks | Your answer |
|---|---|---|---|---|
| **OD-23** | Same-connection retries (A1-19): exact classes, limits, and no retry after uncertain outcome | Approve revision 2: retry only pre-send non-delivery (category A) and rate-limit admission (category E, Q-R1b). Halt on 5xx and post-send uncertainty (category C). No idempotent retry until a provider documents it (category B) | S2 call path; S5 proposals | ☐ Approve ☐ Amend ☐ Reject |
| **Q-R1** | Treat 5xx and 529 as **uncertain** (no retry, halt, no switch)? | **Yes**. This revokes the revision 1 proposal | S2 | ☐ Yes ☐ No (accepts duplicate-charge risk in writing) |
| **Q-R1b** | Treat 429 with a rate-limit code as an admission rejection (retry allowed)? | **Yes**, rate-limit code only. This is an assumption, not a provider guarantee | S2 | ☐ Yes ☐ No (no retry on any 429) |
| **Q-R2** | Accept the provisional retry limits (3 attempts, 30 s budget, 0.5 s base, 8 s cap) | Yes, provisional until tested | S2 | ☐ Yes ☐ Amend |
| **Q-R3** | Surface instead of waiting when `Retry-After` exceeds the budget | Yes | S2 | ☐ Yes ☐ No |
| **Q-R4** | After an uncertain outcome, offer "send again as a new request" as a labelled user action | Yes, with a possible-duplicate label and D7 confirmation | S2 UI | ☐ Yes ☐ No |
| **Q-R5** | Send an optional `X-Client-Request-Id` per attempt, for support correlation only | Yes | S2 | ☐ Yes ☐ No |

**Consequence to note:** the S2 Slice 1 code on this branch still encodes revision 1 (`ServerError` retried, then advanced).
Approving Q-R1 means that code is corrected in S2 (see C-1).

## Part 5 — Voice and speech (OD-19 to OD-22, Q-V)

| ID | Decision | Recommendation | Blocks | Your answer |
|---|---|---|---|---|
| **OD-19** | Add M5b, Push-to-Talk, between M5 and M6 | Accept as proposed | Not Phase 3. Required before M5b | ☐ Accept ☐ Amend ☐ Reject |
| **OD-20** | First voice release scope: Push-to-Talk, multilingual speech-to-text (English, Hindi, Hinglish), written responses only | Accept | Not Phase 3. Required before M5b | ☐ Accept ☐ Amend |
| **OD-21** | Speech engine and audio dependency | **Not chosen.** Recommendation: faster-whisper (MIT). `small` as the CPU default; `large-v3-turbo` as an option after the Windows benchmark. No install until approved | M5b implementation | ☐ Choose faster-whisper ☐ Other ☐ Defer |
| **OD-22** | Phase 8 narrowing: remove TTS, wake word, interruption and VAD from product scope | Accept | Not Phase 3 | ☐ Accept ☐ Amend |
| **Q-V1** | Hinglish output script policy: keep the recogniser's script, no transliteration | Yes | M5b | ☐ Yes ☐ Other |
| **Q-V2** | Owner PC hardware (GPU or CPU only; RAM) for the speech benchmark | Owner provides | M5b benchmark | ☐ Provided: ________ |
| **Q-V3** | Speech model download: explicit, user-initiated, with size and host shown (Hugging Face, new outbound host) | Yes. No silent download | M5b; network architecture check | ☐ Explicit download ☐ Operator-supplied model folder |

## Part 6 — Sprint gates and implementation sequence

| ID | Decision | Recommendation | Your answer |
|---|---|---|---|
| **C-1** | Correct the S2 Slice 1 code (`classifier.py`) for `ServerError` (Q-R1) **and** `AuthError` automatic advance (A1-21, pending) | Correct `ServerError` in S2 slice 2 after S1.1. Change `AuthError` to a proposal after A1-21 is decided | ☐ Agree ☐ Amend |
| **C-2** | S1.1 rewrites `test_provider_roles.py` as migration assertions (the plan defers it to S1.2) | Yes | ☐ Agree ☐ Amend |
| **C-3** | S0 gate: S0-09 says S1 must not begin until the S0 set is explicitly approved | **Owner decides.** Either approve the S0 set, or state in writing that S1.1 may start under the approved plan. This is not inferred from B2 | ☐ Approve S0 ☐ Waive for S1.1 in writing ☐ Hold |
| **C-4** | Sequence after approval | S1.1 (WI-1, WI-5, WI-6 gate) → S1.2 (WI-2, WI-3, WI-4, WI-7, WI-9, WI-10) → S2 (transport, classifier correction) → S3 → S4 → S5. M3 and M5b remain separate | ☐ Accept ☐ Amend |

## Part 7 — Known contradictions to resolve with this checklist

| ID | Contradiction | Resolution in this checklist |
|---|---|---|
| K-A | Retry revision 1 retried 5xx; the speech and failover docs assume safe uncertainty handling | Q-R1 |
| K-B | S2 Slice 1 code retries 5xx and advances on `AuthError` | C-1 |
| K-C | S0-09 requires S0 approval before S1; PROJECT_STATUS reports S2 slice 1 code on this branch | C-3 and C-4 |
| K-D | Plan defers `test_provider_roles.py` to S1.2, but S1.1 removes `role` | C-2 |
| K-E | Owner package OD-23 placed retries in S5 only | Corrected to S2 (call path) and S5 (proposals) |

## Part 8 — What is not yet decided

- No speech engine dependency has been chosen or installed (OD-21).
- No provider idempotency path is enabled. None is verified for Phase 3 (retry §4).
- Provider terms for multiple accounts are not verified (OD-08).
- Gemini and Groq key formats and idempotency are not verified by primary source.
- The Windows behaviour of every component is **not** verified. No Windows run has been made for this round.

## Part 9 — Sign-off

- Approved items: ______________________________________________
- Amended items (write the change): ______________________________
- Rejected items: ______________________________________________
- Owner name and date: ______________________________________

**Implementation starts only after this sign-off is returned in writing. Until then, nothing in this checklist is
approved, and no code is written.**
