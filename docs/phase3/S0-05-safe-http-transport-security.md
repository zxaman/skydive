# S0-05 — SafeHTTPTransport security design

**Status: Draft — awaiting approval.** · Phase 3 S0 · Specifies ADR-008 D5
(custom endpoints) and the transport security decisions from review round 3.
**[FACT]** = repository evidence · **[REC]** = proposal.

## 1. Scope

One transport boundary every adapter call passes through. No adapter may
construct its own HTTP client — enforcement by code structure (adapters
receive a bound transport from the connection context), verified by tests.

This transport **mitigates** the threats enumerated below; it is **not**
described as a complete defense — the DNS-rebinding validation-to-dial
TOCTOU remains **unresolved** until pinning ships (§3).

## 2. Transport rules

**R1 — Redirects always disabled.** `httpx.Client(follow_redirects=False)`
made explicit (pin the setting; do not rely on library default). Any 3xx →
`UnexpectedRedirectError` (non-retryable, surfaced). Rationale: redirects
are the classic Authorization-forwarding vector; legitimate gateways must be
configured with their final URL directly.

**R2 — Per-connection client, connection-scoped authentication.** `base_url`
and `credential_ref` are read from the same `ConnectionConfig` atomically;
the `Authorization` header is injected only by that connection's bound
transport at request-build time. Structural isolation: no shared client with
per-request auth overrides exists, so pairing A's key with B's origin is
impossible by construction.

**R3 — URL validation at save and pre-flight.** Scheme ∈ {`https`, `http`};
**reject userinfo** (`user:pass@host` — credentials-in-URL leak via logs);
normalize host to punycode/IDN-ASCII before storage and display (homograph
defense); sane port; path allowed (`/v1` gateways); query allowed but
secret-shaped params (`key`, `token`, `api_key`) redacted in all logs.
Re-validated on every request (config can change between load and use).

**R4 — HTTPS enforcement (two-flag ladder).**
- Non-private host: `https://` required; `http://` rejected unless
  `allow_insecure_http=True` (double-explicit, warned, never default).
- Private/loopback host: `http://` permitted (traffic never leaves the host)
  but requires `allow_private_network=True`.
- TLS verification `verify=True` is **not disableable** in v1 — no
  `verify=False` escape hatch exists to regress. Self-signed cases use
  loopback http or a user-installed CA.

**R5 — Connect-time destination policy (DNS rebinding / SSRF-class).** At
request time, resolve the configured hostname and classify every resolved IP
via `ipaddress`: loopback, RFC1918, link-local (`169.254.0.0/16` incl.
metadata `169.254.169.254`), IPv6 ULA/`::1`, IPv4-mapped forms, `0.0.0.0`,
multicast/reserved — **and non-canonical host encodings**
(`2130706433`, `0x7f000001`, `0177.0.0.1` must be normalized before
classification). Private/loopback refused unless `allow_private_network=True`.
R5 mitigates SSRF-class exposure but does **not** by itself eliminate DNS
rebinding — see §3 (TOCTOU) and the pinning gate.

**R6 — Privilege flags never travel.** `allow_insecure_http` and
`allow_private_network` are stripped to `False` on any config import; they
are settable only by deliberate local action.

**R7 — Hostname visibility + first-use acknowledgment.** Effective origin
(`scheme://host:port`, punycode) is stored, logged and displayed with the
connection; imported configs containing custom endpoints trigger a listing
interstitial ("data and keys for these connections go to: …"); first dispatch
from a custom connection emits `custom_endpoint_first_use(host)`.

## 3. DNS rebinding, the TOCTOU risk and the IP-pinning decision

**Threat — DNS rebinding:** an attacker-controlled or compromised name
resolves differently at different moments, steering the client between
public and private targets.

**TOCTOU (validation-to-connection) — explicitly unresolved [REC]:** there
are **three points** where resolution can be observed — (1) config-save
validation, (2) connect-time check (R5), (3) the actual dial — and a
rebinding attacker can answer differently at each step. R5's connect-time
classification narrows the window but a gap remains **between check and
dial** within a single request (and between requests until re-validation).
**While that gap exists the transport must not be described as fully
protected against rebinding.**

**Decision (recorded for approval):**

- **IP pinning is a prerequisite for enabling custom endpoints.** The
  `openai-compat` kind is config-expressible but **disabled at
  enable-time** until the pinning mechanism below ships. Built-in adapters
  with fixed, host-validated hostnames ship first (S0-09 S2).
- **Pinning requirements (all mandatory):**
  1. **Resolve → validate → bind → dial:** resolve the hostname, classify
     **every** address (R5, including non-canonical encodings), bind the
     validated address set to *that connection's* transport (record family,
     scope, and TTL), then dial the **pinned address**.
  2. **TLS SNI carries the original hostname**; the **certificate is
     verified against the original hostname** (SAN/CN) — never against the
     pinned IP.
  3. **Never disable TLS verification to implement pinning** —
     `verify=False` does not exist in this design and must not be
     introduced for pinning or any other reason.
  4. **Re-validation:** on TTL expiry or reconnect, re-resolve →
     re-validate → re-bind; any address failing classification fails
     closed. Binding lifetime and re-resolution are per-connection
     (aligns with R2 isolation).
- **Not chosen:** always-on pinning deferred indefinitely (leaves the TOCTOU
  open while custom endpoints are live), hostname denylists alone (defeated
  by non-canonical encodings), disabling custom endpoints permanently
  (violates D5), or trusting check-without-pin as "fully protected" (it is
  not — see above).

## 4. Response and request hygiene

- Streamed **response size cap** (abort past ceiling — hostile endpoint
  cannot exhaust memory).
- Separate connect / read / total-request timeouts with a per-request budget.
- Header allowlist: `Authorization`, `Content-Type`,
  `User-Agent: pc-agent/<version>` only. Headers are never logged.
- Redaction processor ahead of `format_exc_info` in the structlog chain
  **[FACT: `src/pc_agent/logging_setup.py` currently has `format_exc_info`
  in the processor chain — redaction must precede it]** (S0-06).

## 5. Bounded HTTP client lifecycle and concurrency

**Invariant: unlimited saved configurations must not imply unlimited active
clients or in-flight requests.** Connections are data; clients are scarce,
lazily created, bounded, and evicted.

### 5.1 Lazy creation

- No `httpx.Client` exists at config load, app startup, or registry build.
- A client is created on the **first dispatch** for that connection and
  cached in a `ClientPool` keyed by `connection_id`.

### 5.2 Bounded active clients

- Proposed defaults (tunable in config, validated ranges):
  `max_active_clients = 8` globally.
- At the bound: **idle-evict first** (§5.3); if all are busy, the request
  waits on a global slot (§5.5) rather than creating a ninth client.
- Saved-but-idle connections consume zero sockets — "unlimited configs" ⇒
  O(1) client count ≤ bound.

### 5.3 Idle-client eviction

- Per-client last-used timestamp; an idle client is evicted after
  `idle_client_ttl_s = 300` (proposed) by a lightweight sweep triggered on
  pool activity (no background thread required).
- Eviction = deterministic close (§5.4); in-flight requests pin the client
  (eviction skips busy clients).

### 5.4 Deterministic cleanup

Ordered, idempotent, tested:

1. Application teardown (existing `aboutToQuit` → `_teardown` pattern
   **[FACT: `src/pc_agent/ui/application.py`**]) calls
   `ClientPool.shutdown()`.
2. `shutdown()`: stop accepting new checkouts → wait (bounded grace) for
   in-flight requests → close all clients (`Client.close()` drains pools) →
   idempotent second call is a no-op.
3. Process-exit safety net: pool close registered as a last-resort atexit
   hook; exceptions suppressed like the existing `_Safe*Handler` philosophy
   **[FACT: `logging_setup.py` "a logging backend must never crash the
   app"]** — cleanup must never raise during interpreter shutdown.
4. Per-request context: every checkout is a context manager; leaving the
   scope returns the client even on exceptions (no leaked checkouts).

### 5.5 Concurrency limits

| Limit | Proposed default | Scope | Behavior at limit |
|---|---|---|---|
| Global in-flight requests | `4` | process-wide semaphore | Wait (bounded by request budget) → `ConcurrencyBusyError` if deadline passes |
| Per-connection in-flight | `2` | per `connection_id` | Wait → same error; protects one connection from self-DoS and from starving others |
| Active clients | `8` | pool (§5.2) | Evict idle; else wait for a slot |
| Idle TTL | `300 s` | pool (§5.3) | Evict |

- Execution model stays **sync adapters on worker threads**
  **[FACT: no asyncio anywhere in the repo]** — the semaphore is a
  `threading.Semaphore`; Qt event loop is never blocked by HTTP.
- Fairness: FIFO wait queues per connection so priority mode is not
  undermined by lock order.
- All limits appear in `ProvidersConfig`-adjacent transport settings with
  validated ranges (`ge=1`), overridable via `PC_AGENT_*` env for tests.

### 5.6 Lifecycle state machine (per connection)

```
absent → checked_out (lazy create) → idle → evicted (TTL)
                ↑_______________|        (busy clients skip eviction)
shutdown(): any → draining → closed (terminal; next dispatch after
shutdown is an error, not a silent recreate)
```

## 6. Local gateways — explicit approval

`127.0.0.1`/private destinations are legitimate (LM Studio, vLLM, corporate
proxies) but require `allow_private_network=True` set **locally** (R6), with
the hostname shown at approval. Default posture: **deny all private
destinations.**

## 7. Threat / failure scenarios

1. Malicious `base_url` 302-redirects to attacker host → blocked (R1; test
   asserts zero requests to the second origin).
2. Imported config targets `169.254.169.254` or an intranet admin service →
   R5 blocks without local flag; R6 strips flags on import.
3. DNS rebinding in the validation→connect→dial window (TOCTOU) →
   **unresolved until pinning ships**; custom endpoints are gated off until
   then (§3).
4. Homograph host misleads the user → punycode normalization + visibility.
5. Key in URL userinfo leaks via logged exception → R3 rejects userinfo.
6. Connection A's header reaches B's origin → impossible by R2 structure.
7. Numeric-host trick (`2130706433`) bypasses string denylists → R5
   normalizes via `ipaddress`.
8. Hundreds of saved connections exhaust sockets/threads → §5 bounds
   clients and concurrency; idle configs cost nothing.
9. Hostile endpoint streams gigabytes → size cap (§4).
10. Teardown with requests in flight → deterministic drain, never raises.

## 8. Test cases (spec)

**Unit:** URL validator matrix (userinfo, schemes, punycode, query
redaction); IP classification matrix (loopback, RFC1918, link-local,
metadata, ULA, v4-mapped, `0.0.0.0`, `2130706433`, `0x7f000001`,
`0177.0.0.1`); flag matrix (each exception requires its own flag); import
strips flags; redirect → error with zero second-origin calls (MockTransport
call log); credential isolation property (two connections × 100 requests →
key_A only on origin_A); **pool tests** — lazy creation (0 clients before
first dispatch), bound enforcement (N+1 dispatches → ≤ `max_active_clients`,
idle evicted first), TTL eviction skips busy clients, shutdown idempotent
and drains in-flight, global/per-connection semaphores gate and release
fairly, checkout context-manager returns client on exception, post-shutdown
dispatch errors (no silent recreate).

**Integration:** stdlib loopback gateway denied without flag / works with
it; hostile redirect server (authorization byte-compared, absent on hop 2);
resolver monkeypatch (public name → `127.0.0.1`) blocked at R5 (rebinding
simulation — baseline mitigation only; the validation-to-dial TOCTOU
remains unresolved until pinning, §3); pinning suite (once shipped): dial
pinned IP with `verify=True`, SNI = original hostname, certificate
validated against the original hostname, TTL re-bind fails closed on a
reclassified address, mutation removing hostname verification → fail;
oversized response aborts cleanly; concurrent burst of 16 requests across
6 connections → observed in-flight ≤ global limit, all completed or
`ConcurrencyBusyError`.

## 9. Sprint placement

URL validator, flag ladder, import stripping, destination policy, pool
interfaces: **S1**. `SafeHTTPTransport` enforcement (R1/R2/R5, timeouts,
size caps, client pool with §5 limits): **S2**. **IP pinning (TLS-preserving,
§3) — prerequisite for enabling `openai-compat` custom endpoints — lands in
S2 before any custom-endpoint enablement** (not a stretch item). First-use
acknowledgment + import interstitial UI: with provider settings UI (later
phase); events exist from S1/S2.
