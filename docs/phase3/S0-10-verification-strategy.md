# S0-10 — Verification strategy and acceptance criteria

**Status: Draft — awaiting approval.** · Phase 3 S0 · Supports ADR-008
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
   classification (incl. non-canonical encodings), redirect denial with
   zero second-origin calls, credential-isolation property (2 connections ×
   100 requests), rebinding simulation via resolver monkeypatch — baseline
   mitigation only; the validation-to-dial TOCTOU remains **unresolved**
   until pinning ships (S0-05 §3) — size cap, pool bounds (lazy create ≤
   cap, TTL eviction, busy-skip, shutdown drain/idempotency, semaphore
   gating), privilege-flag stripping on import.
2. **Redaction canary (S0-06 §5):** plant `sk-canary-123` in config,
   transport and a forced exception → assert absent from log file, console,
   and pytest capture.
3. **Export safety:** generated export scanned for secret material
   (structural assertion); import produces `credential_missing` for dangling
   refs.
4. **Billing:** consent matrix (3 rungs × 4 tiers); zero-HTTP assertions
   for failed preventive gates; detective tripwire labeled as such in test
   names (never conflated with prevention).
5. **Uncertain-outcome suite (review findings 1, 4, 8):**
   - **`outcome_unknown` prevents both same-provider retry AND
     cross-provider failover** — inject an after-send timeout; assert zero
     subsequent dispatches to *any* candidate (same provider and other
     providers), the logical request halted, and the attempt ledger records
     the uncertain attempt; contrast case: proven non-delivery → retry
     permitted with a fresh free-only eligibility check; mutation
     re-enabling advance/retry-on-uncertain → test fails;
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
   Additionally, under `outcome_unknown` **no dispatch occurs to any
   provider** (same- or cross-provider) until non-delivery is proven or a
   verified idempotency mechanism applies (S0-03/S0-07).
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
