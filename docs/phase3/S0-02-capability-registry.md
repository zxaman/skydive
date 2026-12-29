# S0-02 — Capability registry specification

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D8.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Goals

- Model-level capabilities: text, vision, tool calling, speech in/out, image
  generation, video generation, future modalities.
- Capabilities are **per `(connection_id, model_id)`** — never inherited from
  the provider kind; two models on one connection routinely differ.
- Wrong-modality prevention: a video-generation model must not be selected
  for desktop-agent reasoning (unless it genuinely also declares text).

## 2. Capability enum

```python
class Capability(str, Enum):
    TEXT = "text"
    VISION = "vision"
    TOOLS = "tools"
    SPEECH_IN = "speech_in"
    SPEECH_OUT = "speech_out"
    IMAGE_GEN = "image_gen"
    VIDEO_GEN = "video_gen"
    # future modalities append new members; config values not in the enum
    # are item-scoped quarantined (same forward-compat rule as unknown
    # adapter kinds, S0-01 §4)
```

## 3. Evidence model — persistent evidence vs transient suspect state

Persistent evidence and the temporary suspect state are **separate
structures with separate lifetimes** (review finding 6):

```python
class CapabilityEvidence(BaseModel):       # PERSISTENT — serialized
    capability: Capability
    status: Literal["supported", "refuted"]  # refuted carries TTL + re-probe
    source: Literal["declared", "discovered", "observed"]
    at: datetime

class SuspectState:                        # TRANSIENT — in-memory only
    capability: Capability
    since: datetime
    hits: int
    # session-scoped; NEVER written to config or state files;
    # cleared by re-probe success or decay (§5)
```

`CapabilityEvidence` is the only persisted form (declared/discovered inputs
plus observed confirmations and TTL-bound refutations). `SuspectState` is a
runtime marker produced by the first qualifying gate event (§5); it is
discarded on process exit and never masquerades as evidence.

**Effective set** for a model:

```
effective = (declared ∪ discovered) − refuted − suspect
```

| Source | Origin | Authority |
|---|---|---|
| **Declared** | `ModelConfig.capabilities` in config (user) | Required for custom endpoints (no metadata API); additive |
| **Discovered** | Provider metadata (`list_models`) — e.g. OpenRouter `supported_parameters`/`modalities` (rich); Gemini model list (partial); OpenAI/Groq (hints only) | Hint quality varies per profile; discovery failure ⇒ declared-only + `discovery_unavailable` event |
| **Observed** | Runtime responses — success confirms, classified 400 refutes | Refutation is the strongest signal (gated, §5) |

**Precedence rationale:** union is optimistic — a missed capability costs one
failed attempt that self-heals through refutation; a falsely persistent
refutation degrades a working model. Therefore refutation is expensive to
grant (§5) and always reversible (TTL + re-probe).

## 4. Discovery and validation lifecycle

1. **Config load** → declared sets read; registry builds inverted index
   `capability → [(connection_id, model_id), …]` (rebuilt on config change).
2. **On-demand discovery** (S3): adapter `list_models()` fills/refreshes
   `discovered` evidence with `at` timestamps; cache with TTL; discovery
   endpoint outages never block declared-only operation.
3. **Pre-flight (selection)**: every request declares
   `required_capabilities` (e.g. reasoning → `TEXT`, plus `TOOLS` when tools
   are present, `VISION` when image parts are present). Candidates lacking
   any required capability are hard-filtered **before scoring and before any
   HTTP** (S0-03).
4. **Runtime (S5)**: classified provider errors feed the refutation gate
   (§5); successful calls record `observed: supported` (refresh).

## 5. Refutation gate — four conditions, all required

A capability becomes **suspect** (session-scoped exclusion, failover
advances, nothing persisted) only when:

1. Status ∈ {400, 404, 422} **AND**
2. Body code or message matches the profile's capability allowlist
   (confidence `certain`/`probable` — never `heuristic`) **AND**
3. The failing request **actually exercised** that capability (the classifier
   receives `required_capabilities`; you can only refute what was tested — a
   TEXT-only request can never refute VISION) **AND**
4. Classification confidence is not `heuristic` (ambiguous bodies →
   `classification_ambiguous` event, no refutation).

**Persistence:** first qualifying event ⇒ `SuspectState` (transient,
in-memory, session-scoped — **not** `CapabilityEvidence`). A **second
independent qualifying event** or a failed deliberate re-probe ⇒ `refuted`
as **persistent evidence**, stored with **TTL (7 days proposed)** and
automatic re-probe before long-term stickiness. Re-probe success or TTL
expiry ⇒ restore (evidence updated; any suspect state cleared).

**Only genuine unsupported-capability errors ever reach this gate.** Context
overflow, content-filter refusals, auth, rate limits, server errors and
timeouts recover without refutation — see the classification table in
[S0-08](S0-08-api-normalization.md) §6.

## 6. Preventing wrong-modality selection

- Selection hard filter: `required ⊆ effective` for every candidate
  (S0-03). Absent capability ⇒ structurally unselectable, not "best effort".
- No candidate satisfies the required set ⇒ `NoCandidateError` (explicit);
  requirements are never silently downgraded.
- Multimodal models that genuinely declare `TEXT` remain eligible for
  reasoning — correct, not an exception.
- Provider-kind defaults exist only as **discovery hints** (which metadata
  API to call), never as capability values.

## 7. Handling incorrect declarations

| Situation | Behavior |
|---|---|
| Declared but unsupported in reality | First use → gated refutation → suspect → (re-probe) → refuted; failover advances meanwhile |
| Discovery contradicts declaration | Union keeps it; observed refutation decides |
| Config from a newer version with unknown capability string | Item-scoped quarantine (consistent with S0-01 §4) |
| User manually removes a capability | Honored immediately (declared is a live input) |
| Refuted model later works (provider fixed it) | Re-probe restores; TTL bounds staleness |

## 8. Test cases (spec)

- Capability matrix: two models, same connection, different sets → routing
  picks correctly (proves no provider-level inheritance).
- Refutation flow (mock 400 + allowlist phrase + exercised capability) →
  suspect → advance; second event → persisted; re-probe success → restored.
- Gate negatives: 400 without allowlist phrase → no refutation; capability
  not exercised → no refutation; heuristic confidence → no refutation.
- Video-only model + `TEXT`-required request → never selected (property over
  candidate set); all-missing → `NoCandidateError`.
- Discovery merge precedence: discovered adds, refuted removes, declared-only
  path works for custom endpoints.
- Mutation: remove the hard filter → wrong-modality test fails.

## 9. Sprint placement

Enum + records + pre-flight filter: **S1**. Discovery per adapter: **S3**.
Refutation machine (interlocked with error classification): **S5**.
Precedence rules and taxonomy: recorded here in **S0** (this document).
