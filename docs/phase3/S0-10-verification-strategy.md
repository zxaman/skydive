# S0-10 — Verification strategy and acceptance criteria

**Status: Approved (decision B2, 2026-12-29).** See [Amendment A1](AMENDMENT-A1-multi-provider-failover.md) for proposed changes that are not yet approved. · Phase 3 S0 · Supports ADR-008
verification obligations. **[FACT]** = current repository practice ·
**[REC]** = Phase 3 additions.

## 1. Quality gates (every sprint, unchanged discipline) [FACT→REC]

| Gate | Command (current convention) | Criterion |
|---|---|---|
| Lint | `ruff check .` | All checks passed (select `E,F,I,UP,B,SIM,RUF`, line 100) |
| Types (native) | `mypy src` | No issues (`disallow_untyped_defs`) |
| Types (Windows) | `mypy --platform win32 src` | No issues (ctypes/CredMan code paths) |
| Syntax | `python -W error::SyntaxWarning -m compileall -q src tests` | Clean |
| Focused tests | `pytest <touched paths>` | All pass |
| Full suite | `pytest` | Record collected/passed/skipped; no new failures vs baseline (Linux baseline at `00de095`: 209 collected, 207 passed / 2 skipped) |

Windows evidence: per-merge table (interpreter, install, focused, full,
smoke) recorded in `PROJECT_STATUS.md` **at S1+ with the work**, never
claimed unless actually executed **[FACT: standing practice]**. CI
workflows: none exist today **[FACT: 0 CI workflows]** — S0 does not add
any; CI remains a separate, explicitly approved initiative.

## 2. Test architecture

- **Layout:** `tests/unit/` (fast, isolated, in-memory stores) +
  `tests/integration/` (subprocess/real-loop where applicable) — existing
  convention **[FACT: `tests/conftest.py` autouse isolation fixtures:
  `isolated_config_env`, `orb_test_isolation`, `QT_QPA_PLATFORM=offscreen`]**.
  New provider tests extend these fixtures (env isolation already clears
  all `PC_AGENT_*`).
- **No live network, ever, in the suite.** All HTTP via injected
  `MockTransport`-style transports; recorded fixtures per profile.
- **Fixtures:** one contract-fixture set per provider profile (success,
  stream, interrupted stream, tool-call streams, every error-class row,
  missing-cost) — living next to the adapter tests.
- **Loopback servers only** where a real socket is required (stdlib
  `http.server` in-thread; no new dependencies) — e.g. gateway approval and
  redirect-hostility tests (S0-05 §8).

## 3. Mutation tests (load-bearing gates must prove independence) [REC]

Precedent: the S4.5.3 signal fix was mutation-verified **[FACT]**. Phase 3
requires the same for:

| Guard | Mutation | Required result |
|---|---|---|
| Free-only P3 (list exclusion) | Disable the pre-scoring billing filter | Failover-to-paid test **fails** |
| Free-only P4 (eggress assert) | Disable P3 only | Egress assert still blocks pre-send; test **passes** (proves layered independence) |
| Capability hard filter (S0-02 §6) | Remove required-capability filter | Wrong-modality selection test **fails** |
| Checkpoint I2 (staging isolation) | Expose staged deltas to callers | Spy-caller test **fails** |
| Checkpoint I4 (single commit) | Commit on first chunk | Property test **fails** |
| Redaction placement | Move redaction after `format_exc_info` | Canary test **fails** |
| Refutation gate condition 3 | Allow refuting non-exercised capabilities | Gate-negative test **fails** |
| `outcome_unknown` halt | Re-enable retry *or* cross-provider advance on uncertain outcomes | Uncertain-outcome suite (§4.5) **fails** |

## 4. Security test suites

1. **Transport matrix (S0-05 §8):** URL validation, flag ladder, IP
   classification (incl. non-canonical encodings; cloud metadata destinations
   always denied under both flag settings, S0-05 R5), redirect denial with
   zero second-origin calls, credential-isolation property (2 connections ×
   100 requests), rebinding simulation via resolver monkeypatch — baseline
   mitigation only; the validation-to-dial TOCTOU remains **unresolved**
   until pinning ships (S0-05 §3) — size cap, pool bounds (lazy create ≤
   cap, TTL eviction, busy-skip, shutdown drain/idempotency, semaphore
   gating), privilege-flag stripping on import; R7 visibility —
   effective-origin listing with punycode hostname and explicit port,
   and `custom_endpoint_first_use` emitted exactly once per custom
   connection (S0-05 §8).
2. **Redaction canary (S0-06 §5):** plant `sk-canary-123` in config,
   transport and a forced exception → assert absent from log file, console,
   and pytest capture. **Prompt-content hygiene:** after a request carrying
   a sentinel prompt body, scan telemetry events, the attempt ledger and
   the dispatch audit records (S0-03 §4, S0-04 D3, S0-07 §2) → sentinel
   present in none; mutation logging prompt content → test fails.
3. **Export safety:** generated export scanned for secret material
   (structural assertion); import produces `credential_missing` for dangling
   refs.
4. **Billing:** consent matrix (3 rungs × 4 tiers); zero-HTTP assertions
   for failed preventive gates; detective tripwire labeled as such in test
   names (never conflated with prevention); D2 freeze acceptance —
   `402`/`insufficient_balance` → `paid_detected` + event + connection
   exclusion with zero further dispatches **to that connection** (other
   eligible connections keep operating) and a negative mutation removing
   the freeze; `paid_detected` persisted across restart and restored
   before selection participation, no-auto-clear, fail-closed recovery
   (ack + fresh conclusive §4 verification; ack alone insufficient), and
   re-freeze on a new D1/D2 event (full wording: S0-04 §8).
   - **dispatch-marker persistence matrix (F22/22A):** a failed marker
     write before dispatch → zero HTTP and the connection blocked for all
     new dispatches in the current process; a failed freeze write → the
     connection blocked for all new dispatches in the current process
     with its marker outstanding ⇒ restart quarantine; an unreadable or
     unverifiable persisted state at startup → every affected connection
     blocked, never silently unblocked.
   - **current-process exclusion (F22B):** with an outstanding dispatch
     marker (failed freeze write, resumed `outcome_unknown` receipt, or
     simulated crash), the affected connection is excluded from selection
     and dispatch for the remainder of the current process — an attempted
     dispatch fails closed with zero HTTP — while other independently
     eligible connections continue to serve unrelated requests; mutation
     removing the in-process block → test fails.
   - **restart quarantine and recovery (F22/22A + F22B):** crash/restart
     simulation with an unresolved marker → connection quarantined
     (excluded, quarantine event, no prompt content), other independently
     eligible connections continue; inconclusive recovery evidence →
     quarantine persists; **no billing event found + fresh §4
     verification + user acknowledgement, without conclusive outcome
     evidence or the documented residual-risk procedure → quarantine
     persists** (mutation lifting on empty billing evidence → test
     fails); conclusive proof of non-delivery or completed outcome, no
     billing event, plus fresh §4 verification → lift (after
     non-delivery a new dispatch may proceed with fresh eligibility
     checks; after a completed outcome the executed logical request is
     not re-dispatched), **or** the documented recovery procedure of
     S0-04 §8 clearing rule (b) — which explicitly establishes safe
     continuation, explicitly authorizes the continuation, and
     acknowledges the residual risk — → lift, continuation only as far
     as that procedure authorizes; a confirmed billing event → durable freeze →
     `paid_detected` flow; the marker is cleared only after confirmed
     outcome resolution or that documented procedure; an
     `outcome_unknown` receipt is recorded with the marker **still
     outstanding**, and re-eligibility follows only after the documented
     safe-recovery criteria are satisfied.
   - **negative tests (F22B):** an `outcome_unknown` receipt alone
     cannot (i) clear the marker, (ii) allow selection in the current
     process or after restart (zero dispatches), or (iii) permit retry —
     each with a mutation proving the test fails; inconclusive
     verification → quarantine persists (mutation clearing the marker
     from the receipt alone → test fails); no billing event found + fresh
     §4 verification + user acknowledgement without conclusive outcome
     evidence or the documented residual-risk procedure → quarantine
     persists (mutation treating empty billing evidence as proof of
     non-delivery → test fails); a recovery procedure that is
     undocumented, independently unreviewed, explicitly unapproved, or
     not covered by acceptance tests cannot clear a marker — until all
     these conditions of clearing rule (b) are met, only clearing rule
     (a) may resolve an outstanding dispatch marker (S0-04 §8 clearing
     rule (b) gate); mutation clearing via such a procedure, or via
     operator acknowledgement alone → test fails; a mutation clearing a
     marker before the confirming basis of the applicable clearing path
     is durable (outcome under (a), procedure record under (b)) →
     restart test fails; a mutation permitting automatic retry, replay,
     or failover when an `outcome_unknown` receipt exists → halt test
     fails; a request with an `outcome_unknown` receipt cannot enter the
     S0-07 §6 retry-tolerant path — a subsequent retryable failure or
     error does not change that restriction, and no retry, replay,
     same-provider dispatch, or cross-provider failover occurs while the
     request remains halted or its applicable connection marker remains
     outstanding (mutation allowing the §6 retry path to process that
     uncertain request → test fails); an idempotency claim without
     verified provider support cannot clear a marker or authorize
     re-dispatch (mutation → test fails); verified idempotency while
     the applicable outstanding marker blocks the connection → zero
     dispatch to it (mutation removing the marker check → test fails);
     a completed outcome following an `outcome_unknown` receipt never
     authorizes re-execution of the same logical request (mutation
     re-dispatching after confirmed completion → test fails); each of an
     `outcome_unknown` receipt, absence of a billing event, fresh
     billing-eligibility verification, or user acknowledgement alone
     also never authorizes re-dispatch (mutations → tests fail); a D2
     mutation claiming a confirmed charge without D1-style evidence →
     test fails.
5. **Uncertain-outcome suite (review findings 1, 4, 8):**
   - **`outcome_unknown` prevents both same-provider retry AND
     cross-provider failover** — inject an after-send timeout; assert zero
     subsequent dispatches to *any* candidate (same provider and other
     providers), the logical request halted, and the attempt ledger records
     the uncertain attempt; contrast cases: proven non-delivery → new
     dispatch permitted with a fresh free-only eligibility check;
     clearing rule (b) with all four gates satisfied and the documented
     procedure explicitly authorizing continuation → re-dispatch
     permitted only as far as authorized (S0-04 §8); a completed
     outcome → marker resolvable but no second execution of the same
     logical request (assert exactly one execution); mutations:
     re-enabling advance/retry-on-uncertain, dispatching while the
     applicable outstanding marker blocks the connection (including via
     a verified idempotency path), or re-executing after a completed
     outcome → test fails;
   - free-quota exhaustion with potential paid-credit fallback → blocked or
     advanced *within* free-only with **zero credit consumption**;
   - caller-requested retry with stale/attestation-only pricing → still
     blocked (consent never silently overrides `free_only`);
   - ceiling qualification: positive spend ceiling → not eligible;
     machine-verified zero-spend ceiling with pre-usage enforcement → may
     qualify; user-attested cap alone → blocked;
   - IP pinning without weakening TLS: dial pinned IP with `verify=True`,
     SNI = original hostname, certificate validated against the original
     hostname; mutation removing hostname verification → fail.
6. **IP pinning acceptance (S0-05 §3 and §8) — extends, does not
   replace, the pinning assertions in item 5:**
   - **numeric pinned-IP socket connection:** the underlying socket
     connects to the pinned IP using the original effective destination
     port, while the HTTP request uses the original authority (HTTP/1.1
     `Host`, or `:authority` if a transport profile enables HTTP/2 —
     hostname + port exactly as originally supplied: explicit default
     port preserved, omission preserved, never rewritten to the pinned
     IP; TLS SNI/certificate validation use the original hostname
     only); mutations — rewriting `Host`/`:authority` (or SNI) to the
     pinned IP → fail; explicitly supplied default port dropped → fail;
     explicitly supplied non-default port dropped or changed → fail;
     port introduced where the original authority omitted it → test
     fails;
   - **client-side socket-peer verification:** connected-socket
     `getpeername()` equals the pinned IP (family + address) — wire
     proof, not a passed argument (server-side alternative:
     accepted-socket `getsockname()` with documented topology;
     accepted-socket `getpeername()` never counts as destination proof);
   - **original-hostname TLS:** certificate chain validated against the
     original hostname with `verify=True`; mutation removing hostname
     verification → fail (asserted here as well as in item 5);
   - **no second uncontrolled DNS resolution** between validation and
     dial — mutation injecting a resolver call at dial time → test fails;
   - **mixed-resolution-set rejection (all-or-nothing, S0-05 R5/§3):**
     with **`allow_private_network=False`** (the default flag state),
     the resolver returns a permitted public address and a prohibited
     private/loopback address in the **same** resolution set → the
     entire set is rejected; **zero socket connections and zero HTTP
     requests**; mutation filtering out the private address and
     continuing with the public address → test fails;
   - **cloud metadata resolution (S0-05 R5):** the resolver returns a listed
     metadata address (IPv4, embedded IPv6 form, or `fd00:ec2::254`) with
     **`allow_private_network=True`** → the entire resolution set is rejected;
     a listed metadata hostname is refused **before any resolver call**; zero
     socket connections and zero HTTP requests; mutation removing the metadata
     check → test fails;
   - **empty resolution set:** the resolver returns **zero addresses** →
     fail closed: binding discarded, error surfaced, **zero socket
     connections and zero HTTP requests**; mutation accepting an empty
     set as a valid binding → test fails;
   - **binding-deadline expiry:** expired binding fails closed (no dial,
     binding discarded); mutation **extending a binding past its
     deadline** → test fails;
   - **TTL-aware binding deadline (earliest-expiry across the complete
     chain, S0-05 resolver policy):** (a) supply a resolution set with
     multiple A/AAAA records with different TTLs → binding deadline =
     earliest applicable record expiry, subject to the hard cap (numeric
     value deferred to S2), and the entire set expires at that deadline;
     (b) supply a CNAME chain whose applicable CNAME TTL is **shorter**
     than the final address records' TTLs → binding deadline = the CNAME
     expiry (earliest across the complete chain), not the address TTL;
     (c) mutations — using a later expiry (longest A/AAAA TTL, or
     ignoring the shorter CNAME TTL) → test fails; (d) verify no expired
     record can be dialled (a longer-TTL sibling never keeps it
     eligible);
   - **bounded fallback deadline (no individual-TTL claim):** with
     individual DNS TTLs unobtainable → binding deadline =
     `now + PINNED_BINDING_MAX_AGE` (a bounded reuse period only — the
     implementation must not claim knowledge of individual record TTLs);
     mutations — reuse extending beyond the maximum age, or proceeding
     past the maximum age without re-resolve + revalidate → test fails;
     an expired fallback binding is never reused;
   - **proxy bypass vs pinning proof:** `trust_env=False` proxy tests
     prove proxy bypass only — necessary but not sufficient, and never
     accepted as pinning evidence.
7. **Billing status vocabulary acceptance (S0-04 §6 boundary, §8):**
   - **`model_free_only` vs `billing_unverified` with incomplete account
     checks:** model free + reportable + checks not established + no risk
     evidence → `model_free_only`; add usable credits or unknown billing
     configuration → `billing_unverified`; add unknown/stale pricing →
     `billing_unverified` regardless of `cost_visibility`;
   - **`free_unreportable` precedence:** `cost_visibility=none` with no
     pricing/account blocker → `free_unreportable`; add any pricing or
     account blocker → primary flips to `billing_unverified` while
     `free_unreportable` stays in the retained blocker set;
   - **multi-blocker retention:** inject ≥2 simultaneous failures (e.g.
     cv=none + stale pricing + account risk) → assert primary status per
     precedence **and** that events/UI expose **every** injected reason
     (mutation dropping one reason → test fails);
   - **zero-spend-ceiling matrix:** machine-verified enforceable zero
     ceiling + complete account safety + fresh pricing → may qualify;
     positive/unenforceable limit → blocked; user-attested cap alone →
     blocked; valid ceiling with a coexisting pricing/account blocker →
     still blocked;
   - **transitions into `free_verified`:** `free_unreportable →
     free_verified` requires **all** of: (1) fresh and known model
     pricing; (2) complete, current account-level safety checks; (3) no
     paid-credit consumption risk; (4) no account-level uncertainty; (5)
     a machine-verified, enforceable zero-spend ceiling with pre-usage
     enforcement; (6) no other §4 blocking condition — assert each
     condition is checked before the transition; `model_free_only →
     free_verified` requires account-check completion under the same
     rule (pricing already fresh); **negative mutations:** unknown/stale
     pricing presented alongside a **valid** zero-spend ceiling →
     transition prevented (stays blocked); any account-level blocker
     alongside a **valid** ceiling → transition prevented (stays
     blocked); mutation promoting the transition before any single
     condition is met → blocked (test fails).

## 5. Acceptance criteria (Phase 3 = end of S5)

**Functional**

1. Four built-in adapters (OpenAI, Gemini, Groq, OpenRouter) + generic
   `openai-compat` pass their contract suites; a fifth kind registers
   without touching selection/failover code (extensibility proof test).
2. Priority and automatic selection both honor hard gates; deterministic
   given fixed inputs.
3. Failover preserves committed context byte-identically across attempts;
   every taxonomy row routes to its specified recovery; only
   unsupported-capability ever refutes (matrix proof).
4. `RequestCheckpoint` invariants I1–I4 hold under fault injection.
5. Capability discovery, pre-flight filtering and refutation TTL/re-probe
   behave per S0-02.

**Security**

6. Under `free_only`, no test in the suite observes a paid/unknown/credit
   candidate dispatched (property + mutation evidence for P3/P4).
   Additionally, under `outcome_unknown` **no re-dispatch of the halted
   logical request occurs to any provider** (same- or cross-provider)
   while it remains halted and unresolved (halt: S0-03 §4 / S0-07 §3).
   Permitted re-dispatch exists only on these bases: (i) proven
   non-delivery under S0-04 §8 clearing rule (a) — a new dispatch may
   then proceed, subject to the applicable safety and eligibility
   checks (fresh free-only evaluation, hard gates); (ii) clearing rule
   (b) with **all four required gates** satisfied (separately
   documented, independently reviewed, explicitly approved, and covered
   by acceptance tests) and the documented procedure explicitly
   authorizing the continuation — only as far as it authorizes. A
   completed outcome confirmed by provider-side evidence resolves the
   uncertainty and **never** authorizes executing the same logical
   request again. Verified provider idempotency makes replay
   technically safe but does not clear a marker and does not authorize
   dispatch while the applicable outstanding marker blocks that
   connection (S0-04 §8 defines no idempotency bypass mechanism). An
   `outcome_unknown` receipt, the absence of a billing event, fresh
   billing-eligibility (§4) verification, user acknowledgement, or an
   idempotency claim without verified provider support **never** alone
   permits re-dispatch or clears a marker. Unrelated requests to other
   independently eligible connections are unaffected (S0-04 §8
   outstanding-marker rule).
7. Transport matrix green; redaction canary green; export safety green;
   credential-missing pre-flight produces zero HTTP.
8. Pool invariants: active clients ≤ bound; in-flight ≤ global and
   per-connection limits under burst; deterministic shutdown with no raises.

**Process / documentation**

9. All S0 documents approved explicitly; ADR-008 moved to `Accepted` only
   by that approval (this set does **not** mark it approved).
10. Full gate table (§1) green on the S5 merge candidate; Windows full-suite
    evidence recorded (expected 209-collected baseline + new provider tests;
    counts recalculated at S5 and stated explicitly).
11. `PROJECT_STATUS.md` / `README.md` updated with the S1–S5 work as it
    lands (never rewritten retroactively) **[FACT: standing rule]**.

## 6. Out of scope for verification (Phase 3)

Live paid-API end-to-end tests (manual, user-run, on the user's keys —
never in CI/suite) · Windows desktop smoke of future tray/hotkey features ·
Phase 4 tool-execution replay drills · performance benchmarking beyond
timeout/concurrency bounds already specified.

## 7. Sprint placement

This strategy: **S0** (approved with the set). Execution: **S1–S5** per
[S0-09](S0-09-sprint-plan.md). Mutation suite lands with each guarded
component (S1 gates for P1/P2/redaction; S2 transport matrix; S5 full
billing/continuity mutations).
