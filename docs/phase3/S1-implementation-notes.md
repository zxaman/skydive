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

- ~~Have `AppConfig` keep the resolutions it computed~~ — done in S1 (review
  round 4, see §5).
- Add a test that a quarantined connection produces zero transport calls.
- Add a property test that candidates are a subset of `resolved ∧ enabled`
  (S0-01 §7).

## 4. Explicitly out of S1

Candidate building, selection modes, failover, the status UI, and the
transport-level quarantine check. (Retaining resolutions on `AppConfig` was
originally deferred; it was brought into S1 in review round 4 because load-time
validation otherwise discarded the outcome. See §5.)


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

- Review round 4: `pending_request()` also refuses once the request is halted.
  It is the rebuild path for every retry and failover (S0-07 §2), so a replay
  cannot be built from a halted checkpoint.
- **Known limit, not fixed in S1:** the halt lives on the checkpoint object. A
  new `RequestCheckpoint` built from the same committed transcript starts
  un-halted. Preventing that needs durable logical-request identity, which is
  owned by the S2 engine and the S5 durable state (ADR-009). S1 does not claim
  otherwise.

## 5. Review round 4 — provider resolution contract (as implemented)

**The S2 integration contract:**

- `AppConfig.resolved_providers` is the only supported source of connections
  eligible for adapter binding, candidate construction and status display.
  S2 must not iterate `AppConfig.providers.items`. That list keeps quarantined
  entries so that saving the user's file never drops them.
- `AppConfig.provider_resolutions` returns one `ConnectionResolution` per item,
  with `reason` set for each quarantined item (`adapter_unknown` or
  `capability_unknown`).
- `AppConfig.load()` computes the resolutions once and retains them. An
  `AppConfig` built directly (not via `load`) computes them on first access.
  An unvalidated configuration therefore never exposes providers as usable.
- Known-kind rule violations raise `ConfigError` on both paths. The check runs
  before capability quarantine, so an unknown capability cannot mask an invalid
  known provider.
- `ConnectionResolution` rejects contradictory states at construction.

**Evidence:** `tests/unit/test_s1_review_regressions.py` covers all of the above.
The test names are the proof. Running them against the pre-round code fails
them.

**Other review-round-4 changes:**

- Capability evidence timestamps must be timezone-aware, and expiry needs an
  aware `now`. Naive values are refused, not guessed into a timezone.
- Hostnames must pass LDH label rules (no leading or trailing hyphen, no
  underscore, no empty label, labels at most 63 characters, names at most 253).
- Redaction now covers quoted dict and JSON keys, compound names such as
  `SECRET_KEY`, and S0-05 query parameters in free text. `token(?!s)` keeps
  usage counters (`max_tokens`, `input_tokens`) visible for billing diagnostics.

**Not implemented in S1 (must be proven by S2 or S5, not assumed):**

- Persistence and restart recovery of capability evidence and suspect state.
  S1 keeps everything in memory.
- Refutation restoration by an observed success is implemented in S1 for the
  capability actually exercised, and by TTL expiry. Its scope and limits are in
  §6. Persistence of that state across restart is not implemented.
- Redirect refusal (R1, `follow_redirects=False`) and DNS pinning. S1 has no HTTP
  client. `resolve_destination` returns the full validated address set, and S2
  must connect only to that set.
- Query-key redaction uses the approved expanded `SECRET_QUERY_KEYS` set (§6).

## 6. Review round 5 — boundaries S1 does and does not enforce

Each item below is either implemented and tested, or stated as an S2/S5
requirement. S1 does not claim any of the "not enforced" items.

**Resolution retention.** `AppConfig.resolved_providers` is recomputed whenever
`providers.items` no longer matches the snapshot the cached resolutions came
from. Removing or adding a connection in memory therefore changes the usable
set. S2 must take candidates only from `resolved_providers`.

**Refutation restoration (S0-02 §5, implemented; approved wording).**
- A refuted capability is restored only by an observed success for that same
  capability that is strictly newer than its latest refutation
  (`CapabilityRegistry.record_success`), or when the refutation's TTL expires.
- A successful observation restores only the capability it names. It does not
  restore other capabilities of the same model.
- Passive declarations (`declared`, `discovered`) never override an unexpired
  refutation, regardless of timestamp.
- A successful observation also clears that capability's suspect marker.
- S5 must record only the capabilities a successful request actually exercised
  before calling `record_success`. S1 cannot verify that.

**Process-local halt (accepted S1 limitation).** A new `RequestCheckpoint` built
from a transcript halted by an `outcome_unknown` attempt inherits the halt only
within the same process and only for identical transcript content
(`_HALTED_TRANSCRIPT_DIGESTS`). The halt does **not** survive a process restart.
It is not shared across processes, and a different transcript is not covered.
Prerequisites, mandatory before S2/S5 enables any automatic retry, replay, or
failover after `outcome_unknown`:
1. durable logical-request identity (ADR-009), and
2. persisted halt recovery, so a halt survives restart and is checked before
   any dispatch.
S1 does not claim this invariant is enforced across restart or processes.

**Per-connection concurrency (S0-05 §5.5/§5.6, round 6).** `ClientLifecycle`
allows several simultaneous checkouts of one connection, up to
`per_connection_limit` (default `TransportLimits.per_connection_in_flight` = 2).
- A checkout over the limit raises `ConcurrencyBusyError` and changes nothing.
- A partial check-in leaves the client `CHECKED_OUT`. Only the final check-in
  moves it to `IDLE`, so a busy client is never idle or evictable.
- `shutdown()` with outstanding checkouts enters `DRAINING`. Only the final
  check-in (or grace expiry) completes it.
- A late check-in after grace expiry is accepted without a state change. A
  check-in with nothing outstanding is refused.
- The per-connection limit is enforced in S1. The global in-flight limit and
  the blocking wait for a slot are S2 responsibilities. `checkout()` never
  blocks.

**Halted transcripts are immutable.** `stage_delta` and `commit_turn` raise
`HaltedRequestError` after a halt, so the transcript digest that the ledger
uses cannot change under a halted request.

**Query-key redaction (S0-05 R3, approved).** `pc_agent.redaction.SECRET_QUERY_KEYS`
is the single source for structured URL redaction and free-text redaction. It
contains the S0-05 names plus the approved expansion. `max_tokens` and
`input_tokens` are not redacted.

**Shutdown grace (pool; S0-05 §5.4 2a–2c, approved).** `shutdown(grace_s)`
requires a finite value in `(0, 30.0]` seconds. The 30 s ceiling is an explicit
shutdown policy limit (`MAX_SHUTDOWN_GRACE_S`), independent of
`TransportLimits.concurrency_wait_s`. Expiry closes the pool and abandons
outstanding checkouts. S2 must treat in-flight requests at expiry as
`outcome_unknown`, never retry them automatically, and invalidate their
connections so late responses cannot reach caller state.

**Not implemented in S1:** DNS pinning and redirect refusal (no HTTP client
yet), restart persistence of capabilities or halts, cross-process enforcement,
and any automatic retry, replay, or failover (S2/S5).

## 7. Review round 7 — Windows credential absence (defect fixed)

Found by the first Windows run (`test_credman_round_trip_rotate_and_delete`).
`_ERROR_NOT_FOUND` was `2` (`ERROR_FILE_NOT_FOUND`). The Credential Manager
reports an absent credential as `1168` (`ERROR_NOT_FOUND`), so `load`, `delete`
and `list_refs` treated absence as a read failure. Corrected to `1168`.
`tests/unit/test_credman_absence.py` pins the absent path (load → `None`,
delete → no-op, list → `[]`) and the unavailability path (other codes still
raise) on every platform. Five of its tests fail with the old value. The
Windows round-trip test remains the real-store check and runs only on Windows.
