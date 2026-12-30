# ADR-008 D7 — Amendment proposal (Explicit confirmation for every switch; disclosed billing)

- **Status: PROPOSED. NOT APPROVED.** Nothing in this document changes ADR-008 or any approved decision
  until the owner reviews and approves it in writing.
- **Amends:** ADR-008 D7 only. D1–D6 and D8–D10 are not changed.
- **Raised by:** owner product decision, 2026-12-30 (see §1).
- **Related:** [Amendment A1](../phase3/AMENDMENT-A1-multi-provider-failover.md) (A1-21 pending),
  [S0-03](../phase3/S0-03-selection-and-fallback.md), [S0-04](../phase3/S0-04-free-only-billing-threat-model.md),
  [Implementation plan](../phase3/IMPLEMENTATION-PLAN-A1.md) §11, [Owner approval package](../phase3/OWNER-APPROVAL-PACKAGE.md).

---

## 1. Owner product decision (verbatim requirements)

The owner's 2026-12-30 instructions, restated without change:

1. Skydive may use both free and paid models.
2. Never switch models or providers silently.
3. Ask for explicit user confirmation before switching, whether the alternative is free or paid.
4. Clearly disclose known pricing, and whether the alternative may incur charges.
5. If pricing or billing eligibility is unknown, disclose the uncertainty and ask before proceeding.
6. If no acceptable alternative exists, stop and explain.
7. `outcome_unknown` must never trigger an automatic retry or switch.

## 2. The current D7 text (as accepted)

D7 is "Strict free-only default with no silent paid fallback". In summary, the accepted text:

- Each connection carries `billing_consent: free_only | allow_credits | allow_paid`, default `free_only`.
- `free_only` eligibility requires reliable evidence that the request cannot incur a paid charge. User
  attestation alone never qualifies. Unknown, stale or unverifiable pricing always blocks.
- Paid or credit-consuming candidates are excluded before scoring.
- Failover to a higher-consent candidate is an abort, never an automatic step-up.
- `outcome_unknown` halts the entire logical request, with no automatic retry and no automatic failover.

## 3. What conflicts

| Current D7 | Owner decision | Conflict |
|---|---|---|
| Paid candidates are excluded before scoring under `free_only` | Skydive may use paid models | Exclusion removes the paid option entirely |
| Higher-consent failover is an abort | Ask the user, then switch | Abort is stricter than needed, and it cannot offer the user a choice |
| Automatic cross-provider failover is not allowed after `outcome_unknown` | Same | **None.** Kept |
| Automatic advance after classified failures (A1 §6.3, when failover is enabled) | Never switch silently | Automatic advance is a silent switch |
| User attestation never qualifies for `free_only` | Explicit confirmation is the consent | Confirmation at the moment of switching is new and is distinct from pre-attestation |

## 4. Proposed replacement text (for review)

> **D7 (proposed) — Explicit confirmation for every switch, with disclosed billing.**
>
> 1. Skydive may use free and paid models.
> 2. A request is sent only to the model, connection and provider the user selected. Any switch to another
>    model, connection or provider requires an explicit confirmation from the user before the request is
>    sent. The rule applies whether the target is free or paid.
> 3. The confirmation discloses: the target provider, connection label and model; the billing class and its
>    source and date; whether the request may incur charges (`no`, `possibly`, or `unknown`); and the reason
>    for the switch.
> 4. Unknown or stale pricing is shown as "unknown — may incur charges". It is never shown as free. Such a
>    switch still requires confirmation.
> 5. The default action in the confirmation is **Stop**. There is no automatic acceptance and no timeout
>    approval. A standing pre-approval is not part of this decision (§6, Q-D7-3).
> 6. If no acceptable alternative exists, the request stops and the reason is shown. Nothing is sent.
> 7. `outcome_unknown` never triggers a retry, a switch or a failover. The only offered actions are to resolve
>    the uncertainty or to stop (S0-07 §3).
> 8. User cancellation aborts immediately (A1-10).
> 9. A key is sent only to the provider selected for its connection, including after a confirmed switch (A1-13).
> 10. With failover disabled (default), no switch is proposed. Safe same-connection retries follow A1-19.
> 11. With failover enabled, a classified failure produces a proposal to switch. The request does not continue
>     on the proposed candidate until the user confirms.
> 12. A context-overflow error (A1-17) produces a proposal, not an automatic advance.
> 13. Billing consent is recorded per connection (see Q-D7-2). It never skips the confirmation in items 2–4.

## 5. Consequences

- **Gains:** the owner's product intent (free and paid models) is available, and no switch is silent.
- **Costs:** failover no longer recovers unattended. Each switch needs a user action. The UI needs a
  confirmation dialog for every candidate (WI-18).
- **Pricing evidence changes role.** It labels a candidate (free, may charge, unknown). It no longer decides
  whether the candidate can be used. The blocking issue in plan §11.1 changes accordingly: S4 can start once
  the labels are implemented, but "known free" labels still need verified evidence (S0-04 §4).
- **Unchanged:** `outcome_unknown` halt; key destination; redaction; capability refutation rules; the
  request-continuity boundary (S0-07); the Phase 3 / Phase 4 boundary.
- **Risk:** a user confirms a paid switch without understanding it. *Mitigation:* the dialog shows the billing
  class and source, uses plain wording ("may be charged"), and defaults to Stop.

## 6. Owner sub-decisions required

| ID | Question | Recommended | Consequence of the recommendation |
|---|---|---|---|
| **Q-D7-1** | Accept the replacement text in §4 as the D7 amendment | Approve, after review | Requires an ADR-008 amendment record. Until then D7 as accepted remains in force |
| **Q-D7-2** | What does `billing_consent` mean after the change? (A) display-only acknowledgement of paid use for a connection, never skipping confirmation; (B) remove the field; (C) keep a hard gate that blocks paid switches unless acknowledged | **A** | A keeps the schema stable (S0-01) and gives the user a per-connection record. B is simpler but removes that record. C is stricter than the owner's request and reintroduces the block the owner removed |
| **Q-D7-3** | Standing pre-approval for a named alternative (e.g., "always fall back to a specific free model") | **No** in MVP | Without it, every switch needs a prompt. With it, a silent-looking path returns, which conflicts with the directive |
| **Q-D7-4** | With failover enabled, prompt for each switch, or allow pre-listed candidates? | **Prompt for each switch** | Consistent with Q-D7-3. Failover becomes "suggest and wait" |
| **Q-D7-5** | Source of pricing disclosures: user-entered only, or documented snapshots with date and expiry? | **Documented snapshots** with date and expiry, plus user-entered prices marked as such | Snapshots need maintenance. The 24-hour TTL in the S0-09 §5 note must be checked against a confirmed pricing source before use (B2 record) |
| **Q-D7-6** | Ask the user when a paid model is about to be used for the first time on a connection? | **Yes**, a one-time notice per connection | Adds one step. Improves disclosure |

## 7. Documents that change if approved

| Document | Section | Change |
|---|---|---|
| ADR-008 | D7 | Replace with §4 text. Record the amendment and date |
| S0-01 | `billing_consent` description | Meaning per Q-D7-2 |
| S0-03 | §2 Mode A, §4 failover table | Higher-consent abort becomes a prompt. Automatic advance becomes a proposal |
| S0-04 | §2 P3 (exclusion before ordering), §4 pricing evidence, §8 tests | P3 becomes disclosure before switch. Tests change accordingly |
| S0-09 | S4 and S5 rows | Gate wording changes |
| Amendment A1 | §6.3 rows, FO-3, FO-11, A1-07, A1-17, A1-19 | Automatic advance replaced by confirmation. A1-21 status updated |
| Implementation plan | §3, §5, §11 item 1, WI-8, WI-9, WI-18 | Gate becomes disclosure and confirmation |
| Usage monitor | §5, §7, §8.3, §11 items 4–5 | Consistent with §4 |

Nothing in this list is changed until the owner approves §4.

## 8. Rejection path

If the owner rejects this proposal, D7 as accepted stays in force. Paid models remain unusable under
`free_only`. The owner's product intent would then be implemented only through an explicit `allow_paid`
connection, with the confirmation rule in §4 still applied to every switch. That would need a separate
proposal.
