# ADR-006: Single-instance election and orb application lifecycle

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 2 — Floating AI Orb · Sprint 2.1 · task S2
- **Supersedes/extends:** ADR-004 (entry point), ADR-005 (S1 spike: `run_orb` contract)
- **Implements:** S2 plan Revision 4, decisions D1–D6, with platform
  adaptations A–D below (measured Qt 6.12 behavior forces them)

## Context

S2 must make the orb a single-instance application: first launch becomes
the primary (Qt event loop, owns a `QLocalServer` endpoint), a second
launch must detect the primary, deliver a `show_orb` frame in under
300 ms, and exit without ever starting a second GUI. Shutdown is
OS-signals-only (D2: no production shutdown IPC). The plan's election
flow (probe → listen → handle `AddressInUseError` as "endpoint in use")
was written assuming standard POSIX socket semantics, where `bind()`
fails with `EADDRINUSE` when a path exists.

Spikes and implementation against **PySide6 6.12.1 on Linux** proved
that assumption wrong, in ways that materially change the flow. All
findings below were measured in this environment (inode-tracked
reproducers, not documentation claims).

## Measured Qt 6.12 facts (the reason for the adaptations)

1. **`listen()` steals instead of failing.** With a path already
   present — a *live* socket of a running primary, a stale socket, or a
   regular file — `QLocalServer::listen()` unlinks the path and rebinds
   it (verified: path inode 530518 → 530520 after the second listen).
   `AddressInUseError` is returned only when the *unlink* itself fails
   (e.g. directory permissions), never because the socket file exists.
   A missing parent directory yields `HostNotFoundError`.
   Consequence: the plan's "listen fails → endpoint in use → guarded
   recovery" main branch is unreachable on POSIX, and a listen-first
   flow would **silently delete a live primary's endpoint**.
2. **`close()` and `~QLocalServer` blindly unlink the path.** Verified:
   after process B stole the path from A, `A.close()` deleted *B's* file,
   and garbage-collecting A's object did the same. A loser process
   therefore must never destroy its `QLocalServer` object once it knows
   it lost — or it removes the winner's live endpoint (violating the
   plan's hardest rule).
3. **Pre-app `listen()` permanently kills the `newConnection` signal.**
   Calling `listen()`/`waitForNewConnection()` with no `QCoreApplication`
   creates the accept notifier against a dispatcher that does not exist /
   is destroyed (`QSocketNotifier: current thread's event dispatcher has
   already been destroyed`); after the app is created the signal never
   fires again (verified: signal accepts 0 with pre-app listen vs 1 with
   post-app listen). The blocking `waitForNewConnection()` path keeps
   working, but async frame delivery depends on the signal.
4. **PySide6 6.12 `QLocalServer` has no error signal.** Only
   `newConnection` exists (no `errorOccurred`); `serverError()` is
   meaningful only after a *failed* `listen()` (success → `UnknownSocketError` = -1).
   `SocketError` must be taken from `QAbstractSocket` (`QLocalServer.SocketError` does not exist; `from PySide6.QtNetwork import SocketError` raises ImportError).
5. **Python OS-signal handlers do not run during `app.exec()`.**
   PySide6's event loop does not pump Python signals on its own; a
   SIGTERM sent to a running primary was ignored for >5 s until an
   in-loop Python callback let the pending handler execute.
6. **API quirks:** `waitForNewConnection()` returns the tuple
   `(connected, timedOut)`; `waitForBytesWritten()` can return False
   when the bytes were already flushed, so "delivered" is judged by
   `bytesToWrite() == 0`; `QLocalSocket.LocalSocketError.name` gives the
   reason string (`ConnectionRefusedError`, `ServerNotFoundError`, …);
   a relative socket name is resolved by Qt to `/tmp/<name>` on Linux;
   `socketDescriptor()` + `fstat` does **not** match the path's inode
   (usable as an identity check); a read-only directory yields
   `SocketAccessError`, not `AddressInUseError`.
7. **`QSocketNotifier` warning:** pre-app socket operations print the
   dispatcher warning above. Not globally suppressed (S2 constraint);
   recorded here as an investigation item (see Windows-pending list).

## Decisions

1. **D1 — this ADR** documents the single-instance/lifecycle design and
   the Qt 6.12 deviations.
2. **D2 — OS signals only** for production shutdown: SIGINT/SIGTERM on
   POSIX, SIGINT/SIGBREAK on Windows (via `_signal.SIGBREAK`). No
   shutdown IPC frame exists in the protocol; tests may stop processes
   externally.
3. **D3 — `show_orb` handling:** allowlist `{show_orb}`; dispatch logs
   `orb_show_orb_received` and calls the no-op `_on_show_orb` hook (real
   window in S4). Unknown/invalid frames log `orb_message_invalid` with a
   machine-readable `reason` (S2 AC7) and are never forwarded.
4. **D4 — endpoint naming:** `pc-agent-orb-<uid>` on POSIX,
   `pc-agent-orb-<SID>` on Windows (both < 92 chars; documented as
   "documented" per plan R12), env override `PC_AGENT_ORB_SOCKET` for
   tests. `socket_name()` resolves the platform id via
   `getpass.getuser()`/`os.getuid()` or `ctypes.windll` SID.
5. **D5 — layout:** `src/pc_agent/ui/single_instance.py` (protocol,
   naming, probe, election, secondary send) and
   `src/pc_agent/ui/application.py` (primary loop, wiring, signals,
   lifecycle). Qt is imported lazily: `--version` and the CLI path stay
   Qt-free (G7/S1 contract preserved: `type(app) is QCoreApplication`,
   never `QApplication`, for secondaries).
6. **D6 — tests:** `tests/integration/` package for real-process tests
   (G10); unit tests for protocol, naming, election branches and
   application lifecycle.

### Platform adaptations (forced by the measurements)

- **A — probe-first election (deviation from plan Rev 4's listen-first
  flow).** `elect()` probes *before* any listen: `CONNECTED` → secondary
  fast path (frame round-trip ≤300 ms, never listens, never removes);
  `INCONCLUSIVE` → fail closed (`probe_inconclusive:<reason>`, no listen);
  `STALE` → listen (Qt performs the physical stale removal itself) →
  blocking ownership confirm → primary (`mode="primary"`) or downgrade to
  secondary if a winner appeared. Because a live endpoint is probed as
  `CONNECTED`, a running primary's socket is **never** listened on or
  removed — the property the plan's rule 1 demanded, achieved without
  relying on `bind()` failure (which cannot happen, fact 1).
- **B — in-use branch shrinks to Guard-R, then post-app rebind.** With
  probe-first, `listen()` fails only for non-in-use reasons (missing
  directory → `not_in_use_no_recovery` fail-closed) or, in the
  unlink→bind TOCTOU race, `AddressInUseError`. That rare branch keeps
  the plan's Guard-R exactly: fresh probe (`CONNECTED` → secondary;
  inconclusive → fail, no removal; stale → continue), endpoint identity
  `(st_ino, st_size, st_mtime_ns)` unchanged, ≤1 `removeServer`, ≤1
  retry, ownership confirm, machine-readable reason on every failure
  (`stale_identity_changed`, `retry_probe_stale`, …). Windows: zero
  recovery removals (`windows_stale_recovery_unsupported`), one re-probe
  to detect a live winner (→ secondary). Additionally, because a
  pre-app listen breaks async accepts (fact 3), `_run_primary` re-binds
  the endpoint *after* `QApplication` construction (`close()` + `listen()`
  on the same object) and then confirms ownership via the now-live
  `newConnection` signal.
- **C — loser-safe exits, positive proof before any close (fact 2).**
  Three layers, hardened in S2 review round 2:
  1. **Election level** (`_claim_primary`, server already listening):
     a `lost` confirm signals the winner and leaves via
     `flush_and_exit()` (`logging.shutdown()` + `os._exit`); an
     `anomaly` (cannot verify right after our own bind) logs
     `orb_single_instance_failed reason=ownership_unverifiable` and
     `flush_and_exit(1)`. Neither path may return normally — the caller
     would drop the `QLocalServer` and its destructor would blind-unlink
     the winner's endpoint.
  2. **`_run_primary` step (a):** positive ownership proof is required
     before *any* `close()`/rebind. On POSIX a test connection must
     succeed **and** `SO_PEERCRED` must return our own PID (Linux);
     connect failure → `ownership_check_connect_failed`, unverifiable
     owner (incl. non-Linux POSIX without `SO_PEERCRED`) →
     `ownership_unverifiable` — both fail closed via `_flush_and_exit(1)`
     without touching the server (any leftover stale file is recovered
     probe-first on the next launch). Only a proven own PID reaches
     `close()`+re-listen. Windows skips the check: pipe handles are
     process-scoped, `close()` has no path-unlink semantics. Step (c)'s
     post-rebind `anomaly` likewise fails closed without `close()`.
  3. **Mid-run:** the signal-based confirm after rebind, plus a
     periodic ownership tick (every 2 s: connect, self-accept via
     `processEvents`, compare `accept_count`) — a loss sets
     `ownership_lost`, which makes teardown skip `close()`/
     `removeServer()` and exits through `os._exit`, never destructors.
- **D — heartbeat for signal delivery (fact 5).** The primary runs a
  200 ms `QTimer` with a no-op Python slot; pending SIGINT/SIGTERM/
  SIGBREAK handlers execute at that eval-loop iteration. Verified: a
  running primary exits `rc=0` with `orb_app_quit reason=signal:15`
  within ~200 ms of SIGTERM.
- **E — endpoint lock: atomic verify→close→re-listen (review rounds 3–5).**
  Verification and `close()` were separate steps — a check-then-act
  TOCTOU: a competitor holding stale probe evidence could `listen()`
  (unlinking our endpoint) between our `SO_PEERCRED` check and our
  `close()`, and our `close()` would then blind-unlink *its* endpoint
  (reproduced deterministically before this change: a live claimant's
  endpoint file deleted while the claimant was still running).

  **Mechanism:** one cross-process exclusive lock per endpoint —
  `flock(LOCK_EX)` on a hash-derived file held across each entire
  bind/unbind critical section:

  **Lock location (review round 4):**
  `<passwd-home>/.cache/pc-agent/pc-agent-orb-lock-<sha256(name)[:16]>`.
  The directory is resolved from the passwd DB (`pwd.getpwuid`), never
  from `$HOME`/`$TMPDIR`/`$TEMP`/`$TMP`/`$XDG_*`, and the digest keys
  on the endpoint name string exactly as passed — so every process
  using the same endpoint name resolves to exactly one lock file,
  independent of per-process temporary-directory environment
  differences. This matters because both `tempfile.gettempdir()` and
  Qt's `QDir::tempPath()` (the endpoint's own location) follow
  `TMPDIR`: a tempdir-based lock would silently split into per-env
  lock domains (two processes with different `TMPDIR` never contend).
  Qt's endpoint location and `socket_name()` naming are unchanged —
  the lock identity is the digest, so it need not sit beside the
  endpoint.

  **Lock-file security (review rounds 4–5):**
  - *Complete directory trust chain* — validated on every acquisition,
    every link checked, never assumed: (1) passwd-derived home,
    (2) `.cache`, (3) `pc-agent` leaf. Each component is opened with
    `O_RDONLY|O_DIRECTORY|O_NOFOLLOW` and validated via `fstat`:
    must be a directory, owned by our uid, and not group/other-writable.
    A symlink anywhere in the chain is rejected (`ELOOP`), a
    foreign-owned or group/other-writable component is rejected
    (`foreign_owner`/`insecure_permissions`) — we never chmod a
    directory we did not just create, and never follow a planted
    symlink. The leaf is created `0700` (missing components) or
    validated as-is; a normal user setup (`~/.cache` at `0755`,
    user-owned) is accepted unchanged.
  - *No path-component substitution races* — after the home is opened,
    every subsequent step (`.cache`, `pc-agent`, the lock file itself)
    is `dir_fd`-relative (`openat`/`mkdirat`): the kernel resolves
    against the pinned, validated parent inode, so a component cannot
    be swapped between validation and use. All intermediate fds are
    closed on every path (including errors).
  - *Required security flags are mandatory* — `O_NOFOLLOW` and
    `O_DIRECTORY` are checked for presence; if either is missing the
    lock fails closed (`missing_required_open_flags`) instead of
    silently substituting `0` (round 4's defect). Both flags are
    POSIX.1-2008/BSD/Linux/macOS standard; Windows never reaches this
    code (the no-op branch runs first).
  - Lock *file* properties (round 4): creation is atomic
    `O_CREAT|O_EXCL` with mode `0600` (umask only narrows); reopen is
    `O_NOFOLLOW` + `fstat` — regular file, our uid, not
    group/other-writable; any violation (or `ELOOP`) raises →
    **fail closed**: the process never binds without mutual exclusion.
  - The lock file is **never unlinked** while any process could hold
    or acquire it (see limitations).

  1. `_run_primary`: lock held across (a) verify → (b) `close()` +
     re-`listen()` → (c) confirm. `flush_and_exit` paths release the
     lock via process exit.
  2. `elect` bind path (`_bind_and_claim`): lock held across a
     **fresh re-probe** → `listen()` → claim. The unlocked outside
     probe remains only as the ≤300 ms secondary fast path; the
     under-lock re-probe is what makes the bind decision authoritative.
  3. Teardown: lock held across `close()` + `removeServer()` (the same
     check-then-act window at exit).

  Probes/connects stay lock-free (read-only on the name), so the
  probe-first design and its timing budgets are unchanged.

  **Why it is safe:** `flock` acquisition is kernel-atomic on local
  filesystems and is released automatically when the process exits or
  the fd closes — crash-safe, no stale locks (unlike `O_CREAT|O_EXCL`
  pid files). With every participant binding only under the lock, no
  competitor can bind inside another process's [verify … close] window;
  every interleaving resolves to either "verifier sees the competitor's
  PID → yields" or "competitor re-probes after release → CONNECTED →
  secondary". `close()` can therefore only ever unlink our own binding.

  **Platform behaviour:** Linux — full mechanism (flock + SO_PEERCRED,
  both inside the lock). Windows — `endpoint_lock` is a **no-op**:
  named-pipe handles have no path-unlink semantics and bind is
  exclusive; the existing listen-failure branches (elect's
  `AddressInUse` handling and `_run_primary`'s (b) fallback probe →
  yield) already resolve races safely. macOS — `flock` works but there
  is no `SO_PEERCRED`, so a primary still fails closed at step (a)
  (unchanged from round 2).

  **Limitations:** only protocol participants are serialized — an
  arbitrary local process can still unlink the path (out of scope, as
  before); the lock blocks without a timeout by design (holders are
  bounded to milliseconds in production; a crash releases the lock);
  the lock file is **never** unlinked (unlinking would split the lock
  domain across inodes — stale lock files persist harmlessly in the
  private per-user directory); the trust chain is validated from the
  passwd-derived home downward — system ancestors above it (`/`,
  `/home`) are assumed system-owned, as on normal Linux desktop
  installs; a same-uid adversary can always alter the user's own files
  (standard desktop threat-model boundary — out of scope); the lock
  location assumes a local passwd DB and local filesystem (network
  homes/NFS would weaken `flock` — out of scope for this desktop
  app); a group/other-writable home or `~/.cache` fails closed rather
  than being repaired (never chmod shared directories);
  same-process
  re-acquisition would
  self-deadlock (flock is per open-file-description), so each code
  path acquires at most once and never nests (elect → `_bind_and_claim`
  **or** `_run_primary` **or** teardown, sequential).

  Regression tests:
  - `test_endpoint_lock_serializes_verify_close_window` — a real
    primary is paused after verification while holding the lock, a
    competitor with genuine stale evidence attempts the real
    `_bind_and_claim` and must block on the flock (mutation-verified:
    fails when the lock is neutralized), then resolves to a safe
    secondary exit with exactly one surviving primary.
  - `test_lock_path_is_independent_of_temp_env` — same endpoint name →
    same lock file under poisoned `TMPDIR`/`TEMP`/`TMP` and a poisoned
    `tempfile.gettempdir` cache; path lives in the passwd home.
  - `test_endpoint_lock_refuses_symlink` — a symlink at the lock path
    fails closed and the target is never touched.
  - `test_endpoint_lock_refuses_non_regular_file` — a FIFO at the lock
    path fails closed.
  - `test_lock_directory_normal_user_setup` — fresh home (creates
    `0700` chain) and existing normal `0755` `.cache` both work;
    `endpoint_lock` end-to-end; `.cache` never chmod'd.
  - `test_lock_directory_rejects_cache_symlink` — `.cache` symlink →
    fail closed, target untouched.
  - `test_lock_directory_rejects_unsafe_cache_permissions` — `0777`
    `.cache` → `insecure_permissions`.
  - `test_lock_directory_rejects_foreign_cache_owner` — root-owned
    `.cache` → `foreign_owner` (staged via passwordless sudo; skipped
    where privileges are unavailable).
  - `test_lock_directory_rejects_foreign_home` — group/other-writable
    home → fail closed.
  - `test_endpoint_lock_fails_closed_without_nofollow_flag` /
    `..._odirectory_flag` — deleting either flag from `os` →
    `missing_required_open_flags` (never a silent `0`).

## Consequences

- Primary lifecycle: `QApplication` (created only in the primary) →
  heartbeat + ownership timers → event loop → idempotent teardown
  (stop timers, close+remove only while `ownership_lost` is not set,
  restore signal handlers) → `orb_app_quit` with `reason` and
  `exit_code`. Exit codes: 0 normal (incl. delivered secondary), 1
  election/send failure (fail-safe: never start a second GUI), 2
  configuration errors (S1).
- The plan's safety rules survive intact: live endpoints are never
  removed by a prober (probe-first), removals are bounded and
  evidence-guarded (Guard-R), Windows never removes in recovery, and
  teardown only touches our own endpoint — now additionally protected
  against Qt's blind-unlink semantics by C.
- Protocol: JSON line ≤4096 bytes `{"v":1,"cmd":"show_orb"}`,
  newline-terminated, allowlist `{show_orb}`, reasons as enumerated
  strings (`oversize`, `malformed_json`, `not_object`, `bad_version`,
  `unknown_cmd`).
- Test surface: unit (protocol/naming/election/lifecycle/frame
  dispatch/G9 Qt-free subprocess) + integration (G10 real-process
  primary/secondary/signal/teardown/independent endpoint). The
  `AddressInUse`/Guard-R branch is exercised through a scripted
  `listen()` seam because it is unreachable naturally on Qt 6.12
  (chmod-readonly yields `SocketAccessError`, fact 6).

## Windows-pending list (explicitly out of S2 runtime validation)

- No Windows execution here (no wine/cmd.exe; S2 constraint): endpoint
  naming (SID via ctypes), SIGINT/SIGBREAK delivery, fail-closed
  in-use behavior and secondary timing are code-reviewed only.
- `SO_PEERCRED` is Linux-only; on Windows the pipe endpoint is
  process-scoped (no path-unlink hazard), and C's confirm runs via the
  signal-based check after rebind. macOS lacks `SO_PEERCRED` (it would
  need `LOCAL_PEERCRED`): by design (C.2) a primary there **fails
  closed** with `ownership_unverifiable` instead of risking an unlink —
  macOS is not a target platform, and enabling it later requires
  `LOCAL_PEERCRED` (or equivalent positive proof) support.
- The `QSocketNotifier: current thread's event dispatcher has already
  been destroyed` warning (emitted by pre-app socket operations, fact 7)
  remains an open investigation item for a later Windows run; no global
  Qt-warning suppression was added (explicitly rejected in S2 scope).
- `endpoint_lock` is a documented **no-op** on Windows; runtime
  validation of the surrounding race handling there has not been
  performed (Linux sandbox verification only).

## Rejected alternatives

- **Listen-first (plan Rev 4 as written):** unimplementable — listening
  to "check" would unlink a live primary's endpoint (fact 1).
- **`AddressInUseError` as the sole in-use signal:** unreachable except
  in the unlink race; relying on it would miss every real conflict.
- **`fstat(socketDescriptor())` as endpoint identity:** the fd and the
  path report different inodes (fact 6); identity uses the path's
  `(st_ino, st_size, st_mtime_ns)` instead.
- **chmod-readonly directory to force `AddressInUse`:** yields
  `SocketAccessError`; Guard-R is tested via the listen seam instead.
- **Global Qt message-handler suppression for the notifier warning:**
  rejected by scope; recorded for investigation.
- **Re-check the owning PID immediately before `close()`:** another
  check-then-act with the identical gap — the window cannot be shrunk
  to zero, only removed by mutual exclusion (review round 3).
- **Timing-based retries/sleeps around `close()`:** non-atomic by
  construction; rejected in favour of `flock`.
- **`O_CREAT|O_EXCL` pid-file locks:** stale locks after a crash
  require PID-liveness heuristics; `flock` releases on process exit.
