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
| P2 | Freshness gate | `PricingClaim.tier` with `verified_at` TTL; missing/stale/`unknown` → **fail closed, excluded**. No positive free evidence ⇒ no candidate |
| P3 | Candidate-list exclusion | Under `free_only`, paid/unknown/credit-consuming candidates are removed **before scoring** — failover structurally cannot reach them |
| P4 | Egress assert | Immediately before dispatch: paid candidate under `free_only` ⇒ `PaidFeatureDisabledError` **pre-send**. Defense-in-depth: mutation P3 away ⇒ P4 still blocks (mutation-tested) |
| P5 | Provider-side cap attestation | Setup requirement: users set $0/hard spend caps at the payer (OpenAI project budget, OpenRouter credit limit). Recorded as time-decayed `source="provider_side_cap"` claim — the only control enforced outside our process |
| P6 | Quota circuit | Free-tier remaining-quota headers tracked; remaining ≈ 0 ⇒ connection cooled until `reset` (prevents futile hammering; no money involved) |
| P7 | No-silent-upgrade | Failover to a higher-consent candidate is an **abort**, never an automatic step-up; consent changes apply only as explicit future config, re-evaluated per request |

## 3. Detective controls (D1–D3) — damage bounding only

| # | Control | Mechanism |
|---|---|---|
| D1 | Observed-cost tripwire | Where the provider reports response cost (`cost_visibility: full`): observed `cost > 0` on a `free_only` connection ⇒ freeze (`paid_detected`), exclude, alert. Bounded by one response's cost |
| D2 | Billing-error feed | `402` / `insufficient_balance` class ⇒ same freeze + classification input |
| D3 | Dispatch audit | Per-attempt log (connection, model, time, outcome) for post-hoc review — metadata only, never prompt bodies |

## 4. Pricing evidence and provider-specific uncertainty

**Evidence sources** (each a `PricingClaim` with `verified_at` TTL):

1. `provider_metadata` — e.g. OpenRouter's models API exposes per-model
   pricing and `:free` variants (high confidence); Gemini/Groq free-tier
   semantics derived from account tier metadata (partial); generic
   `openai-compat` endpoints usually expose **none**.
2. `user_attestation` — explicit user statement; allowed, TTL-decayed,
   never sufficient alone for long.
3. `provider_side_cap` — user attests a $0/hard cap exists at the payer (P5).
4. `observed_cost` — post-hoc evidence feeding claims (detective, upgrades
   confidence downward on cost > 0).

**Uncertainty handling per provider profile:**

```
cost_visibility = "full"   → D1 available; free eligibility =
                             fresh free claim (P2)
cost_visibility = "none"   → D1 blind; free eligibility requires
                             (fresh free claim OR fresh provider_side_cap
                              attestation); else blocked
custom/private gateway     → cost_visibility = "none" by definition;
                             upstream billing is unknowable through it —
                             explicit warning, same stronger rule
```

**Missing or stale metadata:** fail closed — `unknown` is treated as paid.
Exit paths are all explicit: re-attest pricing (fresh TTL), raise that
connection's consent, or set + attest a provider-side cap. Nothing
auto-promotes `unknown → free`.

## 5. Credits vs quotas (distinct axes)

| | Free-tier **quota** | Account **credits** |
|---|---|---|
| Nature | Volume/rate limits on free access (RPM, tokens/day) | Prepaid monetary balance |
| Money involved | **None** | **Yes** — spending a purchased resource |
| Error class | `QuotaExceededError` | `CreditSpendDisabledError` |
| Recovery | Cool-down until `reset` (P6), automatic; advance candidates | Requires `allow_credits` rung; abort-class under `free_only` |
| Consent impact | Never | Always |

## 6. Communicating "free usage cannot be guaranteed"

No bare "Free" badge without a fresh verified claim. Status vocabulary
(required for logs, status UI, events):

| Status | Meaning | User-facing copy (proposed) |
|---|---|---|
| `free_verified` | Fresh `tier=free` claim | "Verified free" |
| `free_unverified` | Unknown/stale — **blocked** | "Cannot confirm zero cost — blocked under free-only" |
| `free_unreportable` | `cost_visibility=none`, cap-bounded only | "Provider doesn't report spend; bounded only by provider-side limits" |
| `paid_detected` | D1/D2 fired — frozen | "Paid usage detected — connection frozen" |
| `consent_paid` | User opted in | "Paid usage enabled by you" |

Event: `free_guarantee_degraded(connection_id, reason)` whenever a connection
moves away from `free_verified`.

## 7. Threat model (summary)

| Threat | Layer that stops it | Residual |
|---|---|---|
| Static "free" claim goes stale | P2 TTL (pre-send) | TTL window exposure → D1 bounds |
| Provider omits cost fields | P4 stronger rule (`cost_visibility=none`) | Requires P5 attestation |
| Failover drifts into paid model | P3 list exclusion + P4 egress assert + P7 abort | None if P3/P4 mutation tests hold |
| Imported config falsely marks free | P2 + D1; attestation risk is user's explicit action | One-response cost possible |
| Quota misread as payment (or vice versa) | Separate error classes, tested matrix | None |
| Custom gateway bills upstream invisibly | `cost_visibility=none` warning + stronger rule | User responsibility, documented |
| Bug bypasses selection filter | P4 egress assert (last line, pre-send) | Mutation tests prove independence |

## 8. Test cases (spec)

- P2: stale/missing/unknown claim → excluded with **zero transport calls**.
- P3 property: candidate set under `free_only` contains no paid/unknown/
  credits entries.
- P4 mutation: disable P3 → dispatch still raises pre-send, no HTTP.
- P7: all-paid chain → abort, no silent advance (mutation: allow advance →
  fail).
- Consent matrix: 3 rungs × {free, credits, paid, unknown}.
- Quota vs credit: `QuotaExceededError` cools down and recovers at reset
  with no consent errors; `CreditSpendDisabledError` under `free_only`.
- `cost_visibility=none`: blocked without cap attestation, allowed with.
- D1 (labeled detective): `cost>0` → freeze + event + exclusion.

## 9. Sprint placement

Claims/consent schema + P1/P2/P4 + status vocabulary: **S1**. Profile
cost-extraction (feeds P6/D1): **S4**. P3/P7 integration, P6, P5 attestation,
D1 tripwire: **S5**. Control taxonomy: recorded here in **S0**.
