# S0-09 — Phase 3 sprint plan with dependencies

**Status: Draft — awaiting approval.** · Phase 3 S0 · Specifies ADR-008
execution sequence. **No sprint below has started; S1 must not begin until
this S0 set is explicitly approved.**

## 1. Sprint overview

| Sprint | Scope | Depends on | Exit gates |
|---|---|---|---|
| **S0** | This documentation set + ADR-008 (`Accepted` for D1–D10; D6(b)/D7 amendment proposed, not approved) + review | — | Docs reviewed; **no code** |
| **S1** | Config schema (`ProvidersConfig`, S0-01) · adapter registry + quarantine · error taxonomy (`providers/errors.py`) · credential stores + redaction processor + pre-flight (S0-06) · URL validator + flag ladder + import stripping (S0-05) · capability records + pre-flight filter interface (S0-02) · `RequestCheckpoint` types (S0-07) · status vocabulary (S0-04) · durable billing-safety state mechanism decision (S0-04 §8: dispatch markers, outcome receipts, freeze records) | S0 approved | ruff · mypy native+win32 · compileall · focused + full pytest · Windows CredMan smoke |
| **S2** | `SafeHTTPTransport` (R1/R2/R5, timeouts, size caps, **client pool with bounded lifecycle/concurrency**, S0-05 §5) · **IP pinning (TLS-preserving) — prerequisite for custom-endpoint enablement (S0-05 §3)** · canonical types (S0-08) · `outcome_unknown` classification (S0-07) · OpenAI adapter profile + mock-transport harness · classifier skeleton | S1 | Gates + transport security unit matrix (S0-05 §8) + pinning TLS assertions |
| **S3** | Gemini native adapter · `list_models` discovery + cache (S0-02 §4) · capability index build | S2 | Gates + Gemini round-trip contract suite |
| **S4** | Groq + OpenRouter profiles (OpenRouter provider-side fallback disabled per request, A1-18; cost extraction) · selection modes + candidate pipeline (S0-03 §1–3) · quota header parsing (P6 inputs) | S2 (parallel with S3 after S2) | Gates + selection matrix tests |
| **S5** | Failover engine incl. **halt-on-`outcome_unknown`** (S0-03 §4) · `RequestCheckpoint` engine (staging/commit/discard, S0-07) · refutation machine (S0-02 §5) · preventive gates integration P1–P7 + egress assert + **request-level eligibility predicate** + detective D1/D2 (S0-04) · durable dispatch markers + outcome receipts + freeze persistence with immediate in-process exclusion (S0-04 §8 persistence ordering) · P5 verified zero-spend ceiling · circuits · TTL re-verification | S3 **and** S4 | Gates + mutation tests (P3/P4 independence, commit rules, uncertain-outcome halt) + full failover matrix |

Dependency graph:

```
S0 ─→ S1 ─→ S2 ─→ S3 ─┐
              │       ├─→ S5
              └─→ S4 ─┘
```

## 2. Cross-sprint invariants

1. **Gates every sprint:** `ruff check .` · `mypy src` ·
   `mypy --platform win32 src` · `python -W error::SyntaxWarning -m
   compileall -q src tests` · focused tests · full suite (record collected /
   passed / skipped counts) — matching the Phase 2 discipline **[FACT:
   PROJECT_STATUS.md gate history]**.
2. **One PR per sprint** on the session branch; merge only on explicit
   user instruction; Windows evidence recorded per merge (never claimed
   unless executed).
3. **No live network in tests** — MockTransport / recorded fixtures only
   (S0-10).
4. **Mutation tests** for load-bearing gates: free-only P3/P4, capability
   hard filter, checkpoint commit rules (S0-10 §3).
5. **Dependencies:** runtime dependency `httpx>=0.27,<1` is owner-approved and implemented
   (added in M1, `a4e634a`). No ADR-003 httpx addendum is recorded in the repository. No
   provider SDKs, no LiteLLM, no
   asyncio, no `verify=False`, no Ollama (ADR-008 non-goals).
6. **Stale-doc correction at S1 start** (not S0): `providers/__init__.py`
   docstring ("Ollama, Nemotron-compatible") and the `PROJECT_STATUS.md`
   Phase 3 row are updated *with* the S1 work, per standing status-doc
   practice. Status: see §6.

## 3. Deliverable checklist per sprint (acceptance pointers)

- **S1:** config loads with/without `providers` section; unknown kind
  quarantined; refs resolve via in-memory store; redaction canary green;
  privilege flags stripped on import; URL/destination validators green.
- **S2:** transport rule matrix green (redirect, isolation, IP
  classification, pool bounds); OpenAI profile contract fixtures green;
  `outcome_unknown` semantics proven.
- **S3:** Gemini contract fixtures + schema round-trip green; discovery
  cache TTL behavior green.
- **S4:** selection matrix green; OpenRouter fallback-disabled assertion
  green; quota parsing green.
- **S5:** failover matrix green; mutation tests green; continuity
  properties green; preventive-vs-detective separation asserted; Windows
  full-suite evidence recorded.

## 4. Explicit non-goals (Phase 3)

Ollama/local models · tool execution · permission/audit UI · SQLite
persistence · asyncio · `verify=False` · entry-point plugin loading ·
prefix-resume of partial streams · **any desktop task execution** · tray/
hotkey/settings-persistence UI beyond provider configuration · changes to
`positioning.py`/`orb_positioning.py` (unchanged standing restriction).

## 5. Open items for S0 approval

1. Proposed numeric defaults: client pool (`max_active_clients=8`,
   `idle_client_ttl_s=300`), concurrency (global 4 / per-connection 2),
   refutation TTL 7 days, pricing-claim TTL (proposed 24 h), backoff base
   0.5 s — all tunable, recorded for review.
2. IP-pinning timing — **decided**: prerequisite for enabling
   `openai-compat` custom endpoints, scheduled in S2 before any enablement
   (S0-05 §3). TLS requirements (SNI + certificate/hostname verification
   against the original hostname; never `verify=False`) are part of that
   scope.
3. Export/import command and rotation UX in S1 vs later phase (S0-06 §10
   recommendation: minimal in S1).

## Amendment A1 sequencing (owner-reviewed 2026-12-30)

- Provider scope is OpenAI, Gemini, Groq and OpenRouter. Anthropic is excluded from Phase 3 (A1-01).
- Config, primary selection, priority order and the failover setting may be implemented before S4 (A1-09). Their migration is in A1 §7.
- The failover engine stays in **S5** (A1-09).
- Gemini is S3, Groq and OpenRouter are S4. A provider is **supported** only after its adapter contract tests pass and an owner-run live check on Windows.
- Implementation steps S1.1 and S1.2 are described in [IMPLEMENTATION-PLAN-A1](IMPLEMENTATION-PLAN-A1.md). They need the owner's approval before any code is written.

## 6. S1-start correction log

Records corrections made after S1 work. Windows results are owner-reported, not executed by Arena.

| # | Item | Status | Where |
|---|---|---|---|
| 1 | `providers/__init__.py` docstring named Ollama and Nemotron | Completed before this round: already cloud-first on `main` (`fd2b38c`) | `src/pc_agent/providers/__init__.py` |
| 2 | `openai_adapter.py` docstring listed Ollama and Nemotron as future adapters | Completed: docstring only | `src/pc_agent/providers/openai_adapter.py` |
| 3 | `PROJECT_STATUS.md` Phase 3 row: stale B2 wording, httpx 'not approved', 'not Windows-verified' | Completed; owner-reported Windows results at `1f7d80e` recorded | `PROJECT_STATUS.md` |
| 4 | ADR-008 repository facts (placeholder docstring, no HTTP library) | Completed: marked as S0 evidence with current state | `docs/adr/ADR-008-cloud-first-multi-provider-llm-architecture.md` |
| 5 | httpx dependency wording in §2 item 5 | Completed: owner-approved and implemented; no ADR-003 httpx addendum recorded | this file |
| 6 | Amendment A1 header, §8 and §10 C2 | Completed | `docs/phase3/AMENDMENT-A1-multi-provider-failover.md` |
| 7 | Usage monitor §11 'are now decided' | Completed: wording only; proposals remain pending | `docs/phase3/USAGE-QUOTA-MONITOR.md` |
| 8 | ADR-008 D6(b) clarification on automatic selection | Completed: note only; D6(b) text unchanged | ADR-008 |
| 9 | Whether D6(b) may change an active selection automatically | Outstanding: owner decision | A1-21; ADR-008 proposal |
| 10 | Duplicate `credential_ref` values load; no load-time rejection or repair | Outstanding: not approved | `src/pc_agent/providers/config.py` |
| 11 | Review findings F-3 to F-7 | Outstanding: not fixed | settings and config code |
| 12 | S2 strict xfail `test_server_error_policy_halts_without_retry_or_failover` | Outstanding: documented | `tests/unit/test_retry_policy_revision2.py` |
| 13 | `importer.py` does not run the migration hook (A1 §7.3) | Outstanding | `src/pc_agent/providers/importer.py` |
| 14 | ADR-008 D4 says all four adapters ship in Phase 3; only OpenAI is implemented | Outstanding: status noted in ADR-008; D4 text unchanged; owner to decide | ADR-008 D4 |
| 15 | Windows verification of S1.1 at `1f7d80e` | Owner-reported (user-reported), not executed by Arena. Credential Manager failure scenarios not manually exercised: pending | `PROJECT_STATUS.md` |
