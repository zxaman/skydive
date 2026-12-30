# Provider Usage & Quota Monitor — design and data availability

**Status: PROPOSED. Not approved. Not implemented.** Scope, sprint placement and the
decisions in §11 need owner approval before any code is written.

Related: [Amendment A1](AMENDMENT-A1-multi-provider-failover.md),
[Implementation plan](IMPLEMENTATION-PLAN-A1.md), [S0-04](S0-04-free-only-billing-threat-model.md),
[S0-03](S0-03-selection-and-fallback.md), [ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md) (D7).

**Evidence labels**
- **[OFFICIAL-FETCHED]** the provider's own page, read in full or in the cited part on 2026-12-30.
- **[OFFICIAL-EXCERPT]** the provider's own host, read as a search excerpt only. Re-verify before
  implementation.
- **[THIRD-PARTY]** not an official source. Not relied on for any decision.

---

## 1. Principles

1. **Never combine metrics.** Requests, tokens, spend, remaining balance, rate-limit headroom and
   per-key limits are separate values. There is no single "usage %" across them.
2. **Three data states only.** Every value carries exactly one state:
   - **VERIFIED**: supplied by a provider usage or quota source. The source endpoint or header and
     the fetch time are stored.
   - **ESTIMATED**: calculated by Skydive from its own recorded calls and a stated assumption. The
     formula and the assumption are shown.
   - **UNAVAILABLE**: the data cannot be obtained reliably. A reason is shown.
3. **Never present an estimate as provider quota.** ESTIMATED values never trigger the quota
   warning thresholds, and never appear in a field labelled "remaining quota".
4. **Never invent a number.** No remaining quota, percentage, price or reset time is produced from
   a guess. A missing denominator means UNAVAILABLE, not 0% and not 100%.
5. **Model lists are not billing sources.** Model-list responses are used for model identity only.
   None of the four providers' model-list responses is treated as a source of price, quota or
   billing class (§5).
6. **No usage data leaves the PC** except the read-only usage requests the user explicitly enables,
   sent to the selected provider.

---

## 2. What is recorded locally (ESTIMATED inputs)

Skydive records only the facts it observes on its own calls. No prompt or response content is
stored.

| Field | Source | Notes |
|---|---|---|
| `connection_id`, `model_id` | Skydive config | Identity, never a key |
| `timestamp_utc` | Skydive clock | Used for daily, weekly and monthly windows |
| `call_kind` | Skydive | `test` (model-list check) or `request` (a real task call). Only `request` counts as usage |
| `outcome` | Classifier (S0-03 table) | Success, classified error, or `outcome_unknown` |
| `input_tokens`, `output_tokens` | Provider response usage fields, when the response contains them | Stored as reported. Missing values are stored as missing, never as 0 |
| `http_status`, `ratelimit_*` headers | Transport | Only the header values listed in §4 |

**Retention:** local only, default 30 days, configurable. Deleting the usage history never changes
credentials or configuration.

**Storage choice:** a local file under the existing app data directory. Whether this is JSON-lines or
SQLite is an implementation detail. SQLite is in the Python standard library, so it adds no
dependency. The choice is an open item (§11) only because the file format affects the migration plan.

---

## 3. Provider data availability matrix

Each cell states the data state the provider can support. "Needs" lists the extra credential or
setup. "Source" links the evidence.

### 3.1 OpenRouter

| Metric | State | Needs | Source |
|---|---|---|---|
| Key-scoped spend (USD): all-time, daily, weekly, monthly | **VERIFIED** | The connection's own key | [OFFICIAL-FETCHED] `GET /api/v1/key` → `usage`, `usage_daily`, `usage_weekly`, `usage_monthly` |
| Per-key spending cap: `limit`, `limit_remaining`, `limit_reset` | **VERIFIED** when the key has a cap. **UNAVAILABLE** when `limit` is null | The connection's own key | [OFFICIAL-FETCHED] same endpoint. The page says `limit_remaining` is a per-key cap, not the account balance |
| Enforced budgets and effective budget | **VERIFIED** | The connection's own key | [OFFICIAL-FETCHED] `budgets`, `effective_budget` |
| Free-model requests today: `used`, `limit`, `remaining` | **VERIFIED** | The connection's own key | [OFFICIAL-FETCHED] `free_model_daily_requests` |
| Account balance (`total_credits − total_usage`) | **VERIFIED** only with a management or admin key. Otherwise **UNAVAILABLE** | A separate management key | [OFFICIAL-FETCHED] `GET /api/v1/credits`. Returns 403 for non-admin keys |
| BYOK usage | **VERIFIED**, reported separately. Not in the `usage_*` fields | The connection's own key | [OFFICIAL-FETCHED] `byok_usage_*` |
| Requests and tokens used | **ESTIMATED** from local records. The key endpoint does not return request or token totals | None | §2 |
| Rate-limit headroom | Capacity headers (`X-Ratelimit-*`) appear only when a capacity limit applies. Otherwise **UNAVAILABLE** | None | [OFFICIAL-FETCHED] limits page |

**Routing constraint (A1-18):** every OpenRouter request sends `provider.allow_fallbacks = false`,
so OpenRouter's own provider-side fallback cannot move a request to another upstream provider. Skydive
keeps control of candidate selection and failover.

### 3.2 OpenAI

| Metric | State | Needs | Source |
|---|---|---|---|
| Spend (USD) by day, optionally by project or API key | **VERIFIED** with an **Admin key** only | A separate Admin key (`sk-admin-…`) that must never be used for model calls | [OFFICIAL-EXCERPT] Costs API reference, `GET /v1/organization/costs` |
| Token and request usage by day | **VERIFIED** with an Admin key only | Admin key | [OFFICIAL-EXCERPT] Usage API, `/v1/organization/usage/*` |
| Monthly hard spend limit | **VERIFIED** with an Admin key only | Admin key | [OFFICIAL-EXCERPT] Admin APIs page, spend-limit endpoints |
| Remaining prepaid balance | **UNAVAILABLE**. No balance endpoint found in the official pages read. A third-party source says none exists, which is not relied on | — | [THIRD-PARTY] only |
| Rate-limit headroom: `x-ratelimit-remaining-requests`, `x-ratelimit-remaining-tokens`, `x-ratelimit-reset-*`, `x-ratelimit-limit-*` | **VERIFIED** from response headers, for the organization's current window | None. Headers arrive with normal model calls | [OFFICIAL-EXCERPT] Rate-limits guide |
| Requests and tokens for a normal key | **ESTIMATED** from local records | None | §2 |
| Out-of-credit behaviour | A `429` with error code `insufficient_quota`. The status code alone is not enough to classify it | — | [OFFICIAL-EXCERPT] rate-limits guide |

**Caution:** the Costs API groups spend by project and API key, not by Skydive connection. Mapping
a Skydive connection to an OpenAI API key needs a user-entered mapping and a check that the
mapped key still exists. Until the mapping is confirmed, OpenAI spend is shown as organization or
project spend, not per connection.

### 3.3 Groq

| Metric | State | Needs | Source |
|---|---|---|---|
| Requests remaining today (RPD) | **VERIFIED** from `x-ratelimit-remaining-requests` and `x-ratelimit-reset-requests` | None. Headers arrive with normal model calls | [OFFICIAL-FETCHED] Groq rate-limits page |
| Tokens remaining this minute (TPM) | **VERIFIED** from `x-ratelimit-remaining-tokens` and `x-ratelimit-reset-tokens` | None | [OFFICIAL-FETCHED] same page |
| Limit values for the organization | **VERIFIED** from the `x-ratelimit-limit-*` headers. The public table is a summary and is not used as a denominator | None | [OFFICIAL-FETCHED] same page: "high level summary and there may be exceptions" |
| `retry-after` | Present only on `429`. Used for the retry delay, not as quota | — | [OFFICIAL-FETCHED] same page |
| Daily token cap (TPD) | **UNAVAILABLE**. The page documents TPD but no header for it | — | [OFFICIAL-FETCHED] page lists TPD; no TPD header documented |
| Spend, balance, billing | **UNAVAILABLE**. No usage or balance endpoint in the page read. Usage is shown only in the console | — | [OFFICIAL-FETCHED] page read; no such endpoint documented there |
| Requests and tokens used | **ESTIMATED** from local records | None | §2 |

### 3.4 Google Gemini

| Metric | State | Needs | Source |
|---|---|---|---|
| Remaining quota (RPM, TPM, RPD) | **UNAVAILABLE** through the API for an AI Studio key. Limits are viewable only in AI Studio | — | [OFFICIAL-FETCHED] rate-limits page links to AI Studio. [OFFICIAL-EXCERPT] Google staff reply on the developer forum: no public API, OAuth scope or rate-limit header for remaining quota |
| Spend-based limit (per 10 minutes, by tier) | **UNAVAILABLE**. The tier is not readable through the API | — | [OFFICIAL-FETCHED] tier table |
| Usage tier | **UNAVAILABLE** through the API | — | [OFFICIAL-FETCHED] usage-tier section |
| Spend and billing | **UNAVAILABLE** through the API. The AI Studio billing and cost dashboards exist | — | [OFFICIAL-EXCERPT] AI Studio announcements |
| Cloud Monitoring quota metrics | **Possible but out of MVP scope.** Needs a Google Cloud project and credentials, which the forum describes as too heavy for ordinary users | A Google Cloud project and service credentials | [OFFICIAL-EXCERPT] forum reply. Not verified in detail |
| Requests and tokens used | **ESTIMATED** from local records. Response usage metadata is to be verified at S3 | None | §2 |
| Rate-limit headroom from response headers | **UNAVAILABLE**. No quota headers are documented on the page read | — | [OFFICIAL-FETCHED] (partial read). Re-verify at S3 |

**Gemini limits are project-scoped.** Two keys in one Google Cloud project share one pool. The
connection label cannot be treated as a separate quota.

### 3.5 Summary

| Provider | Remaining quota | Spend | Requests/tokens | Rate-limit headroom | Extra credential |
|---|---|---|---|---|---|
| OpenRouter | VERIFIED (per-key cap, if set; free-model daily count) | VERIFIED (per key, USD) | ESTIMATED | Partial | None for per-key data. Management key for account balance |
| OpenAI | UNAVAILABLE for a normal key | VERIFIED with Admin key | VERIFIED with Admin key, else ESTIMATED | VERIFIED (headers) | Admin key, optional |
| Groq | VERIFIED for requests per day and tokens per minute headroom. Daily token cap UNAVAILABLE | UNAVAILABLE | ESTIMATED | VERIFIED (headers) | None |
| Gemini | UNAVAILABLE | UNAVAILABLE | ESTIMATED | UNAVAILABLE | None in MVP. Cloud Monitoring is a later option |
| `openai-compat` (custom) | UNAVAILABLE | UNAVAILABLE | ESTIMATED | UNAVAILABLE | Not in scope (D5 gate) |

---

## 4. Rate-limit headroom (separate from quota)

Rate-limit headroom describes the **current window**. It is not a quota or a balance.

- Fields come from response headers only, and only for the fixed set: `retry-after`,
  `x-ratelimit-limit-requests`, `x-ratelimit-remaining-requests`, `x-ratelimit-reset-requests`,
  `x-ratelimit-limit-tokens`, `x-ratelimit-remaining-tokens`, `x-ratelimit-reset-tokens`.
- Header names are compared case-insensitively. Values are parsed strictly. Anything else is ignored.
- Each window is labelled by its period, taken from the provider's own documentation. Groq states that
  request headers refer to the daily request limit and token headers to the per-minute token limit.
  Those meanings are not inferred from the header name.
- A window is shown only when both the remaining value and the limit value are present.

---

## 5. Billing classification of models

The owner's rule: never invent pricing. The billing class is shown with its source.

| Class | Meaning | Source allowed |
|---|---|---|
| `free_documented` | The provider documents a free tier for this model | A provider documentation snapshot, with its URL and date. Not the model list |
| `paid_user_entered` | The user has entered a price for the model | The user, with a date |
| `usage_based_unknown` | Charged by usage, price not known | — |
| `unknown` | No source | — |

- The model-list response is never a source for any class. The owner's instruction is: do not assume
  model-list APIs expose pricing or quota.
- A class from a documentation snapshot expires after a stated age. After expiry it becomes `unknown`.
- Under `billing_consent = free_only` (the default), ADR-008 D7 and S0-04 §4 apply. Eligibility needs
  machine-verified zero-spend evidence. A `free_documented` class alone is **not** sufficient. This
  section does not change those rules.

---

## 6. Warning thresholds

Defaults (owner-proposed, PROPOSED until approved): **70 %** normal monitoring · **80 %** warning ·
**90 %** critical · **100 %** exhausted.

Rules:
- Thresholds apply **only** to a VERIFIED metric with a VERIFIED denominator. Examples: the OpenRouter
  per-key cap, the OpenRouter free-model daily count, and Groq or OpenAI rate-limit headroom for the
  current window.
- ESTIMATED and UNAVAILABLE metrics never trigger thresholds.
- The 100 % state for a rate-limit window means the remaining value is 0 for that window. It is not a
  quota exhaustion, and it does not by itself trigger a model switch.
- Thresholds are configurable within bounds: each value between 50 and 100, strictly increasing.
- A threshold crossing produces a notice. It never changes routing on its own (§7).

---

## 7. Behaviour rules

1. **No silent switching.** Reaching a threshold, exhausting a quota, or a billing change never moves a
   request to another model, account or provider on its own.
2. **Explicit confirmation** is required for quota exhaustion, billing changes and provider changes, even
   when automatic failover is enabled. **PROPOSED**: this is not yet an approved decision. It needs owner
   approval (§11, and the [D7 proposal](../adr/ADR-008-D7-amendment-proposal.md) for paid switching).
3. **Outcome-unknown.** If the previous request's outcome is uncertain, Skydive does not retry and does
   not switch. It explains the uncertainty and waits for the user (A1 §6.3; S0-07 §3).
4. **Free and paid alike.** The confirmation applies to free and paid alternatives.
5. **Estimates are labelled** wherever they appear, with the formula and the assumption shown.

---

## 8. User interface

### 8.1 Orb (compact)
- One compact indicator for the **active** connection and model.
- Shows the worst VERIFIED state among its metrics, with the metric name. Example: "Groq requests
  today 82 % used (verified, headers, 14:03)".
- Shows "usage unavailable" when no VERIFIED metric exists. It does not show a percentage.
- Placement belongs to the panel-integration milestone (M5). Not in Phase 3.

### 8.2 Settings: usage dashboard
- One section per configured connection, grouped by provider.
- For each metric: value or "unavailable", state badge (VERIFIED / ESTIMATED / UNAVAILABLE), data source,
  last updated time, and a plain reason for any UNAVAILABLE value.
- Circular progress indicators appear **only** for VERIFIED metrics with a VERIFIED denominator. Each
  ring is labelled with its own metric. Rings are never combined.
- A refresh action for verified sources. Refresh is user-initiated and sends only the read-only usage
  request for that connection.
- Admin or management key entry is an explicit, separate step with its own consent text. It is off by
  default.

### 8.3 Model-switching dialog
- Shown only after a threshold, exhaustion, or a failure that requires a choice.
- Lists eligible alternatives: same connection other model, same provider other connection, other
  configured provider, and "stop the task".
- Each row shows provider, connection label, model ID, billing class with source and date, and the usage
  state of its metrics.
- The user must select and approve an alternative. There is no default choice that continues the task
  automatically.
- If `outcome_unknown` applies, the dialog explains the uncertainty and offers only "stop" and "wait"
  unless the user has resolved the uncertainty (S0-07 §3).

### 8.4 Wording rules
- Never "remaining quota" for an ESTIMATED value.
- Never "verified" for a model-list value.
- Never "free" unless the class is `free_documented` and shows its source.

---

## 9. Sprint placement and dependencies

Work items are numbered WI-12 to WI-19 in the [implementation plan](IMPLEMENTATION-PLAN-A1.md#13-usage--quota-monitor-work-items-proposed).

| Item | Sprint | Depends on |
|---|---|---|
| Local usage records and the three-state model (WI-12) | S2 (transport and records) | Transport response metadata (S2) |
| Rate-limit header capture and headroom (WI-13, OpenAI and Groq) | S2 for capture, S3 for display | S2 transport, OpenAI adapter (M1) |
| OpenRouter per-key reads (WI-14) | S4 | OpenRouter adapter (S4) |
| Thresholds and notices (WI-15) | S4 | WI-12, WI-13, WI-14 |
| Settings usage dashboard (WI-16) | S4 | WI-12 to WI-15 |
| OpenAI admin usage and costs, optional (WI-17) | Later, after approval | Admin credential decision (§11) |
| Model-switching dialog (WI-18) | S5 | Candidate pipeline (S4), failover engine (S5) |
| Orb compact indicator (WI-19) | M5 (panel integration) | WI-15 |

**Provider API dependencies:** each read above depends on the provider's current response format.
Each must be re-verified at the start of its adapter's sprint.

---

## 10. Risks

| Risk | Mitigation |
|---|---|
| A provider changes a header name or endpoint | Parse strictly. Unknown or missing values become UNAVAILABLE. Contract tests per provider |
| An estimate is mistaken for a quota | Three-state badge on every value. ESTIMATED never triggers thresholds |
| Admin key stored and misused | Separate credential, off by default, never used for model calls, its own consent text |
| Spend mapped to the wrong connection | Mapping is user-entered and verified. Until then show organization or project spend |
| Usage data accumulates on disk | Retention limit, deletion action, no content stored |
| Headers from another account leak into a display | Headers are stored per connection only |

---

## 11. Owner decisions required (remaining)

Each item lists the recommendation and what follows from it. Nothing here is approved.

1. **Scope and sprint placement (WI-12 to WI-19, §9).** *Recommend:* approve WI-12 to WI-16 for S2 and S4 as
   proposed, WI-18 with S5, WI-19 with M5, and defer WI-17. *Consequence:* the monitor adds work in S2 and S4.
   It has no dependency outside Phase 3 except the M5 orb placement.

2. **Admin key (OpenAI) and management key (OpenRouter account balance).** *Recommend:* **not in the MVP.**
   Both stay optional and are deferred (WI-17). No MVP feature requires them. The OpenAI admin key is a
   high-privilege secret that must never ship. The OpenRouter per-key cap (`GET /api/v1/key`) needs no extra key.
   *Consequence:* OpenAI spend and OpenRouter account balance show UNAVAILABLE in the MVP.

3. **Threshold defaults 70 / 80 / 90 / 100 (§6).** *Recommend:* approve, with the bounds 50–100 and strictly
   increasing. *Consequence:* the thresholds only produce notices. They never change routing, and they apply only
   to verified metrics with a verified denominator.

4. **Local storage format for usage records (WI-12).** *Recommend:* SQLite through Python's standard
   `sqlite3` module. It is in the standard library, so it needs no new dependency. *Consequence:* transactional
   writes and simple retention queries. A new file sits beside `config.json`, and the config migration is unaffected.
   JSON-lines needs no library, but writes and queries are harder to make atomic.

5. **Gemini Cloud Monitoring path.** *Recommend:* out of the MVP. It needs a Google Cloud project and service
   credentials, which is too heavy for an ordinary user. *Consequence:* Gemini shows UNAVAILABLE for quota,
   spend and headroom in the MVP.

**Superseded in this document.** Former item 4 (paid-candidate prompts) and former item 5 (automatic failover
after transient errors) are now decided by the ADR-008 D7 proposal (Q-D7-1 to Q-D7-6) and A1-21. The
recommended answer under both is: no automatic advance, and a confirmation before every switch
(see [D7 proposal](../adr/ADR-008-D7-amendment-proposal.md) and [plan §11](IMPLEMENTATION-PLAN-A1.md)).
