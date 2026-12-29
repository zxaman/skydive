"""Single-instance enforcement for the floating orb (Phase 2, task S2).

Elect-or-signal design (Technical Plan Rev 2; S2 plan Revision 4, adapted
to Qt 6.12 platform behavior discovered during implementation — see
ADR-006):

- Probe FIRST (no Qt application instance): a live endpoint means this
  process is secondary -> send ``{"v":1,"cmd":"show_orb"}`` and exit
  (fast path <= 300 ms). A live endpoint is never removed and never
  re-bound.
- Only with stale evidence (ConnectionRefused / ServerNotFound) does this
  process call ``listen()`` — on POSIX Qt 6.12 ``listen()`` silently
  unlinks whatever exists at the path, so probing before listening is
  what actually prevents stealing a live endpoint.
- After a successful ``listen()``, ownership is confirmed with a
  self-connection check; losing a startup race downgrades this process
  to secondary (signals the winner) instead of running two primaries.
- Inconclusive probes fail closed (rule 4).
- ``removeServer()`` for recovery happens only in the rare
  AddressInUse branch on POSIX (Guard-R: evidence + inode identity,
  <=1 removal, <=1 retry — rules 1-5). Windows never removes an
  endpoint for recovery (rule 2, fail closed).
- ``removeServer()`` during teardown is reserved for an endpoint this
  process successfully created (own-instance guard, rule 3).
"""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import json
import logging
import os
import socket
import stat
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, NoReturn

import structlog
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket

# PySide6 exposes the server error enum only nested under QAbstractSocket.
SocketError = QAbstractSocket.SocketError

logger = structlog.get_logger(__name__)

__all__ = [
    "ALLOWED_COMMANDS",
    "CMD_SHOW_ORB",
    "CONNECT_TIMEOUT_MS",
    "MAX_FRAME_BYTES",
    "PROTOCOL_VERSION",
    "SEND_TIMEOUT_MS",
    "SIGNAL_DELIVERY_BUDGET_MS",
    "ElectionResult",
    "Frame",
    "FrameError",
    "ProbeOutcome",
    "Role",
    "SocketError",
    "elect",
    "encode_frame",
    "endpoint_lock",
    "endpoint_peer_pid",
    "flush_and_exit",
    "linux_peer_pid",
    "parse_frame",
    "socket_name",
    "windows_peer_pid",
]

PROTOCOL_VERSION = 1
CMD_SHOW_ORB = "show_orb"
ALLOWED_COMMANDS = frozenset({CMD_SHOW_ORB})
MAX_FRAME_BYTES = 4096
CONNECT_TIMEOUT_MS = 200  # probe budget (S2 plan Rev 4)
SEND_TIMEOUT_MS = 100  # send budget; total <= 300 ms
# Windows delivery budget (round 11): a zero-buffer pipe write completes
# only when the primary READS it, and the primary's QApplication cold
# start on Windows (observed ~300-500 ms) outlasts the <=300 ms
# fast-path attempts — both timed out at 100 ms while the winner was
# still starting (round-10 Windows race failure). The fast path is
# unchanged (already-reading primary: first write completes in ms); this
# bounds only the slow path, including a wedged winner.
SIGNAL_DELIVERY_BUDGET_MS = 2000
SOCKET_ENV_VAR = "PC_AGENT_ORB_SOCKET"
SOCKET_PREFIX = "pc-agent-orb"


class FrameError(ValueError):
    """Raised when a received frame fails protocol validation."""


@dataclass(frozen=True)
class Frame:
    """A validated protocol frame."""

    version: int
    cmd: str


def encode_frame(cmd: str, version: int = PROTOCOL_VERSION) -> bytes:
    """Encode *cmd* as a single newline-terminated JSON frame."""
    payload = json.dumps({"v": version, "cmd": cmd}, separators=(",", ":"))
    return payload.encode("utf-8") + b"\n"


def parse_frame(raw: bytes) -> Frame:
    """Validate *raw* against the S2 protocol allowlist.

    Raises:
        FrameError: with a machine-readable reason on any violation.
    """
    if len(raw) > MAX_FRAME_BYTES:
        raise FrameError("oversize")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise FrameError("malformed_json") from exc
    if not isinstance(data, dict):
        raise FrameError("not_object")
    version = data.get("v")
    if type(version) is not int or version != PROTOCOL_VERSION:
        raise FrameError("bad_version")
    cmd = data.get("cmd")
    if not isinstance(cmd, str) or cmd not in ALLOWED_COMMANDS:
        raise FrameError("unknown_cmd")
    return Frame(version=version, cmd=cmd)


def _windows_sid() -> str | None:
    """Return the current user's SID string on Windows; None on any failure.

    Uses only the stdlib (ctypes) — no new dependencies. Guarded by
    ``sys.platform`` so non-Windows interpreters never touch ctypes windll.

    Every foreign function declares ``argtypes``/``restype`` explicitly.
    Without them ctypes assumes ``int`` for return values and arguments, so
    the pointer-sized ``GetCurrentProcess()`` pseudo-handle (-1) is truncated
    and ``OpenProcessToken`` fails; every machine then took the hash fallback.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        kernel32.GetCurrentProcess.argtypes = ()
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        )
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        )
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.ConvertSidToStringSidW.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        token_query = 0x0008
        token_user = 1  # TokenUser
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)
        ):
            return None
        try:
            size = wintypes.DWORD()
            # Sizing call: fails with ERROR_INSUFFICIENT_BUFFER and sets size.
            advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
            if size.value == 0:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(
                token,
                token_user,
                ctypes.cast(buffer, ctypes.c_void_p),
                size.value,
                ctypes.byref(size),
            ):
                return None
            # TOKEN_USER starts with SID_AND_ATTRIBUTES { PSID Sid; ... }.
            sid_ptr = ctypes.c_void_p.from_buffer_copy(
                buffer.raw[: ctypes.sizeof(ctypes.c_void_p)]
            ).value
            if not sid_ptr:
                return None
            string_ptr = ctypes.c_void_p()
            if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(string_ptr)):
                return None
            string_addr = string_ptr.value
            if not string_addr:
                return None
            try:
                return ctypes.wstring_at(string_addr)
            finally:
                # ConvertSidToStringSidW allocates with LocalAlloc.
                kernel32.LocalFree(string_addr)
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return None


def _identity_suffix() -> str:
    """Per-user endpoint suffix: SID on Windows, uid on POSIX, hash fallback."""
    if sys.platform == "win32":
        sid = _windows_sid()
        if sid:
            return sid
        logger.warning("orb_socket_identity_fallback", reason="sid_lookup_failed")
    else:
        return str(os.getuid())
    ident = f"{getpass.getuser()}:{socket.gethostname()}"
    return hashlib.sha256(ident.encode("utf-8")).hexdigest()[:16]


def socket_name() -> str:
    """Return the local endpoint name (env override for tests/isolation)."""
    override = os.environ.get(SOCKET_ENV_VAR)
    if override:
        return override
    return f"{SOCKET_PREFIX}-{_identity_suffix()}"


def _is_windows() -> bool:
    """Platform seam (monkeypatchable in tests)."""
    return sys.platform == "win32"


def _passwd_home() -> str:
    """Home directory from the passwd DB (never ``$HOME``/``$XDG_*``)."""
    if sys.platform == "win32":
        # POSIX-only path (round 9): on Windows `endpoint_lock` takes the
        # Global-mutex branch before any lock-file work, so this is
        # unreachable there — fail closed if a platform mix-up ever
        # reaches it, and keep `pwd`/`os.getuid` out of win32 typing.
        raise RuntimeError("endpoint_lock_unavailable:not_posix")
    import pwd

    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError as exc:  # no passwd entry -> cannot establish domain
        raise RuntimeError("endpoint_lock_unavailable:no_passwd_entry") from exc


def _require_open_flags() -> tuple[int, int]:
    """Return ``(O_NOFOLLOW, O_DIRECTORY)`` or fail closed (round 5).

    These flags are security-critical: without ``O_NOFOLLOW`` an open
    would follow a planted symlink; without ``O_DIRECTORY`` a directory
    open could land on a non-directory. Both are POSIX.1-2008 /
    Linux / BSD / macOS standard — Windows never reaches this code
    (the documented ``endpoint_lock`` no-op branch runs first). A
    platform that lacks either must **fail closed**; silently
    substituting ``0`` (as round 4 did) would degrade to an unsafe
    open without any indication.
    """
    nofollow = getattr(os, "O_NOFOLLOW", None)
    odir = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or odir is None:
        raise RuntimeError("endpoint_lock_unavailable:missing_required_open_flags")
    return nofollow, odir


def _validate_dir_fd(fd: int) -> None:
    """Validate an opened directory fd via ``fstat`` (fail closed)."""
    if sys.platform == "win32":
        # POSIX-only path (round 9): unreachable on Windows (the
        # `endpoint_lock` Global-mutex branch returns first) — fail
        # closed if ever reached, and keep `os.getuid` out of win32 typing.
        raise RuntimeError("endpoint_lock_unavailable:not_posix")
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("endpoint_lock_unavailable:not_a_directory")
    if info.st_uid != os.getuid():
        raise RuntimeError("endpoint_lock_unavailable:foreign_owner")
    if info.st_mode & 0o022:
        # Group/other-writable: an attacker could replace children.
        # We never chmod foreign or shared directories — reject.
        raise RuntimeError("endpoint_lock_unavailable:insecure_permissions")


def _open_dir_absolute(path: str, flags: tuple[int, int]) -> int:
    """Open an absolute directory path with ``O_DIRECTORY|O_NOFOLLOW``."""
    nofollow, odir = flags
    try:
        fd = os.open(path, os.O_RDONLY | odir | nofollow)
    except OSError as exc:
        raise RuntimeError(
            f"endpoint_lock_unavailable:open_dir:{exc.errno}"
        ) from exc
    try:
        _validate_dir_fd(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _open_or_create_dir(name: str, parent_fd: int, flags: tuple[int, int]) -> int:
    """Open (or atomically create) a child directory under *parent_fd*.

    All operations are ``dir_fd``-relative: once the parent fd is
    validated and open, no path-component substitution between parent
    and child is possible (the kernel resolves against the pinned
    parent inode).
    """
    nofollow, odir = flags
    try:
        fd = os.open(name, os.O_RDONLY | odir | nofollow, dir_fd=parent_fd)
    except FileNotFoundError:
        with contextlib.suppress(FileExistsError):
            # raced with another process creating it
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        try:
            fd = os.open(name, os.O_RDONLY | odir | nofollow, dir_fd=parent_fd)
        except OSError as exc:
            raise RuntimeError(
                f"endpoint_lock_unavailable:open_dir:{exc.errno}"
            ) from exc
    except OSError as exc:
        raise RuntimeError(
            f"endpoint_lock_unavailable:open_dir:{exc.errno}"
        ) from exc
    try:
        _validate_dir_fd(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _lock_directory() -> int:
    """Open and validate the complete lock-directory trust chain.

    Chain (round 5), every link checked — never assumed:

    1. passwd-derived home directory (``_passwd_home``);
    2. ``.cache`` (must exist or be creatable; owned by us; not
       group/other-writable — a symlink here is rejected via
       ``O_NOFOLLOW``, a foreign-owned or writable one via ``fstat``);
    3. ``pc-agent`` leaf (created ``0700`` if missing, then the same
       validation).

    Returns an open fd (``O_DIRECTORY|O_NOFOLLOW``) on the leaf;
    the caller must close it. All child lookups are ``dir_fd``-relative,
    so a validated parent cannot be swapped between steps. Any unsafe
    component raises ``RuntimeError`` — fail closed: the caller never
    binds without mutual exclusion. System ancestors above ``$HOME``
    (``/``, ``/home``) are assumed system-owned, as on normal Linux
    desktop installs (documented limitation).
    """
    flags = _require_open_flags()
    home_fd = _open_dir_absolute(_passwd_home(), flags)
    try:
        cache_fd = _open_or_create_dir(".cache", home_fd, flags)
    except BaseException:
        os.close(home_fd)
        raise
    os.close(home_fd)
    try:
        leaf_fd = _open_or_create_dir("pc-agent", cache_fd, flags)
    except BaseException:
        os.close(cache_fd)
        raise
    os.close(cache_fd)
    return leaf_fd


def _lock_file_name(name: str) -> str:
    """Deterministic lock-file *filename* for endpoint *name* (unchanged
    from round 4: ``pc-agent-orb-lock-<sha256(name)[:16]>``)."""
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    return f"pc-agent-orb-lock-{digest}"


def _lock_file_path(name: str) -> str:
    """Deterministic lock-file path string for endpoint *name*.

    ``<passwd-home>/.cache/pc-agent/pc-agent-orb-lock-<sha256(name)[:16]>``

    Identity is unchanged from round 4 (same directory, same digest) —
    used by tests and for diagnostics; production opens go through the
    dir-fd chain of :func:`_lock_directory`. The directory comes from
    the passwd DB, never ``$HOME``/``$TMPDIR``/``$TEMP``/``$TMP``/
    ``$XDG_*``, so every process resolves the same endpoint name to
    the same lock file regardless of per-process temporary-directory
    environment differences (``tempfile.gettempdir()`` and Qt's
    ``QDir::tempPath()`` both follow ``TMPDIR`` — the endpoint's
    *location* is Qt's business and stays untouched).
    """
    fd = _lock_directory()
    os.close(fd)
    return os.path.join(_passwd_home(), ".cache", "pc-agent", _lock_file_name(name))


def _open_lock_file(name: str, dir_fd: int) -> int:
    """Open the lock file relative to *dir_fd*; never follow symlinks.

    - First use: atomic ``O_CREAT|O_EXCL`` (POSIX: refuses an existing
      symlink) with mode ``0600`` (restrictive; umask can only narrow).
    - Otherwise: ``O_NOFOLLOW`` reopen (``dir_fd``-relative — the
      validated parent cannot be substituted), then validate the fd via
      ``fstat`` — must be a regular file, owned by us, and not
      group/other-writable. Any violation (or open failure such as
      ``ELOOP`` on a symlink) raises -> the caller never binds without
      mutual exclusion (fail closed). The file is never unlinked here.
    """
    if sys.platform == "win32":
        # POSIX-only path (round 9): unreachable on Windows (the
        # `endpoint_lock` Global-mutex branch returns first) — fail
        # closed if ever reached, and keep `os.getuid` out of win32 typing.
        raise RuntimeError("endpoint_lock_unavailable:not_posix")
    nofollow, _ = _require_open_flags()
    try:
        return os.open(
            name, os.O_RDWR | os.O_CREAT | os.O_EXCL | nofollow, 0o600, dir_fd=dir_fd
        )
    except FileExistsError:
        pass
    try:
        fd = os.open(name, os.O_RDWR | nofollow, dir_fd=dir_fd)
    except OSError as exc:
        raise RuntimeError(
            f"endpoint_lock_unavailable:open:{exc.errno}"
        ) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError("endpoint_lock_unavailable:not_regular_file")
        if info.st_uid != os.getuid():
            raise RuntimeError("endpoint_lock_unavailable:foreign_owner")
        if info.st_mode & 0o022:
            raise RuntimeError("endpoint_lock_unavailable:insecure_permissions")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _mutex_name(name: str) -> str:
    r"""Kernel-object name for the Windows endpoint lock (round 6/7).

    ``Global\\pc-agent-orb-lock-<sha256(name)[:16]>`` — the same digest
    identity as the POSIX lock file (``_lock_file_name``), so every
    process using the same endpoint name resolves to exactly one lock
    object. The name is derived from the endpoint name string only —
    never from ``TMPDIR``/``TEMP``/``TMP``/``$HOME``/``$XDG_*`` — so it
    is environment-independent (Qt's pipe location follows no temp env
    either: pipe names are explicit, not path-derived).

    **Always** ``Global\`` (round 7): Qt's endpoint is
    ``\\.\pipe\<name>``, a single machine-wide NPFS namespace visible
    from every session, so the lock must be machine-wide too. A
    session-local name would put competing sessions on *different*
    mutex objects while they race for the *same* endpoint.
    """
    return f"Global\\{_lock_file_name(name)}"


def _windows_mutex_api() -> tuple[Any, Any]:
    """Configured ``kernel32`` bindings for the endpoint mutex (win32).

    Fail closed with ``endpoint_lock_unavailable:not_windows`` off
    Windows. Single seam so POSIX CI can simulate ``CreateMutexW``
    failures (round 7) without touching ``sys.platform``.
    """
    if sys.platform != "win32":
        raise RuntimeError("endpoint_lock_unavailable:not_windows")
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    k32.ReleaseMutex.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.CloseHandle.restype = wintypes.BOOL
    return k32, ctypes


def _windows_mutex_acquire(name: str, timeout_ms: int) -> int:
    r"""Acquire the named mutex for *name*; fail closed on any error.

    ``CreateMutexW`` + ``WaitForSingleObject`` give flock-equivalent
    semantics: kernel-atomic exclusion, ownership released automatically
    when the owning thread exits or the handle closes (crash-safe, no
    stale locks). ``WAIT_ABANDONED`` (previous owner died holding it)
    counts as acquired.

    Round 7: **exactly one** ``CreateMutexW`` attempt, always on the
    ``Global\`` name — **no session-local fallback**. The endpoint
    (``\\.\pipe\<name>``) is machine-wide across sessions while a
    session-local mutex is not, so falling back would let two sessions
    hold different locks while competing for the same endpoint
    (fail-open). If the Global object cannot be created/opened (DACL
    denial, name squatting, resource failure), raise
    ``endpoint_lock_unavailable:*`` and never yield the lock — callers
    then never bind the endpoint (same fail-closed discipline as the
    POSIX chain).
    """
    k32, ctypes = _windows_mutex_api()
    handle = k32.CreateMutexW(None, False, _mutex_name(name))
    if not handle:
        raise RuntimeError(
            f"endpoint_lock_unavailable:CreateMutex:{ctypes.get_last_error()}"
        )
    if not isinstance(handle, int):  # defensive: c_void_p-style handles
        handle = handle.value or 0
    # INFINITE when timeout_ms is 0xFFFFFFFF; WAIT_OBJECT_0=0,
    # WAIT_ABANDONED=0x80 (previous owner died — we own it now).
    result = k32.WaitForSingleObject(handle, timeout_ms & 0xFFFFFFFF)
    if result not in (0, 0x80):
        k32.CloseHandle(handle)
        raise RuntimeError(f"endpoint_lock_unavailable:wait:{result}")
    return int(handle)


def _windows_mutex_release(handle: int) -> None:
    """Release and close the mutex handle (best-effort; close alone
    also drops ownership, so cleanup cannot leak the lock)."""
    k32, _ctypes = _windows_mutex_api()
    with contextlib.suppress(Exception):
        k32.ReleaseMutex(handle)
    with contextlib.suppress(Exception):
        k32.CloseHandle(handle)


@contextmanager
def _endpoint_lock_windows(name: str) -> Iterator[None]:
    """Windows branch of :func:`endpoint_lock` (round 7).

    Split out so POSIX CI can exercise the fail-closed path through the
    real contextmanager (with :func:`_windows_mutex_api` patched)
    without touching ``sys.platform``. Any acquisition failure raises
    ``endpoint_lock_unavailable:*`` *before* the body runs, so callers
    never reach ``listen()``/bind.
    """
    handle = _windows_mutex_acquire(name, 0xFFFFFFFF)  # INFINITE
    try:
        yield
    finally:
        _windows_mutex_release(handle)


@contextmanager
def endpoint_lock(name: str) -> Iterator[None]:
    r"""Cross-process mutex serializing endpoint bind/unbind (ADR-006).

    Every operation that *creates or destroys* the endpoint binding
    (``listen()``/``close()``/``removeServer()``) must hold this lock,
    and every bind must re-probe while holding it. That makes the
    verify -> close -> re-listen sequence atomic across processes:
    a competitor cannot bind inside another process's critical section,
    so ``close()`` can only ever unlink our own binding (POSIX) and no
    competitor can bind inside another's verify/close window (Windows).

    POSIX: exclusive ``flock`` on the file resolved by
    :func:`_lock_file_name` inside the validated directory chain of
    :func:`_lock_directory` — kernel-atomic acquisition, released
    automatically when the process exits or the fd closes (crash-safe;
    no stale locks). The lock file is **never** unlinked while any
    process could hold or acquire it (unlinking would split the lock
    domain across inodes); creation/open is hardened per
    :func:`_open_lock_file` (``dir_fd``-relative, no symlink following,
    0600, regular-file + ownership validation, fail closed — as is the
    full directory trust chain and any missing ``O_NOFOLLOW``/
    ``O_DIRECTORY`` flag).

    Windows: kernel named mutex (round 6) — ``CreateMutexW``/
    ``WaitForSingleObject`` on :func:`_mutex_name`. Qt's Windows
    ``listen()`` is **not** exclusive (no ``FILE_FLAG_FIRST_PIPE_INSTANCE``,
    ``PIPE_UNLIMITED_INSTANCES`` — qtbase qlocalserver_win.cpp), so the
    old documented no-op rested on a false premise: two racers could both
    bind and the confirm step was nondeterministic. The mutex restores
    the same serialization the flock provides on POSIX; ownership is
    released on process exit/crash (``WAIT_ABANDONED`` is treated as
    acquired). Round 7: the mutex name is **always** ``Global\`` with
    no session-local fallback — the endpoint lives in the machine-wide
    ``\\.\pipe\`` namespace, so any Global-creation failure fails
    closed (``endpoint_lock_unavailable:*``) instead of silently
    splitting the lock domain per session. The mechanism follows the
    real platform (``sys.platform``), not the ``_is_windows()`` policy
    seam, so Windows-policy unit tests can still run on POSIX CI.

    Reentrancy: POSIX flock self-deadlocks on re-acquisition (per open
    file description); the Windows mutex is thread-recursive but is held
    exactly once per path anyway. Each code path acquires at most once
    and never nests (elect -> ``_bind_and_claim`` OR ``_run_primary``
    OR teardown).
    """
    if sys.platform == "win32":
        with _endpoint_lock_windows(name):
            yield
        return
    filename = _lock_file_name(name)
    dir_fd = _lock_directory()
    try:
        fd = _open_lock_file(filename, dir_fd)
    finally:
        os.close(dir_fd)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def linux_peer_pid(sock: QLocalSocket) -> int | None:
    """Return the server PID behind *sock* via SO_PEERCRED (Linux only).

    Used to detect that another process owns the endpoint we believed
    ours (Qt 6.12 listen/close blindly unlink paths). Returns None when
    unavailable (non-Linux, or the OS call failed).
    """
    if sys.platform != "linux":
        return None
    try:
        import ctypes

        class UCred(ctypes.Structure):
            _fields_ = [
                ("pid", ctypes.c_int32),
                ("uid", ctypes.c_uint32),
                ("gid", ctypes.c_uint32),
            ]

        fd = sock.socketDescriptor()
        if fd == -1:
            return None
        cred = UCred()
        length = ctypes.c_uint32(ctypes.sizeof(cred))
        libc = ctypes.CDLL("libc.so.6", use_last_error=True)
        if libc.getsockopt(fd, 1, 17, ctypes.byref(cred), ctypes.byref(length)) != 0:
            return None  # SOL_SOCKET=1, SO_PEERCRED=17
        return int(cred.pid)
    except Exception:
        return None


def windows_peer_pid(sock: QLocalSocket) -> int | None:
    """Return the server PID behind *sock* on Windows (round 6).

    Uses ``GetNamedPipeServerProcessId`` (kernel32, Vista+) on the
    client-side pipe handle — the Windows analogue of ``SO_PEERCRED``:
    after ``connectToServer`` succeeds, the OS reports which process
    owns the pipe instance we connected to. Returns None when
    unavailable (not Windows, invalid handle, or the call failed) so
    callers fail closed, exactly like the POSIX path.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        handle = sock.socketDescriptor()
        if not handle or handle == -1:
            return None
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetNamedPipeServerProcessId.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.ULONG),
        )
        k32.GetNamedPipeServerProcessId.restype = wintypes.BOOL
        pid = wintypes.ULONG()
        if not k32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
            return None
        return int(pid.value)
    except Exception:
        return None


def endpoint_peer_pid(sock: QLocalSocket) -> int | None:
    """Platform-dispatched ownership proof for a connected probe socket.

    Linux: ``SO_PEERCRED`` (server process id). Windows:
    ``GetNamedPipeServerProcessId`` (server process id of the pipe
    instance we connected to). Other platforms / any OS failure:
    None -> callers fail closed (ADR-006).
    """
    if sys.platform == "win32":
        return windows_peer_pid(sock)
    return linux_peer_pid(sock)


def _endpoint_identity(name: str) -> tuple[int, int, int] | None:
    """POSIX identity of the endpoint file for *name* (None if absent).

    Includes size and mtime_ns because inode numbers alone can be
    recycled immediately after unlink+create on the same filesystem.
    """
    path = name if os.path.isabs(name) else os.path.join(tempfile.gettempdir(), name)
    try:
        info = os.lstat(path)
        return (info.st_ino, info.st_size, info.st_mtime_ns)
    except OSError:
        return None


class ProbeOutcome(Enum):
    """Result of connecting to an existing endpoint."""

    CONNECTED = "connected"  # live primary exists
    STALE = "stale"  # reliably absent (Refused / NotFound)
    INCONCLUSIVE = "inconclusive"  # timeout / access / unknown -> fail closed


def _probe(name: str) -> tuple[ProbeOutcome, QLocalSocket | None, str | None]:
    """Connect-probe *name* with no Qt application instance (spike-verified).

    Returns (outcome, connected_socket_or_None, error_name_or_None).
    Only ConnectionRefused/NotFound count as stale evidence; everything
    else is inconclusive and fails closed (S2 plan Rev 4, rule 4).
    """
    sock = QLocalSocket()
    sock.connectToServer(name)
    if sock.waitForConnected(CONNECT_TIMEOUT_MS):
        return ProbeOutcome.CONNECTED, sock, None
    error = sock.error()
    error_name = error.name
    if error in (
        QLocalSocket.LocalSocketError.ConnectionRefusedError,
        QLocalSocket.LocalSocketError.ServerNotFoundError,
    ):
        return ProbeOutcome.STALE, None, error_name
    return ProbeOutcome.INCONCLUSIVE, None, error_name


def _confirm_ownership(
    server: QLocalServer, name: str
) -> tuple[str, QLocalSocket | None]:
    """Verify that *server* owns the endpoint path after ``listen()``.

    Qt 6.12 ``listen()`` unlinks existing paths, so another process may
    re-bind between our probe and our bind (or right after it). A
    self-connection tells us who actually answers at *name*:

    - ``("owned", None)``: a connection reached our server (the
      self-connection in the uncontended case); accepted connections
      are left pending for the wiring to serve, never popped here.
    - ``("lost", socket)``: connected, but not to us — the returned
      socket is attached to the winner (ready for the secondary signal).
    - ``("anomaly", None)``: could not connect right after our own bind
      (unverifiable) — callers fail closed.
    """
    client = QLocalSocket()
    client.connectToServer(name)
    if not client.waitForConnected(CONNECT_TIMEOUT_MS):
        logger.warning(
            "orb_ownership_unverifiable", socket=name, error=client.error().name
        )
        return "anomaly", None
    raw = server.waitForNewConnection(CONNECT_TIMEOUT_MS)
    # PySide6 returns (connected, timedOut)
    accepted = raw[0] if isinstance(raw, tuple) else raw
    if accepted:
        # Round 10: do NOT pop or disconnect the accepted connection.
        # The first pending connection may belong to a racing secondary
        # carrying its show_orb signal — the old nextPendingConnection()
        # + disconnect killed it silently (the intermittent-flake root
        # cause), and an accept that fires before _ServerWiring exists
        # has no newConnection slot yet. Leave everything in Qt's
        # pending list: _ServerWiring's init drain serves it, and
        # Qt-accepted connections survive the step-(b) rebind
        # (close() only drops the listener's unaccepted backlog).
        client.disconnectFromServer()
        return "owned", None
    logger.warning("orb_ownership_lost_at_startup", socket=name)
    return "lost", client


class Role(Enum):
    """Election role for this process."""

    PRIMARY = "primary"
    SECONDARY = "secondary"
    FAILED = "failed"


@dataclass
class ElectionResult:
    """Outcome of the single-instance election."""

    role: Role
    mode: str = ""  # primary | recovered | secondary | failed
    reason: str | None = None
    server: QLocalServer | None = None
    signal_ok: bool = False
    elapsed_ms: float = 0.0


def _make_server() -> QLocalServer:
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    return server


def _send_show_orb(sock: QLocalSocket) -> tuple[bool, float, str | None]:
    """Send the show_orb frame on a connected socket.

    Completion is verified via ``bytesToWrite() == 0`` (spike finding 3),
    not solely via ``waitForBytesWritten()``'s return value.
    """
    start = time.perf_counter()
    sock.write(encode_frame(CMD_SHOW_ORB))
    sock.flush()
    if sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
        sock.waitForBytesWritten(SEND_TIMEOUT_MS)
    # Round 10: bytesToWrite()==0 alone also holds for a socket whose
    # peer is already gone (a failed/discarded write queues nothing),
    # which falsely reported success after the primary's startup rebind
    # dropped the connection — and it suppressed the retry that would
    # have healed it. Require a live connection as well.
    sent = (
        sock.bytesToWrite() == 0
        and sock.state() == QLocalSocket.LocalSocketState.ConnectedState
    )
    if sent:
        error = None
    elif sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
        error = "disconnected"
    else:
        error = sock.errorString()
    return sent, (time.perf_counter() - start) * 1000, error


def _complete_secondary(
    sock: QLocalSocket, name: str, start: float
) -> ElectionResult:
    """Confirmed live primary: create QCoreApplication (never QApplication)
    and deliver the signal within the <=300 ms fast path."""
    if QCoreApplication.instance() is None:
        QCoreApplication(["pc-agent"])
    sent, send_ms, error = _send_show_orb(sock)
    if not sent and sys.platform == "win32":
        # Windows named pipes are created with a zero-byte buffer
        # (qtbase qlocalserver_win.cpp: BUFSIZE 0): a write completes
        # only when the reader consumes it. Two failure shapes (round
        # 11, root-caused from the round-10 Windows race failure):
        # (1) the primary has not reached its event loop yet — its
        # QApplication cold start outlasts the <=300 ms fast-path
        # attempts (both timed out with the connection healthy,
        # errorString "Unknown error"): the queued write completes the
        # moment the primary reads, so KEEP WAITING on a live
        # connection instead of abandoning it;
        # (2) the pre-rebind listener was closed under us by step (b):
        # the connection is dead — reconnect to the post-rebind
        # endpoint and write again (round-6 W6).
        # Total wait is bounded by SIGNAL_DELIVERY_BUDGET_MS; when the
        # primary is already reading the first write completes in
        # milliseconds and none of this slow path runs. Success-path
        # timing (and POSIX behavior) are unchanged; show_orb is
        # idempotent so a late-completing first frame is harmless.
        deadline = time.perf_counter() + SIGNAL_DELIVERY_BUDGET_MS / 1000.0
        while not sent and time.perf_counter() < deadline:
            if sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
                # Live connection with data queued: wait for the reader.
                sock.waitForBytesWritten(SEND_TIMEOUT_MS)
                if (
                    sock.bytesToWrite() == 0
                    and sock.state()
                    == QLocalSocket.LocalSocketState.ConnectedState
                ):
                    sent, error = True, None
                else:
                    error = "delivery_timeout"
            else:
                # Connection died (typically the step-(b) rebind):
                # fresh connection, write again.
                with contextlib.suppress(Exception):
                    sock.disconnectFromServer()
                outcome, fresh, probe_error = _probe(name)
                if outcome is ProbeOutcome.CONNECTED and fresh is not None:
                    sock = fresh
                    retried, retry_ms, retry_error = _send_show_orb(fresh)
                    send_ms += retry_ms
                    sent, error = retried, retry_error
                else:
                    # Cannot reach the primary at all: fail closed with
                    # a machine-readable signal_send_failed:<error>.
                    error = probe_error or "reconnect_failed"
                    break
    with contextlib.suppress(Exception):
        sock.disconnectFromServer()
    elapsed_ms = (time.perf_counter() - start) * 1000
    if sent:
        logger.info(
            "orb_signal_sent",
            socket=name,
            elapsed_ms=round(elapsed_ms, 1),
            send_ms=round(send_ms, 1),
        )
        return ElectionResult(
            Role.SECONDARY, mode="secondary", signal_ok=True, elapsed_ms=elapsed_ms
        )
    reason = f"signal_send_failed:{error}"
    logger.error(
        "orb_signal_failed",
        socket=name,
        error=error,
        elapsed_ms=round(elapsed_ms, 1),
    )
    return ElectionResult(
        Role.SECONDARY,
        mode="secondary",
        signal_ok=False,
        reason=reason,
        elapsed_ms=elapsed_ms,
    )


def _fail(reason: str, error: str | None = None) -> ElectionResult:
    logger.error("orb_single_instance_failed", reason=reason, error=error)
    return ElectionResult(Role.FAILED, mode="failed", reason=reason)


def flush_and_exit(code: int) -> NoReturn:
    """Flush logs and exit without running Qt/Python destructors.

    Qt 6.12 POSIX ``QLocalServer.close()`` and the destructor **blindly
    unlink the endpoint path**: a process that lost — or cannot prove it
    won — the endpoint must never run them, or it would delete the
    winner's live endpoint (ADR-006). ``os._exit`` skips all
    destructors; ``logging.shutdown`` flushes the JSON log first.
    """
    with contextlib.suppress(Exception):
        logging.shutdown()
    os._exit(code)


def _claim_primary(
    server: QLocalServer, name: str, start: float, mode: str
) -> ElectionResult:
    """Ownership-confirm a freshly bound server before declaring primary.

    When the confirm reports ``lost``/``anomaly`` the server has already
    listened, so returning normally would let the caller drop it and run
    the blind-unlinking destructor (ADR-006). Those paths therefore
    signal the winner (when known) and leave via :func:`flush_and_exit`
    instead of returning.
    """
    status, thief = _confirm_ownership(server, name)
    if status == "owned":
        if mode == "recovered":
            logger.info("orb_single_instance_recovered", socket=name)
        return ElectionResult(Role.PRIMARY, mode=mode, server=server)
    if status == "lost" and thief is not None:
        # Lost the bind race: the winner owns the path -> signal it, then
        # exit without destructors (never close()/GC this server).
        result = _complete_secondary(thief, name, start)
        code = 0 if result.signal_ok else 1
        logger.info(
            "orb_ownership_yield",
            socket=name,
            reason="lost_bind_race",
            exit_code=code,
        )
        flush_and_exit(code)
    _fail("ownership_unverifiable")
    flush_and_exit(1)


def _guard_r(name: str, start: float) -> ElectionResult:
    """POSIX Guard-R for the rare AddressInUse branch (Rev 4 rules 1-5).

    Evidence: in-use listen error + Refused/NotFound re-probe + unchanged
    inode identity; at most one removal and one listen retry.
    """
    identity_first = _endpoint_identity(name)
    outcome2, sock2, error_name2 = _probe(name)
    if outcome2 is ProbeOutcome.CONNECTED and sock2 is not None:
        return _complete_secondary(sock2, name, start)
    if outcome2 is not ProbeOutcome.STALE:
        return _fail(f"probe_inconclusive_after_stale:{error_name2}", error_name2)
    identity_second = _endpoint_identity(name)
    if identity_second is None:
        # Endpoint vanished on its own; nothing to remove - just retry.
        retry = _make_server()
        if retry.listen(name):
            return _claim_primary(retry, name, start, "recovered")
        return _fail("retry_listen_failed", retry.serverError().name)
    if identity_first is None or identity_second != identity_first:
        return _fail("stale_identity_changed")

    # Removal budget: exactly one removal per process (R4), own stale target.
    QLocalServer.removeServer(name)
    retry = _make_server()
    if retry.listen(name):
        return _claim_primary(retry, name, start, "recovered")

    if retry.serverError() == SocketError.AddressInUseError:
        # Someone else won the race after our removal -> detect, don't remove.
        outcome3, sock3, error_name3 = _probe(name)
        if outcome3 is ProbeOutcome.CONNECTED and sock3 is not None:
            return _complete_secondary(sock3, name, start)
        return _fail(f"retry_probe_{outcome3.value}", error_name3)
    return _fail("retry_listen_failed", retry.serverError().name)


def elect(name: str) -> ElectionResult:
    """Run the single-instance election for endpoint *name*.

    Probe-first sequence (ADR-006): Qt 6.12 ``listen()`` silently unlinks
    any existing path (including a live endpoint), so the only way to
    honor "never disturb a live primary" is to probe before listening.
    The unlocked probe is only a fast path (secondary <=300 ms, no lock
    contention); the bind itself always runs through
    :func:`_bind_and_claim`, which serializes re-probe -> ``listen`` ->
    claim under :func:`endpoint_lock`. The AddressInUseGuard-R and
    Windows fail-closed rules are unchanged.
    """
    start = time.perf_counter()

    outcome, sock, error_name = _probe(name)
    if outcome is ProbeOutcome.CONNECTED and sock is not None:
        # Live primary: fast path (<=300 ms), never listen, never remove.
        return _complete_secondary(sock, name, start)
    if outcome is ProbeOutcome.INCONCLUSIVE:
        # Rule 4: do not listen either - binding could steal an
        # unreachable-but-live endpoint.
        return _fail(f"probe_inconclusive:{error_name}", error_name)

    # Stale evidence (Refused / NotFound) -> bind under exclusion.
    return _bind_and_claim(name, start)


def _bind_and_claim(name: str, start: float) -> ElectionResult:
    """Locked bind path: re-probe, listen and claim under exclusion.

    Caller context: reached from :func:`elect` with stale outside-probe
    evidence (or directly by tests exercising the real contention path).
    Holding :func:`endpoint_lock` makes the re-probe authoritative — a
    competitor that bound since the outside probe is observed here and
    downgraded to secondary — and prevents any participant's ``listen``
    from landing inside another process's verify/close window.
    """
    with endpoint_lock(name):
        outcome, sock, error_name = _probe(name)
        if outcome is ProbeOutcome.CONNECTED and sock is not None:
            # Bound by someone else while we waited for the lock.
            return _complete_secondary(sock, name, start)
        if outcome is ProbeOutcome.INCONCLUSIVE:
            return _fail(f"probe_inconclusive_locked:{error_name}", error_name)

        server = _make_server()
        if server.listen(name):
            return _claim_primary(server, name, start, "primary")

        error = server.serverError()
        if error == SocketError.AddressInUseError:
            if _is_windows():
                # Rev 4 rule 2: Windows never removes an endpoint on probes.
                # Contradictory state (probe stale + listen in-use) = race or
                # anomaly -> one re-probe for a live winner, else fail closed.
                outcome2, sock2, error_name2 = _probe(name)
                if outcome2 is ProbeOutcome.CONNECTED and sock2 is not None:
                    return _complete_secondary(sock2, name, start)
                return _fail("windows_stale_recovery_unsupported", error_name2)
            return _guard_r(name, start)
        # Non-in-use listen failure (missing dir, permissions, ...): rule 1/2.
        return _fail("not_in_use_no_recovery", error.name)
