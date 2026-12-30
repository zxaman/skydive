# Phase 3 S0 — Architecture documentation set

> **Status: APPROVED (decision B2, 2026-12-29).** The S0 set is approved
> by the project owner, with the numeric defaults in S0-09 §5 accepted as
> initial, tunable values. ADR-008 is `Accepted`. Implementation status is
> recorded in `PROJECT_STATUS.md`, not here.

**Branch/context:** created from `main` at `00de095` (PR #14 merged) during
Sprint 3.0 task S0 (documentation only). Provenance: three independent
read-only architecture review rounds — repository assessment, architecture
challenge, final security & reliability review.

## Documents

| Doc | Deliverable | Summary |
|---|---|---|
| [S0-01-configuration-models.md](S0-01-configuration-models.md) | Provider/connection/account/model configuration design | Schema for `ConnectionConfig`, `ModelConfig`, consent ladder, registry + quarantine, stable IDs, config precedence |
| [S0-02-capability-registry.md](S0-02-capability-registry.md) | Capability registry specification | Per-model capability records, discovery vs declared vs observed, four-condition refutation gate, required-capability filtering |
| [S0-03-selection-and-fallback.md](S0-03-selection-and-fallback.md) | Provider selection & fallback specification | Priority and automatic modes, failover state machine, request continuity, `outcome_unknown` |
| [AMENDMENT-A1-multi-provider-failover.md](AMENDMENT-A1-multi-provider-failover.md) | Amendment A1 (owner-reviewed 2026-12-30) | Provider scope, primary/priority, failover setting, migration, implementation plan |
| [S0-04-free-only-billing-threat-model.md](S0-04-free-only-billing-threat-model.md) | Free-only billing policy & threat model | Preventive (P1–P7) vs detective (D1–D3) controls, pricing uncertainty, credits vs quotas, status vocabulary |
| [S0-05-safe-http-transport-security.md](S0-05-safe-http-transport-security.md) | SafeHTTPTransport security design | Redirect/URL/destination policy, DNS rebinding & IP-pinning decision, **bounded client lifecycle & concurrency** |
| [S0-06-credential-manager-design.md](S0-06-credential-manager-design.md) | Windows Credential Manager design | Opaque refs, CredMan via ctypes, rotation, redaction, safe export, `credential_missing` state machine |
| [S0-07-requestcheckpoint-boundary.md](S0-07-requestcheckpoint-boundary.md) | RequestCheckpoint contract & Phase 3/4 boundary | Atomic commit, partial-stream rules, failure recovery, responsibility table, no task execution in Phase 3 |
| [S0-08-api-normalization.md](S0-08-api-normalization.md) | Provider API normalization specification | Canonical types, OpenAI-compat core + profiles, Gemini native, error classification table |
| [S0-09-sprint-plan.md](S0-09-sprint-plan.md) | Phase 3 sprint plan with dependencies | S0–S5 breakdown, dependency graph, exit gates, non-goals |
| [S0-10-verification-strategy.md](S0-10-verification-strategy.md) | Verification strategy & acceptance criteria | Quality gates, mutation tests, redaction canary, contract suites, Windows evidence |

The ADR record lives with the other decision records:
[`docs/adr/ADR-008-cloud-first-multi-provider-llm-architecture.md`](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md)
(`Status: Proposed`).

## Decisions preserved from review (checklist)

- [x] No local LLM downloads or Ollama dependency (ADR-008 D1)
- [x] Users supply their own API keys (D2)
- [x] Multiple provider connections and model configurations (D3)
- [x] OpenAI, Gemini, Groq and OpenRouter as initial adapters (D4)
- [x] Extensible adapter registry and custom OpenAI-compatible endpoints (D5)
- [x] Priority and automatic provider selection (D6)
- [x] Strict free-only default with no silent paid fallback (D7)
- [x] Per-model capability detection (D8)
- [x] Separate local desktop perception and action systems (D9)
- [x] No desktop task execution implementation during Phase 3 (D10)

## Explicitly addressed in this set

| Requirement | Home document |
|---|---|
| DNS rebinding and the IP-pinning decision | S0-05 (§ destination policy, § IP pinning decision) |
| Bounded HTTP client lifecycle and concurrency | S0-05 (§ resource limits) |
| Preventive versus detective billing safeguards | S0-04 (§ control taxonomy) |
| Provider-specific pricing uncertainty | S0-04 (§ pricing evidence & uncertainty) |
| Secret redaction and safe configuration export | S0-06 (§ redaction, § export/import) |
| Failure recovery and partial streaming behavior | S0-07 (§ recovery, § streaming rules) + S0-08 |

## Reading order

ADR-008 (decisions) → S0-01 (data shapes) → S0-02/S0-03 (routing) →
S0-04/S0-05/S0-06 (security pillars) → S0-07/S0-08 (contracts) →
S0-09/S0-10 (execution & verification).
