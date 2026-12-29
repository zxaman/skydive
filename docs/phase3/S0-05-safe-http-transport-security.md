# S0-05 — SafeHTTPTransport security design

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Specifies ADR-008 D5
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
secret-shaped params redacted in all logs. The minimum set is `key`, `token`,
`api_key`, plus `access_token`, `refresh_token`, `apikey`, `client_secret`,
`password`, `authorization`, `auth`, `auth_token`, `id_token`, `secret`,
`passwd`, `api-key`, matched case-insensitively. Token-counter names such as
`max_tokens` and `input_tokens` are not secret and stay visible. One shared
set (`pc_agent.redaction.SECRET_QUERY_KEYS`) drives both structured URL
redaction and free-text redaction.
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
via `ipaddress`: loopback, RFC1918, link-local (`169.254.0.0/16`, except the
cloud metadata destinations below), IPv6 ULA/`::1`, IPv4-mapped forms, `0.0.0.0`,
multicast/reserved — **and non-canonical host encodings**
(`2130706433`, `0x7f000001`, `0177.0.0.1` must be normalized before
classification). Private/loopback refused unless `allow_private_network=True`.

**Cloud metadata destinations are always denied.** The destinations listed here
are denied regardless of `allow_private_network` and of any other flag, import,
or resolution result: IPv4 `169.254.169.254` (AWS, GCP, Azure and OpenStack
instance metadata), `169.254.170.2` (AWS ECS task metadata), `100.100.100.200`
(Alibaba Cloud metadata), `192.0.0.192` (Oracle Cloud metadata) and
`168.63.129.16` (Azure WireServer host agent); IPv6 `fd00:ec2::254` (AWS IPv6
instance metadata); and the hostnames `metadata.google.internal` and
`metadata.goog`. The rule applies to the canonical address and to every
representation that embeds one of these IPv4 addresses: IPv4-mapped
(`::ffff:a.b.c.d`), IPv4-translated (`::ffff:0:a.b.c.d`), IPv4-compatible
(`::a.b.c.d`), NAT64 well-known (`64:ff9b::a.b.c.d`) and 6to4
(`2002:AABB:CCDD::/48`). Hostnames are matched case-insensitively after one
trailing dot is removed, and a listed hostname is refused before any DNS
resolution is attempted. The check runs before the private-network exception and
is applied identically in URL validation and in the connect-time policy. This
rule does not widen the private-network exception: other link-local, RFC1918,
loopback and ULA destinations still require `allow_private_network=True`.

**Multicast, unspecified and reserved addresses are always denied** under every
flag setting. Loopback is not in this class: `127.0.0.0/8` and `::1` remain
private-class and require `allow_private_network=True`.

**Host canonicalization.** The same canonicalization applies to static URL validation (config save, load and pre-flight), to destination classification, and to log redaction, so a host is classified the same way everywhere. (1) **Brackets are URL delimiters.** An IPv6 literal may appear in a URL authority as `[` address `]`. The URL parser removes the brackets, and the enclosed text must be a complete IPv6 address with no zone identifier. Valid examples are `https://[::1]/` and `https://[2606:2800:220:1::1]:443/`. Brackets that remain in the host text (unbalanced, doubled, or followed by other text, as in `https://[::1/` or `https://[::1]x/`) are malformed and rejected, and the error does not echo the input. (2) **Forbidden characters.** A host containing whitespace, control characters, or any of `/ \ @ ? # [ ] % < > " '` is rejected. This includes IPv6 zone identifiers (`https://[fe80::1%25eth0]/`) and percent-encoded hosts. (3) **One trailing dot.** Exactly one trailing dot (the fully-qualified root form) is removed before classification, so `localhost.` classifies as `localhost` and `127.0.0.1.` as `127.0.0.1`; a second trailing dot (`localhost..`) is rejected. (4) **Numeric IPv4 forms.** A numeric IPv4 host is accepted only in a full form that normalizes to one address: a single 32-bit integer (`2130706433`), a single 0x-hex value (`0x7f000001`), or four dotted parts in decimal, 0x-hex or legacy octal (`0177.0.0.1`). It is normalized to dotted-quad before classification. Any other numeric-looking host is rejected, including 1–3-part shorthand (`127.1`, `0x7f.1`, `10.1`, `192.168.1`), five or more parts, and octets above 255. A host is treated as numeric when its final DNS label is all digits or 0x-hex. (5) **IPv4 embedded in IPv6.** An IPv6 address is also classified by any IPv4 address it embeds, in these forms. **IPv4-mapped**, `::ffff:a.b.c.d`, has 80 zero bits, then `FFFF`, then the 32-bit IPv4 address (RFC 4291 §2.5.5.2). **IPv4-compatible**, `::a.b.c.d`, has 80 zero bits, then 16 zero bits, then the 32-bit IPv4 address; RFC 4291 §2.5.5.1 states that this format is now deprecated and that new or updated implementations are not required to support it, and it is recognized here only so that the embedded address can be classified. **IPv4-translated**, `::ffff:0:a.b.c.d` (prefix `::ffff:0:0:0/96`), is a historical transition format defined by RFC 2765 §2.1, which RFC 6145 has since obsoleted; it is recognized only so that the classifier can see the embedded address, and it is not a recommended mechanism. **NAT64 well-known**, `64:ff9b::a.b.c.d` (prefix `64:ff9b::/96`, RFC 6052 §2.1), places the IPv4 address in the last 32 bits, per RFC 6052 §2.2 (positions 96–127 from the most significant end, bits 0–31 from the least significant end). **6to4** (RFC 3056 §2) uses the prefix `2002:V4ADDR::/48`, in which the 32-bit IPv4 address occupies the second and third 16-bit groups after `2002`. Counted from the least significant end of the 128-bit address, the embedded IPv4 address occupies bits 80–111 (bits 16–47 when counted from the most significant end). Each embedded address is checked against the metadata and always-denied rules in R5. (6) **Unicode hosts** are converted to punycode (IDNA) before classification. Static validation (`validate_url`) and connect-time classification (`check_destination_policy`) apply the same always-denied and metadata checks. A resolver answer with an IPv6 zone identifier has the zone stripped before classification; this is a resolver-output path, separate from the URL-host rejection in item (2). *References: RFC 2765 §2.1; RFC 3056 §2; RFC 4291 §2.5.5.1–2.5.5.2; RFC 6052 §2.1–2.2; RFC 6145.*

Resolution sets are evaluated **all-or-nothing**: if any returned address
violates the policy, the **entire set is rejected for that attempt** —
never filtered down to a passing subset (§3 pinning steps apply the same
rule at bind and re-validation).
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
  enable-time** until the pinning mechanism below ships **and is
  independently verified** (the §3 "Not implemented / not verified" gate;
  ADR-008 D5). Built-in adapters with fixed, host-validated hostnames
  ship first (S0-09 S2).
- **Pinning requirements (all mandatory):**
  1. **Resolve → validate → bind → dial:** resolve the hostname, classify
     **every** address (R5, including non-canonical encodings), bind the
     validated address set to *that connection's* transport (record family,
     scope, and an absolute **binding deadline** set per the resolver
     policy in "Pinning mechanism" below — the platform resolver supplies
     no DNS TTL), then dial the **pinned address**.
  2. **TLS SNI carries the original hostname**; the **certificate is
     verified against the original hostname** (SAN/CN) — never against the
     pinned IP.
  3. **Never disable TLS verification to implement pinning** —
     `verify=False` does not exist in this design and must not be
     introduced for pinning or any other reason.
  4. **Re-validation:** on binding-deadline expiry or reconnect, re-resolve →
     re-validate → re-bind; **if any address in the new resolution fails
     classification, the entire set is rejected and the connection fails
     closed** (no dial, binding discarded). Binding lifetime and
     re-resolution are per-connection (aligns with R2 isolation).
- **Not chosen:** always-on pinning deferred indefinitely (leaves the TOCTOU
  open while custom endpoints are live), hostname denylists alone (defeated
  by non-canonical encodings), disabling custom endpoints permanently
  (violates D5), or trusting check-without-pin as "fully protected" (it is
  not — see above).

### Pinning mechanism (implementation specification — [REC], not yet implemented)

**Premise:** `trust_env=False` (next section) only suppresses environment
proxy variables — it does **not** pin a destination IP. The default
httpx/httpcore connect path performs its own DNS resolution inside the
network backend's `connect_tcp`, so a hostname argument passed to the
library can still be re-resolved at dial time. Pinning therefore requires
a **custom transport / network-backend implementation** — not a
configuration flag. **No such code exists in this repository yet; this
section is specification only** (builds in S2, §9).

**Required mechanism (all five steps, mandatory):**

1. **Resolve and validate every destination address.** At connection
   establishment, resolve the hostname once **via the resolver policy
   below** and classify **every** returned address per R5 (including
   non-canonical encodings). **All-or-nothing: if any returned address
   violates the destination policy, reject the entire resolution set —
   fail closed, no dial** (addresses are never filtered down to a passing
   subset). Only a fully passing set is accepted; record its family,
   scope and a **binding deadline** (platform `getaddrinfo()` exposes
   **no** DNS TTLs — see resolver policy below). An empty set →
   **fail closed, no dial.**
2. **Bind the validated address set to that connection's pool entry.**
   Binding is per-connection (R2 isolation); no other connection may dial
   without running its own resolve → validate cycle.
3. **Dial the pinned IP without a second uncontrolled DNS resolution.**
   The socket connects to the **numeric pinned address** directly — no
   DNS lookup occurs between validation and connect, closing the
   validation-to-dial TOCTOU for that connection attempt.
4. **Preserve the original HTTP authority and hostname for TLS.**
   Protocol-specific authority preservation — the original authority is
   **never** rewritten to the pinned IP, and its port representation is
   preserved exactly:
   - **HTTP/1.1:** the `Host` header carries the original authority —
     the original hostname plus the port **exactly as originally
     supplied**: if the original authority explicitly supplies a port,
     that port is preserved verbatim (including an explicitly supplied
     **default** port); if the original authority omits the port, that
     omission is preserved (no port is introduced).
   - **HTTP/2:** the `:authority` pseudo-header carries the same
     original authority under the same port-representation rule (port
     verbatim when explicitly supplied, omission preserved). HTTP/2 is
     **not assumed**: no S0 document or transport profile
     currently enables it; this rule applies **only if/when** a
     transport profile explicitly enables HTTP/2 — until then,
     HTTP/1.1 `Host` is the authority of record.
   - **TLS:** SNI carries the original hostname, and the certificate is
     verified against the original hostname (SAN/CN) with `verify=True` —
     the **hostname only, never a port and never the pinned IP**.
     `verify=False` remains forbidden (§2 R4).
   The authority/hostname is used **only** at the request/TLS layers —
   the socket itself connects to the numeric pinned IP using the
   original effective destination port (step 3).
5. **Re-resolve and revalidate on binding-deadline expiry and reconnect.**
   When the binding deadline (resolver policy below) passes or a pooled
   connection is re-established, re-run steps 1–3; **any address that now
   fails classification rejects the whole new set** — fail closed,
   binding discarded, no dial; the binding lifetime is per-connection.

**Resolver and binding-lifetime policy:** `getaddrinfo()` (the platform
resolver used by ordinary socket code) returns **no DNS TTL information**
— this design does not imply otherwise. The binding deadline is set by
exactly one of two documented sources:

1. **TTL-aware resolver (preferred):** resolve via a DNS-protocol client
   that follows the **complete DNS resolution chain** (CNAME chain plus
   final A/AAAA records) and reads **each** applicable record TTL from
   the DNS response. When the accepted resolution set contains records
   with **different TTLs** — including a CNAME TTL shorter than the
   final address records' TTLs — the binding deadline is the **earliest
   applicable expiry across the complete chain** for every record in
   the accepted set, subject to the configured hard cap: deadline =
   `min(earliest applicable record/CNAME expiry, now + hard cap)`.
   **No record may outlive its own TTL:** because the binding deadline
   equals the earliest applicable expiry, the whole set expires
   together — an expired record (or expired CNAME) can never remain
   eligible for dialing merely because another record in the same set
   has a longer TTL (any applicable expiry ends the entire binding →
   re-resolve, §3 step 5). The exact numeric hard-cap value remains an
   S2 implementation decision (as with `PINNED_BINDING_MAX_AGE` below).
2. **Bounded re-resolution fallback (mandatory whenever individual DNS
   TTLs cannot be obtained):** a documented **fixed maximum binding age**
   constant (e.g. `PINNED_BINDING_MAX_AGE`, chosen at S2, conservative —
   seconds-to-minutes, never infinite); binding deadline = `now + max
   age`, regardless of any TTL. This provides a **bounded reuse period
   only** — it does **not** verify, and must never be claimed to verify,
   that each individual record is still within its (unknown) DNS TTL;
   the fallback **cannot** assert individual record TTL expiry. After
   the fallback deadline: re-resolve and revalidate (§3 step 5); an
   expired fallback binding is **never** reused.

In both cases the deadline is **absolute and enforced**: an expired
binding **cannot be reused** — the pooled connection is torn down and must
complete resolve → validate → bind again before any further dial; **no
code path may dial on an expired binding**. In TTL-aware mode, **no
individual record may be dialled after its own TTL (or CNAME) expiry** —
under the earliest-expiry rule the whole set expires simultaneously, so a
longer-TTL sibling can never keep an expired record eligible. In bounded
fallback mode the same no-reuse rule is enforced against the fallback
deadline, **without any claim of knowledge about individual (unknown)
record TTLs**. Reconnect always re-resolves regardless of remaining
age. Mutation extending a binding past its deadline → test fails (§8).

**Feasible httpx/httpcore approach:** a custom `httpx.BaseTransport`
(async equivalent where applicable) that wraps an `httpcore` pool whose
**network backend / connect path is replaced**: the injected backend
accepts the pre-resolved pinned IP (and optional local address) and
performs the socket connect to that numeric address, while httpcore's TLS
handshake keeps `server_hostname` = original hostname for SNI and
certificate verification. **If the pinned httpcore version exposes no
stable seam for injecting that backend at pool construction, a fully
custom transport/network-backend implementation (own connect path) is
required** — explicitly identified as the fallback. Either way this is a
custom component to be built and reviewed in S2, not a library setting.

**Not implemented / not verified:** this document does not claim the
mechanism above is present, working, or verified. Implementation, its
tests (§8) and independent verification are prerequisites for enabling
`openai-compat` (D5 gate, ADR-008).

### Environment proxies vs pinning (scoped policy, per review amendment)

[FACT] `httpx` clients honor environment proxy variables (`HTTP_PROXY`,
`HTTPS_PROXY`, `ALL_PROXY`) by default (`trust_env=True`). When such a
proxy is active, the TCP peer is the **proxy**, not the configured
destination — destination classification and IP pinning would then **not
describe the actual connection**, and no destination-pinning protection can
be claimed across an unverified proxy hop.

**Selected policy (scoped — not a global transport default):**

- **Custom endpoints requiring IP pinning (`openai-compat`):** the
  connection's client is created with **`trust_env=False`** — environment
  proxies are ignored and the client dials the **pinned address directly**,
  so **no unverified proxy can bypass the destination-pinning guarantee**.
  When a proxy variable is set, one `proxy_env_ignored` event is logged at
  client creation. This flag is set **per connection on pinned/custom
  endpoints only**.
- **Standard provider connections (built-in kinds):** environment proxies
  **remain honored** (`trust_env=True`, httpx default). Documented policy:
  traffic to fixed, host-validated provider hostnames may traverse the
  user's environment proxy; R5's local address classification still runs
  (it classifies the resolved *destination*, not the proxy hop), but **IP
  pinning and end-to-end destination guarantees are not in force through
  the proxy** — and no such claim is made for standard connections
  (pinning applies to custom endpoints; §3 above).
- **Trusted-proxy mode: deferred, not implemented.** Letting a configured
  proxy serve pinned connections would require destination validation and
  pinning enforced *through* the proxy, which this design cannot verify.
  Until a separate design is reviewed and approved, **no protection claims
  are made for any proxied path**.

**Residual risks / limitations:**

1. Custom endpoints behind mandatory egress proxies lose direct
   connectivity (`trust_env=False` cannot traverse the corporate proxy) —
   escape hatch: run a **local gateway** as an explicitly approved local
   endpoint (§6), not an environment proxy.
2. Any future proxy support for custom endpoints requires the
   trusted-proxy design above **plus independent review** before any
   pinning claim.
3. Corporate DNS manipulation and proxy infrastructure outside the user's
   control remain outside this boundary for standard connections.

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
2a. **Grace bound (explicit policy limit).** `shutdown(grace_s)` requires a
   finite value in `(0, 30.0]` seconds. The 30 s ceiling is an explicit
   shutdown policy limit (`MAX_SHUTDOWN_GRACE_S`). It is independent of
   `TransportLimits.concurrency_wait_s`, which governs checkout waits, not
   shutdown. Values outside the range, including NaN, are rejected.
2b. **Expiry.** When the grace period ends, `expire_grace()` moves the pool to
   `closed` and abandons outstanding checkouts. It does not await them. A late
   `checkin` is accepted without error and discards the client. After expiry
   no new checkout is possible.
2c. **S2 transport responsibility.** Before S2 can dispatch requests through
   the pool, the transport must: (a) treat every request still in flight at
   expiry as `outcome_unknown` and record it in the checkpoint; (b) never retry,
   replay, or fail over such a request automatically (see S0-07 §3 and
   ADR-009); (c) close or invalidate the underlying connection of each
   abandoned checkout so that late responses cannot reach caller state; (d)
   never surface a late response as a committed result.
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
2. Imported config targets a cloud metadata destination → denied by R5 under
   every flag setting, including `allow_private_network=True`. Imported config
   targets an intranet admin service → R5 blocks without local flag; R6 strips
   flags on import.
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
11. Environment proxy (`HTTP_PROXY`/`HTTPS_PROXY`) reroutes the peer of a
    pinned custom endpoint → impossible: pinned/custom clients use
    `trust_env=False` and dial the pinned address directly (§3); mutation
    flipping that client to `trust_env=True` → test fails. Standard
    connections may traverse env proxies by documented policy (no pinning
    claim there).

## 8. Test cases (spec)

**Unit:** URL validator matrix (userinfo, schemes, punycode, query
redaction); IP classification matrix (loopback, RFC1918, link-local,
metadata (always denied under both flag settings, incl. embedded forms), ULA, v4-mapped, `0.0.0.0`, `2130706433`, `0x7f000001`,
`0177.0.0.1`); flag matrix (each exception requires its own flag); import
strips flags; redirect → error with zero second-origin calls (MockTransport
call log); credential isolation property (two connections × 100 requests →
key_A only on origin_A); **pool tests** — lazy creation (0 clients before
first dispatch), bound enforcement (N+1 dispatches → ≤ `max_active_clients`,
idle evicted first), TTL eviction skips busy clients, shutdown idempotent
and drains in-flight, global/per-connection semaphores gate and release
fairly, checkout context-manager returns client on exception, post-shutdown
dispatch errors (no silent recreate).
- **proxy policy (scoped):** with `HTTP_PROXY`/`HTTPS_PROXY` set to a
  recording local proxy, a pinned/custom-endpoint client (a) logs
  `proxy_env_ignored`, (b) opens **zero** connections to the proxy and
  dials the pinned address directly — no unverified proxy can bypass
  pinning; a standard-provider client still honors env proxies (documented
  policy, no pinning claim); mutation flipping the custom client to
  `trust_env=True` → test fails.
- **R7 hostname visibility:** import of a custom-endpoint config lists the
  effective origin as `scheme://host:port` with the punycode-normalized
  hostname **and the explicit port** (shown even when the scheme default
  would omit it); `custom_endpoint_first_use(host)` is emitted **exactly
  once** per custom connection on first dispatch (not re-emitted on later
  dispatches); mutations — suppressing the event, dropping the port, or
  displaying the raw Unicode hostname → test fails.

**Integration:** stdlib loopback gateway denied without flag / works with
it; hostile redirect server (authorization byte-compared, absent on hop 2);
resolver monkeypatch (public name → `127.0.0.1`) blocked at R5 (rebinding
simulation — baseline mitigation only; the validation-to-dial TOCTOU
remains unresolved until pinning, §3); pinning suite (once shipped, per
the §3 mechanism): the HTTP request uses the **original authority**
(HTTP/1.1 `Host` — hostname + port exactly as originally supplied
(explicit default port preserved, omission preserved) — or the
`:authority` pseudo-header carrying the same original authority if a
transport profile enables HTTP/2); TLS SNI and certificate validation
use the original hostname only; the
**underlying socket connects to the numeric pinned IP** (§3 step 3 — no
second DNS resolution); destination proof is taken from the **client-side
connected socket** — its `getpeername()` must equal the pinned IP
(family + address) exactly. **Alternative
server-side assertion:** the **accepted socket's `getsockname()`** (the
server's *local* address — an accepted socket's `getpeername()` shows the
**client's** address and is never used as destination proof) must equal
the pinned IP, with the test topology documented (server bound to the
pinned address, e.g. loopback with two addresses such as `127.0.0.1` and
`127.0.0.2`, server bound to the pinned one). Either form reads the
**wire address, not an argument**: a mutation where the dial path
actually connects to address B while the pinned argument says A must
fail both forms of the check. TLS assertions: SNI = original hostname,
certificate chain validated against the original hostname, `verify=True`;
authority assertion: the request's authority — HTTP/1.1 `Host`, or
`:authority` when a transport profile enables HTTP/2 — equals the
original authority **verbatim** (hostname + port exactly as originally
supplied: explicit default port preserved, omission preserved) and
**never** the pinned IP (mutations: rewriting the authority to the
pinned IP → fail; explicitly supplied default port dropped → fail;
explicitly supplied non-default port dropped or changed → fail; port
introduced where the original authority omitted it → fail); mutations —
(i) resolver returns a
different address at dial time
(second DNS lookup injected) → test fails, (ii) removal of hostname
verification → test fails, (iii) binding-deadline expiry with a
reclassified address → fail closed, and a mutation **extending a binding
past its deadline** → test fails; **`trust_env=False` proxy tests (the
proxy-policy unit bullet above) prove proxy bypass only — necessary but
not sufficient, and never accepted as pinning evidence**; oversized
response aborts cleanly; concurrent burst of 16 requests across 6
connections → observed in-flight ≤ global limit, all completed or
`ConcurrencyBusyError`.

## 9. Sprint placement

URL validator, flag ladder, import stripping, destination policy, pool
interfaces: **S1**. `SafeHTTPTransport` enforcement (R1/R2/R5, timeouts,
size caps, client pool with §5 limits): **S2**. **IP pinning
(TLS-preserving, custom network backend/transport per the §3 mechanism) —
prerequisite for enabling `openai-compat` custom endpoints — lands in
S2 before any custom-endpoint enablement** (not a stretch item). First-use
acknowledgment + import interstitial UI: with provider settings UI (later
phase); events exist from S1/S2.
