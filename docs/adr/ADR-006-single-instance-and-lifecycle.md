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
8. **Windows `listen()` is NOT name-exclusive** (round 6, Qt source):
   `qlocalserver_win.cpp` creates each listener with
   `PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED`,
   `PIPE_REJECT_REMOTE_CLIENTS`, `PIPE_UNLIMITED_INSTANCES` and **no
   `FILE_FLAG_FIRST_PIPE_INSTANCE`**; Qt's own `listen()` docs state
   "On Windows, two local servers can listen to the same pipe at the
   same time, but each incoming connection will go to any one of
   them." The endpoint path therefore cannot prove ownership, and
   `listen()` never fails with `AddressInUseError` there.
9. **Windows pipe I/O is synchronous and unbuffered** (round 6, Qt
   source): `BUFSIZE 0` — a write only completes when the reader
   consumes it; `connectToServer` is a synchronous `CreateFile` loop
   (`ERROR_PIPE_BUSY` → `WaitNamedPipe(5000)` → up to 5 s blocking
   probe); error map: `FILE_NOT_FOUND`→`ServerNotFoundError` (STALE),
   busy-wait timeout (`ERROR_SEM_TIMEOUT`/`ERROR_NO_DATA`)→
   `ConnectionError` (probe INCONCLUSIVE), other/`PIPE_BUSY`→
   `UnknownSocketError`.
10. **`QLocalServer::close()` spares accepted connections; Windows
    `removeServer()` is a no-op** (round 6, Qt source): `close()` only
    `qDeleteAll(pendingConnections)` + `closeServer()` — "Existing
    connections are not affected" — and on Windows `removeServer()`
    "does nothing". An accepted connection handle kept alive past
    teardown therefore keeps the pipe object (and its name) alive, so
    the next process's probe hits `ERROR_PIPE_BUSY`.
11. **Windows peer-PID proof:** `GetNamedPipeServerProcessId`
    (kernel32, Vista+) on the client-side pipe handle is the
    `SO_PEERCRED` analogue — after `connectToServer` succeeds it
    returns the PID of the process owning the pipe instance we
    connected to; unavailable/failed → `None` → fail closed.
12. **PySide6 `waitForNewConnection()` holds the GIL for the entire
    blocking wait** (round 6 measurement: a probe thread, a
    `time.sleep(0.2)` and a second `Thread.start()` all froze for the
    wait's full duration). The child in a test must therefore be an
    already-running *process* before a reader thread enters the wait;
    this is a test-infrastructure constraint, not a runtime one.
13. **Windows namespaces (round 7, verified):** named pipes live in
    the single machine-wide NPFS namespace `\\.\pipe\<name>` — outside
    the BaseNamedObjects Global/Local scheme entirely — and are
    visible from every session (Qt builds exactly this path:
    `qlocalserver_win.cpp`, `pipePath = "\\\\.\\pipe\\"`). Mutexes
    created with `Global\` land in `\BaseNamedObjects` and are visible
    from every session; `Local\` (or a bare name) lands in the
    caller's session directory (`\Sessions\<n>\BaseNamedObjects`) —
    "a per-session mutex does not stop" a competitor in another
    session. `SeCreateGlobalPrivilege` is required **only** for
    file-mapping objects (and symbolic links) in the global namespace,
    **not** for mutexes: any interactive user can create a `Global\`
    mutex (Microsoft, "Kernel object namespaces"). A mutex's default
    DACL is taken from the creator's token: the same user in another
    session can always open the same Global object; a *different* user
    may receive `ERROR_ACCESS_DENIED`.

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

### Round 6 — Windows implementation (S2 Windows test-failure fix)

Driven by the 8 failures of the suite run on real Windows 11
(Python 3.13.11, PySide6 6.12.1); each decision maps to facts 8–12.

- **W1 — `endpoint_lock` on Windows = named mutex.** `CreateMutexW` +
  `WaitForSingleObject(INFINITE)` on
  `Global\pc-agent-orb-lock-<sha256(name)[:16]>` (session-local
  fallback), the same digest identity as the POSIX lock file; the name
  derives from the endpoint name only — never from `TMPDIR`/`TEMP`/
  `TMP`/`$HOME`/`$XDG_*` (the POSIX lock directory comes from the
  passwd DB for the same reason). `WAIT_ABANDONED` counts as acquired
  (previous owner died — crash-safe, no stale locks); any kernel32
  failure raises `endpoint_lock_unavailable:*` (fail closed, same
  discipline as the POSIX chain). The POSIX flock chain is untouched.
- **W2 — teardown releases accepted-connection handles *before*
  `server.close()`** (`_ServerWiring.close_all_connections()`): fact 10
  means `close()` alone leaves our own accepted handles open, which
  keeps the pipe alive after teardown and makes the next run's probe
  hit `ERROR_PIPE_BUSY` (the `test_primary_run_is_repeatable_in_process`
  second-run failure).
- **W3 — ownership proof (step (a)) runs on every platform.** The old
  `if sys.platform != "win32"` guard is gone: `_run_primary` now
  connects and reads the server PID via
  `single_instance.endpoint_peer_pid()` (`SO_PEERCRED` on Linux,
  `GetNamedPipeServerProcessId` on Windows). Unverifiable → fail closed
  (`ownership_unverifiable`, no close, no unlink); someone else → yield
  to the winner. This is what makes failures 3/4 (fail-closed absent)
  reachable on Windows and closes fact 8's "endpoint path proves
  nothing" gap.
- **W4 — tolerant logging handlers.** `logging.shutdown()` (atexit)
  flushes handlers *outside* `emit`'s try/except; a stream closed by
  pytest/session-teardown ordering escaped as
  `ValueError: I/O operation on closed file` (failure 8).
  `_SafeFileHandler`/`_SafeStreamHandler` guard `emit`/`flush`/
  `close`/`handleError`, and `setup_logging`'s handler-replace loop
  closes old handlers under `contextlib.suppress`. A logging backend
  must never crash the app — production hardening, not test weakening.
- **W5 — 5-second synchronous probe documented** (fact 9): on Windows
  a probe against a live-but-unreading endpoint can block up to
  `WaitNamedPipe(5000)`; a busy-timeout maps to
  `ConnectionError` → probe INCONCLUSIVE → election fails closed.
  Correct-by-design (fail closed) but a real latency bound to keep in
  mind for later rounds.
- **W6 — Windows-only one signal retry** in `_complete_secondary`: a
  fast-path connection made to the winner's *pre-rebind* listener is
  broken by the winner's step-(b) `close()`, and a 0-buffer write
  cannot complete before the winner's loop starts reading — so a failed
  first send does one bounded retry (fresh probe + resend, one
  attempt) on Windows. Success-path timing and POSIX behavior are
  unchanged; `show_orb` is idempotent so a late-completing first frame
  is harmless.
- **Tests (round 6):** POSIX-only suites marked
  `skipif(sys.platform == "win32")` with reasons pointing at their
  Windows counterparts (lock-directory trust chain, Guard-R, POSIX
  listen-failure, lock-path env) — no assertions weakened; Windows
  counterparts added (non-in-use listen failure → fail closed with
  zero removals, mutex exclusivity across threads, mutex creates no
  files, `_mutex_name` env-independence runs on both platforms);
  `test_elect_windows_in_use_race_signals_live_winner` redesigned
  around a *real* winner process + forced-stale probe calls 1–2 so the
  Windows branch's own re-probe (call 3) is the discovery point;
  the secondary-signal test now accepts+reads concurrently (spawn the
  child first — fact 12) and tolerates the W6 retry's second
  connection; endpoint-teardown assertions branch per platform
  (file presence on POSIX, probe STALE on Windows).

### Round 7 — Windows mutex namespace (fail-closed, Global-only)

- **Problem:** round 6's `_windows_mutex_acquire` fell back to a
  session-local mutex name when `CreateMutexW(Global\...)` failed.
  Per fact 13 the endpoint (`\\.\pipe\<name>`) is **machine-wide**
  while a session-local mutex is **per-session** — so a process that
  took the fallback would acquire a *different* lock object than a
  competitor in another session while both raced for the *same*
  endpoint: mutual exclusion silently broken (fail-open). Global
  creation can genuinely fail (default-DACL denial from a foreign
  creator/squatter, transient handle exhaustion, the pre-first-logon
  edge), so the fallback could not be shown to be unreachable.
- **Decision:** **remove the session-local fallback — fail closed.**
  Exactly one `CreateMutexW` attempt, always on the
  `Global\pc-agent-orb-lock-<digest>` identity; any failure raises
  `endpoint_lock_unavailable:CreateMutex:<err>` *before* the lock
  yields, so callers never reach `listen()`/bind. Guarantee (Q2): any
  two processes that can reach the same endpoint name resolve to the
  **same** Global mutex object (the kernel keeps one object per name
  in a namespace), and a process that cannot create/open that object
  fails closed instead of diverging. Availability trade-off accepted:
  an uncreatable Global mutex stops the endpoint from binding — the
  same fail-closed discipline the POSIX chain already applies
  (`missing_required_open_flags`, directory trust chain).
- **Mechanics:** kernel32 access moved behind the
  `_windows_mutex_api()` seam (returns `(k32, ctypes)`; own
  `endpoint_lock_unavailable:not_windows` guard off Windows), and the
  Windows branch of `endpoint_lock` was split into
  `_endpoint_lock_windows()` so POSIX CI can exercise the real
  contextmanager without touching `sys.platform`. `_mutex_name` lost
  its `global_` parameter — the Global identity is not optional.
- **Tests (round 7, all on Linux via the seam):**
  `test_windows_mutex_global_failure_fails_closed_no_local_fallback`
  (simulated `ERROR_ACCESS_DENIED` → `endpoint_lock_unavailable`,
  exactly one `CreateMutexW`, Global name only, never waits);
  `test_windows_lock_global_failure_never_binds` (the contextmanager
  raises before yielding → the bind body never runs, server never
  listens); `test_windows_mutex_acquire_uses_global_identity_only`
  (success path: single Global attempt, INFINITE wait, release/close).
  Mutation-verified: re-inserting the fallback fails the first two
  tests (they detect the second attempt). POSIX locking and all
  round-6 protections untouched.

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
- Round 6/7 implemented the Windows side (W1–W7 above) **but the
  suite has not yet been executed on Windows** — everything is
  verified against Linux gates (pytest/ruff/mypy), the round-7
  `_windows_mutex_api` seam, and Qt 6.12.1 / Microsoft documentation
  citations; the Windows run (and macOS, `LOCAL_PEERCRED`) remains
  outstanding, as do `SIGBREAK` delivery and SID naming checks. The
  round-7 Global-only mutex therefore still needs one real-Windows
  confirmation that `CreateMutexW(Global\...)` succeeds for the
  interactive single-user case (expected: fact 13 — no privilege
  required) and that a forced failure surfaces as
  `endpoint_lock_unavailable:*`.
- On Windows the endpoint path is a pipe name (no path-unlink hazard),
  yet ownership still requires positive proof: fact 8 means the path
  alone proves nothing, so W3's `GetNamedPipeServerProcessId` check and
  W1's named mutex are load-bearing, not belt-and-braces.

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
