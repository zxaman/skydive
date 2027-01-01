# S0-08 — Provider API normalization specification

**Status: Draft — awaiting approval.** · Phase 3 S0 · Specifies ADR-008 D4/D5.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Goals

One adapter ABC; one canonical data model; provider wire formats stay inside
adapters. Future providers register in the registry (S0-01 §3) without
touching selection, failover, billing or capability code.

## 2. Adapter ABC (specification)

```python
class ProviderAdapter(ABC):
    kind: ClassVar[str]

    def validate_config(self, conn: ConnectionConfig) -> None: ...
    def capabilities(self) -> list[ModelCapabilities]: ...     # static hints
    def list_models(self) -> list[ModelConfig]: ...            # discovery (S0-02)
    def complete(self, req: ProviderRequest, *, model: str) -> ProviderResponse: ...
    def stream(self, req: ProviderRequest, *, model: str) -> Iterator[ProviderChunk]: ...
    @staticmethod
    def classify(exc: Exception) -> ProviderError: ...         # → §6 taxonomy
```

Sync API executed on worker threads (no asyncio — stack unchanged
**[FACT: no asyncio anywhere in the repository]**); adapters never build
their own HTTP clients (bound `SafeHTTPTransport`, S0-05).

## 3. Canonical types

```python
ProviderRequest:
    messages: list[Message]            # roles: system|user|assistant|tool
    content_parts: …                   # text | image(b64|url, mime) | …
    tools: list[ToolSchema] | None     # OpenAI JSON-schema dialect (canonical)
    temperature, max_tokens, …         # optional generation params
    required_capabilities: set[Capability]   # pre-flight filter input (S0-02)
    trace_id: str                      # telemetry correlation (no prompt content)

ProviderResponse:
    text: str | None
    tool_calls: list[ToolCall]         # ToolCall(name, arguments_json: str, id)
    finish_reason: FinishReason        # stop|length|tool_calls|content_filter|other
    usage: Usage | None                # tokens (+ cost when visible)
    raw_meta: dict                     # provider ids, safe metadata only

ProviderChunk = TextDelta | ToolCallDelta(index-scoped) | Usage | Done(finish_reason)
```

- `arguments_json` stays an **opaque string** until Phase 4 validates it —
  premature parsing commits to a parse the provider never guaranteed.
- Image inputs canonical part: `{kind: image, data: b64|url, mime}`;
  adapters convert (Gemini `inline_data`, OpenAI `image_url`, Groq
  vision only when capability-gated).

## 4. Shared OpenAI-compatible core + profiles

**Genuinely shared** by OpenAI, Groq, OpenRouter: `POST /chat/completions`
wire format, `messages[]` roles, `tools` schema, SSE stream with `data:`
chunks + `[DONE]`, `Authorization: Bearer`, most of the
`{"error":{code,type,message}}` envelope, request build/stream decode/
chunk normalize/retry plumbing.

**Profile object (data, not subclasses)** — per provider:

| Profile field | OpenAI | Groq | OpenRouter |
|---|---|---|---|
| base_url default | api.openai.com | api.groq.com | openrouter.ai/api |
| param dialect | `max_completion_tokens` for newer models; legacy `max_tokens` | own limits/params | OpenAI-compatible |
| discovery endpoint | models list (partial metadata) | models list (partial) | models API (**rich**: `supported_parameters`, `modalities`, pricing) |
| error table | `error.type` mapping | own codes/strings | own codes + `:free` variants |
| cost extraction | limited | limited | `usage.cost` with `usage: {include: true}` → feeds S0-04 D1 |
| special | o-series rejects `temperature` | aggressive rate/quota headers → P6 | **built-in multi-model fallback (`models` field) must be explicitly disabled** — our engine is the sole authority (attempt ledger, billing gates, cost attribution would otherwise fork) |

**Rejected alternatives (recorded):** one adapter with an internal `kind`
switch (violates D5 extensibility); official provider SDKs (3+ heavyweight
deps, version churn, vendor exception types leak — violates ADR-003 lean
policy); LiteLLM-style super-SDK (same + it owns routing/failover, colliding
with S0-04); forcing Gemini through an OpenAI-compat shim (fidelity loss in
tool/schema edge cases, extra dependency).

## 5. Gemini native adapter

Separate adapter, same ABC:

- `:generateContent` / `:streamGenerateContent?alt=sse`
- `contents[].parts` with `role: user|model`; `systemInstruction`
- `functionDeclarations` (camelCase) ↔ canonical tool schema, both
  directions, round-trip tested
- Auth: `x-goog-api-key` header (never query string in logs — R3 redaction
  also covers `?key=` if ever present)
- Error envelope `{"error": {code, message, status}}` → §6 table
- `safetySettings` mapped to `ContentFilterError` outcomes (never capability
  refutations)

## 6. Error classification table (conservative)

Layered: transport (no HTTP) → status → body code → message allowlist with
confidence (`certain | probable | heuristic`). **Only genuine
unsupported-capability errors create refutation**, and only under the
four-condition gate of [S0-02](S0-02-capability-registry.md) §5.

| Type (incl. representative signals) | Delivery | Error | Retry permitted? | Failover permitted? | Refutes capability? |
|---|---|---|---|---|---|
| Unsupported capability — 400/404/422 + allowlist phrase + capability exercised + confidence ≥ probable | Proven (response received) | `UnsupportedCapabilityError` | No (same candidate) | Yes — advance (after suspect/refute gate) | **Yes — only class** |
| Invalid request schema — 400/422, malformed messages/tools JSON, no capability phrase | Proven (response received) | `InvalidRequestError` | No | Only if window-dependent; else surface | No |
| Context/window overflow — 400 + `context_length_exceeded` / `max_tokens` too large | Proven (response received) | `ContextTooLargeError` | No | Yes — advance only to a candidate with a larger known context window (A1-17) | **No** (size ≠ capability) |
| Content filter — `content_filter`/safety finish or code | Proven (response received) | `ContentFilterError` | No — do not hammer | No — surface | No |
| Invalid API key — 401/403 + `invalid_api_key`/`UNAUTHENTICATED` | Proven (response received) | `AuthError` | No | Yes — circuit connection, advance to other accounts | No |
| Rate limit (transient) — 429 + `Retry-After`/`rate_limit` | Proven (response received) | `RateLimitError` | Yes — backoff within budget | Yes — after budget exhausted | No |
| Free-tier quota — 429 + remaining=0/quota codes + long reset | Proven (response received) | `QuotaExceededError` | No — until reset (P6 cool-down) | Yes — advance | No |
| Temporary server failure — 5xx / 529 | Proven (response received); **completion not proven (under review)** | `ServerError` | **No (under review: uncertain, halt)** | **No (under review: halt)** | No |
| Model unavailable — 404 `model_not_found` | Proven (response received) | `ModelUnavailableError` | No | No — circuit connection/model | No (model-level) |
| Billing — 402 / `insufficient_balance` | Proven (response received) | billing lane (S0-04 D2) | No | No — freeze/abort under free_only | No |
| Unexpected redirect — 3xx | Proven (response received) | `UnexpectedRedirectError` | No — non-retryable (S0-05 R1) | No | No |
| Ambiguous 4xx — 400, no discriminating body | Proven (response received) | `InvalidRequestError` (heuristic) | No — surface | No — surface | **No** (conservative default; `classification_ambiguous` event) |
| Transport, non-delivery **proven** — connect-phase failure or send-phase proof that no bytes were delivered | **Proven (request not sent)** | `TimeoutError(outcome_unknown=False)` | Yes — free-only eligibility re-checked first | Yes — request never delivered, so replay is safe | No |
| Transport, delivery **not proven** — after-send read/write/pool timeout, ambiguous send | **Uncertain** | `TimeoutError(outcome_unknown=True)` → `outcome_unknown` | **No — HALT the entire logical request** | **No — HALT (no cross-provider failover either)**; resume only on proven non-delivery (new dispatch subject to safety and eligibility checks) or the four-gated recovery procedure of S0-04 §8 clearing rule (b) that explicitly authorizes continuation; verified idempotency never bypasses an outstanding dispatch marker (S0-07 §3) | No |

> **Under review (2026-12-30, not approved):** the 5xx/529 row is changed to *no retry, no failover; treated as uncertain (`outcome_unknown` policy)*. Processing may already have occurred, so a retry or a failover could repeat work and charges. See [RETRY-SAFETY-PROPOSAL-OD-23](RETRY-SAFETY-PROPOSAL-OD-23.md) revision 2 (§2, §3, §9) and Q-R1.

**Conservative defaults:** ambiguous → not refuting; heuristic → not
refuting; status-only 400 → not refuting; refutation scope = exercised
capability only; all refutations TTL-bound + re-probe (self-healing beats
permanent degradation).

## 7. Unsupported features — reported, never silently degraded

- Pre-flight: request requiring a capability absent from the model →
  `UnsupportedCapabilityError` **before HTTP** (zero calls), naming
  capability/provider/model.
- Never strip a required feature (no "remove tools because the model
  lacks them") — fail or route elsewhere. Honest failure over silent
  degradation.
- Optional *generation params* a profile rejects (e.g. `temperature` on
  o-series) are profile-level adaptations with `param_adapted` telemetry —
  an adapter concern, not a capability event.

## 8. Test cases (spec)

- Per-profile contract suite on MockTransport with recorded fixtures:
  success, full stream, interrupted stream, tool-call stream (clean +
  mid-die), each §6 taxonomy row, missing-cost response.
- Param dialect assertions (which fields each profile sends).
- Gemini schema round-trip: canonical tools → `functionDeclarations` →
  normalized `ToolCall`.
- OpenRouter: `models` fallback explicitly disabled (assertion); cost
  extraction wired to S0-04.
- Unsupported pre-flight: vision request to non-vision model → error, zero
  HTTP.
- Classification matrix: one fixture per row → exact class, recovery,
  `refutes` flag (only capability row True).
- Streaming: in-stream error frame classified like initial response; bare
  mid-stream death → timeout lane, staging discarded, nothing refuted.

## 9. Sprint placement

This specification: **S0**. Canonical types + transport + OpenAI profile +
classifier skeleton: **S2**. Gemini + discovery: **S3**. Groq + OpenRouter
profiles: **S4**. Classification refinement + refutation interlock: **S5**.
