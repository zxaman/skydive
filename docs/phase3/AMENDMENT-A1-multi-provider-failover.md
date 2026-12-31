# Amendment A1 — Multi-provider model management, priority and failover

**Status: owner decisions recorded 2026-12-30. The status label of each decision in §3 is
authoritative: APPROVED, PROVISIONAL (A1-11), or PENDING OWNER (A1-14, A1-15 and A1-21). S1.1 is implemented on the feature branch under limited owner authorisation
(WI-1, WI-5, WI-6). No later sprint has started. Further implementation requires the owner's
explicit approval of [the implementation plan](IMPLEMENTATION-PLAN-A1.md).**

- Nothing in ADR-008 D1–D10 is changed. ADR-008 remains `Accepted`.
- **PROVISIONAL** values are working defaults until implementation tests and documented
  rationale support them (A1-11).
- Evidence labels: **[FACT]** = repository text or an official page read in this work.
  **[SEC]** = secondary source only.

Related: [ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md),
[S0-01](S0-01-configuration-models.md), [S0-03](S0-03-selection-and-fallback.md),
[S0-04](S0-04-free-only-billing-threat-model.md), [S0-08](S0-08-api-normalization.md),
[S0-09](S0-09-sprint-plan.md), [Implementation plan](IMPLEMENTATION-PLAN-A1.md).

---

## 1. Scope

Covers the Phase 3 provider set, the provider / connection / model separation, primary selection
and a single priority order, the automatic failover setting, provider detection from a pasted key,
configuration migration from M1/M2, and sequencing.

Does **not** cover: implementing any adapter; the failover engine (S5); microphone capture
(Phase 8); Ollama or any local LLM (ADR-008 D1 unchanged); any hosted backend, account or cloud
service.

---

## 2. Provider status matrix

Three separate levels. A provider is **supported** only at level 3.

| Provider | In Phase 3 scope (D4) | 1. Catalogue entry (code) | 2. Adapter implemented | 3. Tested and verified |
|---|---|---|---|---|
| OpenAI | Yes | Yes, available | **Yes** (`openai_adapter.py`, M1 `a4e634a`) | Offline mock tests only. **Not verified live.** |
| Google Gemini | Yes | Yes, not available | No (S3) | No |
| Groq | Yes | Yes, not available | No (S4) | No |
| OpenRouter | Yes | **No** — add in S1.1 (catalogue, not available) | No (S4) | No |
| Anthropic | **No — excluded from Phase 3 (A1-01)** | Yes, not available — **remove in S1.1** | No, not planned | — |
| `openai-compat` (custom endpoint) | Gated by D5 (IP pinning) | No | No | No |

**Registry profiles are not support.** `providers/registry.py` registers profiles for `openai`,
`groq`, `openrouter`, `gemini` and `openai-compat` [FACT]. A profile lets a connection be
*validated*. It does not make the provider *routable*. Routing requires an implemented adapter
(see the implementation plan, item 6). Anthropic has no registry profile [FACT].

---

## 3. Decision register

Status values: **APPROVED** (owner decision) · **PROVISIONAL** (working default, revisit with
evidence) · **APPLIED** (documentation correction made).

| ID | Topic | Decision | Status |
|---|---|---|---|
| A1-01 | Provider set | OpenAI, Gemini, Groq, OpenRouter. Anthropic excluded from Phase 3. | APPROVED |
| A1-02 | "Supported" meaning | Catalogue presence is not support. Support = adapter + contract tests + verification. | APPROVED |
| A1-03 | Multiple connections per provider | Yes. Each connection has its own key, label, priority and billing consent. | APPROVED |
| A1-04 | Any connection can be primary | Yes. "Set as primary" moves that connection/model to the highest priority. | APPROVED |
| A1-05 | Remove `role` | Remove `role`. `priority` is the single ordering source. Legacy `role` migrated (§7). | APPROVED |
| A1-06 | Equal-priority tie-break | Stable connection **`id`** ordering when priorities are equal. | APPROVED |
| A1-07 | Failover setting | Explicit enable/disable. **Default: disabled.** | APPROVED |
| A1-08 | Failover is part of routing | Yes, in the routing design (S0-03 §4). | APPROVED |
| A1-09 | Engine timing | Failover **engine stays in S5**. Config, primary, priority UI and the setting may land earlier. | APPROVED |
| A1-10 | User cancellation | Abort immediately. No retry, no advance, no circuit change. | APPROVED |
| A1-11 | Circuit breaker values | 3 consecutive transient failures; 60 s cooldown; one half-open probe. Provisional until supported by implementation tests and rationale. | **PROVISIONAL** |
| A1-11b | Authentication circuit | `AuthError` stays blocked until the credential is replaced or explicitly revalidated. No timer. | APPROVED |
| A1-12 | Provider detection | Best-effort. Prefixes suggest, never decide. No network request just to identify a key. Never log or echo a key. | APPROVED |
| A1-13 | Key destination | A key is **never sent to a provider the user did not select**. | APPROVED |
| A1-14 | S0 headers | The S0 headers had been changed to "Approved (B2)" without owner acknowledgement. Reverted to "Draft — awaiting approval" on 2026-12-30. S0 status is pending owner confirmation. | REVERTED, PENDING OWNER |
| A1-15 | ADR-008 status in S0-09 | Row S0 reads ADR-008 `Accepted`, per the owner's standing constraint. The B2 provenance is pending owner confirmation (A1-14). | APPLIED, PENDING OWNER |
| A1-16 | Multiple models per connection | Approved. `routing_models` lists several models under one connection. Connection identity (`id`, credential ref) is kept separate from each model identity. | APPROVED |
| A1-17 | Context overflow | Approved. Advance **only** to a candidate with a larger known context window **and** that satisfies every other capability and billing restriction. Otherwise surface the error. | APPROVED |
| A1-18 | OpenRouter provider-side fallback | Approved. Disable OpenRouter's provider-side fallback **per request** (`provider.allow_fallbacks = false`, verified below). Skydive keeps control of candidate selection and failover. | APPROVED |
| A1-19 | Retries with failover disabled | Approved. Safe same-connection retries follow the failure policy. No other connection or provider may be selected while failover is disabled. **An `outcome_unknown` request is never retried.** | APPROVED |
| A1-20 | Configuration migration | Approved with safeguards (§7): backup before the first migration save; never overwrite a backup; verify the backup before touching the original; preserve credential refs; convert legacy `role` into priority before strict validation; idempotent; on failure keep the original and report. | APPROVED |
| A1-21 | Switching requires explicit confirmation (owner product decision, 2026-12-30) | The user-selected model, connection and provider stay active. Skydive may use free and paid models. No model, connection or provider changes without explicit user confirmation that discloses known pricing, or that pricing is unknown. Automatic failover and automatic selection (ADR-008 D6(b)) produce **proposals**; they cannot bypass confirmation. `outcome_unknown` never triggers a retry or a switch. If no acceptable alternative exists, stop and explain. Would supersede the automatic-advance wording in §6.3, A1-07, A1-17 and A1-19 if approved. **Proposed, not approved.** See [ADR-008 D6(b) and D7 amendment proposal](../adr/ADR-008-D7-amendment-proposal.md) (OD-04, OD-07). | PENDING OWNER |

### 3.1 A1-18 verification

[FACT] OpenRouter's Provider Routing page (`openrouter.ai/docs/guides/routing/provider-selection`,
read 2026-12-30) documents a `provider` object in the request body for Chat Completions and
Responses. It has `allow_fallbacks` (boolean, default `true`): "Whether to allow backup providers
when the primary is unavailable." Setting it to `false` is the per-request switch.
The same page says that with default routing, a failed request is retried on another provider. The
implementation must therefore always send `allow_fallbacks: false` and send exactly one model per
request. The implementation tests must check that the field is present in every OpenRouter request
body.

---

## 4. Provider detection (best-effort)

### 4.1 Principles

- A prefix is a **suggestion**. The user always confirms the provider.
- No network request identifies a key. Network is used only after the user presses **Validate**,
  and only against the selected provider (A1-12, A1-13).
- A key is never logged, echoed or shown again after saving.

### 4.2 Prefix hints

| Hint | Suggests | Verification status |
|---|---|---|
| `sk-` but not `sk-ant-` and not `sk-or-` | OpenAI | **[FACT]** existing rule; exclusions are the M1/M2 fix (`4d3018d`) |
| `sk-or-v1-` followed by 64 lowercase hex | OpenRouter | **[FACT]** OpenRouter authentication page |
| `sk-ant-` | Not a supported provider in this version (no suggestion) | **[FACT]** Anthropic prefix on its own docs |
| `gsk_` | Groq | **[SEC]** not confirmed on Groq's site |
| `AIza` (legacy) / `AQ.` (newer) | Gemini | **[SEC]** not confirmed on Google's page |

### 4.3 Decision rules

1. Local normalisation only (existing rules).
2. Exactly one hint **and** that provider has an implemented adapter → "Detected: <provider>. Is
   this correct?" The user confirms or changes it.
3. Zero hints, several hints, or a hint for an unsupported provider → the user picks from the list.
   Nothing is auto-selected.
4. Validate → one read-only model-list request to the selected provider.
   - Accepted → save the key to Credential Manager, store the reference, show the models.
   - Rejected (401/403) → "This key was not accepted by <provider>." Nothing is saved.
   - Network, rate-limit or provider error → safe message (S0-08 §6). Nothing is saved.

### 4.4 Acceptance criteria

- **PD-1** Each fixture hint gives the expected suggestion list (synthetic keys only). Zero or
  multiple hints never auto-select.
- **PD-2** Zero outbound requests before Validate (counted at the transport mock).
- **PD-3** A key is never sent to a provider other than the one selected. A 401 from the selected
  provider causes exactly one request in total.
- **PD-4** No key, prefix or hint string appears in UI text, logs or exception messages.
- **PD-5** A rejected key is not written to Credential Manager or to the config file.
- **PD-6** `sk-ant-` keys produce "not a supported provider in this version", not a suggestion.

---

## 5. Connections, models, primary and priority

### 5.1 Concepts (kept separate)

```
Provider  (kind: openai | gemini | groq | openrouter)          what the service is
  └─ Connection  (id, label, credential_ref, enabled, priority, billing_consent)   one account / key
       ├─ routing_models: [model_a, model_b, ...]   ordered; models the user routes through it
       └─ models: discovered list (stored, not ordered)
Candidate = (connection.id, model_id)                          what routing orders
```

- `connection.id` is the stable identity. It is used for the credential reference, logs (no key
  material) and tie-breaks. A label is display text only.
- `model_id` is the provider-side model name. It is never a credential holder.
- The credential reference belongs to the connection, never to a model.

### 5.2 Ordering and primary

- Candidate order: `connection.priority` ascending → position of the model in `routing_models` →
  `connection.id` ascending (A1-06).
- **Primary** = the first candidate in that order whose connection is enabled and routable. Exactly
  one primary exists whenever at least one such candidate exists.
- **Set primary (connection C, model M):** C gets priority 0; M moves to index 0 of C's
  `routing_models`; all other connections are renumbered 1…n, keeping their relative order.
- Disabled connections are never primary and never appear in the failover list. They keep their
  priority values.
- A connection whose kind has no implemented adapter is **quarantined**: it is kept in the file
  unchanged, is not routable, and is shown as "not available in this version" (see §7.6).
- Ordering is a pure function of saved config.

### 5.3 Acceptance criteria

- **PR-1** For any set of enabled routable connections, the primary is the minimum priority
  (property test).
- **PR-2** "Set as primary" on the second or third provider makes it the only primary after save.
- **PR-3** Disabled and quarantined connections never appear as primary or in the failover list.
- **PR-4** Ordering is stable across 100 evaluations of the same config.
- **PR-5** After any save, enabled routable priorities have no gaps and no duplicates.
- **PR-6** Equal priorities are ordered by `connection.id` (A1-06).

---

## 6. Automatic failover

### 6.1 Setting

- `FailoverConfig.enabled: bool = False` (A1-07), stored in `providers.failover`.
- Until S5 exists the setting is only stored. The UI must say so: "Saved. Automatic failover takes
  effect when the failover engine is available." It must not present failover as working.

### 6.2 When disabled (A1-19)

- Only the primary candidate is attempted.
- Safe same-connection retries follow the S0-03 §4 rows.
- **No** other connection, model or provider is selected.
- The failure is shown with its classified reason.
- If the primary's circuit is open, the request fails with "primary unavailable". No other
  candidate is used.
- `outcome_unknown` is never retried, in either mode.

### 6.3 When enabled (after S5)

Follows S0-03 §4 with these approved changes. Where the table says "propose", the proposed (not yet approved) behaviour is a user confirmation before any attempt on another candidate.

| Outcome | Action | Source |
|---|---|---|
| `UserCancelled` | **Abort immediately.** No retry, advance or circuit change. | A1-10 |
| `AuthError` (401/403) | Connection circuit stays open until the credential is replaced or revalidated. **Propose** another configured connection; the user confirms (A1-21). | A1-11b |
| `InvalidRequestError`, permanent (not window-dependent) | Surface. No advance. | S0-03 / S0-08 |
| `ContextTooLargeError` | **Propose** only a candidate with a larger known window **and** that passes all other capability and billing gates; the user confirms. Otherwise surface. | A1-17, A1-21 |
| `outcome_unknown = True` | **Halt the whole logical request.** No retry, no advance. | S0-03 §5, S0-07 §3 |
| `ContentFilterError`, `ModelUnavailableError`, `UnexpectedRedirectError`, billing `402`, paid-feature and credit-spend errors | No advance. | S0-03 §4 |

**Enabled-mode rule (proposed under A1-21, not approved).** When failover is enabled, an eligible failure produces a **ranked proposal** of alternatives immediately. The request does not continue on any candidate until the user confirms that candidate. Stop is the default. The active selection stays unchanged until then (ADR-008 D6(b) proposal, §4).

**Under owner review (A1-21, not approved).** The owner's 2026-12-30 product decision requires explicit user confirmation before any switch. The automatic-advance rows above (`AuthError` advance, `ContextTooLargeError` advance, and automatic advance after failures when failover is enabled) conflict with that decision. They are not approved for implementation until A1-21 is decided.

Billing and capability gates run before every attempt, in both modes. Under `free_only`, paid or
unknown candidates are excluded before ordering (S0-04 P3). A failover never raises the
billing-consent level of a request (S0-04 P7).

### 6.4 Circuit breaker (PROVISIONAL, A1-11)

- Opens after 3 consecutive transient failures on one connection (`ServerError`, `RateLimitError`
  after its retry budget, `TimeoutError` with `outcome_unknown=False`).
- Cooldown 60 s, then one half-open probe on the next request.
- `AuthError` is handled by §6.3, not by a timer.
- Before these values are treated as permanent, the implementation tests must show the behaviour
  and record the rationale in the S5 notes.

### 6.5 Exhaustion summary

Each failed request returns an attempt ledger: `(connection_id, kind, model_id, attempt,
error_kind, http_status)`. It never contains prompt content, keys or raw provider bodies.

### 6.6 Acceptance criteria (verified in S5 unless noted)

- **FO-1** `enabled = false`: a primary failure produces only same-connection attempts. No other
  connection is attempted. (Testable from S4 once the pipeline exists.)
- **FO-2** Each row of §6.3 has a fixture asserting its action. Mutating a no-advance class to
  "advance" fails the matrix.
- **FO-3** A failover proposal never includes a candidate excluded by a billing or capability gate, and no attempt starts on a candidate the user has not confirmed (A1-21, proposed).
- **FO-4** `outcome_unknown = True` produces exactly one physical request in total, across all
  connections and both modes.
- **FO-5** Partial streamed output is never returned as a completed response (S0-07).
- **FO-6** Every attempt sends a byte-identical request built from committed context.
- **FO-7** Ledger and logs contain no prompt, key or raw body.
- **FO-8** A cancelled request produces zero further requests and zero circuit changes.
- **FO-9** With the engine absent, the UI shows the setting as "saved, not yet active".
- **FO-10** Every OpenRouter request body contains `provider.allow_fallbacks = false` and exactly
  one model (A1-18).
- **FO-11** A context-overflow proposal is withheld when the next candidate has an unknown or
  smaller window, or fails a billing or capability gate (A1-17). Proposed under A1-21.
- **FO-12** (proposed, A1-21) With failover enabled, an eligible failure yields a proposal and zero attempts on other candidates until the user confirms. Mutation test: remove the confirmation check, and the test fails.
- **FO-13** (proposed, A1-21) The active selection is unchanged by priority, health or circuit changes until the user confirms a switch (ADR-008 D6(b) proposal, rule 1).

---

## 7. Configuration migration (A1-20)

### 7.1 Assumption

Existing configuration files may exist on other machines. They are treated as present. Migration
must be backward-compatible and must not silently discard configuration data.

### 7.2 Current M2 shape

- `ConnectionConfig` has `role: primary|secondary` and `selected_model: str | None`.
- `priority` is the default `100` for every connection, because M2 never set it.
- `FailoverConfig` has no `enabled` field.
- `ConnectionConfig` and `ProvidersConfig` use `extra="forbid"`. A file that still contains
  `role` would fail strict validation once the field is removed. **Migration must therefore run
  before strict validation.**
- The earlier `active` key is handled by the existing M2 migration and is kept as is.

### 7.3 Migration rules (pure, in memory, before validation)

1. **Legacy `active`:** existing migration, unchanged.
2. **Legacy `selected_model`:**
   - If `routing_models` is absent → `routing_models = [selected_model]`.
   - If `routing_models` is present and does not contain `selected_model` → `selected_model` is
     inserted at index 0.
   - If it is already present → nothing is added.
   Then `selected_model` is dropped.
3. **Ordering of routable connections:**
   1. connections with `role == "primary"` and `enabled` first, in file order (the first such
      wins);
   2. then all other routable connections by `(priority, id)` (A1-06).
4. **Renumber** the ordered routable connections to `0..n-1`.
5. **Legacy `role`:** removed after step 3. Additional `primary` entries are demoted in the
   ordering only. A migration report line records the demotion (contains no key and no secret).
6. **Missing `failover`:** `{"enabled": false}`.
7. **Quarantined connections** (kind unknown or without an adapter): kept verbatim (kind,
   priority, `credential_ref`, models). They are not renumbered and are not routable.
8. **Idempotency:** after migration the priorities are unique and sorted, so applying the rules to
   a migrated file changes nothing.

### 7.4 Write procedure (first save of a migrated file)

Load never writes to disk. The write procedure runs only on an explicit save:

1. Detect whether the file needs migration. If not, save normally.
2. **Backup:** if `config.json.pre-a1.bak` already exists:
   - if its bytes equal the current original → continue (a re-run after a crash);
   - otherwise → **stop**, keep the original unchanged, and report "a different backup already
     exists; resolve it manually". Never overwrite it.
3. Create the backup with an exclusive create (`xb`) in the same directory. `fsync` it.
4. **Verify the backup:** re-read it and compare bytes with the original. Only if equal does
   migration continue. Otherwise stop and report.
5. Build the migrated document in memory. Validate it against the strict schema **without touching
   disk**. Failure → stop and report; the original is unchanged.
6. Write the new content to a temporary file in the same directory, `fsync`, then `os.replace`
   (atomic on Windows).
7. Re-read the file and validate it again. If this fails, report the error and point to the backup.
   The original is still in the backup.
8. The providers section only is written. `PC_AGENT_*` environment values are never written (M2 fix).

### 7.5 Rollback

- `restore_pre_a1_backup()` copies `config.json.pre-a1.bak` back over `config.json` after verifying
  the backup's bytes. It refuses if the backup does not exist.
- Credential Manager entries are never touched by migration or rollback. Connection
  `credential_ref` values are preserved exactly, so the restored configuration points at the same
  keys.
- Rollback never deletes the backup.
- A file written by the new build cannot be read by an M2 build. The documented downgrade path is
  the restore function above.

### 7.6 Compatibility

- Schema `version` stays `1`. The change is additive plus removal, handled by migration on load.
- Imports (`providers/importer.py`) use the same migration function before strict validation, so
  an imported M2 file is handled the same way.
- No data is silently discarded. Each legacy key is converted (`role` → priority,
  `selected_model` → `routing_models`) or preserved (quarantined connections). Unknown keys still
  fail strict validation.

### 7.7 Migration and rollback tests (implementation step S1.1)

Offline, fixture-based:
- M2 shapes: one primary; primary as second of three; primary disabled; two `role=primary`;
  `selected_model` without `role`; `selected_model` plus `routing_models`; no `failover`; `active`
  key; quarantined kind.
- Round trip: migrate → save → load gives the same effective candidate order.
- Idempotency: migrating a migrated file is an identity.
- Backup: created with exclusive create; never overwritten; mismatched existing backup stops the
  migration; identical existing backup allows a re-run.
- Failure paths: schema failure before write leaves the original byte-identical; interrupted write
  (simulated) leaves the original or the complete new file, never a partial file.
- Credentials: `credential_ref` values are identical before and after; no store call is made.
- Rollback: restore is byte-identical to the original; refuses without a backup; keeps the backup.
- Environment override is not written to the file (writer-level test).
- Unknown keys still rejected after migration.

---

## 8. Implementation plan

The full plan is in [IMPLEMENTATION-PLAN-A1.md](IMPLEMENTATION-PLAN-A1.md). It covers files,
dependencies, acceptance criteria, tests, risks, rollback and sprint placement for each work item.
**S1.1 is implemented on the feature branch under limited owner authorisation (WI-1, WI-5,
WI-6). No later sprint has started.**

---

## 9. Microphone (unchanged in Phase 3)

The microphone control stays disabled in Phase 3, with an accurate explanation. No capture, permission, device,
VAD or speech code, and no speech dependency is added in Phase 3.

Voice input is a **proposed** milestone, M5b (Push-to-Talk, multilingual speech-to-text, written responses only),
placed after M4 and M5. It is not approved. See `docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md`. Earlier roadmap text placed
voice in Phase 8. That text is under review (OD-22).

---

## 10. Consistency review

Automated in `tests/unit/test_architecture_consistency.py`:

| # | Check | Status |
|---|---|---|
| C1 | ADR-008 `Accepted`; D1–D10 headings present | Verified by test |
| C2 | Every S0 header reads "Draft — awaiting approval" | Verified by test |
| C3 | `UserCancelled` is an approved failure row | Verified by test |
| C4 | Adapters implemented ⊆ D4 | Verified by test |
| C5 | `TimeoutError` exposes `outcome_unknown` | Verified by test |
| C6 | S0-09 row S0 reads ADR-008 `Accepted` | Verified by test |
| C7 | Catalogue kinds ⊆ D4, except out-of-scope `anthropic` (no adapter) | Verified by test; catalogue change in S1.1 |
| C8 | Failover cannot select a paid candidate under `free_only` | Specified (S0-04 P3); testable from S4 |
| C9 | Register: every row has a valid status | Verified by test |
| C10 | S0-01 `FailoverConfig.enabled` defaults to `False` | Verified by test |
| C11 | PROJECT_STATUS has the 2026-12-30 entry | Verified by test |
| C12 | Final decisions A1-16…A1-20 and A1-06 are APPROVED | Verified by test (added this round) |
| C13 | OpenRouter `allow_fallbacks` is recorded as verified in §3.1 | Verified by test (added this round) |
| C14 | Implementation plan exists and states that no implementation has started | Verified by test (added this round) |
| C15 | Usage monitor document exists, is PROPOSED, states the three data states and the no-combined-percentage rule | Verified by test (documentation check only; no usage code) |

---

## 11. Provider Usage & Quota Monitor (PROPOSED)

Full design, provider availability matrix and sources: [USAGE-QUOTA-MONITOR.md](USAGE-QUOTA-MONITOR.md).
**Not approved. Not implemented.**

- **Three data states.** Every value is VERIFIED (provider usage or quota source), ESTIMATED (Skydive's
  recorded calls plus a stated assumption), or UNAVAILABLE. ESTIMATED is never shown as verified quota.
- **No combined percentage.** Requests, tokens, spend, balance and rate-limit headroom are separate metrics.
  Rings are per metric.
- **Thresholds (proposed defaults):** 70 % normal, 80 % warning, 90 % critical, 100 % exhausted. These
  apply only to VERIFIED metrics with a VERIFIED denominator. They never change routing on their own.
- **Provider availability (summary, from primary sources read on 2026-12-30):**

  | Provider | Verified | Estimated only | Unavailable |
  |---|---|---|---|
  | OpenRouter | Per-key spend and cap (`GET /api/v1/key`), free-model daily count | Requests and tokens | Account balance without a management key |
  | OpenAI | Per-response rate-limit headroom (headers). Spend and tokens only with an Admin key | Requests and tokens (normal key) | Remaining balance; spend with a normal key |
  | Groq | Requests per day and tokens per minute headroom (headers) | Requests and tokens | Daily token cap; spend and balance |
  | Gemini | None through the API | Requests and tokens | Remaining quota, spend, tier, headroom |

- **Model lists are not billing sources.** No model-list response is used for price or quota.
- **UI placement:** orb (compact indicator, active connection only, M5); settings dashboard (per metric,
  with state, source and time); switch dialog (usage and billing class of each alternative, user approval).
- **Sprint placement:** WI-12 to WI-19 in the [plan](IMPLEMENTATION-PLAN-A1.md#13-usage--quota-monitor-work-items-proposed).
  Each provider read depends on its adapter and must be re-verified at that sprint's start.
- **Owner decisions:** see the usage document §11 (admin and management keys, thresholds, storage format,
  Gemini Cloud Monitoring, paid-candidate prompts under D7).
