# ADR-008 amendment proposal — D6(b) selection and D7 switching policy

- **Status: PROPOSED. NOT APPROVED.** Nothing in this document changes ADR-008 or any approved decision
  until the owner approves it in writing. The file name is kept for link stability; the scope is D6(b) and D7.
- **Amends:** ADR-008 D6(b) (automatic selection) and D7 (free/paid policy and switching). D1–D5, D6(a) and D8–D10 are not changed.
- **Raised by:** owner product decisions, 2026-12-30 (§1). The owner indicated agreement with the recommendations
  in this document on 2026-12-30. That is recorded as a **proposed decision**, not as final approval. Final approval
  requires implementation approval, as stated in §9.
- **Related:** [Amendment A1](../phase3/AMENDMENT-A1-multi-provider-failover.md) (A1-21 pending),
  [S0-03](../phase3/S0-03-selection-and-fallback.md), [S0-04](../phase3/S0-04-free-only-billing-threat-model.md),
  [Implementation plan](../phase3/IMPLEMENTATION-PLAN-A1.md) §11, [Owner approval package](../phase3/OWNER-APPROVAL-PACKAGE.md).

---

## 1. Owner product decisions (restated)

1. Skydive may use both free and paid models.
2. Never switch models or providers silently.
3. Ask for explicit user confirmation before switching, whether the alternative is free or paid.
4. Clearly disclose known pricing, and whether the alternative may incur charges.
5. If pricing or billing eligibility is unknown, disclose the uncertainty and ask before proceeding.
6. If no acceptable alternative exists, stop and explain.
7. `outcome_unknown` must never trigger an automatic retry or switch.
8. (2026-12-30, this round) The user-selected model/provider remains active. If it becomes unavailable or its quota
   is exhausted, Skydive presents alternatives. The user explicitly chooses whether to switch. Automatic failover
   cannot bypass this confirmation.

## 2. Accepted text (for comparison)

**D6 — Two selection modes.** (a) User-defined provider/model priority; (b) automatic selection by capability match,
billing eligibility, health and priority tie-break. Both modes pass the same hard gates (billing, capability,
quarantine) before scoring.

**D7 — Strict free-only default with no silent paid fallback.** `billing_consent: free_only | allow_credits | allow_paid`,
default `free_only`. `free_only` eligibility requires reliable, machine-verifiable evidence that the request cannot incur
a paid charge. User attestation never qualifies. Paid candidates are excluded before scoring. Failover to a higher-consent
candidate is an abort, never a step-up. `outcome_unknown` halts the logical request.

## 3. What conflicts

| Accepted text | Owner decision | Conflict |
|---|---|---|
| D6(b): automatic selection by health and priority | The selected model stays active. No silent change | Automatic selection can change the active candidate without a user step |
| D7: paid candidates excluded before scoring | Paid allowed with confirmation | Exclusion removes the option entirely |
| D7: higher-consent failover is an abort | Ask, then switch | Abort prevents a choice |
| A1 §6.3: automatic advance after failures (when enabled) | Never switch silently | Automatic advance is a silent switch |
| D7: user attestation never qualifies | Confirmation at the moment of switching is the consent | New consent point, distinct from attestation |

No conflict with `outcome_unknown`. It is kept in full.

## 4. Proposed replacement text: D6(b) (for review)

> **D6 (proposed amendment of mode (b)) — Selection modes.**
> (a) User-defined provider/model priority. Unchanged.
> (b) **Automatic candidate proposal.** When the active connection or model is unavailable, or a VERIFIED quota is
> exhausted, Skydive ranks the eligible alternatives by capability match, billing eligibility, health and priority
> tie-break, and presents the ranked list to the user. Mode (b) never changes the active model, connection or provider
> by itself.
> Both modes pass the same hard gates (billing, capability, quarantine) before ranking.

Rules that accompany D6(b) (proposed):

1. **The active selection stays.** The user-selected connection and model remain active. Priority changes, health
   changes and circuit changes do not change the active selection. "Set as primary" (A1-04) is a user action.
2. **Triggers for a proposal:** (i) a failure that S0-03 §4 permits to advance; (ii) a **VERIFIED** quota exhaustion
   (usage design §6); (iii) an explicit user request to find an alternative. **ESTIMATED** usage never triggers a proposal.
3. **Presentation.** Each candidate shows the D7 disclosure (§5, item 3). No candidate is pre-selected as "continue".
   The default action is **Stop**.
4. **Confirmation.** The request does not continue on a candidate until the user confirms that exact candidate.
5. **No candidates.** Stop and explain.
6. **`outcome_unknown`.** No proposal to retry, no switch. The only actions offered are to resolve the uncertainty or stop.
7. **Quarantined or circuit-open candidates** are not proposed. Authentication-blocked connections (A1-11b) are not proposed
   until the credential is replaced or revalidated.
8. **Deterministic order.** Ties are broken by the stable connection `id` (A1-06). The order is shown to the user.

## 5. Proposed replacement text: D7 (for review)

> **D7 (proposed) — Explicit confirmation for every switch, with disclosed billing.**
>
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
> 11. With failover enabled, an eligible failure produces a **proposal** immediately. The request does not continue
>     on the proposed candidate until the user confirms it.
> 12. A context-overflow error (A1-17) produces a proposal, not an automatic advance.
> 13. Billing consent is recorded per connection (Q-D7-2, option A). It never skips the confirmation in items 2–4.

## 6. Proposed decisions (recommendations applied)

| ID | Question | Proposed decision | Consequence |
|---|---|---|---|
| **OD-01 / Q-D7-1** | Approve the D6(b) and D7 text above | **Approve after final wording review** (this document is the wording to review) | Requires an ADR-008 amendment record and date. Until then the accepted text is operative |
| **OD-02 / Q-D7-2** | Meaning of `billing_consent` | **Option A**: display-only acknowledgement of paid use per connection; never skips confirmation | Stable schema. Per-connection record |
| **OD-03 / Q-D7-3** | Standing pre-approval for a named alternative | **No standing pre-approval in the MVP** | Every switch needs a prompt |
| **OD-04 / Q-D7-4** | With failover enabled, prompt per switch | **Prompt per switch** (§5 item 11) | Failover becomes "propose and wait" |
| **OD-05 / Q-D7-5** | Pricing source | **Dated, sourced pricing snapshots with expiry**. User-entered prices marked as such | Snapshots need maintenance. Expired labels read "unknown" |
| **OD-06 / Q-D7-6** | First-paid-use notice | **Yes**, once per connection | One notice and one flag per connection |
| **OD-23 / Q-D6-1** | Are same-connection retries automatic? (A1-19) | **Yes, under the failure policy**: only classified transient failures before any response bytes; bounded by config; never after `outcome_unknown`; never a switch | Retries stay on the same connection and do not require confirmation |

## 7. Documents that change if approved

| Document | Section | Change |
|---|---|---|
| ADR-008 | D6(b), D7 | Replace with §4 and §5 text. Record the amendment and date |
| S0-01 | `billing_consent` | Meaning per OD-02 |
| S0-03 | §2 Mode B, §4 failover table | Automatic selection becomes proposal (D6(b)). Advance becomes proposal |
| S0-04 | §2 P3, §4, §8 | P3 becomes disclosure before switch |
| S0-09 | S4 and S5 rows | Gate and switching wording |
| Amendment A1 | §6.3 rows, FO-3, FO-11, A1-07, A1-17, A1-19, A1-21 | Advance becomes proposal (see the text in the amendment §6.3, which now shows the proposed wording) |
| Implementation plan | §0 (R15 to R20), constraints, WI-8, WI-9, WI-18, §3, §5, §11 | Proposal and confirmation |
| Usage monitor | §5, §7, §8.3, §11 | Consistent with §4 and §5 |

Nothing in this list is changed until the owner approves §4 and §5.

## 8. Rejection path

If the owner rejects this proposal, D6(b) and D7 as accepted stay in force. Paid models remain unusable under `free_only`.
The product intent could then be pursued only through a separate proposal, for example an explicit `allow_paid` connection
with the confirmation rule in §5 still applied to every switch.

## 9. Approval status

- Owner direction recorded 2026-12-30: approve after final wording review; the recommendations in §6 are applied as
  **proposed decisions**.
- Not approved. ADR-008 remains unchanged until the owner approves in writing.
- Implementation approval is a separate step. This document does not authorise implementation.
