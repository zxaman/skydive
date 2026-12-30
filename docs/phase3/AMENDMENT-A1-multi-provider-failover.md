# Amendment A1 — Multi-provider model management, priority and failover

**Status: owner-reviewed 2026-12-30. Decisions below are APPROVED unless marked otherwise.
Implementation has NOT started and requires owner approval of the implementation plan (§8).**

- Nothing in ADR-008 D1–D10 is changed. ADR-008 remains `Accepted`.
- The approved S0 documents are updated only where this amendment is approved; their
  headers still read as approved.
- **PROVISIONAL** values are working defaults. They are not permanent until implementation
  tests and documented rationale support them (A1-11).
- **CLARIFIED** items fill a gap in approved wording. They are implementation details that
  the owner must confirm before the implementation step that depends on them (§9).

Related: [ADR-008](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md),
[S0-01](S0-01-configuration-models.md), [S0-03](S0-03-selection-and-fallback.md),
[S0-04](S0-04-free-only-billing-threat-model.md), [S0-08](S0-08-api-normalization.md),
[S0-09](S0-09-sprint-plan.md).

Evidence labels: **[FACT]** = repository text or an official page read in this work.
**[SEC]** = secondary source only, not checked against the provider's own documentation.

---

## 1. Scope

Covers: the Phase 3 provider set; the provider / connection / model separation; primary
selection and a single priority order; the automatic failover setting; provider detection
from a pasted key; config migration from M1/M2; sequencing.

Does **not** cover: implementing any new adapter; the failover engine (S5); microphone
capture (Phase 8); Ollama or any local LLM (ADR-008 D1 unchanged); any backend, account,
or cloud service.

---

## 2. Provider status matrix

Three separate levels. A provider is **supported** only at level 3.

| Provider | In Phase 3 scope (D4, owner A1-01) | 1. Catalogue entry (code) | 2. Adapter implemented | 3. Tested and verified |
|---|---|---|---|---|
| OpenAI | Yes | Yes, available | **Yes** (`openai_adapter.py`, M1 `a4e634a`) | Offline mock tests only. **Not verified live.** |
| Google Gemini | Yes | Yes, not available | No (S3) | No |
| Groq | Yes | Yes, not available | No (S4) | No |
| OpenRouter | Yes | **No** — add in implementation step | No (S4) | No |
| Anthropic | **No — excluded from Phase 3 (A1-01)** | Yes, not available — **remove in implementation step** | No, not planned | — |
| `openai-compat` (custom endpoint) | Gated by D5 | No | No | No |

Registry profiles (`providers/registry.py`) for Groq and Gemini are **not** support. Only
row 3 counts as supported. Anthropic is out of scope and needs separate owner approval
before any adapter, catalogue entry or detection hint is added.

---

## 3. Decision register

Status values: **APPROVED** · **PROVISIONAL** · **CLARIFIED** (confirm before dependent
step) · **APPLIED** (documentation correction made in this round).

| ID | Topic | Owner decision / position | Status |
|---|---|---|---|
| A1-01 | Provider set | OpenAI, Gemini, Groq, OpenRouter. **Anthropic excluded** from current scope. | APPROVED |
| A1-02 | "Supported" meaning | Catalogue presence is not support. Support = adapter + contract tests + verification. | APPROVED |
| A1-03 | Multiple connections per provider | Yes. Multiple accounts/keys for the same provider. Each connection has its own key, label and priority. | APPROVED |
| A1-04 | Any connection can be primary | Yes. "Set as primary" moves that connection/model to the highest priority. | APPROVED |
| A1-05 | Remove `role` | Remove the `role: primary\|secondary` field. **`priority` is the single source of truth** for order. M2 configurations are migrated (§7). | APPROVED |
| A1-06 | Editable priority order | Remaining eligible candidates follow the explicit priority order. Equal priorities are renumbered on save so none remain in normal use. Any residual tie is broken by connection `id` (ascending). | APPROVED; tie-break CLARIFIED |
| A1-07 | Automatic failover setting | Explicit enable/disable. **Default: disabled.** | APPROVED |
| A1-08 | Failover is part of routing | Yes, in the routing design (S0-03 §4). | APPROVED (unchanged) |
| A1-09 | Engine timing | Failover **engine stays in S5**. Config, primary, priority UI and the setting may land earlier. | APPROVED |
| A1-10 | User cancellation | Abort immediately. No retry, no candidate advance, no circuit-state change. | APPROVED — row added to S0-03 §4 |
| A1-11 | Circuit breaker values | Three consecutive transient failures; 60 s cooldown; one half-open probe. | **PROVISIONAL** |
| A1-11b | Authentication circuit | `AuthError` stays blocked until the credential is replaced or explicitly revalidated by the user. A timer never clears it. | APPROVED |
| A1-12 | Provider detection | Best-effort only. Prefixes suggest; never decide. Uncertain → user selects. Validate only the selected provider. No network request just to identify a key. Never log or echo a key. | APPROVED |
| A1-13 | Key destination | A user's API key is **never sent to a provider the user did not select**. | APPROVED |
| A1-14 | Draft headers | S0-01…S0-08 and S0-10 headers corrected from Draft to Approved (B2). | APPLIED |
| A1-15 | ADR-008 status in S0-09 | Corrected to `Accepted`. | APPLIED |
| A1-16 | Multiple models per connection | Each connection can have several models with an explicit routing order. Schema detail in §5.2. | **CLARIFIED** |
| A1-17 | Permanent invalid request vs context overflow | "Permanent invalid request" = `InvalidRequestError` that is not window-dependent → **surface, never advance**. `ContextTooLargeError` → advance **only** to a candidate with a larger known context window, otherwise surface. This aligns S0-03 and S0-08. | **CLARIFIED** |
| A1-18 | OpenRouter provider-side fallback | Our failover is app-level. OpenRouter's server-side routing fallback is disabled per request, so each attempt uses exactly one candidate. S0-09 wording clarified. | **CLARIFIED** |
| A1-19 | Failover disabled and retries | With failover disabled, the per-class **same-connection** retry rows (S0-03 §4) still apply. The setting only blocks advancing. | **CLARIFIED** |
| A1-20 | Migration writes | Loading never writes. The first save writes the new format and keeps a one-time backup of the old file (§7). | **CLARIFIED** |

---

## 4. Provider detection (best-effort)

### 4.1 Principles

- A prefix is a **suggestion**, not a decision. The user always confirms the provider.
- No network request is made to identify a key. Network is used only after the user presses
  **Validate**, and only against the selected provider.
- A key is never sent to a provider the user did not select (A1-13).
- The key is never logged, echoed or shown again after saving.

### 4.2 Prefix hints

| Hint | Suggests | Verification status |
|---|---|---|
| `sk-` but not `sk-ant-` and not `sk-or-` | OpenAI | **[FACT]** existing rule; the exclusions are the M1/M2 fix (`4d3018d`) |
| `sk-or-v1-` followed by 64 lowercase hex | OpenRouter | **[FACT]** OpenRouter authentication page: "`sk-or-v1-` followed by 64 lowercase hexadecimal characters" |
| `sk-ant-` | Not a supported provider in this version | **[FACT]** Anthropic prefix on its own docs. No suggestion is offered. |
| `gsk_` | Groq | **[SEC]** secondary sources only. Not confirmed on Groq's site. |
| `AIza` (legacy) / `AQ.` (newer) | Gemini | **[SEC]** secondary sources only. Google's page confirms auth keys but not the literal prefixes. |

### 4.3 Decision rules

1. Local normalisation only (existing rules: strip invisible edge characters, reject interior
   whitespace or control characters, cap at 512 characters).
2. Exactly one hint **and** that provider has an implemented adapter → show "Detected:
   <provider>. Is this correct?" The user confirms or changes it.
3. Zero hints, several hints, or a hint for an unsupported provider → the user picks from the
   list. Nothing is auto-selected.
4. Validate → one read-only model-list request to the selected provider.
   - Accepted → save key to Credential Manager, store the reference, show models.
   - Rejected (401/403) → "This key was not accepted by <provider>." Nothing is saved.
   - Network, rate-limit or provider error → safe message per S0-08 §6. Nothing is saved.

### 4.4 Acceptance criteria

- **PD-1** Each fixture hint yields the expected suggestion list (synthetic keys only). Zero
  or multiple hints never auto-select.
- **PD-2** Zero outbound requests before the user presses Validate (counted at the transport
  mock).
- **PD-3** A key is never sent to a provider other than the one selected. A 401 from the
  selected provider causes exactly one request in total.
- **PD-4** No key, prefix or hint string appears in UI text, logs or exception messages.
- **PD-5** A rejected key is not written to Credential Manager or to the config file.
- **PD-6** `sk-ant-` keys produce a "not a supported provider in this version" message, not a
  provider suggestion.

---

## 5. Connections, models, primary and priority

### 5.1 Concepts (kept separate)

```
Provider (kind: openai | gemini | groq | openrouter)      ← what the service is
  └─ Connection (id, label, credential_ref, enabled,      ← one account / key
                 priority, billing_consent, routing_models)
       └─ Model (model_id, discovered from a successful test)   ← what the account can call
Candidate = (connection, model in routing_models)         ← what routing orders
```

### 5.2 Schema (CLARIFIED, A1-16)

- `ConnectionConfig.priority: int` — lower = earlier. Single source of truth for connection order.
- `ConnectionConfig.routing_models: list[str]` — ordered models the user routes through this
  connection. Replaces the M2 `selected_model: str | None`. The first entry is the connection's
  primary model.
- `ConnectionConfig.role` — **removed** (A1-05).
- `ModelConfig` — discovered models. Stored, not ordered.

### 5.3 Ordering and primary

- Candidate order: `connection.priority` ascending → position of the model in `routing_models`
  → connection `id` ascending (deterministic residual tie-break, A1-06).
- **Primary** = the first **enabled** candidate in that order. There is exactly one primary
  whenever at least one enabled candidate exists.
- **Set primary (connection C, model M):** C gets priority 0 and M moves to index 0 of its
  `routing_models`. All other connections are renumbered 1…n, keeping their relative order.
- Disabled connections are not ordered and never primary. They keep their priority value.
- Ordering is a pure function of saved config. No runtime state changes it.

### 5.4 Acceptance criteria

- **PR-1** For any set of enabled connections, the primary is the minimum priority (property test).
- **PR-2** "Set as primary" on the second or third provider makes it the only primary after save
  (round-trip test).
- **PR-3** Disabled connections are never primary and never appear in the failover list.
- **PR-4** Ordering is stable over 100 consecutive evaluations of the same config.
- **PR-5** Priorities after any save have no gaps and no duplicates among enabled connections.

---

## 6. Automatic failover

### 6.1 Setting

- `FailoverConfig.enabled: bool = False` (A1-07). Stored in `providers.failover`.
- **Until S5 exists, the setting is only stored.** The UI must say so, for example:
  "Saved. Automatic failover takes effect when the failover engine is available." It must
  not present failover as working.

### 6.2 When disabled

- Only the primary candidate is attempted.
- Same-connection retries follow the S0-03 §4 rows (A1-19).
- No candidate advance, no switch to another connection, model or provider.
- The failure is shown with its classified reason.
- If the primary's circuit is open, the request fails with "primary unavailable". It does not
  use another candidate.

### 6.3 When enabled (after S5)

Follows S0-03 §4, with these approved changes:

| Outcome | Action | Source |
|---|---|---|
| `UserCancelled` (Stop/Cancel) | **Abort immediately.** No retry, advance or circuit change. | A1-10 |
| `AuthError` (401/403) | Connection circuit stays open until credential replaced or revalidated. Advance to the next configured connection is allowed. | A1-11b |
| `InvalidRequestError`, permanent (not window-dependent) | Surface. No advance. | A1-17 |
| `ContextTooLargeError` | Advance only to a candidate with a larger known context window; otherwise surface. | A1-17 |
| `outcome_unknown = True` | **Halt the whole logical request.** No retry, no advance. | S0-03 §5, S0-07 §3 (unchanged) |
| `ContentFilterError`, `ModelUnavailableError`, `UnexpectedRedirectError`, billing `402`, paid-feature and credit-spend errors | No advance (unchanged). | S0-03 §4 |

Billing and capability gates run before every attempt. Under `free_only`, paid or unknown
candidates are excluded before ordering (S0-04 P3). A failover never raises the
billing-consent level of a request (S0-04 P7).

### 6.4 Circuit breaker (PROVISIONAL, A1-11)

- Opens after **3 consecutive** transient failures on one connection (`ServerError`,
  `RateLimitError` after its retry budget, `TimeoutError` with `outcome_unknown=False`).
- Cooldown **60 s**, then one half-open probe on the next request.
- `AuthError` is handled by §6.3 and is not a timer.
- Rationale: none documented yet. The implementation tests must document why these values
  work before they are treated as permanent.

### 6.5 Exhaustion summary

Each failed request returns an attempt ledger: `(connection_label, kind, model_id, attempt,
error_kind, http_status)`. It never contains prompt content, keys, or raw provider bodies.

### 6.6 Acceptance criteria (verified in S5 unless noted)

- **FO-1** `enabled = false`: a primary failure produces exactly one advance-free attempt
  sequence. (Testable as soon as the pipeline exists, S4.)
- **FO-2** Each row of the §6.3 table has a fixture asserting the action. Mutating a no-advance
  class to "advance" fails the matrix.
- **FO-3** A failover never reaches a candidate excluded by a billing or capability gate.
  Mutation: remove the consent filter → the paid-candidate test fails.
- **FO-4** `outcome_unknown = True` produces exactly one physical request in total across all
  connections.
- **FO-5** Partial streamed output is never returned as a completed response (S0-07 atomic commit).
- **FO-6** Every attempt sends a byte-identical request built from committed context.
- **FO-7** Ledger and logs contain no prompt, key or raw body (redaction test).
- **FO-8** A cancelled request produces zero further requests and zero circuit changes.
- **FO-9** With the engine absent, the UI shows the setting as "saved, not yet active".

---

## 7. Migration from M1/M2 configuration

### 7.1 Current shape (M2, commit `7faf9a8` / `0f9e875`)

- `ConnectionConfig` has `role: primary|secondary` and `selected_model: str | None`.
- `priority` is the default `100` for every connection, because M2 never set it.
- `FailoverConfig` has no `enabled` field.
- `ConnectionConfig` uses `extra="forbid"`. A file that still contains `role` fails validation
  once the field is removed. The migration must therefore run **before** validation.

### 7.2 Migration rules (load, in memory)

1. Legacy `active` key: existing migration, unchanged.
2. `selected_model` → `routing_models = [selected_model]` when `routing_models` is absent.
   Then drop `selected_model`.
3. Order the connections:
   1. a connection with `role == "primary"` and `enabled` first (first such in file order wins);
   2. then by `(priority, file position)`.
4. Renumber `priority` to `0..n-1` in that order.
5. Drop `role`. If several connections were marked primary, the others are demoted in the
   ordering only. Record an INFO event that contains no key and no label.
6. Missing `failover` → `enabled = false`.

Load never writes to disk.

### 7.3 Write behaviour

- The first save of a migrated file writes the new format, with no `role` or `selected_model`.
- Before that first write, the original file is copied to `config.json.pre-a1.bak` (created
  once, never overwritten). The original file holds no key material, only references.
- Save continues to write only `providers`. It never writes `PC_AGENT_*` environment values
  (M2 fix).

### 7.4 Compatibility

- Schema version stays `1`. The change is additive plus removal, and it is handled by
  migration on load. **Confirm** that no config files outside the development machines exist.
  If any do, a version bump is needed.
- A file written by the new build cannot be loaded by an M2 build. No downgrade path is
  promised.

### 7.5 Migration tests (to be written in the implementation step)

Fixture-based, offline:
- M2 with one primary; M2 with the primary as the second of three; M2 with the primary disabled;
  M2 with two `role=primary` entries (first wins); M1 `active` key; `selected_model` without
  `role`; file with `providers.failover` missing.
- Round trip: load → save → load gives the same effective candidate order.
- Backup written once; a second save does not overwrite it.
- Environment override (`PC_AGENT_*`) is not written to the file (writer-level test).
- Unknown keys are still rejected after migration (`extra="forbid"` preserved).

---

## 8. Implementation plan (for owner approval; NOT started)

### 8.1 Exact code changes

| File | Change | Affected tests |
|---|---|---|
| `providers/catalog.py` | Remove `anthropic` entry. Add `openrouter` (not available). Change the `sk-ant-` message to "not a supported provider in this version". | `test_provider_catalog.py` (Anthropic parametrisation, lines ~20 and ~39); `test_provider_setup.py` (line ~66); `test_architecture_consistency.py` (C7) |
| `providers/config.py` | Remove `role` and its heal logic (`_migrate_and_heal_roles`). Add `routing_models`. Add `FailoverConfig.enabled`. Add migration (§7.2) as a before-validator. Validate unique enabled priorities. | `test_provider_roles.py` → renamed `test_provider_priority.py`; `test_provider_setup.py` (role assertions) |
| `providers/setup.py` | `add_provider` (priority = max+1, no role). `set_primary` (§5.3). `select_model` → `routing_models`. `set_failover_enabled`. `remove_provider` renumbers. Remove role-based code paths. | `test_provider_setup.py` (44 tests) |
| `config/settings.py` | `save_provider_items` writes `failover` as well as items. No `role` written. Creates the one-time `.pre-a1.bak`. | Writer-level tests (new) |
| `ui/settings_controller.py` | `set_primary`, `move_up`, `move_down`, `set_failover_enabled`. Primary is derived from priority. | `test_settings_controller.py` (12 tests) |
| `ui/settings_dialog.py` | Priority list with move up/down. Primary indicator derived from priority. Failover checkbox, default off, labelled "saved; not active until failover is available". Anthropic no longer listed (from catalogue). | Qt dialog tests: **need Windows** |
| `ui/orb_panel.py` | No change. | — |
| `tests/unit/test_architecture_consistency.py` | Update C3 and C7 to the approved state (§9 of this doc records the check); add register checks. | Self |

No new dependency. No new network host. No adapter code.

### 8.2 Dependencies and sequencing

```
Step P — Config and settings (after owner approves §8 and confirms §9 items)
   catalogue scope · migration · primary/priority · failover setting persistence · settings UI
   No network. No new adapter. No engine.
        │
S3 — Gemini adapter (native API) + detection hint verification (AIza / AQ.)
        │
S4 — Groq + OpenRouter adapters/profiles (OpenRouter per-request fallback disabled, A1-18)
     + candidate pipeline (free_only filter, priority order, S0-03 §1–3)
        │
S5 — Failover engine (halts, circuits, ledger, cancellation)
     → failover setting becomes active only here
```

A provider becomes **supported** only after its adapter's contract tests pass and an owner-run
live check on Windows with a real key. Live keys are never used by the agent or stored in the repo.

### 8.3 Compatibility checks before Step P

- M1 OpenAI adapter and transport: unchanged.
- M2 settings UI: unchanged apart from the changes in §8.1.
- Existing M2 configs: migrated per §7; a fixture test for each M2 shape.

---

## 9. Items to confirm before Step P

Only these need owner confirmation. Every other item is already approved.

1. **A1-16:** the `routing_models` schema (§5.2).
2. **A1-17:** the context-overflow rule (advance only to a larger window).
3. **A1-18:** OpenRouter per-request provider-side fallback disabled.
4. **A1-19:** same-connection retries still apply when failover is disabled.
5. **A1-20:** one-time `config.json.pre-a1.bak` on first save.
6. **§7.4:** no config files exist outside development machines.
7. **A1-06:** the residual tie-break by connection `id`.

---

## 10. Microphone (unchanged)

Voice input is **Phase 8 — Voice intelligence** (PROJECT_STATUS roadmap; ADR-008 D9 names
microphone capture a future local component). The control stays disabled with an accurate
explanation. No capture, permission, device, VAD or speech code, and no speech dependency is
added in Phase 3.

---

## 11. Consistency review

Automated in `tests/unit/test_architecture_consistency.py`:

| # | Check | Status after this round |
|---|---|---|
| C1 | ADR-008 status `Accepted`; D1–D10 headings present | Verified by test |
| C2 | No S0 header says Draft | Verified by test |
| C3 | `UserCancelled` is an approved row of the S0-03 failure table | Verified by test |
| C4 | Adapters implemented ⊆ D4 | Verified by test |
| C5 | `TimeoutError` exposes `outcome_unknown` | Verified by test |
| C6 | S0-09 row S0 reads ADR-008 `Accepted` | Verified by test |
| C7 | Catalogue kinds ⊆ D4, except `anthropic`, which is recorded as out of scope with no adapter | Verified by test (catalogue removal is Step P) |
| C8 | Failover cannot select a paid candidate under `free_only` | Specified (S0-04 P3). Not testable until S4/S5. |
| C9 | Register: every row has a valid status | Verified by test |
| C10 | S0-01 `FailoverConfig.enabled` defaults to `False` | Verified by test |
| C11 | PROJECT_STATUS has the 2026-12-30 entry and no open "proposed" A1 entry | Verified by test |
