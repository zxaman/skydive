# S0-06 — Windows Credential Manager design

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D2
(BYO keys) and the credential decisions from review rounds 2–3.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Principles

- Secrets live **only** in the OS credential store (production) — never in
  `config.json`, `OrbState`, logs, exceptions, traces, or exports
  (structural: config carries opaque `credential_ref` values only).
- Callers hold references, never values, outside the store boundary.
- One reference per connection (accounts = connections, S0-01 §1).

## 2. Opaque credential references

- Format: `cred_<uuid4>` — generated, pattern-validated
  (`^cred_[0-9a-f]{32}$`), unique, containing no provider/host/secret
  material (refs are safe to log).
- CredMan target name: `PCAgent/providers/<credential_ref>` with
  `Type = CRED_TYPE_GENERIC`; the *comment/description* field holds
  non-secret metadata only (kind, created date).
- `credential_ref` lives in `ConnectionConfig` (S0-01); rotation never
  changes the ref.

## 3. Store implementations

| Store | When | Notes |
|---|---|---|
| **WindowsCredentialManager** (production) | Windows, any environment | `ctypes` against `advapi32`: `CredWriteW`, `CredReadW`, `CredDeleteW`, `CredEnumerateW` — **no pywin32 dependency**, mirroring the proven advapi32 pattern in `src/pc_agent/ui/single_instance.py` **[FACT]** |
| **FileCredentialStore** (development) | non-Windows **and** `environment=development` only | `<config dir>/credentials.json` with `0600` semantics; refused with `CredentialStoreError` when `environment=production` on Windows **[FACT: `environment` Literal already exists in `AppConfig`]** |
| **InMemoryCredentialStore** (tests) | injected via constructor | zero filesystem/CredMan access; the default in unit tests |

Store selection is dependency-injected (constructor parameter on the
credential service) — tests never touch a real store.

```python
class CredentialStore(ABC):
    def store(self, ref: str, secret: str) -> None: ...
    def load(self, ref: str) -> str | None: ...
    def delete(self, ref: str) -> None: ...
    def list_refs(self) -> list[str]: ...
```

## 4. Rotation, deletion, orphan sweep

- **Rotation:** `store(ref, new_secret)` overwrites in place — ref stable,
  config untouched. A failed write leaves the old secret intact (CredWrite
  replace semantics); failure raises `CredentialError`, never a partial
  state.
- **Deletion:** connection removal → `delete(ref)`.
- **Orphan sweep:** `list_refs()` reconciled against config refs; orphans
  are **reported, not auto-deleted** (a user may have intentionally kept a
  key). Sweep is a maintenance command/logging event.

## 5. Secret redaction

1. **structlog redaction processor** inserted **ahead of `format_exc_info`**
   in the processor chain **[FACT: `src/pc_agent/logging_setup.py` currently
   chains `format_exc_info`; unscrubbed kwargs would render]**. Scrubs keys
   matching `secret|api_key|authorization|token|password|credential` →
   `***REDACTED***`.
2. **Exception hygiene:** `ProviderError` messages are built from classified
   metadata only (status, code, provider id) — never raw response bodies or
   headers; no `raise ... from` may chain an exception carrying the
   `Authorization` header.
3. **Transport logging:** method + host(origin) + status only; headers never
   logged (S0-05 §4).
4. **Canary test:** plant `sk-canary-123` in config/transport/exception →
   run the full logging pipeline and a forced failure → assert absence from
   log file, console, and pytest capture (S0-10).

## 6. Safe configuration export / import

- **Export** = the config JSON. Secrets are **structurally impossible** to
  include (they are not in the config tree); `credential_ref` values are
  included (opaque, machine-local meaning).
- **Import** validator:
  - strips privilege flags (`allow_insecure_http`,
    `allow_private_network` → `False`, S0-05 R6);
  - detects **dangling refs** (ref present, no matching credential on this
    machine) → those connections load as `credential_missing` with guided
    re-entry; other connections unaffected;
  - lists custom-endpoint hostnames (visibility interstitial, S0-05 R7).
- Cross-machine restore necessarily requires key re-entry — documented
  behavior, not an error.

## 7. Credential resolution state machine — missing vs transient read failure

A **missing credential** and a **temporary Credential Manager read failure**
are distinct outcomes with distinct recovery (review finding 7):

```
resolve(ref)
  ├─ secret found ──────────────────────→ ready (key bound to transport)
  │
  ├─ ref genuinely absent (CredRead: not found)
  │     → CredentialNotFoundError (pre-flight, BEFORE any HTTP)
  │     → connection.state = credential_missing
  │     → excluded from selection candidates
  │     → event provider_credential_missing(ref)   # ref only, no secret
  │     → re-entry required (user action); clears only on store()
  │     → failover may advance to other accounts/connections
  │
  ├─ TRANSIENT read failure (locked profile, I/O error, store busy)
  │     → CredentialReadError (pre-flight, BEFORE any HTTP)
  │     → retry with backoff; temporary circuit — NOT marked missing
  │     → NO re-entry prompt (nothing is missing)
  │     → after N consecutive failures → credential_store_unavailable
  │       (surfaced; still distinct from credential_missing)
  │
  └─ HTTP 401/403 → AuthError
        → circuit-break connection after N
        → suggest rotation (§4)
        → never auto-delete, never silent env-var fallback
```

- Pre-flight resolution means either failure produces **zero network
  traffic**.
- `credential_missing` clears only on explicit re-entry (`store()`);
  transient read failures clear on the next successful read.
- Environment-variable keys are an explicit **development-only** escape
  hatch, consistent with the intentionally omitted dotenv source
  **[FACT: `settings.py` comments that dotenv/secrets sources are
  omitted]** — never a production fallback.

## 8. Threat / failure scenarios

1. Import on new machine → dangling refs → `credential_missing`, re-entry
   flow, rest of config works.
2. Key revoked upstream → 401 → `AuthError` circuit, no deletion, rotation
   path offered.
3. CredWrite fails mid-rotation → old key intact, `CredentialError` surfaced.
4. Secret reaches a log via error kwargs → redaction canary test fails (CI
   signal).
5. Manual config edit leaves an orphan ref → sweep reports it.
6. Attacker reads `config.json` → only opaque refs; CredMan access requires
   the user's Windows profile ACL.
7. Two processes rotate concurrently → single-instance app
   **[FACT: ADR-006]** bounds the window; CredWrite is last-writer-wins,
   ref stable.

## 9. Test cases (spec)

- Rotation: ref unchanged; old value unreadable afterward; new value
  returned.
- Missing ref → pre-flight `CredentialNotFoundError`, zero HTTP, connection
  excluded, event emitted, failover to second account succeeds.
- Transient CredMan read failure (injected) → `CredentialReadError`, backoff
  retry, **not** marked `credential_missing`, **no** re-entry prompt;
  N consecutive failures → `credential_store_unavailable` (still distinct
  from missing); success on a later retry restores `ready`.
- Redaction canary (§5.4) across file + console + pytest capture.
- Export payload scan: no secret material (structural assertion over
  generated export); import strips privilege flags; dangling refs →
  `credential_missing`.
- Store gating: production+Windows → file store refused; dev+non-Windows →
  file store works; unit tests use in-memory (assert zero filesystem
  writes).
- 401 → circuit, no deletion, no env fallback.
- Orphan sweep reports without deleting.

## 10. Sprint placement

Threat model, ref scheme, export/redaction policy (this document, S0):
**S0**. All three stores, redaction processor, error types (including the
missing-vs-transient-read split of §7), pre-flight check: **S1**. Rotation/orphan UX and export/import command: **S1 if
minimal, else later phase** (does not block adapters).
