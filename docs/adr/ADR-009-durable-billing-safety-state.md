# ADR-009: Durable billing-safety state mechanism

- **Status:** Proposed — **pending independent review** (S1 decision record; not accepted until the S1 PR is reviewed and merged)
- **Date:** 2026-12-19
- **Phase:** 3 — LLM Integration · Sprint S1 (provider foundation)
- **Extends:** ADR-002 (configuration & logging), ADR-006 (single-instance & lifecycle), ADR-008 (D7)
- **Specifies:** [S0-04](../phase3/S0-04-free-only-billing-threat-model.md) §8 *Minimum durable state* and *Persistence ordering*; [S0-07](../phase3/S0-07-requestcheckpoint-boundary.md) §3 item 5

## Context

S0-04 §8 requires one durable runtime-state surface holding three record kinds:

1. **Dispatch markers** `{connection_id, dispatch_id, started_at}` — one per in-flight dispatch, committed **before** request bytes are sent.
2. **Outcome receipts** — confirmed outcomes and `outcome_unknown` receipts (S0-07 §3).
3. **Freeze records** — `paid_detected` per connection (D1/D2), persisted before the next dispatch may be selected.

S0-04 requires these to survive restart with fail-closed startup verification, and says S1 chooses the mechanism. Constraints from S0-04/S0-06/S0-07: **not** `config.json` / S0-01 configuration, **not** Windows Credential Manager (S0-06), **not** SQLite (a Phase 3 non-goal requiring separate approval). S0-07 §3 item 5 states that the in-memory checkpoint and attempt ledger give **no** crash recovery, so this surface is the only restart-safety source.

The repository already has an atomic-save precedent: `AppConfig.save` (`src/pc_agent/config/settings.py`) writes a temp file in the same directory, `fsync`s it, and `os.replace`s it onto the target.

## Decision

**Use a single versioned JSON state file, written with the same atomic-save discipline as `AppConfig.save`, in the PC Agent config directory as a file separate from `config.json`.**

- **Location:** `<app config dir>/billing_safety_state.json` (sibling of `config.json`; a separate file, never merged into it).
- **Schema:** strict pydantic model (`ConfigDict(strict=True, extra="forbid")`, versioned `version: Literal[1]`), the OrbState pattern. It holds only `connection_id`, `dispatch_id`, timestamps, outcome-class enums, and freeze reasons. **No prompt bodies, no secrets, no response content** (S0-04 D3 metadata-only rule).
- **Writes:** temp file in the same directory → `flush` → `fsync` → `os.replace`. A write that fails returns an error to the caller, which applies the S0-04 §8 fail-closed rules (marker-write failure ⇒ no dispatch; freeze-write failure ⇒ in-process block and restart quarantine).
- **Startup:** the file is read and verified before any connection participates in selection. Unreadable, corrupt, or partially written state fails closed for every affected connection; wholly unreadable state blocks all connections (S0-04 §8 ordering 5).
- **Concurrency:** single-instance election (ADR-006) bounds the window to one writer. Writes are serialized inside the process by a lock.

## Alternatives rejected

| Option | Reason rejected |
|---|---|
| Merge into `config.json` | Mixes user-editable configuration with per-dispatch runtime writes; the config import path (S0-06 §6) would then have to strip runtime records; violates S0-04 §8's explicit exclusion. |
| Windows Credential Manager | Designed for secrets (S0-06); not a general state store; per-dispatch writes and structured records do not fit; explicitly excluded by S0-04 §8. |
| SQLite | Phase 3 non-goal; requires separate approval. Not requested. |
| In-memory only | Cannot satisfy restart quarantine (S0-04 §8 transitions) — a crash could silently lift a block. |
| Append-only log | More recovery logic for the same three record kinds; the record set is small and the atomic replace is the existing proven precedent. |

## Consequences

- **Positive:** no new dependency; reuses a reviewed atomic-write pattern; the state is inspectable and small; the schema is strict, so unknown or tampered fields fail closed.
- **Negative:** whole-file rewrite per update. Acceptable at the expected record count (one marker per in-flight dispatch, plus freezes and receipts); revisit only if the count grows materially.
- **Not in S1:** this ADR records the **decision only**. The store, the marker lifecycle, and the restart quarantine are implemented in **S5** (S0-09 §1). S1 adds no runtime-state file and writes no state.

## Verification plan (for S5)

Tests named in S0-04 §8 (a)–(i) apply unchanged: marker-write failure blocks before dispatch; freeze-write failure blocks in-process with quarantine on restart; startup read failure blocks the affected connections; mutations that clear a marker before its confirming basis is durable must fail.
