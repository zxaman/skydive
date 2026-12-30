# Final architecture review — exact proposed wording

- **Status: PROPOSED. NOT APPROVED.** Nothing in this document is accepted until the owner approves it in writing.
- **Date:** 2026-12-30. **Branch:** `arena/83f5be34-skydive` (documentation only).
- **Companion documents:** [ADR-008 D6(b) and D7 amendment proposal](../adr/ADR-008-D7-amendment-proposal.md),
  [Amendment A1](AMENDMENT-A1-multi-provider-failover.md), [OD-23 retry proposal](RETRY-SAFETY-PROPOSAL-OD-23.md),
  [OD-21 speech evaluation](../roadmap/SPEECH-ENGINE-EVALUATION.md), [owner approval package](OWNER-APPROVAL-PACKAGE.md),
  [voice proposal](../roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md).

---

## 1. ADR-008 D6(b) — selection mode (b)

**Accepted text (operative until approved otherwise):**
> **D6 — Two selection modes.** (a) User-defined provider/model priority; (b) automatic selection by capability match,
> billing eligibility, health and priority tie-break. Both modes pass the same hard gates (billing, capability,
> quarantine) before scoring.

**Proposed replacement text (not approved):**
> **D6 (proposed amendment of mode (b)) — Selection modes.**
> (a) User-defined provider/model priority. Unchanged.
> (b) **Automatic candidate proposal.** When the active connection or model is unavailable, or a VERIFIED quota is
> exhausted, Skydive ranks the eligible alternatives by capability match, billing eligibility, health and priority
> tie-break, and presents the ranked list to the user. Mode (b) never changes the active model, connection or provider
> by itself.
> Both modes pass the same hard gates (billing, capability, quarantine) before ranking.

**Accompanying rules (proposed):**
1. The active selection stays. Priority, health and circuit changes do not change it. "Set as primary" is a user action.
2. Triggers for a proposal: (i) a failure that S0-03 §4 permits to advance; (ii) a VERIFIED quota exhaustion; (iii) an
   explicit user request. ESTIMATED usage never triggers a proposal.
3. Each candidate shows the D7 disclosure. No candidate is pre-selected. The default action is **Stop**.
4. The request does not continue on a candidate until the user confirms that exact candidate.
5. No candidates: stop and explain.
6. `outcome_unknown`: no proposal to retry or switch. Only "resolve the uncertainty" or "stop".
7. Quarantined and circuit-open candidates are not proposed. Authentication-blocked connections (A1-11b) are not
   proposed until the credential is replaced or revalidated.
8. Ties are broken by the stable connection `id` (A1-06). The order is shown.

---

## 2. ADR-008 D7 — billing and switching policy

**Accepted text (operative until approved otherwise):**
> **D7 — Strict free-only default with no silent paid fallback.** `billing_consent: free_only | allow_credits | allow_paid`,
> default `free_only`. `free_only` eligibility requires reliable, machine-verifiable evidence that the request cannot
> incur a paid charge. User attestation never qualifies. Paid candidates are excluded before scoring. Failover to a
> higher-consent candidate is an abort, never a step-up. `outcome_unknown` halts the logical request.

**Proposed replacement text (not approved):**
> **D7 (proposed) — Explicit confirmation for every switch, with disclosed billing.**
> 1. Skydive may use free and paid models.
> 2. A request is sent only to the model, connection and provider the user selected. Any switch to another model,
>    connection or provider requires an explicit confirmation from the user before the request is sent. This applies
>    whether the target is free or paid, and whether the switch is proposed by D6(b), by failover, or by a context rule.
> 3. The confirmation discloses: the target provider, connection label and model; the billing class and its source and
>    date; whether the request may incur charges (`no`, `possibly`, or `unknown`); and the reason for the switch.
> 4. Unknown or stale pricing is shown as "unknown — may incur charges". It is never shown as free. Such a switch still
>    requires confirmation.
> 5. The default action is **Stop**. There is no automatic acceptance and no timeout approval. No standing pre-approval
>    in the MVP (Q-D7-3).
> 6. If no acceptable alternative exists, the request stops and the reason is shown. Nothing is sent.
> 7. `outcome_unknown` never triggers a retry, a switch or a failover. The only offered actions are to resolve the
>    uncertainty or to stop (S0-07 §3).
> 8. User cancellation aborts immediately (A1-10).
> 9. A key is sent only to the provider selected for its connection, including after a confirmed switch (A1-13).
> 10. With failover disabled (default), no switch is proposed. Same-connection retries follow A1-19 and are not switches.
> 11. With failover enabled, an eligible failure produces a **proposal** immediately. The request does not continue on
>     the proposed candidate until the user confirms it.
> 12. A context-overflow error (A1-17) produces a proposal, not an automatic advance.
> 13. Billing consent is recorded per connection (Q-D7-2, option A). It never skips the confirmation in items 2–4.

**What changes in practice:** the accepted D7 excludes paid candidates before scoring and aborts on step-up. The
proposal keeps paid models available, but only after confirmation that discloses the billing class. The owner's
direction on paid and free use requires this change. Under ADR-008 governance, it is not operative until approved.

---

## 3. Amendment A1 — failover behaviour

**Accepted (approved) A1 items relevant here:** A1-07 (`failover.enabled`, default `false`), A1-10 (user cancellation
aborts), A1-11 (circuit values provisional), A1-11b (authentication blocked until replacement or revalidation), A1-13
(key destination), A1-17 (context rule: larger window only, and all gates), A1-19 (same-connection retries when
disabled; no other connection; no retry after `outcome_unknown`).

**Pending: A1-21.** Before the owner's 2026-12-30 product decision, §6.3 allowed automatic advance after `AuthError`,
after `ContextTooLargeError`, and after failures when failover was enabled. This proposal changes those rows.

**Proposed §6.3 table (replaces the advance wording; other rows unchanged):**

| Outcome | Proposed action | Basis |
|---|---|---|
| `UserCancelled` | **Abort immediately.** No retry, advance or circuit change. | A1-10 (approved) |
| `AuthError` (401/403) | Connection circuit stays open until the credential is replaced or revalidated. **Propose** another configured connection; the user confirms. | A1-11b, A1-21 (pending) |
| `InvalidRequestError`, permanent | Surface. No advance. | S0-03, S0-08 |
| `ContextTooLargeError` | **Propose** only a candidate with a larger known window **and** that passes all other capability and billing gates; the user confirms. Otherwise surface. | A1-17, A1-21 (pending) |
| `outcome_unknown = True` | **Halt the whole logical request.** No retry, no advance. | S0-03 §5, S0-07 §3 |
| `ContentFilterError`, `ModelUnavailableError`, `UnexpectedRedirectError`, billing 402, paid-feature and credit-spend errors | No advance. | S0-03 §4 |

**Enabled-mode rule (proposed under A1-21):** when failover is enabled, an eligible failure produces a **ranked proposal**
immediately. The request does not continue on any candidate until the user confirms that candidate. Stop is the default.
The active selection stays unchanged until then.

**Same-connection retries (OD-23 proposal, [RETRY-SAFETY-PROPOSAL-OD-23.md](RETRY-SAFETY-PROPOSAL-OD-23.md)):**
retry only the classes in its §3 (`RateLimitError` with a rate-limit code, proven non-delivery
`TimeoutError`, transient `CredentialReadError`). **`ServerError` (5xx) is not retried and halts as uncertain** (revision 2, Q-R1). Never after `outcome_unknown`, never after cancellation, never after a
streamed byte, never to another connection.

**Failover test IDs (proposed):** FO-12 (no attempt on another candidate before confirmation), FO-13 (selection unchanged
by priority, health or circuit changes until confirmation), FO-3 and FO-11 as reworded.

---

## 4. Product requirement traceability

Source: [IMPLEMENTATION-PLAN-A1 §0](IMPLEMENTATION-PLAN-A1.md). Status after this review:

| ID | Requirement | Where it is represented | Status |
|---|---|---|---|
| R1 | Fully local Windows desktop application | ADR-008; plan §0; architecture check §5 | Preserved (accepted) |
| R2 | User-owned keys, sent directly from the PC | ADR-008 D2/D3; A1-13 | Preserved (accepted) |
| R3 | No mandatory Skydive backend, account or cloud data | ADR-008; plan §0 | Preserved (accepted) |
| R4 | Text input | Current app and README | Preserved |
| R5 | Multilingual voice input (English, Hindi, Hinglish) | Voice proposal V7; OD-21 evaluation | **Proposed, not approved**; engine not chosen |
| R6 | Push-to-Talk | Voice proposal §3; M5b | **Proposed, not approved** (OD-19, OD-20) |
| R7 | Written AI responses only | Voice proposal §1; OD-22 | **Proposed, not approved**; Phase 8 text still lists TTS until OD-22 |
| R8 | Screen observation | Roadmap Phase 6 | Preserved as roadmap; not Phase 3 |
| R9 | Mouse and keyboard interaction | Roadmap Phase 5 | Preserved as roadmap; not Phase 3 |
| R10 | Task execution | Roadmap Phase 5 and 9; ADR-008 D9 | Preserved as roadmap; not Phase 3 |
| R11 | Verification of results | Roadmap Phase 6 | Preserved as roadmap; not Phase 3 |
| R12 | Application and browser interaction | Roadmap Phase 5 and 6 | Preserved as roadmap; not Phase 3 |
| R13 | Error handling and recovery for tasks | Roadmap; plan §0 | Preserved as roadmap; Phase 3 covers request errors only |
| R14 | Permission and security boundaries | ADR-008 D9; A1-13 | Preserved (accepted for Phase 3 scope) |
| R15 | Explicit permission before any model, connection or provider switch | D7 proposal item 2; A1-21 | **Proposed, not approved** |
| R16 | No automatic retry or switch after `outcome_unknown` | S0-03 §5; A1-19; D7 proposal item 7 | Preserved (accepted) |
| R17 | Selected model stays active; alternatives are presented | D6(b) proposal rule 1 | **Proposed, not approved** |
| R18 | Automatic failover cannot bypass user confirmation | A1-21; FO-12 | **Proposed, not approved** |
| R19 | Microphone is never open continuously; closed before AI processing; not reopened automatically | Voice proposal §4 (state machine) | **Proposed, not approved** |
| R20 | Audio stays local; no audio sent to a provider | Voice proposal §4; OD-21 §5 | **Proposed, not approved** |

**Gaps stated plainly:**
- R5 and R20 are **design only**. No speech engine is chosen. Hinglish accuracy is unmeasured for every candidate.
- R6 and R19 depend on M5b, which is unapproved. Until then the microphone stays disabled.
- R8–R12 are roadmap items. They are intentionally not in Phase 3.
- Retry numbers (OD-23) are provisional.

---

## 5. Architecture check (local-first)

Components that **assume a remote service**, named explicitly:

| Component | Remote dependency | Status |
|---|---|---|
| LLM providers (OpenAI now; Gemini, Groq, OpenRouter later) | Called directly from the PC with the user's own key. Not a Skydive backend | Accepted (ADR-008 D2/D3) |
| Provider model lists and usage APIs | Same as above | Accepted; usage is optional and per connection |
| OpenAI Admin key usage (optional) | Admin key on the user's PC, never used for model calls | Proposed, optional (OD-14) |
| Speech model download (proposed) | Hugging Face on first use, unless the owner supplies the model folder | **New outbound host. Pending Q-V3** |
| Speech recognition at run time | None. Local only (R20) | Proposed |

No Skydive-hosted API, account, cloud database, sync or remote task service appears in any proposal here. The architecture
is consistent with ADR-008 and the binding local-first rule. The one new outbound host (model download) must be approved.

---

## 6. Checks run for this review (Linux sandbox, not Windows)

- Relative links in the 5 Markdown files changed in this round: **0 broken**.
- `tests/unit/test_architecture_consistency.py`: **49 passed**, including checks that the D6(b) and D7 wording here equals the proposal text, that OD-21 selects nothing and adds no speech dependency, and that the retry limits match the S0-01 defaults.
- Full unit suite: **1506 passed, 5 skipped, 12 failed, 1 error**. All 12 failures and the 1 error are `libGL.so.1` import failures in this sandbox (Qt tests). No other failure.
- `ruff check src tests`: passed. `mypy src`: no issues in 40 files.
- `src/` and `pyproject.toml`: unchanged from HEAD.
- Mocked tests only. No live network calls, no real keys. No Windows run.

## 7. Decisions needed from the owner

1. Approve or amend D6(b) and D7 (OD-01), and A1-21 (OD-07). Decide them together, with OD-04.
2. Confirm the retry rules (revision 2) and open points Q-R1 to Q-R5 (OD-23). Q-R1 now means: 5xx is uncertain, no retry.
3. Choose the speech engine direction (OD-21): Option A recommended, dependency approval after your review.
4. Confirm the model download method (Q-V3) and the output script policy (Q-V1).
5. Decide the voice placement and scope (OD-19, OD-20, OD-22).

**No implementation, no M3, no merge, and no change to `main` until you approve in writing.**
