# Amendment A1 — Multi-provider model management, priority and failover

**Status: PROPOSED — pending owner approval.** Nothing in this document changes an
Accepted decision. ADR-008 remains `Accepted` and its D1–D10 text is unchanged.
Items marked **NEEDS OWNER APPROVAL** must not be implemented until the owner approves
them. Items marked **Clarified** fill gaps without reversing an approved decision, and
still need the owner's confirmation.

Related: [ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md),
[S0-01](S0-01-configuration-models.md), [S0-03](S0-03-selection-and-fallback.md),
[S0-04](S0-04-free-only-billing-threat-model.md), [S0-09](S0-09-sprint-plan.md).

Evidence labels: **[FACT]** = repository text or an official page read in this work.
**[SEC]** = secondary source only, not checked against the provider's own documentation.
**[REC]** = recommendation.

---

## 1. Scope

This amendment covers:

1. Adding a provider connection from a pasted key, including provider detection and validation.
2. Multiple connections per provider, and models per connection.
3. Primary selection and an editable priority order over any connection.
4. A failover on/off switch, and the failover rules that apply to user-visible routing.
5. Consistency fixes across the S0 documents.
6. Where microphone capture belongs in the roadmap (section 9).

It does **not** start M3 or any failover code. The failover engine stays in S5, as
approved. It does not add a dependency, a backend, or a provider adapter.

---

## 2. Approved baseline the amendment builds on

| Area | Approved text | Where |
|---|---|---|
| Provider set | OpenAI, Gemini, Groq, OpenRouter; "all four ship in Phase 3" | ADR-008 D4 |
| Custom endpoints | `openai-compat`, disabled until IP pinning is verified | ADR-008 D5, S0-05 §3 |
| Selection | Mode A: user priority. Mode B: automatic. Both pass the same hard gates | ADR-008 D6, S0-03 §2–3 |
| Billing | `free_only` default. Paid candidates removed before scoring. Failover to a higher-consent candidate is an abort | ADR-008 D7, S0-04 P3/P7 |
| Failover | Failure table, budgets, halt on `outcome_unknown`, no prefix-resume | S0-03 §4–5 |
| Continuity | Atomic commit, staged deltas never visible, byte-identical retry request | S0-07, S0-03 §5 |
| Sprints | Selection modes S4. Failover engine S5. Groq/OpenRouter S4. Gemini S3 | S0-09 §3 |
| Microphone | Future local component, Phases 5–8 | ADR-008 D9 |

**[FACT] Implementation state (this branch):** one adapter exists, OpenAI
(`openai_adapter.py`). Gemini, Groq and OpenRouter have profiles or catalogue entries but
no working adapter. Anthropic is not in D4 or the sprint plan. The catalogue lists
Gemini, Groq and Anthropic as "not available"; it does not list OpenRouter.

---

## 3. Decision register

| ID | Requirement | Current position | Proposal | Status |
|---|---|---|---|---|
| A1-01 | Provider set | D4 lists OpenRouter, not Anthropic. Your earlier round listed Anthropic, not OpenRouter. | Owner chooses the Phase 3 set. This document assumes D4 (OpenAI, Gemini, Groq, OpenRouter). Anthropic would be a new adapter, a new allowed host, and a new sprint item. | **NEEDS OWNER APPROVAL** |
| A1-02 | "All four ship in Phase 3" | Only OpenAI is implemented. | A provider is shown as **supported** only when its adapter exists and its contract tests pass. Others show as "not available yet". | Clarified |
| A1-03 | Multiple connections per provider kind | S0-01 `items` allows any number of connections, each with its own id and credential ref. The M2 code allows one per kind. | Allow many connections per kind. Each has its own key, label and priority. | Clarified (code change needed) |
| A1-04 | Any connection can be primary | D6 mode A orders by `connection.priority`, so any connection can be first. | Primary = the first **enabled** candidate in priority order. "Set as primary" moves that connection to the top. There is exactly one primary at a time. | Clarified |
| A1-05 | `role` vs `priority` | S0-01 has `priority: int`. M2 added `role: primary/secondary` to `ConnectionConfig`. The two are not the same concept. | Remove `role` from the schema. Derive "primary" from `priority`. Migrate existing `role` values on load: primary → priority 0, others keep their order. | **NEEDS OWNER APPROVAL** (schema change) |
| A1-06 | Editable priority order | Ordering is ascending `priority`, ties broken by model order, then `model_id`. | Keep this rule. The UI renumbers priorities to 0, 1, 2 … so ties do not occur in normal use. | Clarified |
| A1-07 | Enable or disable failover | `FailoverConfig` has no on/off switch. | Add `FailoverConfig.enabled: bool`. **When disabled**, only the primary is attempted. A failure is shown, not forwarded to another connection. Every billing and capability gate still applies. **[REC] default `true`** — owner to choose. | **NEEDS OWNER APPROVAL** (schema change) |
| A1-08 | Failover is part of routing, not a later feature | S0-03 §4 already defines it as the routing engine. | Keep it there. Implementation stays in **S5**. The UI toggle and priority editor ship in S4 with the selection pipeline. | Unchanged (timing) |
| A1-09 | Move any failover work earlier than S5 | D6 is S4. The failover engine is S5. The planning decision deferred failover. | Do **not** move the engine. Minimal "single attempt, show error" behaviour needs no engine. | **NEEDS OWNER APPROVAL** if they want the engine earlier |
| A1-10 | User cancellation | S0-03 §4 has no cancellation row. The code has no cancellation error class. | New row: **UserCancelled → abort**. No retry, no advance, no refutation, no circuit change. | Clarified (gap fill) — owner to confirm |
| A1-11 | Circuit breaker values | S0-03 §3 says "N consecutive failures", "cooldown", "half-open". No values are given. | **[REC]** circuit opens after 3 consecutive transient failures on one connection. Cooldown 60 s, then one half-open probe. `AuthError` opens the circuit until the key is replaced, not on a timer. | **NEEDS OWNER APPROVAL** (numeric values; S0-09 §5 approved only the values it lists) |
| A1-12 | Provider detection from a key | Not in any document. | Section 4. Prefixes are hints only. The user confirms the provider. | **NEEDS OWNER APPROVAL** (new behaviour) |
| A1-13 | Keys are sent only to the chosen provider | Implied by D2 and S0-06. Not stated for trial validation. | **A key is never sent to a provider the user did not select.** No "try the other providers" loop. | Clarified — owner to confirm |
| A1-14 | Status headers of S0-01…S0-08 and S0-10 | Headers say "Draft — awaiting approval". README and the B2 record say the S0 set is approved. S0-09 and ADR-008 match the B2 record. | Headers changed to "Approved (B2, 2026-12-29)" with a pointer to this amendment. | Clarified (documentation consistency) |
| A1-15 | ADR-008 status in S0-09 row S0 | S0-09 table says ADR-008 is `Proposed`. ADR-008 is `Accepted`. | Corrected to `Accepted` in the sprint table. | Clarified (documentation) |

---

## 4. Provider detection and validation (proposed)

**Principle:** detection is a *hint*. The user always confirms the provider. The key is
validated only against the provider the user selected.

### 4.1 Steps

1. **Local normalisation (no network).** Apply the existing rules: strip invisible edge
   characters, reject interior whitespace, cap at 512 characters, reject control characters.
2. **Prefix hints (no network).** Produce a list of candidate providers:

   | Hint | Provider | Source |
   |---|---|---|
   | `sk-ant-` | Anthropic | [FACT] Anthropic docs confirm `sk-ant-` [official]; `api03` and `admin01` variants [SEC] |
   | `sk-or-v1-` followed by 64 lowercase hex | OpenRouter | [FACT] OpenRouter authentication page |
   | `sk-` (not `sk-ant-` or `sk-or-`) | OpenAI | [FACT] existing rule; the exclusions are the fix in this round |
   | `gsk_` | Groq | [SEC] only. Not checked against Groq's own page. |
   | `AIza` (legacy), `AQ.` (newer) | Gemini | [SEC] only. Google's page confirms auth keys but I could not confirm the literal prefix. |

3. **Decision.**
   - Exactly one hint **and** that provider has a working adapter → show
     "Detected: OpenAI. Is this correct?" The user confirms.
   - Zero hints, several hints, or the hinted provider has no adapter → the user picks
     the provider from the list. Nothing is auto-selected.
4. **Validation.** Only after the user confirms and presses **Validate**, send one
   read-only model-list request to the selected provider.
   - Success → save the key to Credential Manager, store only the reference, show the
     returned models in the dropdown.
   - 401/403 (`AuthError`) → "This key was not accepted by <provider>. Check the key, or
     choose a different provider." Nothing is saved.
   - Network, rate-limit or provider error → safe message per S0-08 §6. Nothing is saved.
5. **Save and display.** The key is never displayed again. The UI shows "Key saved" or
   "Configured".

### 4.2 Measurable acceptance criteria

- **PD-1** For a fixture set of keys (synthetic, never real), each prefix hint yields
  exactly the expected candidate list. Zero keys auto-select a provider when the list has
  more than one entry or none.
- **PD-2** Zero outbound network requests occur before the user presses Validate
  (counted at the transport mock in tests).
- **PD-3** A key is never sent to a provider other than the one selected. Test: a 401 from
  the selected provider produces exactly one request in total.
- **PD-4** No key, prefix or full hint string appears in UI text, logs or exceptions
  (existing redaction tests extended to cover the new messages).
- **PD-5** A key rejected by validation is not written to Credential Manager or to the
  config file.

---

## 5. Connections, models, primary and priority

```
Provider (kind)  ──<  Connection (id, label, credential_ref, enabled, priority, billing_consent)
                              └──  selected_model (one per connection in MVP)
                                      └── Candidate = (connection, selected_model)
```

- **Multiple connections per kind** are allowed (A1-03).
- **Models:** the discovered list is stored per connection. Exactly one model is selected
  per connection in the MVP (matching the M2 code). `ModelConfig` ordering inside a
  connection is not used for routing in the MVP.
- **Primary:** the first enabled candidate in priority order. Exactly one primary exists
  whenever at least one connection is enabled. The primary is never a disabled or
  billing-ineligible candidate.
- **Priority order:** ascending `priority`, then model order inside the connection, then
  `model_id`. This is a pure function of config (S0-03 §2).

### 5.1 Acceptance criteria

- **PR-1** Given any set of enabled connections with distinct priorities, the primary is
  the minimum priority. Property test over generated sets (S4).
- **PR-2** "Set as primary" on any connection, including the second or third provider,
  makes it the only primary after save. Round-trip test (S4).
- **PR-3** Disabled connections are never primary and never appear in the failover list.
- **PR-4** Priorities are renumbered without gaps. Re-running the same ordering gives the
  same result on 100 consecutive runs (S0-03 §7 requirement, extended).

---

## 6. Failover (proposed clarifications to S0-03 §4)

### 6.1 Toggle

- `failover.enabled = false`: attempt the primary once. On any failure, stop and show the
  classified error. No advance, no retry-same unless the table in §4 says so for that
  class.
- `failover.enabled = true`: follow the table below. The billing and capability gates run
  before every attempt in both states.

### 6.2 Table changes

The S0-03 §4 table is unchanged except for this row, added:

| Classified outcome | Action | Refutes capability? |
|---|---|---|
| `UserCancelled` (user pressed Stop/Cancel) | **abort** immediately. No retry, no advance, no circuit change, no refutation. | No |

### 6.3 Circuit values (A1-11, REC)

- Open after 3 consecutive transient failures (`ServerError`, `RateLimitError` after its
  budget, `TimeoutError` with `outcome_unknown=False`) on one connection.
- Cooldown 60 s, then a single half-open probe on the next request.
- `AuthError` opens the circuit until the key is replaced. A timer never clears it.

### 6.4 Exhaustion summary

When all candidates fail, the result carries an attempt ledger:
`(connection_label, kind, model_id, attempt, error_kind, http_status)`. It never contains
prompt content, keys, or raw provider bodies.

### 6.5 Acceptance criteria (verified in S5 unless noted)

- **FO-1** With `failover.enabled = false`, a failure on the primary produces exactly one
  attempt. (Can be tested in S4 once the pipeline exists.)
- **FO-2** For every row in the §4 table, the test asserts the action, and mutation of a
  no-advance class to "advance" fails the matrix (S0-03 §7, unchanged).
- **FO-3** A failover never reaches a candidate excluded by a billing or capability gate.
  Mutation test: remove the consent filter → the paid-candidate test fails (S0-03 §7).
- **FO-4** `outcome_unknown=True` halts the logical request: zero further requests across
  all connections. Test: fake transport that times out after send; assert one physical
  request in total.
- **FO-5** Partial streamed output is never returned as a completed response
  (S0-07 atomic commit).
- **FO-6** Every attempt re-sends a byte-identical request built from committed context
  (hash equality across attempts).
- **FO-7** Logs and exhaustion summaries contain no prompt, key, or raw body. Redaction
  test over the ledger.

---

## 7. Consistency review (documents)

Checks performed in this work, and results. The automated checks live in
`tests/unit/test_architecture_consistency.py`.

| # | Check | Result |
|---|---|---|
| C1 | ADR-008 status is `Accepted` and not edited in its D-text | Verified by test |
| C2 | No S0 document header says "Draft" after this amendment | Verified by test |
| C3 | S0-03 contains the `UserCancelled` row only as a proposal | Verified by test (row is marked) |
| C4 | Implemented adapters ⊆ D4 ∪ {openai}. Every catalogue entry marked available has an adapter | Verified by test |
| C5 | `TimeoutError` exposes `outcome_unknown`, so the halt rule has a code anchor | Verified by test |
| C6 | S0-09 row S0 reads ADR-008 `Accepted` | Verified by test |
| C7 | Anthropic is not in D4 and not in the sprint plan (A1-01 open) | Verified by test |
| C8 | Failover cannot select a paid candidate under `free_only` | Specified (S0-04 P3). Not testable until S4/S5. |

---

## 8. Revised sprint dependencies

No sprint is moved, except as the owner approves.

```
S1 (done) ── S2 (transport, outcome_unknown)
                ├── S3 Gemini adapter, list_models ── S4 (selection, priority UI, failover toggle)
                └── S4 Groq + OpenRouter profiles ───┘
                                                       └── S5 failover engine, halts, refutation
```

- The **UI** for connections, models, primary, priority and the failover toggle can be
  built in S4 against the pipeline. It must not show a failover result before S5 exists.
- Schema changes A1-05 and A1-07 touch S1 code. They should be approved before S4 starts.

---

## 9. Microphone placement (Workstream B result)

- **Phase placement:** voice input is **Phase 8 — Voice intelligence** (PROJECT_STATUS.md,
  README roadmap). ADR-008 D9 names microphone capture as a future local component in
  Phases 5–8. `src/pc_agent/voice/__init__.py` is a stub marked Phase 8.
- **Current state:** the button is disabled by design. No capture, permission, device,
  voice-activity or speech-to-text code exists.
- **Why it is not implemented now:** it is outside Phase 2 (orb UI), Phase 3 (providers)
  and Phase 4 (brain). It would also need new audio and speech dependencies, which
  require approval.
- **Plan when Phase 8 is approved:** see the Report B section of the delivery notes and
  `docs/phase8/` (to be written with Phase 8 approval). In outline: a local capture module
  behind a permission and device check; state kept separate from provider readiness and
  task execution; no raw audio leaves the PC without an explicit, configured speech
  provider and consent.

---

## 10. Owner decisions required

1. A1-01 Provider set (D4 with OpenRouter, or Anthropic instead, or both).
2. A1-05 Remove `role`, derive primary from `priority`.
3. A1-07 `failover.enabled` and its default.
4. A1-09 Keep failover engine in S5, or move a minimal version earlier.
5. A1-10 `UserCancelled` row.
6. A1-11 Circuit numeric values.
7. A1-12 Provider detection behaviour.
8. A1-13 Keys sent only to the selected provider.
9. Confirm the key formats in §4.1 table before Gemini or Groq detection is implemented.
