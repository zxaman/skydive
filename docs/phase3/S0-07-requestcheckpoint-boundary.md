# S0-07 — RequestCheckpoint contract and Phase 3 / Phase 4 responsibility boundary

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D10.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Two continuity concepts — kept separate

| | **A. LLM request continuity** | **B. Desktop task continuity** |
|---|---|---|
| Scope | One provider request attempt-chain: conversation context, request state, partial responses | The user's overall task: completed actions, pending actions, verified execution checkpoints |
| Owner | **Phase 3** | **Phase 4+** (`core/` orchestrator, `automation/` execution, `verification/` checks, `storage/` persistence) |
| Duplicate risk addressed | Duplicate *LLM messages* | Duplicate *physical/tool actions* |
| Artifact | `RequestCheckpoint` (this document) | Action ledger + verified checkpoints (not designed here) |

Phase 3 implements A only. Phase 3 implements **no desktop task execution**
(ADR-008 D9/D10); `core/`, `automation/`, `verification/`, `storage/`
remain one-line placeholders **[FACT: `src/pc_agent/*/__init__.py`]**.

## 2. RequestCheckpoint structure (Phase 3, S1 types / S5 engine)

```python
class RequestCheckpoint:          # opaque to callers; Phase 3 owns it
    committed_messages: list[Message]   # verified-complete turns only
    pending_request: Request            # the turn being attempted
    staged_deltas: list[Chunk]          # streaming accumulation — NEVER visible
    attempt_ledger: list[AttemptRecord] # per-candidate results, usage, cost
```

Invariants:

- **I1 — Atomic commit.** A turn (assistant message *including all tool
  calls*) enters `committed_messages` only after `finish_reason` arrives
  and the response validates.
- **I2 — Staging isolation.** `staged_deltas` are discarded wholesale on
  failure; callers (including Phase 4) can never observe partial content.
- **I3 — Attempt purity.** Each retry/failover rebuilds `pending_request`
  from `committed_messages` — byte-identical committed context across
  attempts (hash-equality property test).
- **I4 — Single commit per turn.** N injected failures ⇒ exactly one
  committed message when a later attempt succeeds (property test).

## 3. Failure recovery rules

1. **Classified failure mid-attempt** → discard staging (I2) → failover
   state machine ([S0-03](S0-03-selection-and-fallback.md) §4) picks the
   next action (retry-same / advance / abort).
2. **Abort paths** (`PaidFeatureDisabledError`, `NoCandidateError`, budget
   exhausted) → nothing committed; attempt ledger returned with the error
   for diagnostics.
3. **`outcome_unknown` halts the entire logical request.** Timeouts are
   classified *before-send* vs *after-send* (transport send phases);
   anything whose non-delivery is not proven →
   `TimeoutError(outcome_unknown=True)`. On that flag the engine **stops
   the attempt chain: no automatic same-provider retry and no automatic
   cross-provider failover** — switching providers re-sends the same
   logical request and may cause duplicate billing (and duplicate
   quota/token consumption). **Resume only when** (a) non-delivery is proven (then it is no longer
   uncertain) — a new dispatch may then proceed subject to the
   applicable safety and eligibility checks — or (b) the documented
   recovery procedure of S0-04 §8 clearing rule (b) applies with all
   four gates satisfied and explicitly authorizes the continuation. A
   **verified provider idempotency mechanism** makes replay technically
   safe at the request level but does not clear an outstanding dispatch
   marker and does not authorize dispatch to a connection that the
   marker blocks (S0-04 §8 defines no idempotency bypass mechanism); a
   completed outcome confirmed by provider-side evidence resolves the
   uncertainty and never authorizes executing the same logical request
   again. **Every permitted attempt
   re-evaluates free-only billing eligibility** from scratch (S0-04).
   Caller consent neither makes an uncertain retry safe nor silently
   overrides `free_only` (§5); where idempotency is unavailable, the
   duplicate-request and duplicate-billing risks are **disclosed**, not
   assumed away. Phase 3 emits the flag and enforces the halt; replay
   policy with action-side consequences remains Phase 4's (§6).
4. **Context budget:** the rebuilt request is re-validated against each
   candidate's context window; overflow → `ContextTooLargeError` → advance.
   Compaction/truncation strategy is Phase 4 context management — Phase 3
   never silently truncates.
5. **Persistence:** checkpoint lifetime is the request chain (in-memory).
   Surviving process restarts is Phase 9 (`storage/`). The checkpoint and
   attempt ledger provide **no crash recovery**: restart safety comes
   solely from the complete durable billing-safety state of S0-04 §8 —
   dispatch markers, outcome receipts and freeze records — minimal
   billing-safety state, not checkpoint content; the Phase 9 boundary for
   checkpoint content is unchanged.

## 4. Partial streaming behavior

- Streamed tool-call deltas are assembled **per index** in staging; a tool
  call — or an assistant message mixing text and tool calls — commits only
  with `finish_reason=tool_calls`.
- Mid-stream death (no `finish_reason`) discards the **entire assistant
  turn, including any text prefix**: a text prefix without its tool calls
  is a context-lying message.
- **No prefix-resume across providers:** 80 % of a dead stream is
  discarded, not continued — tokenizers and continuations differ; stitching
  would corrupt context. The retry regenerates the whole message (cost:
  tokens, not correctness).
- In-stream error frames (`data: {"error": …}`) route through the error
  classifier ([S0-08](S0-08-api-normalization.md) §6) before any commit
  decision.
- Usage/cost recorded per attempt (feeds S0-04 telemetry).

## 5. Duplicate taxonomy — three distinct risks (review finding 4)

| Risk | Phase | Mechanism |
|---|---|---|
| **Duplicate LLM request** — the same logical turn transmitted twice. I1/I4 keep the *transcript* single-valued, but tokens/quota are consumed twice | 3 | `outcome_unknown` **halts the entire logical request** (§3); resume only on proven non-delivery or the four-gated recovery procedure of S0-04 §8 clearing rule (b) explicitly authorizing continuation; verified idempotency never bypasses an outstanding dispatch marker; eligibility re-checked before every attempt |
| **Duplicate billing** — a charge, credit or paid-quota consumption applied twice for one logical operation | 3 (prevent/detect) + 4 (reconcile) | Per-attempt free-only eligibility (S0-04); no automatic retry *or* cross-provider failover on uncertain outcomes; explicit disclosure when provider idempotency is unavailable; Phase 4 reconciliation |
| **Duplicate physical desktop action** — e.g. orchestrator re-sends and a second click lands | **4/5/6** | Action ledger with action IDs + idempotency keys + verification-before-replay (Phase 6 confirms "did it already happen?") |

Phase 3's obligation toward B: define and honor this contract, emit
`outcome_unknown`, **halt rather than retry**, disclose duplicate-request
and billing risks where idempotency is unavailable, and never claim
continuity guarantees it does not have.

## 6. Responsibility boundary table

| Concern | Phase 3 | Phase 4 | Phase 5/6 | Phase 9 |
|---|---|---|---|---|
| Provider attempt/failover continuity | **Owns** | consumes | — | — |
| `RequestCheckpoint` + staging rules | **Owns** | consumes | — | — |
| `outcome_unknown` emission, request halt, per-attempt eligibility re-check | **Owns** | consumes (replay policy, billing reconciliation) | — | — |
| Conversation/task state across turns | contract only | **Owns** | — | persists |
| Tool registry & tool execution | — | **Owns** | executes | persists |
| Duplicate physical action prevention | — | ledger design | verification | persists |
| Verified execution checkpoints | — | consumes | **Owns** | persists |
| Crash resume / task history | — | — | — | **Owns** |
| Screen/mic/mouse/keyboard perception & action | — | — | **Owns** (local only) | — |
| Free-only/capability hard gates | **Owns** | — | — | — |

**Retry boundary:** Mid-stream regeneration follows §4. Retryable API
error handling follows [S0-08](S0-08-api-normalization.md) §6. Neither
mechanism authorizes retry, replay, or failover of a halted request
whose outcome is `outcome_unknown`; such requests resume only under §3.

## 7. Test cases (spec)

- Property: K injected failures → `committed_messages` grows by exactly the
  successful turn; spy caller never observes staged content.
- Tool-call stream killed before `finish_reason` → nothing committed; killed
  after → fully committed; killed mid text+tools turn → entire turn
  discarded.
- Failover context integrity: `hash(committed)` identical across all
  attempts; multi-attempt success == first-try success (byte equality).
- `outcome_unknown` True only for after-send timeouts.
- Abort paths leave zero commits and return the attempt ledger.
- Context-too-large → advance, capability not refuted, no silent truncation.

## 8. Sprint placement

Types + invariants: **S1**. `outcome_unknown` transport classification:
**S2**. Engine (staging, commit, discard, ledger): **S5**. All of column B:
**Phases 4+ — out of scope for Phase 3** (recorded here so the boundary is
explicit at S0).
