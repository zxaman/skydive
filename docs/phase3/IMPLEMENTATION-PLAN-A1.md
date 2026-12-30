# Implementation plan — Amendment A1

**Status: PLAN ONLY. Not approved for implementation. No implementation code has been written.**
Implementation starts only after the owner's explicit approval of this plan (§12).

Governing documents: [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) (final decisions
A1-01…A1-20), [S0-01](S0-01-configuration-models.md), [S0-03](S0-03-selection-and-fallback.md),
[S0-04](S0-04-free-only-billing-threat-model.md), [S0-08](S0-08-api-normalization.md),
[S0-09](S0-09-sprint-plan.md), ADR-008 (`Accepted`, D1–D10 unchanged).

Constraints that apply to every work item:
- Fully local Windows desktop app. No hosted backend, account, cloud database or sync.
- User-supplied keys. Requests go directly from the PC to the selected provider.
- No key is sent to an unselected provider.
- `outcome_unknown` halts the entire logical request.
- No switch of model, connection or provider without explicit user confirmation (owner product decision
  2026-12-30; A1-21, **pending owner approval** — see [D6(b) and D7 proposal](../adr/ADR-008-D7-amendment-proposal.md)).
  The user-selected model stays active. Automatic selection and failover produce proposals only.
  Until that is approved, the accepted D6 and D7 text applies.
- Ollama and local LLMs excluded (ADR-008 D1).
- Microphone stays disabled in Phase 3. Voice input is a **proposed** milestone M5b (not approved); see `docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md`.
- Provider readiness is never confused with task execution (`Running` is reserved for M4).
- The Phase 3 request-continuity boundary (S0-07) and the Phase 4+ task-continuity boundary are not blurred.

---

## 0. Product requirement traceability (checked 2026-12-30)

Each product requirement from the owner's instructions, and where this plan or the governing documents keep it.
"Gap" means the requirement is not yet in the plan or roadmap text, or needs an owner decision.

| # | Requirement | Where it is kept | Phase | Status |
|---|---|---|---|---|
| R1 | Fully local Windows desktop application | Plan constraints; ADR-008 D1, D2; A1 §1 | Phase 3 onward | Preserved |
| R2 | User-owned provider API keys, sent directly from the PC | Plan constraints; A1-13; WI-9 key destination; ADR-008 D2 | Phase 3 | Preserved |
| R3 | No mandatory Skydive backend, account or cloud database | Plan constraints; ADR-008 D1; rollback §7 (local files only); usage design §2 (local records) | All phases | Preserved. Usage records are local (WI-12) |
| R4 | Text input | Current app and README vision ("text or voice") | Phase 3 onward | Preserved |
| R5 | Multilingual voice input (English, Hindi, Hinglish) | README vision; Phase 8 STT candidate. **Proposed milestone M5b** (`docs/roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md`): local speech recognition, language accuracy measured on owner samples (V7) | M5b (proposed) | **Proposed, not approved** (OD-19 to OD-21). Microphone disabled in Phase 3 (§10) |
| R6 | Push-to-Talk voice input | Proposed M5b, after M4 (Brain) and M5 (panel). Capture only while the control is held; closed before AI processing; never reopened automatically (proposal §3) | M5b (proposed) | **Proposed, not approved** (OD-19, OD-20) |
| R7 | Written AI responses only | Proposal excludes TTS, spoken responses, wake word and interruption from product scope (OD-20, OD-22) | All phases | **Preserved as a proposal.** The Phase 8 roadmap text still lists TTS until OD-22 is decided |
| R8 | Screen observation | Roadmap Phase 6 (visual intelligence); ADR-008 D9 (screen capture is a future local component) | Phase 6 | Preserved as later scope. Not in Phase 3 |
| R9 | Mouse and keyboard interaction | Roadmap Phase 5; ADR-008 D9 | Phase 5 | Preserved as later scope. Not in Phase 3 |
| R10 | Task execution | Roadmap Phase 5 and Phase 9; ADR-008 D10 (Phase 3 is request continuity only, S0-07) | Phases 4, 5, 9 | Preserved. Phase 3 never executes desktop tasks |
| R11 | Verification of results | Roadmap Phase 6 (verification); Phase 9 (observation, retries) | Phases 6, 9 | Preserved as later scope |
| R12 | Application and browser interaction | Roadmap Phase 7 | Phase 7 | Preserved as later scope |
| R13 | Error handling and recovery for tasks | Roadmap Phase 9 (retries, cancellation). Phase 3 request-level recovery: S0-03, S0-07 | Phases 3, 9 | Preserved. Request-level only in Phase 3 |
| R14 | Permission and security boundaries | ADR-008 D9; roadmap Phase 10; S0-05; S0-06 | Phase 3 (transport, credentials); Phase 10 (desktop) | Preserved |
| R15 | Explicit permission before any model, connection or provider switch | ADR-008 D7 proposal §5 and A1-21 (confirmation for every switch) | Phase 3 (S4, S5) | **Pending owner approval** (OD-01, OD-07). The accepted D7 still blocks paid candidates rather than asking |
| R16 | No automatic retry or switching after `outcome_unknown` | A1 §6.3 and FO-4; S0-03 §5; S0-07 §3; ADR-008 D7 accepted text; D7 proposal §5 item 7; AC-8.4 | Phase 3 | Preserved in every version of the text, including the proposal |
| R17 | Selected model stays active; alternatives are presented, not applied | ADR-008 D6(b) proposal §4, rule 1; A1-21; FO-13 | Phase 3 (S4, S5) | **Pending owner approval** (OD-04) |
| R18 | Automatic failover cannot bypass user confirmation | D6(b) and D7 proposals; A1-21; FO-12 | Phase 3 (S5) | **Pending owner approval** (OD-04, OD-07) |
| R19 | Microphone never open continuously; closed before AI processing; not reopened automatically after a task | Voice proposal §3 (state machine), rules 1–2; V1, V3 | M5b (proposed) | **Proposed, not approved** |
| R20 | Audio stays local; no audio sent to a provider; no raw audio stored; no transcript in logs | Voice proposal §4; V6 | M5b (proposed) | **Proposed, not approved** |

**Open items:** voice placement and scope are decided by OD-19 to OD-22 in [OWNER-APPROVAL-PACKAGE](OWNER-APPROVAL-PACKAGE.md).
Nothing in Phase 3 depends on them.

---

## 1. Current code baseline (read in this round)

| Area | Current state | Source |
|---|---|---|
| Connection schema | `ConnectionConfig` has `role`, `selected_model`, `priority=100` (unused), `extra="forbid"` | `providers/config.py` |
| Failover schema | `FailoverConfig` has `max_attempts`, `retry_budget_s`, `backoff_base_s`; no `enabled` | `providers/config.py` |
| Legacy migration | `ProvidersConfig._migrate_and_heal_roles` upgrades `active` and repairs `role` | `providers/config.py` |
| Candidate type | `Candidate(connection_id, model_id)` exists | `providers/config.py` |
| Registry | Profiles registered for `openai`, `groq`, `openrouter`, `gemini`, `openai-compat`. Registration does not mean routable | `providers/registry.py` |
| Quarantine | Unknown or invalid kinds are kept, marked `resolved=False`, and excluded | `providers/registry.py` |
| Catalogue | `openai` available; `gemini`, `anthropic`, `groq` listed as not available; no `openrouter` | `providers/catalog.py` |
| Adapters | Only `openai_adapter.py` (M1). No Gemini, Groq or OpenRouter adapter | `providers/` |
| Transport | `SafeHTTPTransport`, host allowlisting, response caps | `providers/transport.py`, `urls.py` |
| Import | `importer.py` strips privilege flags on import, then validates | `providers/importer.py` |
| Billing status vocabulary | `BillingStatus` exists. **No billing gate logic exists** | `providers/status.py` |
| Failover engine | **Does not exist** (S5) | — |
| Settings | Controller and dialog from M2; `role` used for primary | `ui/settings_controller.py`, `ui/settings_dialog.py` |

---

## 2. Work items

Each item lists: files, dependencies, acceptance criteria, tests, risks and rollback, and sprint
placement. Sprint IDs follow [S0-09](S0-09-sprint-plan.md). Two new sub-steps are proposed:
**S1.1** (configuration correction) and **S1.2** (connections, models, priority, settings).

### WI-1 — Configuration schema and migration

**Goal:** remove `role`, add `routing_models` and `FailoverConfig.enabled`, and migrate existing
configuration safely (A1-05, A1-16, A1-19, A1-20).

**Files (expected):**
- `src/pc_agent/providers/config.py`: remove `role` and `_migrate_and_heal_roles`. Add
  `routing_models: list[str]`. Add `FailoverConfig.enabled: bool = False`. Add an invariant
  validator (unique priorities among routable enabled connections, §5.3 PR-5). Call the migration
  before strict validation.
- `src/pc_agent/providers/migration.py` **(new)**: pure migration function, plus the write
  procedure (backup, verify, validate, atomic replace) and `restore_pre_a1_backup()`. Kept separate
  so the schema module stays readable.
- `src/pc_agent/providers/importer.py`: apply the same migration before strict validation.
- `src/pc_agent/config/settings.py`: `save_provider_items` calls the write procedure when the file
  needs migration. Load stays read-only.
- `tests/unit/test_provider_migration.py` **(new)**.
- `tests/unit/test_provider_roles.py` → replaced by `tests/unit/test_provider_priority.py` (WI-4).
- `tests/unit/test_provider_config.py`: review; expected to remain green.

**Dependencies:** owner approval of this plan. Confirmed facts in §1. Nothing else.

**Acceptance criteria:**
- AC-1.1 Each M2 shape in A1 §7.3 migrates to the expected ordering and priorities.
- AC-1.2 Migration is idempotent: migrating a migrated file is an identity.
- AC-1.3 Load never writes to disk (asserted with a file-system spy).
- AC-1.4 The first migrating save creates `config.json.pre-a1.bak` by exclusive create, verifies
  its bytes, and only then replaces the original.
- AC-1.5 An existing, different backup stops the migration. The original is byte-identical after
  the stop.
- AC-1.6 A schema failure before the write leaves the original byte-identical.
- AC-1.7 `credential_ref` values, connection `id`s and labels are identical before and after.
- AC-1.8 No Credential Manager call is made during migration (asserted with a store spy).
- AC-1.9 Unknown keys are still rejected after migration.
- AC-1.10 `restore_pre_a1_backup()` restores a byte-identical original, refuses when the backup is
  missing, and keeps the backup.

**Tests required:** as AC-1.x above, plus fixtures for: one primary; primary as second of three;
primary disabled; two `role=primary`; `selected_model` alone; `selected_model` with
`routing_models`; no `failover`; `active`; quarantined kind; a file with a corrupt JSON body
(must not be modified).

**Risks and rollback:**
- *Risk:* a user file is damaged during the write. *Mitigation:* the backup is verified first; the
  write is atomic (temp file, `fsync`, `os.replace`). *Rollback:* `restore_pre_a1_backup()` or copy
  the backup by hand.
- *Risk:* Windows antivirus or a sync client locks the file during `os.replace`. *Mitigation:* a
  bounded retry with a clear error, and the original left in place. *Verification:* Windows only.
- *Risk:* a machine has a configuration written by a newer build. *Mitigation:* the `version` check
  refuses unknown versions with a message. No silent overwrite.
- *Rollback of the code:* `git revert` of the WI-1 commit. A revert is a new commit, not a history
  rewrite.

**Sprint placement:** S1.1. It must land before WI-2 to WI-4 and WI-7, because they depend on the
schema.

---

### WI-2 — Multiple provider connections per provider

**Goal:** the owner can add several accounts or keys for the same provider, each with its own key,
label, priority and billing consent (A1-03).

**Files (expected):**
- `src/pc_agent/providers/setup.py`: `add_provider` allows more than one connection of the same
  kind (the M2 one-per-kind limit is removed). `id` is generated and stable. The new connection
  gets `priority = max + 1`. `remove_provider` renumbers the remaining connections.
- `src/pc_agent/ui/settings_controller.py`: multi-connection list operations.
- `src/pc_agent/ui/settings_dialog.py`: connection list grouped by provider; each row shows the
  label, provider and status.
- `tests/unit/test_provider_setup.py` (44 tests): update the role and one-per-kind assertions.
- `tests/unit/test_provider_connections.py` **(new)**.

**Dependencies:** WI-1 (schema).

**Acceptance criteria:**
- AC-2.1 Two OpenAI connections with different keys can be saved; each has its own `credential_ref`.
- AC-2.2 Removing one connection does not change the other's key reference or model list.
- AC-2.3 Connection `id` is never derived from the key or from the label.
- AC-2.4 Labels are display text only and are not used for routing.

**Tests required:** two-connection add, remove and reorder; `credential_ref` per connection; the
key-saved status is shown for each connection separately.

**Risks and rollback:**
- *Risk:* the UI conflates two accounts for the same provider. *Mitigation:* `id` and label are
  distinct, and the UI shows the label. *Rollback:* revert the commit.
- *Risk:* quota is per account, so a second account may be used to bypass a provider's limits.
  *Mitigation:* none is required by the approved decisions. Owner to confirm this is acceptable and
  that terms of use are respected. **Unresolved, see §11.**

**Sprint placement:** S1.2.

---

### WI-3 — Multiple models per connection

**Goal:** a connection can route through several models, in an explicit order, while keeping
connection identity separate from model identity (A1-16).

**Files (expected):**
- `src/pc_agent/providers/config.py`: `routing_models` validation (no duplicates; length and
  character limits, matching the existing `selected_model` rules).
- `src/pc_agent/providers/setup.py`: `set_routing_models(connection_id, models)`. `select_model`
  becomes a wrapper that sets index 0.
- `src/pc_agent/providers/config.py` (`Candidate` ordering helper): expands routable connections
  into `Candidate(connection_id, model_id)` in the order of §5.2 of A1.
- `src/pc_agent/ui/settings_dialog.py`: model list per connection with move up and down, and an
  explicit "Custom model" entry that is available only for an allowed model-id pattern.
- Tests: `tests/unit/test_provider_connections.py`, `tests/unit/test_candidate_order.py` **(new)**.

**Dependencies:** WI-1, WI-4 (ordering).

**Acceptance criteria:**
- AC-3.1 A connection with three `routing_models` expands to three candidates in that order.
- AC-3.2 The candidate key is `(connection.id, model_id)`. The same model under two connections gives
  two different candidates.
- AC-3.3 A duplicate model in `routing_models` is rejected.
- AC-3.4 Model ids are validated against a length and character pattern. Nothing is sent to a
  provider during validation.

**Tests required:** expansion order; duplicates; the same model under two connections; ids with
invalid characters; custom id accepted and rejected correctly.

**Risks and rollback:**
- *Risk:* a custom model id that the provider does not offer fails only at request time. *Mitigation:*
  the failure is classified as `ModelUnavailableError` and surfaced (S0-03 §4). It is not failed over.
- *Risk:* the discovered list is stale. *Mitigation:* refresh is an explicit user action in the
  Settings UI.

**Sprint placement:** S1.2.

---

### WI-4 — Primary selection and priority management

**Goal:** any routable connection or model can become primary. Priority is the single order
(A1-04, A1-05, A1-06).

**Files (expected):**
- `src/pc_agent/providers/setup.py`: `set_primary(connection_id, model_id | None)`, `move_up`,
  `move_down`. Each implements A1 §5.2 exactly and keeps priorities unique.
- `src/pc_agent/ui/settings_controller.py`: wraps the above.
- `src/pc_agent/ui/settings_dialog.py`: primary indicator is derived from priority and is not stored
  separately. Controls: "Set as primary", move up and move down.
- `tests/unit/test_provider_priority.py` **(new)**, replacing `test_provider_roles.py`.

**Dependencies:** WI-1.

**Acceptance criteria:**
- AC-4.1 PR-1 to PR-6 (A1 §5.3).
- AC-4.2 A disabled connection cannot be set as primary. The control is disabled, and the setup
  function refuses it.
- AC-4.3 A quarantined connection cannot be set as primary.
- AC-4.4 No stored "primary" flag exists after the change (asserted by a schema check).

**Tests required:** property tests over random priority sets (no duplicates, minimum wins);
the second and third provider as primary; equal priorities resolved by `id`; disabled and
quarantined cases.

**Risks and rollback:**
- *Risk:* the renumbering moves a connection the user did not intend. *Mitigation:* the UI shows the
  new order before the save and states the change. *Rollback:* revert, or restore the backup.

**Sprint placement:** S1.2.

---

### WI-5 — Provider catalogue corrections

**Goal:** Anthropic is out of Phase 3. OpenRouter is listed as a catalogue entry that is not
available yet (A1-01, A1-02).

**Files (expected):**
- `src/pc_agent/providers/catalog.py`: remove the `anthropic` entry. Add `openrouter` with
  `adapter_available=False`. Change the `sk-ant-` message to "not a supported provider in this
  version".
- `src/pc_agent/providers/registry.py`: the `anthropic` profile is absent (already true). Keep the
  `openrouter` profile for validation only, as WI-6 requires.
- `tests/unit/test_provider_catalog.py`: the parametrisation at lines ~20 and ~39 (`anthropic`, and
  the message match) → updated to the new behaviour. Add an OpenRouter case.
- `tests/unit/test_provider_setup.py` line ~66: the loop over `("gemini", "anthropic", "groq")` →
  remove `anthropic`.
- `tests/unit/test_architecture_consistency.py` C7: `OUT_OF_SCOPE_KINDS` becomes "must not appear
  in the catalogue", not "may appear unavailable".

**Dependencies:** none (can run in parallel with WI-1).

**Acceptance criteria:**
- AC-5.1 The catalogue lists exactly: `openai` (available), `gemini`, `groq`, `openrouter` (not
  available).
- AC-5.2 `anthropic` is not in the catalogue and cannot be added.
- AC-5.3 A kind not in the catalogue is refused by `add_provider`.
- AC-5.4 Any existing `anthropic` item in a user file is quarantined, not discarded (A1 §7.3,
  rule 7).

**Tests required:** the catalogue contents; add-refusal for `anthropic` and `openrouter` (until
available); the quarantine of a pre-existing `anthropic` item.

**Risks and rollback:**
- *Risk:* a user has an Anthropic connection from an earlier build. *Mitigation:* the item is kept
  verbatim and shown as "not available in this version". It is not deleted. Current code cannot
  create one, but a hand-edited file could contain one. *Rollback:* revert the catalogue change.

**Sprint placement:** S1.1.

---

### WI-6 — Provider adapters and their implementation status

**Goal:** a provider becomes routable only when its adapter exists and its contract tests pass.
Catalogue presence and registry profiles are not enough (A1-02).

**Files (expected):**
- **S1.1 gate:** `providers/registry.py` and `providers/catalog.py`. `is_routable(connection)` is
  `True` only when the kind has an implemented adapter (`adapter_available`). A single source of
  truth is `catalog.py`, and the registry reads it.
- **S3 Gemini:** `providers/gemini_adapter.py` **(new)**, native Gemini API through the same adapter
  ABC (D4). `tests/unit/test_provider_gemini.py` **(new)**, mock transport only.
- **S4 Groq and OpenRouter:** the shared OpenAI-compatible core is factored out of
  `openai_adapter.py` into `providers/openai_compat_core.py` **(new, refactor)**. `groq` and
  `openrouter` profiles are added to it. `providers/openrouter_adapter.py` **(new)** adds the
  per-request `provider.allow_fallbacks = false` and one model per request (A1-18).
  Tests: `tests/unit/test_provider_groq.py`, `tests/unit/test_provider_openrouter.py` **(new)**.
- `providers/openai_adapter.py`: must still pass its existing tests after the refactor.
- `providers/catalog.py`: `adapter_available` flips to `True` only in the commit that also adds
  the passing contract tests for that provider.

**Dependencies:** S2 transport (`SafeHTTPTransport`, S0-09). WI-5 gate. Each adapter's contract
suite must pass before its catalogue flag changes.

**Acceptance criteria:**
- AC-6.1 Before an adapter exists, `add_provider` and routing refuse the kind with "not available
  yet".
- AC-6.2 Each adapter passes a contract suite on mock transport: model listing, success parse,
  classified errors for 401, 403, 429, 5xx and malformed bodies, and no raw body in the error text.
- AC-6.3 OpenRouter requests always contain `provider.allow_fallbacks = false` and exactly one
  `model` (FO-10).
- AC-6.4 The `openai` refactor changes no existing test expectation.
- AC-6.5 **Live verification is separate.** The agent never uses a real key. The owner runs the
  Windows checklist (§10) with their own key. Only then may a provider be called "verified".

**Tests required:** contract suites per adapter (mock only); the registry-gate test; the
`allow_fallbacks` request-body assertion.

**Risks and rollback:**
- *Risk:* the OpenAI-compatible core refactor breaks the OpenAI adapter. *Mitigation:* the refactor is
  a separate commit with the existing OpenAI test suite as the regression net. *Rollback:* revert.
- *Risk:* Gemini's key formats and endpoints change again (the source notes changes in 2026).
  *Mitigation:* confirm the current Gemini documentation at S3 start. Keep the detection hint
  disabled until verified.
- *Risk:* an OpenRouter response includes a different provider or fallback that changes billing.
  *Mitigation:* `allow_fallbacks=false`. Cost extraction is covered by the S4 gate work (WI-9).

**Sprint placement:** the gate in S1.1; Gemini in S3; Groq and OpenRouter in S4.

---

### WI-7 — Failover enable/disable setting

**Goal:** a persisted, explicit setting, default off (A1-07). The engine is not in this item (A1-09).

**Files (expected):**
- `src/pc_agent/providers/config.py`: `FailoverConfig.enabled` (from WI-1). Persisted under
  `providers.failover`.
- `src/pc_agent/providers/setup.py`: `set_failover_enabled(bool)`.
- `src/pc_agent/config/settings.py`: `save_provider_items` writes `failover` as well as `items`.
- `src/pc_agent/ui/settings_controller.py`, `src/pc_agent/ui/settings_dialog.py`: checkbox, default
  off. Label: "Saved. Automatic failover takes effect when the failover engine is available."
- `tests/unit/test_provider_failover_setting.py` **(new)**.

**Dependencies:** WI-1.

**Acceptance criteria:**
- AC-7.1 Default is `false` for a new config and for a migrated config.
- AC-7.2 The value round-trips through save and load.
- AC-7.3 The UI never describes failover as active before S5 (FO-9).
- AC-7.4 Setting the value changes no candidate ordering and no routing decision in S1.2 to S4.

**Tests required:** default; round-trip; migration default; UI label assertion (Windows Qt test).

**Risks and rollback:**
- *Risk:* a user believes failover is working because the switch is on. *Mitigation:* the label above,
  and the status shows "stored, not active". *Rollback:* revert the commit; the stored key is
  ignored by older code paths.

**Sprint placement:** S1.2 (persistence and UI). Behaviour in S5.

---

### WI-8 — Candidate selection and failure classification

**Goal:** the candidate pipeline (S0-03 §1–3) and the failover engine (S0-03 §4), applied to
A1-10, A1-11, A1-17, A1-19.
Proposed (OD-04, A1-21): the pipeline and engine **propose** ranked alternatives and never change the active
selection without a user confirmation of the exact candidate. Automatic selection (D6(b)) and failover share this rule.

**Files (expected):**
- **S4:** `providers/candidates.py` **(new)**: build the candidate list from config. Apply the
  routability gate (WI-6), enabled flag, and billing and capability gates (WI-9). Order by §5.2.
  `tests/unit/test_candidate_order.py` **(new)**, `tests/unit/test_candidate_pipeline.py` **(new)**.
- **S5:** `providers/failover.py` **(new)**: the attempt loop. It consumes the S4 candidate list,
  applies the S0-03 §4 table, the A1 §6.3 changes, circuits (A1-11), and the attempt ledger (§6.5).
  `providers/classifier.py`: extended so each error maps to one action.
  `tests/unit/test_failover_matrix.py` **(new)**, `tests/unit/test_circuit_breaker.py` **(new)**,
  `tests/unit/test_failover_halt.py` **(new)**.
- `providers/checkpoint.py` (S1): `outcome_unknown` halt is used as-is. Do not change its semantics.

**Dependencies:** WI-3, WI-6, WI-7 (for S4 and S5), WI-9 (gates), S2 transport (outcome flag), S3 and
S4 adapters (to test with more than one provider).

**Acceptance criteria:**
- AC-8.1 Ordering is deterministic over 100 runs (PR-4).
- AC-8.2 With failover disabled, the attempt sequence contains only the primary's candidate
  (FO-1), including retries on the same connection.
- AC-8.3 Each §6.3 row produces exactly its action (FO-2).
- AC-8.4 `outcome_unknown` produces one physical request in total (FO-4).
- AC-8.5 `UserCancelled` produces zero further requests and zero circuit changes (FO-8).
- AC-8.6 A `ContextTooLargeError` advances only when FO-11 holds.
- AC-8.7 Circuit values match A1-11 (3 failures, 60 s, one probe). An `AuthError` circuit does not
  reset on a timer (A1-11b).
- AC-8.8 Partial streamed output is never returned (FO-5). The request body is byte-identical across
  attempts (FO-6).

**Tests required:** the full §6.3 matrix; a mutation check that changes a no-advance class to
"advance" and must fail; circuit timing with a fake clock; the halt test with a fake transport that
times out after send.

**Risks and rollback:**
- *Risk:* the failover engine retries in ways that duplicate billable work. *Mitigation:* the halt
  rule, the no-advance table, and FO-4. *Rollback:* the setting defaults to off, so the engine can be
  disabled by configuration. For code, revert the S5 commits.
- *Risk:* circuit values are wrong for real providers. *Mitigation:* they stay PROVISIONAL until the
  S5 notes record evidence (A1-11).

**Sprint placement:** the pipeline in S4. The engine in S5.

---

### WI-9 — Billing, capability and security enforcement

**Goal:** no switch without explicit confirmation, billing disclosure, no capability bypass, and no key
sent to an unselected provider. The billing part follows the accepted D7 until the D7 proposal is decided:
- *If D7 is unchanged:* exclusion of paid candidates under `free_only` (below).
- *If the D7 proposal is approved:* the gate becomes a disclosure and confirmation step (the `billing.py`
  eligibility labels, the confirmation dialog in WI-18, and tests that a switch without confirmation sends nothing).

**Files (expected):**
- **Billing:** S0-04 gate logic does not exist yet. It is a new module, `providers/billing.py`
  **(new)**, that uses the existing `providers/status.py` vocabulary. Implements the S0-04 §4
  eligibility predicate and P3 (exclusion before ordering). Due in S4 (candidate pipeline) and S5
  (P1–P7 integration, S0-09).
- **Capability:** `providers/capabilities.py` (existing). The S0-02 §6 pre-flight filter is applied in
  `providers/candidates.py` (WI-8).
- **Key destination:** `providers/credentials.py` (existing). A key is fetched by `credential_ref` of
  one connection only. `providers/transport.py` (existing): the destination host must match the
  connection's kind allowlist, asserted at dispatch. Test: a two-connection config must never send
  connection A's key to connection B's host.
- **Egress assertion:** S0-04 P4, as the last check before dispatch.

**Dependencies:** D7 decision (plan §11 items 1 and 5; ADR-008 D7 proposal Q-D7-1 to Q-D7-6). WI-6.

**Acceptance criteria:**
- AC-9.1 *(current D7)* Under `free_only`, a candidate without reliable zero-spend evidence is excluded
  before ordering (P3). Mutation test: remove the filter, and the paid-candidate test fails.
- AC-9.1a *(if D7 proposal approved)* No request is sent to a candidate other than the selected one unless
  the user confirmed that exact candidate. Mutation test: remove the confirmation check, and the test fails.
  A candidate with unknown pricing is labelled "unknown — may incur charges", never "free".
- AC-9.2 No failover, and no retry, ever raises a request's `billing_consent`.
- AC-9.3 Capability: a candidate lacking a required capability is excluded before ordering.
- AC-9.4 Key destination: connection A's key is never sent to connection B's host (test with a fake
  transport). A 401 from the selected provider causes exactly one request (PD-3).
- AC-9.5 No key, no prefix, no raw provider body in logs or errors (redaction tests, extended).

**Tests required:** the P3 exclusion property test; the mutation test; the two-connection key
destination test; the redaction test over the new error messages.

**Risks and rollback:**
- *Risk:* the billing gate fails open. *Mitigation:* fail closed. Any uncertainty excludes the
  candidate. *Rollback:* not reversible by design. Revert only if the gate is wrong, and keep the
  default of excluding paid candidates.
- *Risk:* the gate blocks every candidate, so nothing is routable. *Mitigation:* see §11, which is
  an owner decision, not a code choice.

**Sprint placement:** S4 (candidate gates) and S5 (integration). The key-destination test is S1.2,
because it depends only on the per-connection credential reference.

---

### WI-10 — Settings UI changes

**Goal:** the Models / AI Providers section reflects A1, without confusing provider readiness with
task execution.

**Files (expected):**
- `src/pc_agent/ui/settings_dialog.py`: provider catalogue with three visible levels (catalogue,
  "not available yet", "configured"); connection list with derived primary badge; priority controls;
  model list per connection; failover checkbox (WI-7); migration notice on first load after a
  migration, which shows the backup path and states that no key was touched.
- `src/pc_agent/ui/settings_controller.py`: operations for WI-2 to WI-7.
- `src/pc_agent/ui/activity_state.py`: no change. Saving or testing a provider must never set
  `Running`.
- `src/pc_agent/ui/orb_panel.py`: no change. Microphone stays disabled.
- Qt tests: `tests/integration/test_settings_dialog.py` **(new)**, run on Windows only.

**Dependencies:** WI-1 to WI-7.

**Acceptance criteria:**
- AC-10.1 Each provider is labelled as one of: "not available yet", "configured", or "ready" (a
  successful test with a selected model). Never "supported" for a provider without a passing
  contract suite.
- AC-10.2 Saving a key, a model or a priority never changes the activity status to `Running`.
- AC-10.3 The failover control says "saved, not active" until S5.
- AC-10.4 A key is never displayed after saving. "Key saved" is shown instead.
- AC-10.5 The dialog cannot close during a connection test (M2 behaviour kept).

**Tests required:** controller tests (offline); Qt dialog tests (Windows only, stated as unverified
here).

**Risks and rollback:**
- *Risk:* a Qt layout or behaviour fault appears only on Windows. *Mitigation:* the Windows checklist
  (§10). *Rollback:* revert the dialog commit; the controller is independent.

**Sprint placement:** S1.2.

---

### WI-11 — Automated tests and Windows verification

**Offline (agent-run, Linux sandbox):**
- Unit: all tests named above.
- Architecture consistency: updated for each step (C7, C12, C14 and new checks for each sprint).
- Quality: `ruff check src tests`; `ruff format --check` on changed files only; `mypy` on source.
- Full unit suite, reported with the libGL caveat.

**Windows (owner-run, the only source of "verified" claims):**
- The Windows checklist in §10.

**Sprint placement:** every step, with each step's commit listing its exact test results.

---

## 3. Sprint mapping

| Step | Sprint | Work items | Depends on | Exit gate |
|---|---|---|---|---|
| **S1.1** | Phase 3 S1 correction | WI-1 (schema, migration, backup, rollback), WI-5 (catalogue), WI-6 gate | Owner approval of this plan | Migration tests green; catalogue tests green; no routing change |
| **S1.2** | Phase 3 S1 correction | WI-2, WI-3, WI-4, WI-7 (persistence), WI-9 (key destination), WI-10 | S1.1 | Config and UI tests green; Windows checklist steps 1–5 |
| **S2** | Phase 3 S2 | Transport and `outcome_unknown` (in progress per PROJECT_STATUS) | — | Unchanged |
| **S3** | Phase 3 S3 | WI-6 Gemini adapter | S2, S1.2 | Gemini contract suite green (mock) |
| **S4** | Phase 3 S4 | WI-6 Groq and OpenRouter, WI-8 pipeline, WI-9 billing and capability gates | S2, S3, §11 decision | Matrix tests green; no adapter marked available without its suite |
| **S5** | Phase 3 S5 | WI-8 engine, circuits, ledger, WI-7 behaviour, WI-9 P1–P7 integration | S3, S4 | FO-1 to FO-11 green |
| Owner live check | Windows, after each adapter | WI-6 AC-6.5 | Adapter merged | Owner-recorded result per provider |

Ordering rules:
- Nothing in S1.2 may depend on S3 or later.
- No adapter's catalogue flag changes without its suite.
- The failover engine (S5) must not land before the gates (S4).
- M3 (memory) does not start until the owner approves the amended architecture and this plan.

---

## 4. Dependency graph

```
owner approval
   ├── WI-5 catalogue ───────────────┐
   └── WI-1 schema + migration ──┬───┤
                                 ├── WI-2 connections
                                 ├── WI-4 priority ── WI-3 models
                                 ├── WI-7 setting (persist)
                                 └── WI-10 UI (after WI-2..7)
        WI-6 gate (S1.1) ────────────────────────────────┐
        S2 transport ──► S3 Gemini ──┐                    │
                     └► S4 Groq/OpenRouter ──► WI-8 pipeline + WI-9 gates
                                                        └──► S5 engine (WI-8), WI-7 behaviour
```

---

## 5. Cross-cutting acceptance criteria

- No provider is shown as supported unless its adapter exists and its contract suite passes.
- No key leaves the PC except to the connection's own provider host.
- No failover or retry raises billing consent.
- `outcome_unknown` produces one physical request.
- Migration never discards configuration data.
- Saving configuration never writes `PC_AGENT_*` environment values.
- Microphone remains disabled.

---

## 6. Risks (cross-cutting)

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Migration damages a user file | Low | High | Verified backup, atomic write, restore function, byte-identical tests |
| A paid call is made under `free_only` | Low | High | Fail-closed gates, P3 before ordering, mutation tests, two layers |
| A key reaches the wrong provider | Low | High | Per-connection credential reference, host allowlist per kind, dispatch assertion, test |
| Failover duplicates billable work | Medium | High | `outcome_unknown` halt, no-advance table, FO-4 |
| Gates block every candidate (no routable provider) | **High** | **High** | Owner decision in §11 before S4 |
| Provider API changes (Gemini and others) | Medium | Medium | Confirm current docs at each adapter start; detection hints stay off until verified |
| Windows file locking during replace | Medium | Medium | Bounded retry, clear error, original retained, Windows checklist |
| Multiple accounts used to bypass provider limits | Unknown | Medium | Owner decision in §11 |
| Qt behaviour differs on Windows | Medium | Medium | Windows checklist; Qt tests run on Windows only |

---

## 7. Rollback strategy (general)

1. **Code:** each work item is its own commit (or small series). Roll back with `git revert`. Never
   rewrite history.
2. **Configuration:** `restore_pre_a1_backup()` restores the pre-migration file byte-for-byte. The
   backup is never deleted by the code.
3. **Credentials:** Credential Manager entries are not changed by any work item. A rollback never
   deletes a key.
4. **Behaviour:** the failover setting defaults to off. An adapter whose flag is off is not routed.

---

## 8. Test plan summary

| Layer | What | Where it runs |
|---|---|---|
| Unit (offline) | Schema, migration, priority, candidates, gates, adapters (mock), UI controller | Linux sandbox and Windows |
| Property | Priority ordering, no duplicate priorities, ordering stability | Linux sandbox |
| Mutation | P3 exclusion, no-advance classes, halt rule | Linux sandbox |
| Architecture consistency | Documents and code agree; decision register statuses | Linux sandbox and Windows |
| Qt integration | Settings dialog behaviour, layout, no overlap | Windows only |
| Live provider | One read-only model-list call per provider with the owner's own key | Owner, Windows, after each adapter |

---

## 9. Acceptance criteria for the whole A1 implementation

- AC-A1-1 All decisions A1-01 to A1-20 are implemented or explicitly deferred to S5.
- AC-A1-2 `role` no longer exists in code or in newly saved files.
- AC-A1-3 Every M2 configuration shape migrates, with a verified backup and no discarded data.
- AC-A1-4 Anthropic is absent from the catalogue and cannot be added.
- AC-A1-5 OpenRouter appears as a catalogue entry (not available) until its adapter and suite pass.
- AC-A1-6 Failover is off by default and is labelled "not active" until S5.
- AC-A1-7 The failover matrix and the halt rule pass their tests in S5.
- AC-A1-8 The billing and capability gates pass their tests in S4 and S5.
- AC-A1-9 The Windows checklist (§10) is complete, with each result recorded as owner-run.

---

## 10. Windows verification checklist (owner-run, after each step)

Run these on the Windows development machine. Type each command on its own line.

1. Back up the current configuration first, by hand:
```
copy "%APPDATA%\PCAgent\config.json" "%USERPROFILE%\Desktop\config-before-a1.json"
```
2. Run the offline tests for the step:
```
python -m pytest tests/unit -q -k "provider or settings or architecture"
```
3. Start the app and open Settings. Confirm the catalogue shows OpenAI as available and Gemini,
   Groq and OpenRouter as "not available yet". Anthropic must not appear.
4. Open the configuration after the first migrating save. Confirm that `config.json.pre-a1.bak`
   exists and that `config.json` has no `role` key:
```
dir "%APPDATA%\PCAgent"
```
```
findstr /c:"role" "%APPDATA%\PCAgent\config.json"
```
   The second command must print nothing.
5. Confirm that the key still works. Open Windows Credential Manager and check that the `PCAgent`
   entries are still present. Do not copy or print any key.
6. Restore test (optional, only on a copy): run the restore procedure against the backup and confirm
   the file matches `config-before-a1.json`.
7. Live check (per adapter, owner only): with your own key, press Test connection. Record the
   result as the owner's observation. The agent never runs this step.

Results are recorded in the PR for each step, separately from agent results.

---

## 11. Owner decisions that affect this plan

Full decision table, with recommendations and implementation impact: [OWNER-APPROVAL-PACKAGE](OWNER-APPROVAL-PACKAGE.md),
OD-01 to OD-23 and Q-A. The recommendations below are **proposed decisions** (owner direction recorded 2026-12-30).
None is approved until the owner approves implementation in writing.

| Item | Proposed decision | Blocks |
|---|---|---|
| OD-01, OD-02, OD-03 | Approve the D6(b) and D7 amendment after final wording review. Option A for `billing_consent`. No standing pre-approval in the MVP | S4, S5 |
| OD-04, OD-07 | Failover and automatic selection produce proposals; A1-21 replaces automatic advance | S5 |
| OD-05, OD-06 | Dated, sourced pricing snapshots with expiry. First-paid-use notice | S4 labels; S5 UI |
| OD-08 | Multiple accounts per provider, subject to verified provider terms | S1.2 (WI-2) |
| OD-09 | Custom model IDs allowed; clear failure when unavailable | S1.2 (WI-3) |
| OD-10 | Continue on `arena/83f5be34-skydive` | Process only |
| OD-11 | Owner-run live check for every adapter | Marking an adapter available |
| OD-12 | Keep S0 Draft until its approval scope is explicitly confirmed. Do not infer B2 approval | Plan approval record |
| OD-13 to OD-17 | Usage monitor: proposed scope, admin and management keys deferred, thresholds 70/80/90/100, local SQLite, Gemini Cloud Monitoring deferred | S2 (WI-12), S4 (WI-15) |
| OD-18 | Circuit-breaker values stay PROVISIONAL until S5 exit tests | S5 exit |
| OD-19 to OD-22 | Voice: Push-to-Talk milestone M5b; first voice release scope; audio dependency; Phase 8 narrowing | Not Phase 3 |
| OD-23 | Same-connection retries automatic under the failure policy (A1-19), never after `outcome_unknown` | S5 |

Still open for implementation: the choice of commit and PR process (OD-10) is only a process choice. Owner-run checks
(OD-11) are needed before an adapter is marked available.

---

## 12. Approval requested

Please approve, or amend, in writing:

- The work items WI-1 to WI-11 and their sprint placement (§3), and the two sub-steps S1.1 and S1.2.
- The usage monitor work items WI-12 to WI-19 (§13), or defer them.
- The proposed decisions in §11, and the D6(b) and D7 amendment wording (ADR-008 proposal §4 and §5).

**No implementation code will be written until you approve this plan in writing. M3 stays on hold.**

---

## 13. Usage & Quota Monitor work items (proposed)

Design and provider matrix: [USAGE-QUOTA-MONITOR.md](USAGE-QUOTA-MONITOR.md). **Proposed, not approved.**
No work item below starts before owner approval. Each provider read must be re-verified at its sprint.

| WI | Scope | Sprint | Depends on | Acceptance (measurable) |
|---|---|---|---|---|
| WI-12 | Local usage records (`call_kind`, `outcome`, token fields as reported, no content) and the three-state model (VERIFIED / ESTIMATED / UNAVAILABLE) | S2 | Transport metadata | Records contain no prompt or response text (test: fixture with a sentinel prompt string absent from the stored file). Missing tokens are stored as missing, never 0 |
| WI-13 | Rate-limit header capture (fixed header set, case-insensitive, strict parsing) for OpenAI and Groq | S2 capture, S3 display | S2 transport, OpenAI adapter | Known headers parsed into the right window; unknown or malformed values → UNAVAILABLE; both remaining and limit required before a percentage is shown |
| WI-14 | OpenRouter per-key read (`GET /api/v1/key`), user-initiated refresh, only for the connection's own key | S4 | OpenRouter adapter | Mock contract test per field in USAGE §3.1; 403 or missing `limit` → UNAVAILABLE for the cap, never a percentage |
| WI-15 | Threshold engine (70/80/90/100) over VERIFIED metrics with VERIFIED denominators only | S4 | WI-12 to WI-14 | Table test: ESTIMATED and UNAVAILABLE never trigger; thresholds strictly increasing; values outside 50–100 rejected |
| WI-16 | Settings usage dashboard: per-metric rings, state badge, source, last-updated time, reason for unavailable | S4 | WI-12 to WI-15 | No ring combines metrics (test: one ring per metric key). ESTIMATED values never labelled "remaining quota" (string test) |
| WI-17 | Optional admin or management key for OpenAI spend or OpenRouter balance | Later, after approval | Owner decision (USAGE §11.2) | Off by default; admin key never used for model calls (test); separate Credential Manager entry |
| WI-18 | Model-switching dialog with usage and billing class for alternatives; explicit user approval | S5 | S4 candidates, S5 failover engine | No default continuation (test: dialog returns no selection → no request sent). `outcome_unknown` shows only stop and wait |
| WI-19 | Orb compact indicator for the active connection | M5 | WI-15 | Shows "usage unavailable" when no VERIFIED metric exists (test) |

**Not in Phase 3 MVP unless approved:** Gemini usage (no API path, UNAVAILABLE), Cloud Monitoring, OpenAI
Costs API.
