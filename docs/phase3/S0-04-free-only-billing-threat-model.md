# S0-04 — Free-only billing policy and threat model

**Status: Draft — awaiting approval.** · Phase 3 S0 · Specifies ADR-008 D7.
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
| P2 | Freshness + request-level eligibility gate | `free_only` eligibility requires **reliable evidence that the selected request cannot incur a paid charge**, re-evaluated **before every attempt** (initial, retry, resume, failover). Model pricing metadata is *necessary but not sufficient* — account billing configuration, free-quota-exhaustion behavior and paid-credit consumption must also be established (§4). Missing/stale/unverifiable/unreportable evidence → **fail closed: the connection is blocked** (`billing_unverified`) |
| P3 | Candidate-list exclusion | Under `free_only`, paid/unknown/credit-consuming candidates are removed **before scoring** — failover structurally cannot reach them |
| P4 | Egress assert | Immediately before dispatch: paid candidate under `free_only` ⇒ `PaidFeatureDisabledError` **pre-send**. Defense-in-depth: mutation P3 away ⇒ P4 still blocks (mutation-tested) |
| P5 | Provider-enforced **zero-spend** ceiling | Qualifies for `free_only` **only if it demonstrably prevents paid charges**: a *verified* **zero**-spend ceiling that the provider enforces **before** paid usage can occur. A **positive** spending ceiling (e.g. $10/day) is **not** zero-cost protection and does not qualify. Verification is machine-read from provider reporting — **a user-attested cap is not sufficient evidence** |
| P6 | Quota circuit | Free-tier remaining-quota headers tracked; remaining ≈ 0 ⇒ connection cooled until `reset` (prevents futile hammering; no money involved). **If exhaustion behavior can fall through to paid usage or paid credits, the connection fails P2 and is blocked under `free_only`** (§5) |
| P7 | No-silent-upgrade | Failover to a higher-consent candidate is an **abort**, never an automatic step-up; consent changes apply only as explicit future config, re-evaluated per request |

## 3. Detective controls (D1–D3) — damage bounding only

| # | Control | Mechanism |
|---|---|---|
| D1 | Observed-cost tripwire | Where the **profile-derived** `cost_visibility` is `full`: observed `cost > 0` on a `free_only` connection ⇒ freeze (`paid_detected`), exclude, alert. **Detection only — it cannot prevent charges already incurred**; exposure is bounded only where a P5 zero-spend ceiling is in force, otherwise it stays open until detected |
| D2 | Billing-error feed | `402` / `insufficient_balance` class ⇒ same freeze + classification input |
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
established → block the connection** (state `billing_unverified`, surfaced
in §6). Unknown, stale, unverifiable or unreportable pricing is blocked by
default. Nothing auto-promotes `unknown → free`; exit paths are explicit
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
                             cost-reporting path is established for that
                             endpoint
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
| `free_verified` | Fresh `tier=free` claim | "Verified free" |
| `free_unverified` | Unknown/stale — **blocked** | "Cannot confirm zero cost — blocked under free-only" |
| `billing_unverified` | Request-level paid-charge-safety unestablished (§4) — **connection blocked** | "Cannot confirm this request cannot incur charges — blocked under free-only" |
| `free_unreportable` | `cost_visibility=none`, cap-bounded only | "Provider doesn't report spend; bounded only by provider-side limits" |
| `paid_detected` | D1/D2 fired — frozen | "Paid usage detected — connection frozen" |
| `consent_paid` | User opted in | "Paid usage enabled by you" |

Event: `free_guarantee_degraded(connection_id, reason)` whenever a connection
moves away from `free_verified`.

## 7. Threat model (summary)

| Threat | Layer that stops it | Residual |
|---|---|---|
| Static "free" claim goes stale | P2 TTL (pre-send) | TTL-window exposure remains open unless a P5 zero-spend ceiling is verified; D1 detects but **cannot prevent** |
| Provider omits cost fields | P2 blocks (unreportable under `free_only`) | Availability cost only — connection disabled until machine-verified evidence exists |
| Failover drifts into paid model | P3 list exclusion + P4 egress assert + P7 abort | None if P3/P4 mutation tests hold |
| Imported config falsely marks free | P2 (account-level checks) + D1 | Exposure possible in the detection window; no attestation path grants eligibility |
| Quota exhaustion falls through to paid/credits | P2 account-level check + P6 | Providers that do not hard-stop are blocked entirely |
| Quota misread as payment (or vice versa) | Separate error classes, tested matrix | None |
| Custom gateway bills upstream invisibly | Profile `cost_visibility=none` ⇒ blocked under `free_only` | User must raise consent explicitly to use it |
| Bug bypasses selection filter | P4 egress assert (last line, pre-send) | Mutation tests prove independence |

## 8. Test cases (spec)

- P2: stale/missing/unknown/unverifiable/unreportable evidence → connection
  blocked (`billing_unverified`) with **zero transport calls**.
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
- `cost_visibility=none` (profile-derived): blocked under `free_only` — no
  attestation escape hatch.
- D1 (labeled detective): `cost>0` → freeze + event + exclusion; test name
  and docstring state it cannot prevent charges already incurred.

## 9. Sprint placement

Claims/consent schema + P1/P2/P4 + status vocabulary: **S1**. Profile
cost-extraction (feeds P6/D1): **S4**. P3/P7 integration, P6, P5 verified
zero-spend ceiling, request-level eligibility predicate, D1 tripwire:
**S5**. Control taxonomy: recorded here in **S0**.
