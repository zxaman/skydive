# S0-01 — Provider, connection, account and model configuration design

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D3/D5/D7.
Repository facts marked **[FACT]**; proposals marked **[REC]**.

## 1. Concepts and identity

| Concept | Definition |
|---|---|
| **Adapter kind** | Implementation selector resolved through `AdapterRegistry` (code artifact, not schema) |
| **Connection** | One configured account endpoint: stable ID, kind, base URL, credential reference, model list. **Multiple accounts per provider = multiple connections sharing a kind** |
| **Model configuration** | Pure data attached to a connection; adding a model never requires adapter code changes |
| **Candidate** | The unit of selection/failover: `(connection_id, model_id)` |

**Stable IDs [REC]:** `ConnectionConfig.id` is an immutable slug created once:
`^[a-z0-9][a-z0-9_-]{0,63}$`, unique across `items`. Never derived from
`base_url` or display name (those may change). All references — credential
targets, telemetry, selection state, UI — key off `id`. Renaming a display
label does not touch `id`.

**How immutability is guaranteed:**

1. IDs are **generated write-once at connection creation** (never derived
   from mutable fields) and never rewritten thereafter.
2. Uniqueness is re-validated at **every config load** — duplicates are a
   structural `ConfigError` (§4).
3. No update or rename path may write `id`: any future settings API treats
   the field as **read-only** (mutations address `label` and other fields
   only).
4. **Import preserves IDs as-is** and fails on collision with an existing,
   different connection — imports never mint or reassign IDs.
5. "Rename" therefore always means label-only; `id` is the permanent key.

## 2. Schema (specification — not implemented until S1)

```python
# providers/config.py — all models strict (OrbState pattern:
# ConfigDict(strict=True, extra="forbid"), versioned)

class PricingClaim(BaseModel):
    tier: Literal["free", "paid", "unknown"]
    source: Literal["provider_metadata", "user_attestation",
                    "provider_side_cap", "observed_cost"]
    verified_at: datetime | None      # TTL → stale demotes to "unknown" (S0-04)

class ModelConfig(BaseModel):
    model_id: str                     # provider's model identifier
    display_name: str = ""
    capabilities: list[Capability]    # declared; see S0-02 (data, not code)
    pricing: PricingClaim = PricingClaim(tier="unknown", source="user_attestation",
                                        verified_at=None)
    context_window: int | None = None
    max_output_tokens: int | None = None
    enabled: bool = True

class ConnectionConfig(BaseModel):
    id: str                           # stable slug, validated above
    kind: str                         # registry key: "openai" | "gemini" |
                                      # "groq" | "openrouter" | "openai-compat"
    label: str = ""                   # user-facing name
    base_url: str | None = None       # required for "openai-compat";
                                      # optional override otherwise
    credential_ref: str | None = None # opaque (S0-06); key NEVER stored here
    allow_insecure_http: bool = False # privilege flag — stripped on import
    allow_private_network: bool = False  # privilege flag — stripped on import
    billing_consent: Literal["free_only", "allow_credits",
                             "allow_paid"] = "free_only"
    # cost_visibility is deliberately NOT a config field — it is
    # provider-profile-derived (see the §2 note below)
    priority: int = 100               # lower = preferred; the ONLY ordering field (A1-05)
    enabled: bool = True
    routing_models: list[str] = []    # ordered; first = primary model (A1-16)
    models: list[ModelConfig]

class SelectionConfig(BaseModel):
    mode: Literal["priority", "auto"] = "priority"

class FailoverConfig(BaseModel):
    enabled: bool = False             # automatic failover; off by default (A1-07)
    max_attempts: int = 4
    retry_budget_s: float = 30.0
    backoff_base_s: float = 0.5       # jittered exponential

class ProvidersConfig(BaseModel):
    version: Literal[1] = 1
    selection: SelectionConfig = SelectionConfig()
    failover: FailoverConfig = FailoverConfig()
    items: list[ConnectionConfig] = []
```

`AppConfig` (existing, `src/pc_agent/config/settings.py`) gains
`providers: ProvidersConfig = Field(default_factory=ProvidersConfig)` —
inheriting the existing precedence: init kwargs > `PC_AGENT_*` env (nested
`__`) > `config.json` > defaults **[FACT: framework already enforces this]**.
No framework changes are required.

**`cost_visibility` is provider-profile-derived [REC]** — absent from
`ConnectionConfig` and not user-settable. Each adapter profile declares
`full` or `none`: OpenAI/Groq/OpenRouter/Gemini declare `full` only where
the provider actually returns per-response cost fields, otherwise `none`;
the generic `openai-compat` profile defaults to **`none`** and is upgraded
only if reliable cost reporting is established *and validated* for that
endpoint. Free-only eligibility keys off this derived value (S0-04 §4).

## 3. Adapter registry

```python
class AdapterRegistry:
    def register(self, kind: str, factory: ProviderAdapterFactory) -> None: ...
    def resolve(self, kind: str) -> ProviderAdapterFactory | None: ...
    def known_kinds(self) -> list[str]: ...
```

- Built-ins self-register at import: `openai`, `groq`, `openrouter`,
  `gemini`, `openai-compat`.
- Duplicate registration raises at import (fail fast).
- Each adapter exposes `validate_config(conn) -> None` for kind-specific
  rules (e.g. `openai-compat` requires `base_url`; `gemini` rejects foreign
  `base_url` unless explicitly allowed).

## 4. Validation — two stages, item-scoped

1. **Structural** (pydantic strict): wrong types, duplicate `id`, **duplicate
   `model_id` within a connection** (the same `model_id` on *different*
   connections is legal — that is multi-account), malformed slug, unknown
   enum values → `ConfigError` (whole load), consistent with
   today's `extra="forbid"` behavior **[FACT: `AppConfig.load()` raises on
   `ValidationError`]**.
2. **Adapter resolution**: unknown `kind` → **quarantine**, not fatal:
   connection loaded but `resolved=False`, excluded from selection, one
   `provider_adapter_unknown` warning event listing known kinds. Rationale:
   the application shell must not brick on one stale entry, and traffic must
   fail closed — quarantine means **no implicit fallback** to a generic
   adapter, so prompts/keys can never be sent with the wrong wire format.

Privilege flags (`allow_insecure_http`, `allow_private_network`) are
**stripped to `False` on any config import** — they can only be set by
deliberate local action (S0-05 §2 R6; §6).

## 5. Custom OpenAI-compatible endpoints

- `kind="openai-compat"`, `base_url` mandatory, validated per S0-05
  (scheme, no userinfo, punycode normalization, query redaction).
- Credential isolation: `base_url` and `credential_ref` are read from the
  same `ConnectionConfig` atomically — no code path can pair connection A's
  key with connection B's origin.
- **Cost visibility:** the `openai-compat` profile defaults to
  `cost_visibility = none`; it stays `none` unless reliable cost reporting
  is established and validated for that endpoint (§2 note, S0-04 §4).
- Imported configs listing custom endpoints trigger a hostname-visibility
  interstitial (S0-05 §2 R7).

## 6. Example `config.json` fragment (illustrative)

```json
{
  "providers": {
    "version": 1,
    "selection": { "mode": "priority" },
    "items": [
      {
        "id": "groq-personal",
        "kind": "groq",
        "label": "Groq (personal)",
        "credential_ref": "cred_7f3a…",
        "billing_consent": "free_only",
        "priority": 10,
        "models": [
          {
            "model_id": "llama-3.3-70b-versatile",
            "capabilities": ["text", "tools"],
            "pricing": { "tier": "free", "source": "provider_metadata",
                         "verified_at": "2026-12-19T00:00:00Z" },
            "context_window": 131072
          }
        ]
      }
    ]
  }
}
```

Secrets never appear in this file — only opaque `credential_ref` values
(S0-06).

## 7. Failure scenarios & test cases (spec)

- Unknown kind → quarantined, event emitted, zero HTTP, other connections
  unaffected.
- Duplicate/malformed `id` → `ConfigError`.
- Duplicate `model_id` within one connection → `ConfigError`; the same
  `model_id` on two connections → accepted (multi-account).
- ID immutability: import colliding with an existing id → error; no update
  path writes `id` (API contract test once the settings surface exists).
- Two connections, same kind, distinct refs → independent credential
  resolution (assert per-connection binding).
- `openai-compat` without `base_url` → validation error; http URL without
  `allow_insecure_http` → rejected (S0-05).
- Import strips both privilege flags to `False`.
- Quarantined connection never appears in a selection candidate set
  (property: candidates ⊆ resolved ∧ enabled).

## 8. Sprint placement

Schema + registry + validation + quarantine + import flag-stripping: **S1**.
Account-level failover semantics consume these shapes: **S4/S5**. This
document records design only; no code is written in S0.
