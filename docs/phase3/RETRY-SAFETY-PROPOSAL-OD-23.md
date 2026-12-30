# Same-connection retry safety (OD-23)

- **Status: PROPOSED. NOT APPROVED.** This document makes the existing approved rule (A1-19) exact. It adds numeric
  limits that are **provisional** until implementation tests support them. It does not add any switch, advance or
  candidate selection.
- **Approved base rules (unchanged):** A1-19 (safe same-connection retries follow the failure policy; no other
  connection or provider while failover is disabled; `outcome_unknown` never retried), S0-03 §4 and §5, S0-08 §6,
  S0-07 §3.
- **Related:** [Amendment A1 §6.2–§6.4](../phase3/AMENDMENT-A1-multi-provider-failover.md), [S0-03](S0-03-selection-and-fallback.md),
  [S0-08](S0-08-api-normalization.md), [S0-01](S0-01-configuration-models.md) (`FailoverConfig` defaults).

## 1. What "retry" means here

A **retry** is another physical request, with the **same** logical request body, sent to the **same** connection, the
**same** provider and the **same** model. A retry is not a switch. Switching is a different action and always needs
user confirmation (ADR-008 D7 proposal, A1-21).

## 2. Conditions that must all hold before any retry

| # | Condition | Why |
|---|---|---|
| C1 | The classified outcome is in the retry table in §3 | Only transient or proven-safe classes are retried |
| C2 | `outcome_unknown` is `False` for this attempt | A1-19, S0-03 §5, S0-08 §6 |
| C3 | No content of a successful response has been received or shown for this attempt | Partial output is never presented as complete (FO-5) |
| C4 | Per-connection attempt limit not reached (§5) | Bounded behaviour |
| C5 | Total wait for this logical request is within `retry_budget_s` (§5) | Bounded latency |
| C6 | The user has not cancelled (A1-10) | Cancellation aborts immediately |
| C7 | The connection's circuit is closed, or the single half-open probe is allowed (A1-11) | Quarantined connections are not retried |
| C8 | The connection is not authentication-blocked (A1-11b) | Auth failures wait for a new or revalidated credential |
| C9 | Billing eligibility is **re-evaluated** for this connection and model before the retry; under `free_only`, a paid or unknown result stops the retry | S0-03 §4, S0-04 |
| C10 | The request body is byte-identical to the first attempt, rebuilt only from committed context | FO-6, S0-07 I3 |

If any condition fails, the retry does not happen. The attempt ledger records the reason (no prompt content).

## 3. Retry table

| Classified outcome | Retry? | Max same-connection retries (proposed) | Wait before retry | Notes |
|---|---|---|---|---|
| `RateLimitError` (429 transient, **not** an insufficient-quota or quota code) | **Yes** | 2 | `Retry-After` if present; otherwise backoff (§5). If `Retry-After` exceeds the remaining budget: **no retry, surface** | Check the error code, not only the status. OpenAI reports out-of-credit as 429 `insufficient_quota`, which is **not** a retry (see below) |
| `ServerError` (500, 502, 503, 504, 529) | **Yes (bounded)** | 2 | Backoff (§5) | See open point Q-R1: a 5xx response does not prove that no charge applied |
| `TimeoutError` with `outcome_unknown = False` (proven non-delivery: connect or pre-send) | **Yes** | 2 | Backoff (§5) | Non-delivery proven, so replay is safe (S0-08 §6). C9 applies |
| `CredentialReadError` (transient local store read failure) | **Yes** | 2 | Backoff (§5) | Local only. The credential is **not** marked missing. No network call involved |
| Everything else | **No** | 0 | — | See §4 |

## 4. Never retried

- `outcome_unknown = True`, including after-send read, write or pool timeouts (S0-03 §5, S0-07 §3). **Absolute.**
- `AuthError` (401 and 403). Blocked until the credential is replaced or revalidated (A1-11b).
- `QuotaExceededError`, and 429 with `insufficient_quota` or any quota code. Cool-down until reset, then surface.
- `InvalidRequestError`, including ambiguous 400 responses with no discriminating body (S0-08 table, "heuristic").
- `ContextTooLargeError` (no same-connection retry; any change needs a proposal under A1-17 and A1-21).
- `ContentFilterError`, `ModelUnavailableError`, `UnsupportedCapabilityError`, `UnexpectedRedirectError`.
- Billing `402`, `insufficient_balance`, `PaidFeatureDisabledError`, `CreditSpendDisabledError`.
- `UserCancelled`.
- `CredentialNotFoundError`.
- Any class not listed in §3. S0-08 §6 is authoritative; an unlisted class is never retried by default.
- Any failure **after the first streamed byte** of a response. The partial output is discarded and never shown as
  complete (FO-5); the request is surfaced as failed or uncertain, not retried.

## 5. Limits and timing (proposed; provisional until tested)

| Setting | Proposed value | Source |
|---|---|---|
| Physical attempts per connection per logical request | 3 (1 + 2 retries) | Proposal. Within `FailoverConfig.max_attempts` (S0-01 default 4) |
| Total attempts across all connections (failover enabled, S5) | ≤ `max_attempts` (default 4) | S0-01 |
| `retry_budget_s` (total wait for one logical request, including backoff) | 30 s | S0-01 default |
| Backoff base | `backoff_base_s` = 0.5 s | S0-01 default |
| Backoff growth | ×2 per retry, cap 8 s, full jitter | Proposal |
| `Retry-After` | Honoured if within the remaining budget. Otherwise no retry | Proposal |
| Circuit interaction | Each failed attempt counts toward the three-consecutive-transient-failure rule (A1-11, provisional) | A1-11 |

**Numeric values are provisional.** They become permanent only after the S2 tests show the behaviour and the rationale
is recorded in the S2 notes (A1-11).

## 6. Interaction with failover

- **Failover disabled (default):** only the primary connection and model are used. Retries follow §3 on that connection.
  No other connection, model or provider is selected (A1-19). When retries are exhausted, the failure is surfaced with
  its classified reason.
- **Failover enabled (S5):** retries on the **same** connection happen first, under §2–§5. Only after retries are
  exhausted, or for a class that is not retryable, does the engine produce a **proposal** of another candidate. The
  request does not continue until the user confirms it (A1-21).
- **No retry to another connection, ever, without confirmation.** A retry to a different connection is a switch.

## 7. Cancellation and time

- User cancellation during a backoff wait stops the wait at once. Zero further requests are sent. No circuit state
  changes (A1-10, FO-8).
- A retry is never started after the request deadline has passed.

## 8. Sprint placement (corrects an earlier row)

An earlier version of the owner approval package placed OD-23 in S5 only. That was incomplete.

| Part | Sprint | Reason |
|---|---|---|
| Same-connection retry primitive, classification inputs, C1–C10 checks, tests against a mock transport | **S2** (transport and OpenAI adapter, S0-09) | Retry plumbing sits with the call path and classification |
| Budget across the failover chain, proposals, confirmation, cancellation across candidates | **S5** | Failover engine is S5 (A1-09) |
| Gemini, Groq and OpenRouter retry headers and error codes | **S3 and S4** | Provider-specific classification (for example, Groq sends `retry-after` on 429 only) |

Disabled-mode retries (A1-19) therefore do not wait for S5. They are part of the S2 provider call path.

## 9. Test plan (all mocked; no live calls; no real keys)

| ID | Test | Expected result |
|---|---|---|
| RT-1 | 429 with `Retry-After` 2 s, then success | Exactly 2 physical requests; byte-identical bodies |
| RT-2 | 429 with `insufficient_quota` | 1 request; billing or quota class; no retry |
| RT-3 | 429 with `Retry-After` longer than the remaining budget | 1 request; surfaced; no wait |
| RT-4 | 503 three times | 3 requests total (1 + 2 retries); then surfaced; ledger has 3 entries |
| RT-5 | `TimeoutError(outcome_unknown=True)` on the first attempt | 1 request; no retry; no failover (mutation: remove the check → test fails) |
| RT-6 | `AuthError` | 1 request; connection circuit open; no retry |
| RT-7 | Ambiguous 400 | 1 request; no retry |
| RT-8 | Cancel during backoff | 0 further requests; no circuit change |
| RT-9 | Free-only: retry target now reports paid or unknown | Retry stopped; 0 further requests |
| RT-10 | Streamed response fails after the first byte | No retry; partial output not shown as complete |
| RT-11 | Failover disabled, primary exhausted | No request to any other connection (mutation: allow the next connection → test fails) |
| RT-12 | Body hash compared across attempts | Identical hash for every attempt |
| RT-13 | Circuit open | 0 requests; "primary unavailable" |
| RT-14 | Exact attempt limit | Attempt 4 is never sent on one connection (mutation: raise the limit → test fails) |

## 10. Open points for the owner

| ID | Question | Recommendation | Consequence |
|---|---|---|---|
| **Q-R1** | Retry 5xx responses (`ServerError`)? | **Yes, bounded (2 retries).** A 5xx means the provider returned a response. Charges for failed calls are not verified for each provider | If **No**, 5xx surfaces at once and the user decides whether to resend. Lower spend risk, slower recovery |
| **Q-R2** | Accept the provisional limits in §5 for implementation? | **Yes**, provisional until tested | Changing them later needs only a test update |
| **Q-R3** | Surface instead of waiting when `Retry-After` exceeds the budget? | **Yes** | Avoids long silent waits |

## 11. Evidence used

- S0-03 §4 and §5; S0-08 §6 table (retry and failover columns); S0-07 §3; A1-10, A1-11, A1-11b, A1-17, A1-19, A1-21.
- Provider notes read earlier (documentation, not verified by live calls): OpenAI reports out-of-credit as 429
  `insufficient_quota` and asks clients to check the error code. Groq sends `retry-after` on 429 only. OpenRouter returns
  402 for credit or key limits, 403 for budget and 429 for rate limits.

**Status: PROPOSED. Not approved. No implementation.**
