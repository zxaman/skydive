# ADR-008: Cloud-first multi-provider LLM architecture

- **Status:** Two separate items.
  - **D1–D10 (the accepted architecture):** Accepted, as stated in the project's governing instructions. The original acceptance record and its scope are **not verifiable in this repository**. The 2026-12-29 "B2" entry in `PROJECT_STATUS.md` is an unverified record and is **not** used here as the basis for any approval. No document on this branch changes D1–D10.
  - **D6(b) and D7 amendment:** **PROPOSED, NOT APPROVED.** D6(b) would present ranked alternatives instead of changing the active selection; D7 would require explicit confirmation before any switch. See [ADR-008 D6(b) and D7 amendment proposal](ADR-008-D7-amendment-proposal.md). Until the owner approves it in writing, the D6 and D7 text above remains operative.
  - **Amendment A1** (`docs/phase3/AMENDMENT-A1-multi-provider-failover.md`): decisions marked APPROVED were owner-reviewed on 2026-12-30. A1-11 is PROVISIONAL. A1-14, A1-15 and A1-21 are pending owner approval. The implementation plan awaits approval. Numeric defaults in S0-09 §5 are initial, tunable values, and the 24-hour pricing-claim TTL must be checked against a confirmed pricing source before use.
- **Date:** 2026-12-19
- **Phase:** 3 — LLM Integration · Sprint 3.0 · task S0
- **Extends:** ADR-002 (configuration & logging), ADR-003 (repository layout & dependency policy), ADR-006 (single-instance & lifecycle)

## Context

Phase 3 introduces LLM integration. The architecture direction was fixed by the
product owner and refined through three independent review rounds during S0:

1. Round 1 — read-only repository assessment (existing structure, reuse points).
2. Round 2 — independent architecture challenge (extensibility, free-only,
   capabilities, failover, API compatibility, credential security).
3. Round 3 — final security & reliability review (custom-endpoint transport,
   preventive vs detective billing controls, error classification).

This ADR records the decisions that survived review. **No implementation has
started**; S0 produces documentation only.

Repository facts that shape the design (evidence, not proposals):

- Recorded at S0: `src/pc_agent/providers/` was a placeholder package whose docstring
  named "Ollama, Nemotron-compatible, cloud", which was stale relative to these
  decisions. It was already corrected on `main` (`fd2b38c`): the package docstring is
  cloud-first (no local models or Ollama).
- Recorded at S0: `pyproject.toml` runtime dependencies were `pydantic>=2.7,<3`,
  `pydantic-settings>=2.5,<3`, `structlog>=24,<27` and `PySide6-Essentials>=6.7,<7`.
  No HTTP or LLM library existed at S0 (verified by search). Current state: the
  owner-approved runtime dependency `httpx>=0.27,<1` is implemented (added in
  `a4e634a`). No LLM SDK is a dependency.
- The configuration framework (`src/pc_agent/config/settings.py`) already
  provides nested pydantic models, `PC_AGENT_*` environment overrides, a JSON
  file source, strict validation (`extra="forbid"`) and atomic save — Phase 3
  extends it without new machinery.
- The strict-schema persistence precedent is `OrbState`
  (`src/pc_agent/ui/positioning.py`: `ConfigDict(strict=True, extra="forbid")`,
  versioned, fail-soft load).
- The Windows ctypes precedent for native APIs is
  `src/pc_agent/ui/single_instance.py` (advapi32 `OpenProcessToken` /
  `GetTokenInformation`, named mutexes) — the pattern reused for Credential
  Manager.
- `structlog` processor chain in `src/pc_agent/logging_setup.py` includes
  `format_exc_info`; secret redaction must be inserted **ahead** of it.
- Dependency policy: ADR-003 — base runtime stays lean; phase-specific
  dependencies are added in the phase that needs them, with upper bounds.

## Decisions

**D1 — Cloud-first AI; no local LLM.** No local model downloads, no Ollama
dependency, no local inference runtime. Providers are remote APIs.

**D2 — Users supply their own API keys.** PC Agent never provisions, resells,
or embeds credentials. First-run experience is "bring your own key".

**D3 — Multiple provider connections and model configurations.** Unlimited
saved connections; multiple accounts per provider (one connection per
account); multiple models per connection; stable opaque connection IDs.
Selection operates on `(connection_id, model_id)` candidates.

**D4 — Initial adapters: OpenAI, Gemini, Groq, OpenRouter.** All four ship in
Phase 3. OpenAI, Groq and OpenRouter share an OpenAI-compatible core with
per-provider profiles; Gemini uses its native API through the same adapter ABC.

> **Implementation status (documentation note, 2026-12-30; D4 text unchanged):** OpenAI is
> currently the only implemented adapter. Gemini, Groq and OpenRouter are not yet
> implemented. Anthropic is excluded from Phase 3 (A1-01).

**D5 — Extensible adapter registry and custom OpenAI-compatible endpoints.**
Adapters resolve through an `AdapterRegistry` (`kind` is a registry key, not a
closed `Literal` in the persistence schema). A generic `openai-compat` kind
supports user-supplied base URLs under the transport policy of
[S0-05](../phase3/S0-05-safe-http-transport-security.md). Unknown kinds are
quarantined item-scoped (fail closed for that connection; the application is
not bricked). Future providers require no change to the selection/failover
engine or to any "LLMManager" — registration plus a profile or adapter class.
**Custom-endpoint gate:** the `openai-compat` kind is config-expressible but
remains **disabled until destination IP pinning is implemented and
independently verified**, with TLS certificate verification against the
original hostname and correct SNI preserved
([S0-05 §3](../phase3/S0-05-safe-http-transport-security.md)).

**D6 — Two selection modes.** (a) User-defined provider/model priority;
(b) automatic selection by capability match, billing eligibility, health and
priority tie-break. Both modes pass the same hard gates (billing, capability,
quarantine) before scoring.

> **Documentation note (2026-12-30):** the text above is the accepted D6 text and remains operative. A **proposed** replacement for mode (b) is in [ADR-008 D6(b) and D7 amendment proposal](ADR-008-D7-amendment-proposal.md) §4 and is **NOT APPROVED**. Under the proposal, mode (b) would rank and present alternatives without changing the active selection.

> **Clarification (documentation note, 2026-12-30; D6(b) text unchanged):** the accepted D6(b)
> text does not decide whether an active user selection may change automatically. This document
> does not authorise any automatic change to an active selection. Any such behaviour requires an
> approved amendment and owner confirmation (see A1-21, which is pending).

**D7 — Strict free-only default with no silent paid fallback.** Every
connection carries `billing_consent: free_only | allow_credits | allow_paid`,
default `free_only`. `free_only` eligibility requires **reliable evidence
that the selected request cannot incur a paid charge** — the same rule
spelled out in [S0-04](../phase3/S0-04-free-only-billing-threat-model.md)
§4: model pricing metadata alone is insufficient, and **user attestation
alone never qualifies**. Pricing evidence is fail-closed — **unknown, stale
or unverifiable always blocks**; **unreportable** model cost visibility does
*not* automatically disqualify a connection **if a machine-verified,
enforceable zero-spend ceiling** reliably proves the request cannot incur a
paid charge. **Account-level billing uncertainty, paid-credit consumption
risk and unenforceable limits (e.g. positive spend caps) always block.**
Paid or credit-consuming candidates are excluded *before* scoring, and a
pre-send egress assert is the last line of defense. Failover to a higher-consent candidate is an
abort, never an automatic step-up. An `outcome_unknown` result **halts the
entire logical request** — no automatic same-provider retry and no
automatic cross-provider failover
([S0-03](../phase3/S0-03-selection-and-fallback.md),
[S0-07](../phase3/S0-07-requestcheckpoint-boundary.md)). Preventive controls
are strictly separated from detective (post-response) controls — see
[S0-04](../phase3/S0-04-free-only-billing-threat-model.md).

> **Documentation note (2026-12-30):** the text above is the accepted D7 text and remains operative. A **proposed** replacement (explicit confirmation for every switch, free and paid permitted) is in [ADR-008 D6(b) and D7 amendment proposal](ADR-008-D7-amendment-proposal.md) §5 and is **NOT APPROVED**. The final wording is in [FINAL-ARCHITECTURE-REVIEW](../phase3/FINAL-ARCHITECTURE-REVIEW.md) §2.

**D8 — Per-model capability detection.** Capability records are keyed by
`(connection, model)` — never inherited from the provider kind. Effective set
= **declared ∪ discovered − refuted − suspect**. The two exclusions have
different lifetimes: **persistent `CapabilityEvidence`** (declared/discovered
inputs plus observed confirmations and TTL-bound refutations) is serialized,
while **temporary `SuspectState`** is session-scoped and in-memory only —
never persisted — exactly as specified in
[S0-02](../phase3/S0-02-capability-registry.md) §3/§5. Refutation requires
four conditions (4xx status, allowlist evidence, capability actually
exercised, double confirmation) and is TTL-bound with re-probe.

**D9 — Local desktop perception and action systems stay separate.** Screen
capture, microphone, mouse and keyboard remain future local components
(Phases 5–8). LLM providers never control Windows directly; they return
structured text/tool-calls that the future orchestrator interprets. Phase 3
implements **no** desktop task execution.

**D10 — Phase 3 boundary.** Phase 3 delivers provider configuration, credential
storage, adapter transport, capability registry, selection and failover with
request-level continuity only ([S0-07](../phase3/S0-07-requestcheckpoint-boundary.md)).
Task-level continuity (actions, verified checkpoints, duplicate-action
prevention) belongs to Phases 4+ and is out of scope here.

## Consequences

### Positive

- Provider layer is data-driven and open for growth without core changes.
- The free-only guarantee is structural (multiple independent preventive
  gates), not best-effort.
- Capability routing prevents wrong-modality selections and self-heals via
  refutation with TTL.
- Secrets never enter config files, logs or exports by construction.
- Existing stack unchanged except one new bounded runtime dependency
  (`httpx`), added per ADR-003 addendum at S1.

### Negative / accepted risks

- Fail-closed pricing blocks new/unverified models until attested or
  discovered — deliberate friction.
- Custom endpoints expand the transport attack surface; they remain
  **disabled until destination IP pinning is implemented and independently
  verified** — not optional, and never enable-before-verify — preserving
  TLS certificate verification against the original hostname and correct
  SNI ([S0-05](../phase3/S0-05-safe-http-transport-security.md) §3). The
  validation-to-dial TOCTOU stays documented as unresolved until that
  verification lands.
- Hand-rolled wire code (no provider SDKs) means we own protocol drift;
  bounded by per-profile mock-transport contract suites
  ([S0-10](../phase3/S0-10-verification-strategy.md)).
- `cost_visibility: none` providers cannot be tripwired after the fact;
  they require stronger preventive evidence (S0-04).

### Non-goals for Phase 3

Ollama/local models · tool execution · permission/audit UI · SQLite
persistence · asyncio · `verify=False` TLS escape hatch · entry-point plugin
loading · prefix-resume of partial streams · any desktop task execution.

## References

- [docs/phase3/README.md](../phase3/README.md) — S0 document index
- S0-01 … S0-10 specifications in `docs/phase3/`
- Review provenance: three S0 architecture review rounds (assessment,
  challenge, security/reliability), all read-only; this ADR is their synthesis
