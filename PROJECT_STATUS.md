# PC Agent — Project Status

**Updated:** 2026-12-19 · **Stage:** Phase 2 — 🚧 **in progress** (Sprint 2.1 tasks **S0 ✅ merged, S1 complete — awaiting review, S2 complete — awaiting review**) · Phase 1 ✅ completed (Windows verified)

## Milestones and phases

| # | Milestone | Phase | Scope | Status |
|---|---|---|---|---|
| 1 | Foundation | **Phase 1 — Core foundation** | Python architecture, project structure, dependencies, configuration, logging, testing | ✅ **Completed — verified on Windows** |
| 1 | Foundation | Phase 2 — Floating AI orb | PySide6 orb, transparency, always-on-top, tray, startup, hotkeys, pause/resume/stop | 🟡 **In progress — Sprint 2.1 (S0 + S1 + S2 done)** |
| 2 | AI intelligence | Phase 3 — LLM integration | Ollama, Nemotron/cloud adapters, model selection, multilingual understanding, tool calling | ⬜ Not started |
| 2 | AI intelligence | Phase 4 — Agent brain | Intent recognition, planning, tool registry, context, orchestration, hybrid autonomy | ⬜ Not started |
| 3 | Computer control | Phase 5 — Mouse & keyboard engine | Input control, natural speed, window management, Windows UIA | ⬜ Not started |
| 3 | Computer control | Phase 6 — Visual intelligence | Screenshots, visual understanding, app detection, Paint, verification | ⬜ Not started |
| 4 | Productivity & voice | Phase 7 — Browser & app automation | Playwright, search, forms, Explorer, Office, VS Code/terminal | ⬜ Not started |
| 4 | Productivity & voice | Phase 8 — Voice intelligence | Faster-Whisper, Silero VAD, TTS, wake word, interruption | ⬜ Not started |
| 5 | Autonomy & release | Phase 9 — Autonomous execution | Multi-step workflows, observation, retries, cancellation, persistence | ⬜ Not started |
| 5 | Autonomy & release | Phase 10 — Security & release | Permissions, performance, packaging, installer, E2E, docs | ⬜ Not started |

## Phase 1 — Sprint 1 acceptance criteria

| # | Criterion | Status |
|---|---|---|
| 1 | Python project architecture & structure established (`src/pc_agent` + future-phase packages) | ✅ |
| 2 | Dependency management via `pyproject.toml` (pinned ranges, dev extras) | ✅ |
| 3 | Configuration management (defaults < file < env, validation, atomic save) | ✅ |
| 4 | Structured logging (JSON-lines, rotation, idempotent setup) | ✅ |
| 5 | Centralized error handling (error hierarchy + main/thread excepthooks) | ✅ |
| 6 | Testing infrastructure (pytest — 38 tests at Phase 1 close, all passing) | ✅ |
| 7 | `.gitignore` appropriate for Python + tooling | ✅ |
| 8 | `README.md` prepared (setup, config, logging, layout, roadmap) | ✅ |
| 9 | `PROJECT_STATUS.md` created | ✅ |
| 10 | Initial architectural decisions documented (ADR-001…003) | ✅ |
| 11 | Quality gates green: `ruff`, `mypy`, `pytest` | ✅ |

### Quality results at Phase 1 close

- `ruff check .` → all checks passed
- `mypy src` → no issues (14 source files, `disallow_untyped_defs`)
- `pytest` → **38 passed** (33 Sprint 1 tests + 5 Windows-hardening regression tests), **95% coverage**
- CLI smoke (Linux dev sandbox): `pc-agent --version`, `pc-agent`, `python -m pc_agent` → exit 0

### Windows verification evidence (passed)

Verified on the developer's Windows machine on 2026-12-19:

| Check | Result |
|---|---|
| Python interpreter | **3.13.11** (requirement: 3.11+) |
| `setup.bat` installation | Success — `.venv` created, runtime dependencies installed, `pc-agent 0.1.0 - import OK` |
| `.venv\Scripts\pc-agent --version` | `pc-agent 0.1.0` — **exit code 0** |
| `.venv\Scripts\pc-agent` (readiness) | Success — **exit code 0** |
| `verify_windows.bat` | **VERIFICATION PASS — all checks succeeded** |

This closes the last open Phase 1 acceptance item (literal Windows CLI
execution). Phase 1 is therefore marked **completed**.

## Restrictions observed (Sprint 1)

- ❌ No AI agent, no Ollama/cloud integration, no API keys
- ❌ No mouse/keyboard automation
- ❌ No floating orb (Phase 2)
- ❌ No unnecessary dependencies (base runtime deps: pydantic, pydantic-settings, structlog only)
- ❌ No direct changes to `main`

## Remaining tasks / blockers

| Item | Notes |
|---|---|
| S2 review | Material deviation from plan Revision 4 (probe-first election, see ADR-006) awaiting user review before S3+ |
| CI pipeline (GitHub Actions) | Not in Phase 1 scope list; recommended for Phase 2 start |
| Windows-native items for Phase 2 | Tray, global hotkeys and DPI behaviour still need verification on Windows during Phase 2 |
| Code signing / installer | Deferred to Phase 10 |

## Change log
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2 review round 7 (Windows mutex namespace — fail-closed Global-only)** complete: round 6's `_windows_mutex_acquire` fell back to a **session-local** mutex when `CreateMutexW(Global\...)` failed — but the endpoint `\\.\pipe\<name>` is machine-wide across sessions (Qt qlocalserver_win.cpp builds exactly that path; NPFS sits outside the Global/Local scheme) while a session-local mutex is per-session, so the fallback could let two sessions hold *different* locks while competing for the *same* endpoint (fail-open; Global creation can genuinely fail via default-DACL denial from a foreign creator, transient handle exhaustion, or the pre-logon edge). Verified: `SeCreateGlobalPrivilege` covers file mappings only — any interactive user can create a `Global\` mutex (Microsoft Kernel object namespaces); same user across sessions always resolves the same Global object (kernel: one object per name); different user may get `ERROR_ACCESS_DENIED` → now fails closed instead of diverging. Fix: **session-local fallback removed** — exactly one `CreateMutexW` on `Global\pc-agent-orb-lock-<digest>`, failure raises `endpoint_lock_unavailable:CreateMutex:<err>` *before* the lock yields so no bind happens (POSIX chain untouched); `_mutex_name` lost its `global_` parameter; kernel32 access moved behind the `_windows_mutex_api()` seam and the Windows branch split into `_endpoint_lock_windows()` so POSIX CI exercises the real contextmanager. New tests (3): Global-failure → fail closed with exactly one Global attempt and no session-local retry; lock failure → contextmanager never yields → bind body never runs → server never listens; success path → single Global attempt + INFINITE wait + release. **Mutation-verified** (re-inserting the fallback → both fail-closed tests fail; restored → pass). Linux gates: **105 passed, 2 skipped**, `ruff` clean, `mypy` clean. ADR-006 fact 13 + round-7 section; Windows-pending updated. **Not verified on Windows** — no PR, awaiting review.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2 review round 6 (Windows test-failure fix)** complete: the S2 suite failed repeatedly on a real Windows 11 run (Python 3.13.11, PySide6 6.12.1); root causes were separated into genuine defects vs POSIX-only tests wrongly applied to Windows, with **no assertions weakened**. Qt 6.12.1 source established the governing facts: Windows `listen()` is **not** name-exclusive (`PIPE_UNLIMITED_INSTANCES`, no `FILE_FLAG_FIRST_PIPE_INSTANCE`; Qt docs: two servers can listen on the same pipe), named pipes use **BUFSIZE 0** (writes complete only when read; `connectToServer` is synchronous with `WaitNamedPipe(5000)`), `QLocalServer::close()` **spares accepted connections** while Windows `removeServer()` is a no-op (a lingering accepted handle keeps the pipe name alive → next run's probe gets `ERROR_PIPE_BUSY`), and `GetNamedPipeServerProcessId` is the `SO_PEERCRED` analogue. Fixes: **W1** `endpoint_lock` on Windows = named mutex (`Global\pc-agent-orb-lock-<digest>`, env-independent, `WAIT_ABANDONED` acquired, fail-closed `endpoint_lock_unavailable:*`; POSIX chain untouched); **W2** teardown closes wiring connections before `server.close()`; **W3** step-(a) ownership proof runs on **all** platforms via `endpoint_peer_pid` (was skipped on Windows → failures 3/4); **W4** tolerant logging handlers (`logging.shutdown` flushes outside `emit` → `ValueError: I/O operation on closed file` on Windows teardown ordering); **W5** 5 s synchronous-probe bound documented; **W6** Windows-only one signal retry (fast-path connection to the pre-rebind listener is destroyed by the winner's step-(b) `close()`). Tests: POSIX-only suites marked with reasons pointing at Windows counterparts (lock trust chain ×7, Guard-R ×3, listen-failure, lock-path env); new Windows tests (non-in-use listen failure → fail closed, mutex exclusivity, no-files-created, `_mutex_name` env-independence cross-platform); in-use race test redesigned around a real winner process with forced-stale probe calls 1–2; secondary-signal test accepts+reads concurrently (spawn child first — PySide6 `waitForNewConnection` holds the GIL for the whole wait, measured); teardown assertions branch per platform. ADR-006 facts 8–12 + round-6 section; Windows-pending list updated. Linux gates: **102 passed, 2 skipped** (Windows-only), `ruff` clean, `mypy` clean. **Not yet verified on Windows** — no PR, awaiting the user's Windows run.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2 review round 5** complete (finding on `5888225`): `_lock_directory()` validated only the leaf via `os.stat()` (which follows symlinks) and never checked `.cache` or the home component; `getattr(os, "O_NOFOLLOW", 0)` silently substituted 0 for a missing security flag. Fix (sync design unchanged — flock, lock identity, under-lock re-probe, three critical sections, fail-closed, no nesting all preserved): complete directory trust chain validated on every acquisition — passwd home → `.cache` → `pc-agent`, each opened `O_DIRECTORY|O_NOFOLLOW` and `fstat`-checked (directory, our uid, not group/other-writable); all child steps and the lock-file open are `dir_fd`-relative (no path-component substitution races); missing `O_NOFOLLOW`/`O_DIRECTORY` → `missing_required_open_flags` (fail closed, no silent 0). Normal user setups (user-owned `0755` `~/.cache`) accepted unchanged; we never chmod shared directories. New tests: normal-setup e2e, `.cache` symlink, unsafe permissions (`0777`), foreign owner (passwordless-sudo-staged, else skip), writable home, missing-flag fail-closed ×2. Suite **100 passed**, `ruff` clean, `mypy` clean; lock race 10/10, mutation-verified (`competitor died during contention` → FAILED; restored → passed), concurrent-startup 3/3, loser regression, symlink/FIFO tests pass (Linux sandbox). No PR — awaiting re-review.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2 review round 4** complete (finding on `027a010`): the round-3 endpoint lock had two defects — its path was derived from `tempfile.gettempdir()` (follows `TMPDIR`/`TEMP`/`TMP`), so two processes using the same endpoint name but different temp envs resolved different lock files and never contended (Qt's own endpoint location also follows `TMPDIR`, confirmed via `fullServerName`); and `O_RDWR|O_CREAT` followed symlinks with 0644 and no ownership/regular-file validation. Fix (synchronization design unchanged): lock path is now `<passwd-home>/.cache/pc-agent/pc-agent-orb-lock-<sha256(name)[:16]>` — directory from the passwd DB, digest of the endpoint name string as passed — and open/validate is hardened: atomic `O_CREAT|O_EXCL` `0600` create, `O_NOFOLLOW` reopen + `fstat` (regular file, our uid, not group/other-writable), any violation raises → fail closed (never binds unlocked); non-world-writable parent excludes cross-user pre-creation/DoS; file never unlinked. Qt endpoint location/naming untouched; Windows stays documented no-op (lazy POSIX imports). New tests: `test_lock_path_is_independent_of_temp_env`, `test_endpoint_lock_refuses_symlink`, `test_endpoint_lock_refuses_non_regular_file`. Suite **93 passed**, `ruff` clean, `mypy` clean; lock race test 10/10, mutation-verified (neutralizing `_run_primary`'s lock → `competitor died during contention` → FAILED; restored → passed), concurrent-startup 3/3, loser regression pass (Linux sandbox). No PR — awaiting re-review.

- **2026-12-20** — Phase 2 **Sprint 2.1, task S2 review round 3** complete (finding on `d85df2e`): ownership verification and `server.close()` in `_run_primary` were not atomic — a competitor with stale probe evidence could bind between the `SO_PEERCRED` check and `close()`, and the blind unlink then deleted the competitor's endpoint (**reproduced deterministically pre-fix**: live claimant's endpoint file removed while the claimant ran). Fix: cross-process **`endpoint_lock`** — `flock(LOCK_EX)` on a hash-derived `<tmpdir>/pc-agent-orb-lock-<digest>` file, held across every bind/unbind critical section (`_run_primary` verify→close→re-listen→confirm; elect's new `_bind_and_claim` re-probe→listen→claim; teardown close+removeServer), with a fresh under-lock re-probe making bind decisions authoritative; probes stay lock-free (probe-first fast path preserved). Kernel-atomic, crash-safe release, never unlinked; no-op on Windows (pipe semantics + exclusive bind already safe — documented); macOS keeps fail-closed at peercred. New deterministic test `test_endpoint_lock_serializes_verify_close_window` (real flock contention, mutation-verified); 2 Guard-R tests updated for the under-lock re-probe call order. Suite **90 passed**, `ruff` clean, `mypy src` clean; lock test 10/10, loser/winner + concurrent-startup regressions pass (Linux sandbox). No PR — awaiting re-review.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2 review round 2** complete (findings on `6040e10`): (1) critical — election-loser after a successful `listen()` now exits via `single_instance.flush_and_exit()` (`logging.shutdown()` + `os._exit`) on both `lost` and `anomaly`, so no `close()`/destructor can blind-unlink the winner's endpoint; (2) critical — `_run_primary` step (a) now requires **positive** ownership proof (connect + `SO_PEERCRED` == our PID) before any `close()`/rebind, failing closed (`ownership_check_connect_failed` / `ownership_unverifiable`) without touching the server when unverifiable (incl. non-Linux POSIX by design; Windows pipe-safe), and step (c)'s anomaly fails closed likewise; (3) added real concurrent-startup race integration test (two processes from an absent endpoint → exactly one primary, loser exits 0-with-signal or 1-fail-closed, winner's endpoint stays usable, no second primary) + loser-vs-winner regression test (mutation-verified: fails on the old code). ADR-006 adaptation C/Windows-pending updated. Suite **89 passed** (85 → 89; all 53 Phase-1-origin tests untouched), `ruff` clean, `mypy src` clean. No PR — awaiting re-review.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S2** complete: application lifecycle + single-instance handling for `--orb` (plan Revision 4 + 4 spike findings). Delivered `ui/single_instance.py` (probe-first election, protocol `{"v":1,"cmd":"show_orb"}` ≤4096 B allowlist, endpoint naming uid/SID + `PC_AGENT_ORB_SOCKET`, secondary ≤300 ms fast path), `ui/application.py` (primary lifecycle: lazy `QApplication`, signal-driven shutdown with heartbeat, idempotent own-instance teardown, `show_orb` dispatch → `orb_show_orb_received` + S4 hook, exit codes 0/1/2), `tests/integration/` G10 e2e. **Material deviation flagged for review:** Qt 6.12 on Linux `listen()` *unlinks any existing endpoint* (measured, inode-proven) so the plan's listen-first/`AddressInUse` flow is unimplementable — implemented probe-first election + post-app rebind + loser-safe `os._exit` + ownership tick (all plan safety rules preserved; ADR-006 documents the measurements, adaptations and Windows-pending list). Suite **85 passed** (53 existing untouched), `ruff` clean, `mypy src` clean. PR intentionally not opened — awaiting review.

- **2026-12-19** — Phase 2 **Sprint 2.1, task S1** complete: `--orb` flag routes to `run_orb()` (contract-only entry point — no Qt lifecycle/window per approved scope), ADR-004 written, 7 focused tests (AC1 `--version` byte-identical, AC2 routing + exit-code propagation, shared config validation, unchanged default CLI). Suite **53 passed** (38 Phase 1 untouched), ruff/mypy green. PR intentionally not opened — awaiting review.
- **2026-12-19** — Phase 2 **Sprint 2.1, task S0** complete: PySide6-Essentials 6.12.1 + pytest-qt 4.5.0 dependencies, Qt import smoke tests (8), offscreen test harness. Suite 46 passed (38 Phase 1 tests untouched), ruff/mypy green. Technical Plan Rev 2 approved with 4 open decisions.
- **2026-12-19** — Phase 1 **completed**: Windows verification passed (Python 3.13.11; `pc-agent --version` → `pc-agent 0.1.0`, exit 0; readiness run exit 0; `verify_windows.bat` → VERIFICATION PASS). Status documentation update only, on branch `arena/9a6a692f-skydive`.
- **2026-12-19** — Windows hardening + `verify_windows.bat` merged to `main` via PR #2 (`ea31245`).
- **2026-12-19** — Phase 1 foundation merged to `main` via PR #1 (`98b6fc1`).
- **2026-12-19** — Phase 1 Sprint 1 implemented: foundation complete.
