# Retry and uncertain-outcome safety (OD-23, revision 2)

- **Status: PROPOSED. NOT APPROVED.** Revision 2 (2026-12-30) **withdraws the 5xx retry** that revision 1 proposed.
  It also states the delivery semantics that decide when any retry is safe.
- **Approved base rules (unchanged):** A1-19 (safe same-connection retries follow the failure policy; no other
  connection or provider while failover is disabled; `outcome_unknown` never retried), S0-03 §4 and §5, S0-07 §3, and
  S0-08 §6. Where this document is stricter than S0-08 §6, this document applies and S0-08 needs the change in §9.
- **Numeric limits remain provisional** (A1-11 pattern) until the S2 tests support them.

---

## 1. Principle

A retry is allowed only when Skydive can establish one of two things:

1. The earlier attempt was **never delivered** to the provider, so it cannot have been processed; or
2. The provider has **documented** that the same idempotency key with the same body returns the stored result, or
   prevents a second charge, for that endpoint and key scope.

If neither can be established, the earlier attempt is **uncertain**. An uncertain attempt is never retried and never
followed by a switch. This applies whether the status code is 5xx, a timeout after sending, or a dropped connection.

## 2. Three delivery semantics, and the other cases

| Category | What it means | Examples | Retry? | Failover? |
|---|---|---|---|---|
| **A. Safe pre-send retry** | Request bytes were **not delivered**. Proven by a connect-phase failure, or by send-phase evidence that no bytes reached the provider | DNS failure; TCP connect refused or timed out; TLS handshake failure before the request is written | **Yes**, same connection, at most 2 retries (§5) | Only after a proposal the user confirms (A1-21) |
| **B. Provider-confirmed idempotent retry** | The provider **documents** that a repeated key with the same body returns the stored result or blocks a second charge, for this endpoint, for a stated window and scope | **None verified for Phase 3 chat endpoints** (§4) | Only when the adapter enables it for that endpoint after the conditions in §4.3 | Not a failover path |
| **C. Uncertain post-send** | The request may have been received and processed, and the outcome is not proven | 5xx and 529; a timeout or reset after the body was sent; a dropped connection after sending; a malformed success body | **No.** Treated as `outcome_unknown` (halt) | **No** |
| **D. Definitive rejection** | The provider rejected the request and processing is not expected. Examples are 4xx classes in S0-08 §6 | Invalid request, auth error, content filter, model not found | Per class (§3, §4) | Per S0-08 §6 and A1-21 |
| **E. Rate-limit admission (assumed)** | A 429 with a rate-limit code. Treated as rejected before processing. **This is an assumption**, not a provider guarantee | `rate_limit` style codes with `Retry-After` | **Yes**, under §5, with owner decision Q-R1b | Only after a proposal the user confirms |

**Why these categories differ.** Category A is safe because nothing reached the provider, so a repeat cannot duplicate
work. Category B is safe only because the provider promises that the second request returns the first result. Category C
is different: the provider may have run the request and may have charged for it, and a status code or a timeout does
not tell us which happened. Retrying category C can duplicate both work and charges.

## 3. Retry table (revision 2)

| Classified outcome | Category | Retry? | Max same-connection retries | Notes |
|---|---|---|---|---|
| `TimeoutError`, proven pre-send (`outcome_unknown = False`) | A | **Yes** | 2 | C9 billing re-check first |
| `RateLimitError` with a rate-limit code (not quota) | E | **Yes** (Q-R1b) | 2 | Honour `Retry-After` within budget (Q-R3). Surface if the wait is longer |
| `RateLimitError` with a quota or `insufficient_quota` code | D (billing or quota) | **No** | 0 | Check the error code, not the status. OpenAI reports out-of-credit as 429 `insufficient_quota` |
| `ServerError` (500, 502, 503, 504, 529) | **C** | **No. Halt** | 0 | Changed from revision 1. Treated as `outcome_unknown` for policy |
| `TimeoutError` after send (`outcome_unknown = True`) | **C** | **No. Halt** | 0 | Unchanged |
| `CredentialReadError` (local store) | local (no network) | **Yes** | 2 | Credential is not marked missing |
| Anything else | D or unlisted | **No** | 0 | S0-08 §6 is authoritative |

## 4. Idempotency keys: what was verified

### 4.1 Evidence (read 2026-12-30)

| Provider | Primary-source evidence | Status for Phase 3 |
|---|---|---|
| **OpenAI** | The API reference overview (`developers.openai.com/api/reference/overview`) lists the request headers. It contains **no `Idempotency-Key`**. It documents `X-Client-Request-Id` as a **support and tracing** header for chat completions and responses. That header does **not** deduplicate or prevent charges | **Not available.** No category B path. `X-Client-Request-Id` may be sent as a log correlation value only (optional, Q-R5) |
| **OpenRouter** | The API reference overview (`openrouter.ai/docs/api/reference/overview`) describes chat and responses requests and does not mention an idempotency key. An `Idempotency-Key` for `POST /api/v1/videos` appears only in a secondary citation of its docs | **Not available for chat or responses.** Video endpoints are out of scope |
| **Gemini** | The API reference pages read this round do not describe an idempotency key for `generateContent` | **Not verified.** No category B path |
| **Groq** | No primary-source evidence found this round | **Not verified.** No category B path |

Third-party gateways advertise idempotency keys for their own endpoints. Those are not evidence about the provider's
own API, and they are not used here.

### 4.2 Consequence

No Phase 3 adapter sends an `Idempotency-Key` header. Category B is **inactive**. Phase 3 therefore has no
provider-confirmed idempotent retry, and the retry table in §3 contains none.

### 4.3 Conditions for enabling category B later

An adapter may enable idempotent retry for one endpoint only if **all** of these hold, each recorded in the adapter's
capability record and tested:

1. The provider's own documentation states the semantics for that endpoint: same key and same body return the stored
   result, or a second charge is blocked.
2. The documentation states the key scope (organisation, project, or key), the replay window, and what happens to a
   key that is still in flight.
3. The documentation states what happens on a body mismatch (for example, a conflict error).
4. The owner confirms in a live check on Windows (OD-11) that a duplicate key does not produce a second charge.
5. Tests cover the body-mismatch path, the in-flight path, and a replay after a dropped response.
6. Streaming requests are excluded unless the documentation states replay semantics for streams.

## 5. Limits (provisional)

| Setting | Proposed value | Source |
|---|---|---|
| Physical attempts per connection per logical request | 3 (1 + 2 retries), for categories A, E and local `CredentialReadError` | Proposal. Within `FailoverConfig.max_attempts` (S0-01 default 4) |
| `retry_budget_s` (total wait per logical request, including backoff) | 30 s | S0-01 default |
| Backoff | base `backoff_base_s` = 0.5 s, ×2 per retry, cap 8 s, full jitter | S0-01 default for the base; the rest is proposed |
| `Retry-After` | Honoured within the remaining budget; otherwise no retry and surface | Q-R3 |
| Circuit | Each failed attempt counts toward the provisional three-consecutive-transient rule (A1-11) | A1-11 |

## 6. Never retried

- Any outcome with `outcome_unknown = True`, in either mode, including category C. **Absolute.**
- `ServerError` (5xx, 529). Category C. Halted, not retried.
- `AuthError` (401 and 403). Blocked until the credential is replaced or revalidated (A1-11b).
- `QuotaExceededError`, and 429 with a quota or `insufficient_quota` code.
- `InvalidRequestError`, including ambiguous 400 responses.
- `ContextTooLargeError` (any change needs a proposal under A1-17 and A1-21).
- `ContentFilterError`, `ModelUnavailableError`, `UnsupportedCapabilityError`, `UnexpectedRedirectError`.
- Billing `402`, `insufficient_balance`, `PaidFeatureDisabledError`, `CreditSpendDisabledError`.
- `UserCancelled`, and `CredentialNotFoundError`.
- Any failure **after the first streamed byte**. The partial output is discarded and never shown as complete (FO-5).
- Any class not listed in §3.

## 7. What the user sees after an uncertain outcome

When a request halts as uncertain, Skydive shows:

> The provider may have processed this request. It was not retried, and no other provider was used. Nothing was
> confirmed. You can check your provider's usage page, or send the request again as a new request.

A new request is a **user action** and is never automatic. It is labelled as a possible duplicate, and it follows D7
confirmation rules, because it may incur a charge a second time (Q-R4).

## 8. Interaction with failover

- **Failover disabled (default).** Only the primary connection and model are used. Categories A and E are retried on that
  connection under §3 and §5. Category C halts. No other connection is selected (A1-19).
- **Failover enabled (S5).** The same rules apply to the same connection first. Category C halts the logical request and
  produces **no proposal of another candidate**, because a second provider could repeat the work and charge again. A
  category A or E exhaustion may produce a proposal, which the user must confirm (A1-21).
- **No retry or switch to another connection without confirmation.** A switch is never a retry.

**Sprint placement (unchanged from revision 1, except as noted):**

| Part | Sprint | Reason |
|---|---|---|
| Same-connection retry primitive, categories A to E, C1–C10 checks, tests against a mock transport | **S2** (transport and OpenAI adapter, S0-09) | Retry plumbing sits with the call path and classification |
| Budget across the failover chain, proposals, confirmation, cancellation across candidates | **S5** | Failover engine is S5 (A1-09) |
| `ServerError` halt and the `AuthError` change (§9) | **S2** correction | S2 Slice 1 code on this branch encodes revision 1 |
| Gemini, Groq and OpenRouter retry headers and error codes | **S3 and S4** | Provider-specific classification |

## 9. Changes this revision requires (not applied to code)

| Document or code | Current text or behaviour | Required change (after approval) |
|---|---|---|
| S0-08 §6, the "Temporary server failure — 5xx / 529" row | Retry permitted, bounded; failover after retries | Retry **not** permitted; `outcome_unknown` semantics; failover **not** permitted |
| S0-03 §4, the `ServerError` row | "bounded retry-same, then advance" | "Halt (uncertain); no retry; no advance" |
| `src/pc_agent/providers/classifier.py`, `policy_for` (S2 slice 1, on this branch, not merged) | `RateLimitError \| ServerError` → `FailurePolicy(retry_same=True, failover=True, ...)`. Line ~322 maps 500–599 to `ServerError` | `ServerError` → halt (`retry_same=False`, `failover=False`, `halts_logical_request=True`) with an `outcome_unknown` marker. `RateLimitError` keeps its retry, with failover only through a proposal |
| `classifier.py`, `AuthError` row | `FailurePolicy(False, True, False, False)`: automatic advance | Conflicts with A1-21 (pending). Change to a proposal once A1-21 is decided (C-1 in the checklist) |
| Tests | No test checks 5xx halt | Add RT-4 and RT-15 to RT-17 (§10) |

**Sprint placement:** the corrections belong to S2 (classifier and transport). The S2 Slice 1 code on this branch was
written under revision 1 and is therefore **superseded for `ServerError`** once the owner decides Q-R1.

## 10. Test plan (all mocked; no live calls; no real keys)

| ID | Test | Expected result |
|---|---|---|
| RT-1 | 429 with rate-limit code and `Retry-After` 2 s, then success | 2 physical requests; identical bodies (category E) |
| RT-2 | 429 with `insufficient_quota` | 1 request; billing or quota class; no retry |
| RT-3 | 429 with `Retry-After` longer than the remaining budget | 1 request; surfaced; no wait |
| RT-4 | **503 once** | **1 request. Halt. No retry. No advance.** Uncertain message shown |
| RT-5 | `TimeoutError(outcome_unknown=True)` after send | 1 request; halt; no retry; no failover. Mutation: remove the halt → test fails |
| RT-6 | `AuthError` | 1 request; connection circuit open; no retry |
| RT-7 | Ambiguous 400 | 1 request; no retry |
| RT-8 | Cancel during backoff | 0 further requests; no circuit change |
| RT-9 | Free-only: retry target now reports paid or unknown | Retry stopped; 0 further requests |
| RT-10 | Stream fails after the first byte | No retry; partial output not shown as complete |
| RT-11 | Failover disabled, primary exhausted | No request to any other connection. Mutation: allow the next connection → test fails |
| RT-12 | Body hash compared across attempts | Identical hash for every attempt |
| RT-13 | Circuit open | 0 requests; "primary unavailable" |
| RT-14 | Attempt limit | The 4th attempt on one connection is never sent |
| RT-15 | **Mutation: restore `ServerError` retry in `policy_for`** | RT-4 fails |
| RT-16 | **No adapter sends an `Idempotency-Key` header** | Static search over `src/pc_agent/providers/` finds none; test fails if one is added without §4.3 |
| RT-17 | **Classifier policy for each category A to E** | Table test over `policy_for` matches §3 exactly |
| RT-18 | **After uncertain outcome, the user-facing message does not offer automatic resend** | Message text checked; no code path re-sends |

## 11. Open points for the owner

| ID | Question | Recommendation | Consequence |
|---|---|---|---|
| **Q-R1** | Treat 5xx and 529 as **uncertain** (no retry, halt, no switch)? | **Yes** | If **No**, bounded 5xx retry is allowed. That accepts a possible duplicate charge and work for each retry, and the owner accepts that risk in writing |
| **Q-R1b** | Treat a 429 with a rate-limit code as an admission rejection (retry allowed)? | **Yes**, with a rate-limit code only | If **No**, every 429 halts or surfaces with no retry. Slower recovery, lower risk |
| **Q-R2** | Accept the provisional limits in §5 for implementation? | **Yes**, provisional until tested | Changing them later only needs a test update |
| **Q-R3** | Surface instead of waiting when `Retry-After` exceeds the budget? | **Yes** | Avoids long silent waits |
| **Q-R4** | Offer "send again as a new request" after an uncertain outcome, as a labelled, user-initiated action? | **Yes**, with the possible-duplicate label and D7 confirmation | If **No**, the user has to start a new request by hand outside the app |
| **Q-R5** | Send an optional `X-Client-Request-Id` per attempt for support correlation (not deduplication)? | **Yes** | Logs gain a correlation ID; no prompt content is included |

## 12. Evidence used

- Current code read on this branch: `src/pc_agent/providers/classifier.py` (`policy_for`, lines ~344–380; 5xx mapping, line ~322).
- S0-03 §4 and §5; S0-07 §3; S0-08 §6; A1-10, A1-11, A1-11b, A1-17, A1-19, A1-21.
- Primary provider documentation read this round: OpenAI API reference overview; OpenRouter API reference overview.
  Gemini reference pages read this round. Groq: no primary evidence found.
- Provider behaviour notes from earlier rounds (documentation, not live-tested): OpenAI reports out-of-credit as 429
  `insufficient_quota`. Groq sends `retry-after` on 429 only. OpenRouter returns 402 for credit or key limits, 403 for
  budget, and 429 for rate limits.

**Status: PROPOSED. Not approved. No implementation.**
