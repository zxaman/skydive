# S1 implementation notes — quarantine contract for S2

**Status: Draft — accompanies the S1 provider foundation (review round 2).**
This note documents what S1 delivers for provider quarantine and what S2
must implement on top of it. S1 contains **no** candidate building, selection,
failover or status UI; those are S2+ work.

## 1. What S1 produces

`pc_agent.providers.registry.validate_providers(items)` returns one
`ConnectionResolution` per connection:

| Field | Meaning |
|---|---|
| `connection` | The `ConnectionConfig` as loaded (refs and flags only; no secrets) |
| `resolved` | `True` only if the kind is known, every capability string is known, and kind-specific rules pass |
| `reason` | `None` when resolved; otherwise `adapter_unknown` or `capability_unknown` |

Two outcomes are deliberately different:

- **Quarantine** (`resolved=False`): unknown `kind` or unknown capability string.
  The config still loads. The connection is excluded from selection.
- **Config error** (raised as `ConfigError`): a known kind that breaks its own
  rules, such as `openai-compat` without `base_url`, a foreign `gemini` host,
  or a URL that fails the flag ladder. This fails the whole load.

Entry points that return resolutions:

- `import_providers_payload` / `import_providers_file` return them on
  `ProvidersImport.resolutions`. Privilege flags are stripped first.
- `AppConfig.load` runs `validate_providers` and **logs** quarantine as
  `provider_adapter_unknown` / `provider_capability_unknown` warnings. In S1
  it does not retain the resolutions on the `AppConfig` object.

## 2. Contract S2 must implement

1. **Candidate construction.** The candidate set is built only from
   connections with `resolved=True` **and** `enabled=True`. A quarantined
   connection never has an adapter bound, never reaches the transport, and
   never appears as a candidate.
2. **No implicit fallback.** A quarantined connection is never routed through
   a generic adapter. Its prompts and keys must not be sent in an unknown wire
   format. The requirement is fail-closed for that connection only.
3. **Re-validation.** Quarantine is recomputed on every config load and on
   every import. S2 must not cache a `resolved=True` result across a config
   change.
4. **Exposure.** S2 exposes quarantine through the existing warning events and a
   read-only status view. The status view shows the connection id, `reason`,
   and the known-kind list. It must never show credential values, raw
   `base_url` query strings, or response bodies. Only refs and redacted
   origins may appear (S0-05 R3/R7).
5. **Retained, not hidden.** The status view must list every quarantined
   connection with its reason. Quarantine must not be collapsed into a generic
   "unavailable" message, because that would hide which config item needs
   attention.
6. **Ordering.** Quarantine checks run before billing gates and before any
   network activity. A quarantined connection causes zero HTTP calls.

## 3. Work S2 should add to make the contract consumable

- Have `AppConfig` keep the resolutions it computed, or add an accessor that
  recomputes them, so UI and selection code do not re-parse config.
- Add a test that a quarantined connection produces zero transport calls.
- Add a property test that candidates are a subset of `resolved ∧ enabled`
  (S0-01 §7).

## 4. Explicitly out of S1

Candidate building, selection modes, failover, the status UI, the
transport-level quarantine check, and any change to how `AppConfig` stores
resolutions. Keeping these out of S1 is intentional, so that S1 remains
reviewable on its own.


## RequestCheckpoint halt gate (review round 3)

- `AttemptRecord.outcome_unknown` is derived from `outcome`; contradictory
  states cannot be constructed.
- `RequestCheckpoint.record_attempt()` always accepts records, so the uncertain
  outcome and later diagnostics are never lost.
- Automatic dispatch (retry or cross-provider) must call
  `authorize_automatic_attempt()` first. It raises `HaltedRequestError` once any
  attempt is `outcome_unknown` (S0-07 §3, S0-08). S2/S5 engines must treat this
  as a hard stop.
- S1 provides no recovery API. Resumption after `outcome_unknown` is only via
  proven non-delivery or the S0-04 §8 four-gated clearing procedure, which is
  deferred to S5.
