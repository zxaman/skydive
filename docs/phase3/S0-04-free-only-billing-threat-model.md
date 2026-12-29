# S0-04 — Free-only billing policy and threat model

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D7.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Principle

**The application must never silently incur paid charges — during ordinary
calls or automatic fallback.** Free-only is the default on every connection
(`billing_consent = "free_only"`). The control set is deliberately split
into two layers that must not be conflated:

- **PREVENTIVE** — runs *before any byte is sent*. These controls are the
  guarantee.
- **DETECTIVE** — runs *after a response*. These bound damage; they are
  **not** presented as prevention.

## 2. Preventive controls (P1–P7)

| # | Control | Mechanism |
|---|---|---|
| P1 | Consent ladder | `billing_consent: free_only → allow_credits → allow_paid` per connection; evaluated from config on every selection; default `free_only` |
| P2 | Freshness + request-level eligibility gate | `free_only` eligibility requires **reliable evidence that the selected request cannot incur a paid charge**, re-evaluated **before every attempt** (initial, retry, resume, failover). Model pricing metadata is *necessary but not sufficient* — account billing configuration, free-quota-exhaustion behavior and paid-credit consumption must also be established (§4). Missing/stale/unverifiable evidence → **fail closed: connection blocked** (`billing_unverified`). **Unreportable** model cost visibility blocks *unless* a machine-verified, enforceable zero-spend ceiling (P5) provides that proof; **user attestation alone never qualifies**; account-level uncertainty, paid-credit consumption risk and unenforceable limits always block |
| P3 | Candidate-list exclusion | Under `free_only`, paid/unknown/credit-consuming candidates are removed **before scoring** — failover structurally cannot reach them |
| P4 | Egress assert | Immediately before dispatch: paid candidate under `free_only` ⇒ `PaidFeatureDisabledError` **pre-send**. Defense-in-depth: mutation P3 away ⇒ P4 still blocks (mutation-tested) |
| P5 | Provider-enforced **zero-spend** ceiling | Qualifies for `free_only` **only if it demonstrably prevents paid charges**: a *verified* **zero**-spend ceiling that the provider enforces **before** paid usage can occur. A **positive** spending ceiling (e.g. $10/day) is **not** zero-cost protection and does not qualify. Verification is machine-read from provider reporting — **a user-attested cap is not sufficient evidence** |
| P6 | Quota circuit | Free-tier remaining-quota headers tracked; remaining ≈ 0 ⇒ connection cooled until `reset` (prevents futile hammering; no money involved). **If exhaustion behavior can fall through to paid usage or paid credits, the connection fails P2 and is blocked under `free_only`** (§5) |
| P7 | No-silent-upgrade | Failover to a higher-consent candidate is an **abort**, never an automatic step-up; consent changes apply only as explicit future config, re-evaluated per request |

## 3. Detective controls (D1–D3) — damage bounding only

| # | Control | Mechanism |
|---|---|---|
| D1 | Observed-cost tripwire | Where the **profile-derived** `cost_visibility` is `full`: observed `cost > 0` on a `free_only` connection ⇒ freeze (`paid_detected`), exclude, alert. Positive reported cost **confirms a cost event** (its messages/events may say so). **Detection only — it cannot prevent charges already incurred**; exposure is bounded only where a P5 zero-spend ceiling is in force, otherwise it stays open until detected |
| D2 | Billing-error feed | `402` / `insufficient_balance` class ⇒ same freeze + classification input — a **billing/account safety event that does not prove a charge occurred**; freeze and exclusion identical to D1, but user-facing messages and audit events must **not** claim a confirmed charge without D1-style evidence |
| D3 | Dispatch audit | Per-attempt log (connection, model, time, outcome) for post-hoc review — metadata only, never prompt bodies |

## 4. Pricing evidence, account-level safety and provider-specific uncertainty

**`cost_visibility` is provider-profile-derived** (not a config field —
S0-01 §2): `full` only where the provider actually returns per-response
cost fields; `none` otherwise. The generic `openai-compat` profile defaults
to `none` and stays `none` unless reliable cost reporting is established
and validated for that endpoint.

**Evidence sources** (each a `PricingClaim` with `verified_at` TTL):

1. `provider_metadata` — model-level pricing (e.g. OpenRouter `:free`
   variants; partial elsewhere). **Necessary but not sufficient**: pricing
   for a model says nothing about whether *the account* can incur charges.
2. `provider_side_cap` — machine-verified **zero**-spend ceiling with
   pre-usage enforcement (P5). A user attestation of a cap may be recorded
   as a claim but is **not** independent verification and never grants
   eligibility.
3. `observed_cost` — post-hoc, detective (D1); confirms or contradicts,
   never prevents.

**Account-level factors that must also be established** (review finding 1):

- **Account billing configuration** — tier, auto-upgrade settings, whether
  the account can be billed at all (machine-readable where the provider
  exposes it; otherwise unestablished ⇒ blocked);
- **Free-quota exhaustion behavior** — if exhaustion can *fall through* to
  paid usage or paid credits (§5), the connection is not `free_only`-eligible;
- **Paid-credit consumption** — usable credits that could be spent fail
  eligibility under `free_only` (credits are money, §5).

**Eligibility rule:** `free_only` may dispatch only when evidence
establishes that **the selected request cannot incur a paid charge** —
model-level free pricing *and* account-level free-safety *and* (where
applicable) a verified zero-spend ceiling (P5). **Where that cannot be
established → block the connection** — primary displayed status per the
§6 multiple-blockers rule: **`free_unreportable` only when absent cost
reporting is the primary blocking reason and no higher-precedence
pricing/account blocker exists**; **`billing_unverified` remains the
primary displayed status whenever unknown/stale/unverifiable pricing,
account-level uncertainty, or paid-credit risk exists — regardless of
`cost_visibility`** — and the **complete blocker set is retained in
every case**. Fail-closed specifics (identical to ADR-008 D7):

- **Unknown, stale or unverifiable pricing evidence → always block**
  (no carve-out).
- **Unreportable** model cost visibility (`cost_visibility=none`) does
  **not** automatically disqualify the connection: it may qualify **if a
  machine-verified, enforceable zero-spend ceiling** (P5, enforced before
  paid usage can occur) reliably proves the request cannot incur a paid
  charge. Anything less — an unenforceable or merely *positive* limit —
  does not count.
- **Account-level billing uncertainty, paid-credit consumption risk and
  unenforceable limits → always block.**
- **User attestation alone never qualifies** (neither pricing attestation
  nor cap attestation).

Nothing auto-promotes `unknown → free`; exit paths are explicit
(machine-verified evidence arrives, or the user raises consent — a
deliberate config change, never silent).

**Provider-specific uncertainty:**

```
cost_visibility = "full"   → D1 available (detective); eligibility per the
                             rule above
cost_visibility = "none"   → D1 blind; under free_only the connection is
                             blocked unless the eligibility rule is met by
                             other machine-verified evidence (P5 zero-spend
                             ceiling) — attestation alone never qualifies
custom/private gateway     → cost_visibility = "none" by default; upstream
                             billing is unknowable through it — blocked
                             under free_only unless a validated
                             cost-reporting path is established, or the
                             §4 eligibility rule is otherwise satisfied
                             (complete account-level safety +
                             machine-verified, enforceable zero-spend
                             ceiling) for that endpoint — attestation
                             alone never qualifies
```

## 5. Credits vs quotas (distinct axes)

| | Free-tier **quota** | Account **credits** |
|---|---|---|
| Nature | Volume/rate limits on free access (RPM, tokens/day) | Prepaid monetary balance |
| Money involved | **None** | **Yes** — spending a purchased resource |
| Error class | `QuotaExceededError` | `CreditSpendDisabledError` |
| Recovery | Cool-down until `reset` (P6), automatic; advance candidates | Requires `allow_credits` rung; abort-class under `free_only` |
| Consent impact | Never | Always |

**Exhaustion fall-through:** if a provider's quota-exhaustion path can
consume paid credits or paid usage (provider-specific, verified where
documented), that connection **fails P2** and is blocked under `free_only` —
quota exhaustion must hard-stop, not convert to billing (P6, §7).

## 6. Communicating "free usage cannot be guaranteed"

No bare "Free" badge without a fresh verified claim. Status vocabulary
(required for logs, status UI, events):

| Status | Meaning | User-facing copy (proposed) |
|---|---|---|
| `free_verified` | **Complete eligibility (§4 rule fully passed):** model-level free pricing fresh **and** account-level free-safety established **and** (where applicable) machine-verified enforceable zero-spend ceiling — only this warrants a "verified" message | "Free — eligibility verified: this request cannot incur charges" |
| `model_free_only` | Model pricing verified free, but account/request-level checks **not** established — **blocked** (model-level verification alone proves nothing about the account) | "Model pricing is free; account-level eligibility not established — blocked under free-only" |
| `free_unverified` | Unknown/stale model pricing — **blocked**; retained as a blocker reason — at the §4 connection gate the **primary displayed status is `billing_unverified`** (see multiple-blockers rule below) | "Cannot confirm zero cost — blocked under free-only" |
| `billing_unverified` | Request-level paid-charge-safety unestablished (§4) — **connection blocked** | "Cannot confirm this request cannot incur charges — blocked under free-only" |
| `free_unreportable` | `cost_visibility=none` **and no qualifying proof — blocked**: primary displayed status when absent cost reporting is the blocking reason (no machine-verified, enforceable zero-spend ceiling + complete account-level safety). A cap alone, user attestation, or a positive/unenforceable limit **never** qualifies; transitions to `free_verified` only after the complete §4 rule is satisfied. When pricing/account blockers coexist, the primary status is `billing_unverified` and this reason stays in the retained blocker set | "Provider doesn't report spend — blocked until a verified zero-spend ceiling and account safety are established; a cap alone is not enough" |
| `paid_detected` | D1/D2 fired — connection frozen. **Trigger basis:** **D1** = confirmed cost event (positive reported cost); **D2** = billing/account safety event — **no confirmed charge claimed**. **Persisted per connection** and **survives application restart** (the persisted freeze is restored before the connection can participate in selection); **never clears automatically**; recovery requires **explicit user acknowledgement *and* fresh, conclusive billing/eligibility verification** (the §4 rule re-run from scratch) — **fail closed:** if that verification is unavailable, inconclusive or stale, the connection **remains frozen**, and acknowledgement alone is never sufficient; **persistence fail-closed:** a failed state write blocks the connection **for the current process**, and persisted state that cannot be read or verified at startup blocks that connection **until recovery**; a new D1/D2 event **re-freezes immediately** | (D1) "Paid usage detected — connection frozen" · (D2) "Billing issue detected — connection frozen (no confirmed charge)" |
| `consent_paid` | User opted in | "Paid usage enabled by you" |

**Status boundary (`model_free_only` vs `billing_unverified`):** these two
statuses never compete for the same evidence state. `model_free_only`
applies **only when all** of the following hold: model-level pricing is
verified free (fresh); `cost_visibility` is reportable; there is **no
positive account-risk evidence** (no usable paid credits, no
quota-fall-through path, no unknown or contradictory billing
configuration); and the account/request-level checks are **incomplete —
not yet established** (evidence absent or not yet collected).
`billing_unverified` is primary when model pricing evidence **fails**
(unknown/stale/missing/unverifiable — regardless of `cost_visibility`),
**or** account-level checks surface **active uncertainty or positive
paid-credit risk** (usable credits, quota fall-through possible, billing
configuration unknown or contradictory), **or** any other §4
request-level safety gap. In one sentence: **"incomplete without risk
evidence" → `model_free_only`; "evidence failing or risk present" →
`billing_unverified`.** With `cost_visibility=none` the reportability
condition fails, so the multiple-blockers rule below governs
(`free_unreportable` when no pricing/account blocker exists,
`billing_unverified` when one does).

**Multiple blockers → primary status + full blocker set:** several checks
can fail at once (e.g. `cost_visibility=none` + unknown pricing + account
uncertainty). The implementation must retain the **complete blocker set**
in events/logs/UI detail — one label must never hide the other reasons.
**Primary displayed status** for the combinations specified here:
unknown/stale/missing/unverifiable model pricing, or account-level
uncertainty, or paid-credit risk → `billing_unverified` (regardless of
`cost_visibility`); absent cost reporting without qualifying proof and
with no pricing/account blocker → `free_unreportable`; model-level free
pricing with account-level checks not established while `cost_visibility`
is reportable → `model_free_only`; complete §4 rule satisfied →
`free_verified`; D1 fired → `paid_detected`.

Event: `free_guarantee_degraded(connection_id, reason)` whenever a connection
moves away from `free_verified`.

## 7. Threat model (summary)

| Threat | Layer that stops it | Residual |
|---|---|---|
| Static "free" claim goes stale | P2 TTL (pre-send) | TTL-window exposure remains open unless a P5 zero-spend ceiling is verified; D1 detects but **cannot prevent** |
| Provider omits cost fields | P2 blocks **unless the §4 eligibility rule is met** (unreportable + complete account-level safety + machine-verified, enforceable zero-spend ceiling) | Availability cost only — blocked whenever that rule is not met (incl. unknown/stale/unverifiable evidence, account-level uncertainty, paid-credit risk, unenforceable or merely attested limits) |
| Failover drifts into paid model | P3 list exclusion + P4 egress assert + P7 abort | None if P3/P4 mutation tests hold |
| Imported config falsely marks free | P2 (account-level checks) + D1 | Exposure possible in the detection window; no attestation path grants eligibility |
| Quota exhaustion falls through to paid/credits | P2 account-level check + P6 | Providers that do not hard-stop are blocked entirely |
| Quota misread as payment (or vice versa) | Separate error classes, tested matrix | None |
| Custom gateway bills upstream invisibly | Profile `cost_visibility=none` ⇒ blocked under `free_only` **unless §4 eligibility satisfied** (complete account-level safety + machine-verified, enforceable zero-spend ceiling) | No attestation escape hatch; consent raise remains the fallback when no machine-verified ceiling exists |
| Bug bypasses selection filter | P4 egress assert (last line, pre-send) | Mutation tests prove independence |

## 8. Test cases (spec)

- P2: stale/missing/unknown/unverifiable evidence → connection
  blocked (`billing_unverified`) with **zero transport calls**;
  unreportable evidence → blocked **unless** the §4 eligibility rule is
  met (see the two `cost_visibility=none` cases below) — blocked case
  asserts zero transport calls.
- P2 account-level: model marked free but quota-exhaustion fall-through to
  credits detected → blocked; usable paid credits on the account → blocked.
- Evidence tiers: machine-verified zero-spend ceiling (pre-usage) → may
  qualify; **positive** spend ceiling → does not qualify; **user-attested
  cap alone → does not qualify**.
- P3 property: candidate set under `free_only` contains no paid/unknown/
  credits entries.
- P4 mutation: disable P3 → dispatch still raises pre-send, no HTTP.
- P7: all-paid chain → abort, no silent advance (mutation: allow advance →
  fail).
- Consent matrix: 3 rungs × {free, credits, paid, unknown}.
- Quota vs credit: `QuotaExceededError` cools down and recovers at reset
  with no consent errors; `CreditSpendDisabledError` under `free_only`;
  exhaustion-with-paid-fallback → connection blocked (zero credit
  consumption).
- `cost_visibility=none` — **qualifying case:** model pricing **fresh and
  known** (not unknown/stale/unverifiable), complete account-level safety
  established (fresh account checks; no paid-credit consumption risk, no
  account-level uncertainty), **no other §4 blocking condition present**,
  **and** a machine-verified, enforceable zero-spend ceiling with
  pre-usage enforcement → **eligible**: connection not blocked, dispatch
  permitted; status transitions from `free_unreportable` to
  **`free_verified`** only after the complete §4 eligibility conditions
  are satisfied (never earlier) — **the zero-spend-ceiling exception
  never bypasses the pricing or account gates** — with the ceiling basis
  recorded as proof; mutation removing or weakening the ceiling check →
  blocked (test fails); **negative mutations:** unknown/stale pricing or
  any account-level blocker **alongside** a valid ceiling → the
  `free_unreportable → free_verified` transition is prevented — still
  blocked (test fails).
- `cost_visibility=none` — **non-qualifying cases (parameterized), primary
  displayed status asserted per case:**
  - without a qualifying machine-verified zero-spend ceiling and complete
    account-level safety (alone, + user-attested cap only, +
    positive/unenforceable limit, or insufficient cap) →
    **`free_unreportable`** (blocked), zero transport calls;
  - + unknown/stale model pricing → **`billing_unverified`** (blocked),
    regardless of `cost_visibility`;
  - + account-level uncertainty or paid-credit risk →
    **`billing_unverified`** (blocked), regardless of `cost_visibility`;
  - in every case the **complete blocker set is retained** (no reason
    hidden behind the primary label); a cap alone or user attestation
    never qualifies; mutation presenting a cap as a machine-verified
    ceiling → test fails.
- Status boundary (§6): model free + reportable `cost_visibility` +
  account checks incomplete **without** risk evidence →
  **`model_free_only`** (blocked); the same with usable paid credits or
  unknown/contradictory billing configuration → **`billing_unverified`**;
  the same with unknown/stale model pricing → **`billing_unverified`**
  regardless of `cost_visibility`; `model_free_only` → `free_verified`
  **only after** account-level checks complete — mutation promoting
  before completion → blocked (test fails).
- D1 (labeled detective): `cost>0` → freeze + event + exclusion; test name
  and docstring state it cannot prevent charges already incurred.
- D2 (labeled detective): `402` / `insufficient_balance` → connection
  transitions to `paid_detected` **and** emits the freeze event **and**
  the connection is excluded from selection with **zero further
  dispatches to that frozen connection** — other eligible connections
  continue to operate normally (the assertion is connection-scoped, not
  a global stop); **negative mutation:** freeze removed or ignored →
  test fails.
- `paid_detected` lifecycle: freeze state is **persisted per connection**
  and **survives application restart** — on restart the persisted freeze
  is restored **before** the connection can participate in selection
  (still frozen, still excluded); recovery **only** via explicit user
  acknowledgement **plus** fresh, conclusive billing/eligibility
  verification (§4 rule re-run) → then unfrozen; **fail closed:** if the
  verification is unavailable, inconclusive or stale, the connection
  **remains frozen** — acknowledgement alone is never sufficient;
  **negative mutations:** automatic clear without acknowledgement → test
  fails; recovery without fresh conclusive verification → test fails;
  acknowledgement-only recovery → test fails; a new D1/D2 event on a
  recovered connection → re-freezes (exclusion asserted again).
- **Outstanding dispatch marker rule (immediate exclusion, F22B):** an
  unresolved dispatch marker **immediately blocks that connection from
  all new dispatches in the current process** — no retry, replay, ordinary
  failover, or idempotency-based re-dispatch of the uncertain request is
  dispatched to it (verified provider idempotency never bypasses an
  outstanding marker) — while
  other independently eligible connections continue handling unrelated
  requests (the block is connection-scoped, never a global stop); the
  block persists across restart through the quarantine mechanism (restart
  transitions below); the connection becomes eligible again **only after
  the documented safe-recovery criteria are satisfied** (clearing rule
  below).
- **Minimum durable state (S1 design decision, not this document's
  implementation):** (i) dispatch markers `{connection_id, dispatch_id,
  started_at}` — one per in-flight dispatch; (ii) outcome receipts —
  confirmed outcomes and `outcome_unknown` receipts (S0-07 §3);
  (iii) freeze records (`paid_detected` per connection). One
  runtime-state surface, written atomically and crash-safely (S1 chooses
  the mechanism; candidate: a JSON state file reusing the atomic-save
  precedent [settings.py](S0-01-configuration-models.md)). **Not**
  `config.json` / S0-01 configuration, **not** Credential Manager
  (S0-06), **not** SQLite (Phase 3 non-goal — separate approval
  required).
- **Persistence ordering:**
  1. the dispatch marker is durably committed **before** request bytes
     are sent (every attempt); marker write failure ⇒ the request is not
     dispatched and the connection is blocked for all new dispatches in
     the current process (fail closed).
  2. D1/D2 (§3): the in-process block takes effect first, and the freeze
     record is durably committed before the next dispatch may be
     selected; freeze write failure ⇒ the connection is blocked for all
     new dispatches in the current process with its marker outstanding ⇒
     restart quarantine.
  3. a marker is cleared only after the confirming basis is durably
     recorded — the confirmed outcome under clearing rule (a), or the
     approved and tested procedure record under clearing rule (b)
     (clearing rule below); an `outcome_unknown` receipt never
     resolves its marker.
  4. telemetry/audit events are emitted only after the corresponding
     state commit (never claim durability that has not happened).
  5. startup verification: persisted marker/freeze state is verified
     before any connection participates in selection; unreadable or
     partially written state ⇒ fail closed for every affected connection
     (if wholly unreadable: all connections blocked).
- **Clearing rule (exhaustive):** a dispatch marker is cleared only
  after (a) the outcome is conclusively resolved — proven non-delivery,
  or the completed outcome confirmed by provider-side evidence — or (b)
  a separately documented recovery procedure that explicitly establishes
  safe continuation, **explicitly authorizes the continuation or
  re-dispatch in question**, and acknowledges the residual risk (its
  requirements include fresh §4 verification and user acknowledgement,
  but those alone are never sufficient). **Recovery procedure (b) is
  unavailable unless its exact procedure has been separately documented,
  independently reviewed, explicitly approved, and covered by acceptance
  tests; until all these conditions are met, only clearing rule (a) may
  resolve an outstanding dispatch marker. No ad hoc recovery procedure
  or operator acknowledgement alone may clear the marker.** **Absence of
  a billing event is not proof of non-delivery or non-processing, and
  fresh billing eligibility verification is not proof that the uncertain
  request was not processed** — neither, alone or combined, satisfies
  (a) or (b). **The two (a) evidence types have different request-level
  consequences: proven non-delivery may permit a new dispatch of the
  logical request, subject to the applicable safety and eligibility
  checks (fresh free-only evaluation, hard gates); a completed outcome
  resolves the uncertainty but never authorizes executing the same
  logical request again (duplicate execution). Verified provider
  idempotency makes replay technically safe at the request level but
  does not clear a marker and does not bypass the connection-level
  exclusion: while the applicable outstanding marker blocks a
  connection, no re-dispatch proceeds to it — S0-04 defines no
  idempotency bypass mechanism; any idempotency-based replay must be
  authorized by procedure (b) or follow proven non-delivery under (a).
  An idempotency claim without verified provider support is never
  sufficient.** If neither (a) nor (b) is available, the marker remains
  outstanding and the connection stays quarantined. **An `outcome_unknown`
  receipt alone never clears a marker.**
- **Restart recovery transitions:** restart with an unresolved dispatch
  marker ⇒ quarantine that connection (excluded from selection,
  quarantine event, no prompt content) → billing event found during
  recovery verification ⇒ marker resolved into a durable freeze →
  `paid_detected` flow (ack + fresh §4 verification to lift) / no
  billing event found but the outcome remains unconfirmed ⇒
  **quarantine persists** (absence of a billing event is not proof of
  non-delivery or non-processing) / conclusive outcome evidence per
  clearing rule (a) — proven non-delivery may permit a new dispatch
  subject to the applicable safety and eligibility checks; a completed
  outcome never authorizes re-execution of the same logical request —
  or the documented procedure of clearing rule (b), explicitly
  authorizing the continuation → lift / inconclusive ⇒ fail closed
  (quarantine persists).
- **Three-way distinction (vocabulary):** confirmed receipt → marker
  resolvable (cleared per the clearing rule) | `outcome_unknown` receipt
  (S0-07 §3) → uncertainty recorded, **marker outstanding**: the
  connection is blocked from all new dispatches immediately (current
  process) and across restart (quarantine); the per-request halt of
  S0-03 §4 / S0-07 §3 stands; no automatic retry, replay, or ordinary
  failover of the uncertain request; re-dispatch is released only by:
  proven non-delivery under clearing rule (a) → a new dispatch may
  proceed subject to the applicable safety and eligibility checks; a
  completed outcome under (a) → uncertainty resolved, never a new
  execution of the same logical request; clearing rule (b) with all
  four gates satisfied → continuation only as far as the documented
  procedure explicitly authorizes; verified provider idempotency →
  technically safe replay only, never clearing a marker nor bypassing
  the connection block (no such mechanism exists in S0-04); an
  `outcome_unknown` receipt, the absence of a billing event, fresh §4
  verification, user acknowledgement, or an idempotency claim without
  verified provider support alone → never releases the halt or clears
  the marker; other independently eligible connections continue;
  re-eligible only after the documented safe-recovery criteria are
  satisfied; no freeze unless the §3 D1/D2 rules fire | unresolved marker
  at restart → quarantine until safe recovery. The S0-07 §2 attempt
  ledger is in-memory and provides **no** crash recovery.
- **Tests:** (a) marker-write failure before dispatch → zero HTTP and
  the connection blocked; (b) freeze-write failure → connection blocked
  in-process with marker outstanding ⇒ restart quarantine; (c) startup
  read failure → every affected connection blocked, never silently
  unblocked; (d) **current-process exclusion** — outstanding marker
  (failed freeze write / resumed `outcome_unknown` receipt / simulated
  crash) → connection excluded from selection and dispatch for the rest
  of the process, attempted dispatch fails closed with zero HTTP, other
  independently eligible connections continue; mutation removing the
  in-process block → test fails; (e) crash/restart with an unresolved
  marker → quarantine; no billing event found with the outcome still
  unconfirmed → quarantine persists; conclusive non-delivery or
  completed outcome + no billing event + fresh §4 verification → lift
  (after non-delivery a new dispatch may proceed with fresh eligibility
  checks; after a completed outcome no second execution of the same
  logical request occurs), or the documented recovery procedure of
  clearing rule (b) — four gates met and explicitly authorizing the
  continuation → lift, continuation only as far as authorized;
  billing event → durable freeze → `paid_detected` flow; (f) mutation
  clearing a marker before the confirming basis of the applicable
  clearing path is durable (outcome under (a), procedure record under
  (b)) → restart test fails; (g) mutation permitting automatic retry,
  replay, or failover when an `outcome_unknown` receipt exists → halt
  test fails; mutation permitting idempotency-based dispatch while the
  applicable outstanding marker blocks the connection → test fails;
  (h) F22B negatives — an `outcome_unknown` receipt alone cannot (i)
  clear the marker, (ii) allow selection in the current process or
  after restart (zero dispatches), or (iii) permit retry; inconclusive
  verification → quarantine persists; no billing event found + fresh
  §4 verification + user acknowledgement, without conclusive outcome
  evidence or the documented residual-risk procedure → marker not
  cleared, quarantine persists (mutation treating empty billing
  evidence as proof of non-delivery → test fails); an idempotency claim
  without verified provider support, or a completed outcome, alone
  cannot clear a marker or authorize re-dispatch (mutation → test
  fails); (i) a D2 test asserting a confirmed charge without D1-style
  evidence → test fails.

## 9. Sprint placement

Claims/consent schema + P1/P2/P4 + status vocabulary + **durable
billing-safety state mechanism decision** (the §8 S1 design decision:
dispatch markers, outcome receipts, freeze records — one atomic,
crash-safe surface; `config.json`/S0-01, Credential Manager/S0-06 and
SQLite remain excluded): **S1**. Profile cost-extraction (feeds P6/D1):
**S4**. P3/P7 integration, P6, P5 verified zero-spend ceiling,
request-level eligibility predicate, D1 tripwire, D2 billing-safety
handling, freeze persistence, and dispatch-marker persistence with
restart quarantine (§8 persistence ordering): **S5**. Control taxonomy:
recorded here in **S0**.
