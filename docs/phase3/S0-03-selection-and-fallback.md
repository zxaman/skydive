# S0-03 — Provider selection and fallback specification

**Status: Draft — awaiting approval.** · Phase 3 S0 · Specifies ADR-008 D6/D7/D10.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Candidate pipeline

```
saved connections
  → resolved (registry, S0-01 §4)        # quarantine removed
  → enabled                              # user toggle
  → billing-eligible (S0-04 hard gates)  # consent + fresh free claim
  → freeze/marker-state clear (S0-04 §6/§8)  # no paid_detected freeze; no outstanding dispatch marker or restart quarantine
  → capability-satisfying (S0-02 §6)     # required ⊆ effective
  → scored / ordered                     # mode-specific (§2, §3)
  → failover attempts (§4)
  → pre-send egress assert (S0-04 P4)    # last preventive line
  → SafeHTTPTransport dispatch (S0-05)
```

Hard gates run **before** scoring in both modes — including the S0-04 §6
`paid_detected` freeze and the S0-04 §8 outstanding-marker /
restart-quarantine exclusions — and the failover engine never sees a
candidate that failed a gate (structural: you cannot fall back to what is
not in the list).

## 2. Mode A — user-defined priority (default)

- Order: `connection.priority` ascending, then explicit model order within a
  connection, then `model_id` (deterministic tie-break).
- Pure function of config — no runtime state influences ordering.
- Failover walks the ordered list; never skips a healthy higher-priority
  candidate for a lower one without a classified failure (§4).

## 3. Mode B — automatic selection

Score (deterministic given inputs; jitter exists only in backoff, never in
ordering):

1. **Hard filters** (§1) — capability, billing, quarantine, enabled.
2. **Health** — recent per-candidate success/failure; circuit-break after N
   consecutive failures (cooldown, then half-open probe). Provisional values (A1-11): 3 consecutive transient failures, 60 s cooldown, one half-open probe.
3. **Freshness** — pricing claim and discovery TTLs (stale → already
   filtered out at hard gates).
4. **Priority tie-break** — lower `priority` wins.
5. **Latency EWMA** (later sprints, optional weight) — informational until
   S5 telemetry exists.

`auto` never bypasses a hard gate; switching modes changes only ordering
after the gates.

## 4. Failover state machine

**Failover setting (A1-07, approved):** `FailoverConfig.enabled`, default `false`. Disabled: only the primary is attempted; same-connection retries follow the table below; no advance to another connection, model or provider (A1-19). Enabled: the table below applies. The engine is S5; until then the setting is stored only.

Per request, within `FailoverConfig` budgets (`max_attempts`,
`retry_budget_s`, jittered exponential backoff from `backoff_base_s`):

| Classified outcome | Action | Refutes capability? |
|---|---|---|
| Success | commit response, finish | — |
| `RateLimitError` (429, transient) | backoff, retry same; budget exhausted → advance | No |
| `QuotaExceededError` (free-tier exhausted) | cool down connection until reset, advance | No |
| `ServerError` (5xx/529) | bounded retry-same, then advance *(under review: halt as uncertain, no retry, no advance; see note below the table)* | No |
| `TimeoutError`, non-delivery **proven** (pre-send/connect phase) | retry-same; **free-only eligibility re-evaluated first** | No |
| `outcome_unknown` (after-send timeout or any delivery-not-proven failure) | **HALT the entire logical request** — no same-provider retry, **no cross-provider failover** | No |
| `UnsupportedCapabilityError` (gated, S0-02 §5) | suspect/refute, advance | **Yes — only class** |
| `AuthError` (401/403) | circuit-break connection until the credential is replaced or explicitly revalidated (A1-11b); advance to other configured connections | No |
| `CredentialNotFoundError` | connection → `credential_missing`, advance (S0-06) | No |
| `CredentialReadError` (transient store read failure) | backoff retry same connection; **not** marked missing | No |
| `InvalidRequestError` (permanent, not window-dependent) | surface; never advance (A1-17) | No |
| `ContextTooLargeError` | advance only to a candidate with a larger known context window; otherwise surface (A1-17) | No |
| `PaidFeatureDisabledError` / `CreditSpendDisabledError` | **abort** — never advance to a higher-consent candidate | — |
| `ContentFilterError` | **surface** — never advance, do not hammer (S0-08 §6) | No |
| `ModelUnavailableError` | circuit-break connection/model; surface — **no ordinary failover** (S0-08 §6) | No |
| `UnexpectedRedirectError` | **abort** — non-retryable (S0-05 R1, S0-08 §6) | No |
| Billing `402` / `insufficient_balance` | **freeze** (`paid_detected`, S0-04 D2) — no advance under `free_only` | No |
| `NoCandidateError` | abort with explicit "no eligible candidate" | — |
| Budget exhausted / all candidates failed | abort with attempt ledger attached | — |
| `UserCancelled` (user pressed Stop/Cancel) | **abort immediately**: no retry, no advance, no circuit change, no refutation (A1-10) | No |

> **Amendment A1 (owner-reviewed 2026-12-30):** the `UserCancelled` row, the `failover.enabled` setting and the A1-17 context rule are approved and reflected in §4. See [A1](AMENDMENT-A1-multi-provider-failover.md).

> **Under review (2026-12-30, not approved):** the `ServerError` row changes to "halt as uncertain: no retry, no advance" (processing may already have occurred; see [RETRY-SAFETY-PROPOSAL-OD-23](RETRY-SAFETY-PROPOSAL-OD-23.md) revision 2, §2–§3, Q-R1). This document remains Draft.

Any error class not listed in this table follows the **Failover
permitted?** column of [S0-08](S0-08-api-normalization.md) §6, which is
authoritative — an unlisted class **never** receives ordinary failover by
default.

**Abort / halt vs advance invariant [REC]:** consent-related failures are
*aborts*; uncertain outcomes are *halts* (both non-advance categories);
capability/money state never "recovers" by spending, and an uncertain
logical request never "recovers" by silently re-sending elsewhere. Every
permitted attempt re-evaluates free-only billing eligibility (S0-04).
Telemetry event per transition: `provider_attempt`, `provider_failover`,
`provider_exhausted`, `provider_halted_uncertain`
(connection_id, model_id, attempt, error_kind — never prompt content).

## 5. Request continuity (Phase 3 scope)

Full contract: [S0-07](S0-07-requestcheckpoint-boundary.md). Rules the
failover engine must honor:

- **Atomic commit:** an assistant turn (including all tool calls) enters
  committed context only after `finish_reason` arrives and the response
  validates.
- **Staged deltas are never visible** to callers; failure discards staging
  wholesale; the retry rebuilds the request from committed context —
  byte-identical across attempts (hash-equality property test).
- **No prefix-resume across providers:** 80 % of a dead stream is discarded,
  not continued (tokenizer/continuation mismatch would corrupt context).
- **Partial tool calls:** assembled per index in staging; committed only with
  `finish_reason=tool_calls`. Mid-stream death discards the entire
  assistant turn, including its text prefix.
- **`outcome_unknown` halts the whole logical request:** after-send timeouts
  (or any failure where non-delivery is not proven) set
  `TimeoutError(outcome_unknown=True)`. On that flag the engine stops —
  **no automatic same-provider retry and no automatic cross-provider
  failover**: switching providers re-sends the same logical request and may
  cause duplicate billing (S0-07 §3 is the single source of truth). Resume
  only per S0-07 §3 — proven non-delivery (a new dispatch then subject to
  the applicable safety and eligibility checks) or the four-gated recovery
  procedure of S0-04 §8 clearing rule (b) explicitly authorizing
  continuation; verified provider idempotency never bypasses an
  outstanding dispatch marker, and a completed outcome never authorizes
  re-execution of the same logical request; **free-only eligibility is
  re-evaluated
  before every permitted attempt**; caller consent never silently overrides
  `free_only`. Duplicate *physical actions* remain Phase 4's problem
  (S0-07 §5).

## 6. Failure scenarios (spec)

1. Only paid candidates remain → abort (`PaidFeatureDisabledError`), task
   surfaces "no free candidate".
2. First candidate rate-limits mid-task → backoff/advance; committed context
   unchanged; single committed message per successful turn (property).
3. Stream dies at 80 % → discard, full regenerate on next candidate.
4. Provider processed, client timed out → `outcome_unknown=True` → **whole
   logical request halted** (no retry, no cross-provider failover), surfaced
   with duplicate-request/billing disclosure; resume only per S0-07 §3.
5. All candidates exhausted → abort with ledger; no partial commit.
6. Circuit-open candidate recovers → half-open probe on next request cycle.

## 7. Test cases (spec)

- Property: candidate set under `free_only` contains zero
  paid/unknown/credit entries (S0-04 P3).
- Priority ordering deterministic across 100 runs; auto mode stable given
  fixed health/latency inputs.
- Failover matrix: one fixture per taxonomy row → assert action
  (retry/advance/circuit/abort) and refutation flag; **mutation routing
  any no-failover class (`ContentFilterError`, `ModelUnavailableError`,
  `UnexpectedRedirectError`, billing `402`) to ordinary advance →
  matrix fails.**
- Context integrity: hash(committed) identical across all attempts; N
  injected failures → exactly 1 committed message.
- Mutation: remove consent filter → failover-to-paid test fails; remove
  staging discard → partial-commit test fails.
- `outcome_unknown` set only for after-send timeouts (before-send → False).

## 8. Sprint placement

Checkpoint types: **S1**. Transport-level timeout classification
(`outcome_unknown`): **S2**. Selection modes + candidate pipeline: **S4**.
Failover engine + continuity properties + circuits: **S5**. Rules recorded
here: **S0**.
