"""Credential stores, opaque refs and pre-flight resolution (S1 — S0-06).

Three stores (S0-06 §3), selection dependency-injected — tests never
touch a real store:

- :class:`WindowsCredentialManager` — production, Windows, any
  environment; ``ctypes`` against ``advapi32`` (no pywin32), mirroring
  the proven pattern in ``ui/single_instance.py``.
- :class:`FileCredentialStore` — development only, non-Windows:
  ``<config dir>/credentials.json`` with 0600 semantics; refused with
  ``CredentialStoreError`` in production (and on Windows).
- :class:`InMemoryCredentialStore` — tests; zero filesystem access.

Pre-flight (:meth:`CredentialService.preflight`) distinguishes
*genuinely missing* credentials (``CredentialNotFoundError`` →
``credential_missing``, re-entry required) from *transient read
failures* (``CredentialReadError`` → retry/backoff, never marked
missing; N consecutive failures → ``CredentialStoreUnavailableError``).
Either way: **zero network traffic** — resolution happens before any
HTTP (S0-06 §7).

Secrets never appear in config, logs, exceptions or events — only
opaque ``cred_<uuid4>`` refs (S0-06 §2).
"""

from __future__ import annotations

import abc
import contextlib
import json
import os
import re
import sys
import tempfile
import uuid
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any, Literal

import structlog

from pc_agent.config.settings import app_config_dir
from pc_agent.providers.errors import (
    CredentialError,
    CredentialNotFoundError,
    CredentialReadError,
    CredentialStoreError,
    CredentialStoreUnavailableError,
)

__all__ = [
    "CRED_REF_PATTERN",
    "CredentialService",
    "CredentialStore",
    "FileCredentialStore",
    "InMemoryCredentialStore",
    "WindowsCredentialManager",
    "generate_credential_ref",
    "is_valid_credential_ref",
    "select_credential_store",
]

logger = structlog.get_logger(__name__)

#: Opaque reference format (S0-06 §2) — no provider/host/secret material.
CRED_REF_PATTERN: re.Pattern[str] = re.compile(r"^cred_[0-9a-f]{32}$")

_FILE_STORE_NAME = "credentials.json"
_TARGET_PREFIX = "PCAgent/providers/"

# Windows Credential Manager constants (winuser.h / wincred.h).
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
# ERROR_NOT_FOUND (winerror.h = 1168, "Element not found"): what CredReadW,
# CredDeleteW and CredEnumerateW return for an absent credential. Do NOT
# confuse it with ERROR_FILE_NOT_FOUND (2). Value 2 was a defect (round 7):
# absence was reported as a read failure on real Windows.
_ERROR_NOT_FOUND = 1168

import ctypes  # noqa: E402  (module-level struct defs are cross-platform)

_DWORD = ctypes.c_uint32
_LPWSTR = ctypes.c_wchar_p
_LPBYTE = ctypes.POINTER(ctypes.c_ubyte)


class _Filetime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", _DWORD), ("dwHighDateTime", _DWORD)]


class _CredentialW(ctypes.Structure):
    """CREDENTIALW — laid out with stdlib ctypes so the struct is
    importable on every platform; only the advapi32 calls are Windows-
    guarded (narrowed via ``sys.platform`` for mypy win32/native)."""

    _fields_ = [
        ("Flags", _DWORD),
        ("Type", _DWORD),
        ("TargetName", _LPWSTR),
        ("Comment", _LPWSTR),
        ("LastWritten", _Filetime),
        ("CredentialBlobSize", _DWORD),
        ("CredentialBlob", _LPBYTE),
        ("Persist", _DWORD),
        ("AttributeCount", _DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", _LPWSTR),
        ("UserName", _LPWSTR),
    ]


_cred_api_cache: Any = None


def _last_error() -> int:
    """GetLastError() on Windows; 0 elsewhere (never called off-Windows)."""
    if sys.platform == "win32":
        return ctypes.get_last_error()
    return 0


def _require_windows() -> None:
    if sys.platform != "win32":
        raise CredentialStoreError("Windows Credential Manager requires Windows")


def _cred_api() -> Any:
    """advapi32 with Cred* signatures bound (cached; Windows only)."""
    global _cred_api_cache
    _require_windows()
    if _cred_api_cache is None:
        if sys.platform != "win32":  # pragma: no cover — guarded by _require_windows
            raise CredentialStoreError("Windows Credential Manager requires Windows")
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CredentialW), _DWORD]
        advapi32.CredWriteW.restype = ctypes.c_int
        advapi32.CredReadW.argtypes = [_LPWSTR, _DWORD, _DWORD, ctypes.POINTER(ctypes.c_void_p)]
        advapi32.CredReadW.restype = ctypes.c_int
        advapi32.CredDeleteW.argtypes = [_LPWSTR, _DWORD, _DWORD]
        advapi32.CredDeleteW.restype = ctypes.c_int
        advapi32.CredEnumerateW.argtypes = [
            _LPWSTR,
            _DWORD,
            ctypes.POINTER(_DWORD),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        advapi32.CredEnumerateW.restype = ctypes.c_int
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None
        _cred_api_cache = advapi32
    return _cred_api_cache


def generate_credential_ref() -> str:
    """Mint a fresh opaque ref: ``cred_<uuid4 hex>`` (S0-06 §2)."""
    return f"cred_{uuid.uuid4().hex}"


def is_valid_credential_ref(ref: str) -> bool:
    return bool(CRED_REF_PATTERN.fullmatch(ref))


def _check_ref(ref: str) -> None:
    if not is_valid_credential_ref(ref):
        raise CredentialError("malformed credential_ref", ref=ref)


class CredentialStore(abc.ABC):
    """Store boundary — callers hold refs, never values (S0-06 §1)."""

    @abc.abstractmethod
    def store(self, ref: str, secret: str) -> None:
        """Persist/overwrite the secret for *ref* (rotation = same ref)."""

    @abc.abstractmethod
    def load(self, ref: str) -> str | None:
        """Return the secret, ``None`` if genuinely absent.

        Transient failures raise :class:`CredentialReadError` — absence
        and unavailability are distinct outcomes (S0-06 §7).
        """

    @abc.abstractmethod
    def delete(self, ref: str) -> None:
        """Remove the secret; absent ref is a no-op."""

    @abc.abstractmethod
    def list_refs(self) -> list[str]:
        """All refs in the store (for orphan reporting — never auto-delete)."""


class InMemoryCredentialStore(CredentialStore):
    """Test store: zero filesystem/CredMan access (S0-06 §3)."""

    def __init__(self, *, fail_next_reads: int = 0) -> None:
        self._data: dict[str, str] = {}
        self._fail_next_reads = fail_next_reads

    def store(self, ref: str, secret: str) -> None:
        _check_ref(ref)
        self._data[ref] = secret

    def load(self, ref: str) -> str | None:
        _check_ref(ref)
        if self._fail_next_reads > 0:
            self._fail_next_reads -= 1
            raise CredentialReadError("injected transient read failure", ref=ref)
        return self._data.get(ref)

    def delete(self, ref: str) -> None:
        _check_ref(ref)
        self._data.pop(ref, None)

    def list_refs(self) -> list[str]:
        return sorted(self._data)


class FileCredentialStore(CredentialStore):
    """Development file store: ``<config dir>/credentials.json``, 0600,
    atomic writes. Development-only — production refuses it (S0-06 §3)."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        environment: Literal["development", "production"] = "development",
        platform: str | None = None,
    ) -> None:
        current_platform = sys.platform if platform is None else platform
        if current_platform == "win32":
            raise CredentialStoreError(
                "FileCredentialStore is not available on Windows — "
                "production uses WindowsCredentialManager (S0-06 §3)"
            )
        if environment != "development":
            raise CredentialStoreError(
                "FileCredentialStore is development-only; "
                "production requires WindowsCredentialManager (S0-06 §3)"
            )
        self._path = path if path is not None else app_config_dir() / _FILE_STORE_NAME

    @property
    def path(self) -> Path:
        return self._path

    def _read(self) -> dict[str, str]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise CredentialReadError(f"credential file unreadable: {exc}") from exc
        try:
            data = json.loads(raw)
            credentials = data["credentials"]
            if not isinstance(credentials, dict):
                raise TypeError("credentials must be an object")
            return {str(k): str(v) for k, v in credentials.items()}
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise CredentialReadError("credential file corrupt") from exc

    def _write(self, credentials: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": 1, "credentials": credentials}, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".credentials-", suffix=".tmp", dir=self._path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
            with contextlib.suppress(OSError):
                os.chmod(self._path, 0o600)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise

    def store(self, ref: str, secret: str) -> None:
        _check_ref(ref)
        credentials = self._read()
        credentials[ref] = secret
        self._write(credentials)

    def load(self, ref: str) -> str | None:
        _check_ref(ref)
        return self._read().get(ref)

    def delete(self, ref: str) -> None:
        _check_ref(ref)
        credentials = self._read()
        if ref in credentials:
            del credentials[ref]
            self._write(credentials)

    def list_refs(self) -> list[str]:
        return sorted(self._read())


class WindowsCredentialManager(CredentialStore):
    """Production store via advapi32 Cred* APIs (S0-06 §3).

    Target name ``PCAgent/providers/<ref>``, ``CRED_TYPE_GENERIC``; the
    comment field holds non-secret metadata only; ``UserName`` carries
    the opaque ref (safe to display). No pywin32 dependency.
    """

    def __init__(self) -> None:
        _require_windows()  # fail fast at construction

    @staticmethod
    def _target(ref: str) -> str:
        return f"{_TARGET_PREFIX}{ref}"

    @staticmethod
    def _ref_from_target(target: str) -> str | None:
        if not target.startswith(_TARGET_PREFIX):
            return None
        return target[len(_TARGET_PREFIX) :]

    def store(self, ref: str, secret: str) -> None:
        _check_ref(ref)
        _require_windows()
        api = _cred_api()
        blob = secret.encode("utf-8")
        buffer = ctypes.create_string_buffer(blob, len(blob))
        created = date.today().isoformat()
        comment = f"PC Agent provider credential (created {created})"
        credential = _CredentialW()
        credential.Type = _CRED_TYPE_GENERIC
        credential.TargetName = self._target(ref)
        credential.Comment = comment
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(buffer, _LPBYTE)
        credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = ref
        if not api.CredWriteW(ctypes.byref(credential), 0):
            error = _last_error()
            raise CredentialError(
                f"CredWriteW failed (winerror={error}); previous secret left intact", ref=ref
            )

    def load(self, ref: str) -> str | None:
        _check_ref(ref)
        _require_windows()
        api = _cred_api()
        pointer = ctypes.c_void_p()
        if not api.CredReadW(self._target(ref), _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            error = _last_error()
            if error == _ERROR_NOT_FOUND:
                return None
            raise CredentialReadError(f"CredReadW failed (winerror={error})", ref=ref)
        try:
            credential = ctypes.cast(pointer, ctypes.POINTER(_CredentialW)).contents
            size = int(credential.CredentialBlobSize)
            if size == 0 or not credential.CredentialBlob:
                return ""
            raw = ctypes.string_at(credential.CredentialBlob, size)
        finally:
            api.CredFree(pointer)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            # Never include the blob or any byte of it in the error.
            raise CredentialReadError("credential blob is not valid UTF-8", ref=ref) from None

    def delete(self, ref: str) -> None:
        _check_ref(ref)
        _require_windows()
        api = _cred_api()
        if not api.CredDeleteW(self._target(ref), _CRED_TYPE_GENERIC, 0):
            error = _last_error()
            if error == _ERROR_NOT_FOUND:
                return
            raise CredentialError(f"CredDeleteW failed (winerror={error})", ref=ref)

    def list_refs(self) -> list[str]:
        _require_windows()
        api = _cred_api()
        count = _DWORD(0)
        array = ctypes.c_void_p()
        filter_pattern = f"{_TARGET_PREFIX}*"
        if not api.CredEnumerateW(filter_pattern, 0, ctypes.byref(count), ctypes.byref(array)):
            error = _last_error()
            if error == _ERROR_NOT_FOUND:
                return []
            raise CredentialReadError(f"CredEnumerateW failed (winerror={error})")
        refs: list[str] = []
        try:
            pointers = ctypes.cast(array, ctypes.POINTER(ctypes.POINTER(_CredentialW)))
            for index in range(count.value):
                entry = pointers[index]
                if not entry:
                    continue
                target = entry.contents.TargetName or ""
                ref = self._ref_from_target(target)
                if ref is not None and is_valid_credential_ref(ref):
                    refs.append(ref)
        finally:
            api.CredFree(array)
        return sorted(refs)


class CredentialService:
    """Ref-facing service: creation, rotation, pre-flight, reconciliation.

    Rotation overwrites in place — the ref is stable, config untouched
    (S0-06 §4). Pre-flight distinguishes missing vs transient per the
    §7 state machine; events carry refs only, never secrets.
    """

    def __init__(self, store: CredentialStore, *, unavailable_threshold: int = 3) -> None:
        if unavailable_threshold < 1:
            raise ValueError("unavailable_threshold must be >= 1")
        self._store = store
        self._unavailable_threshold = unavailable_threshold
        self._consecutive_read_failures = 0

    @property
    def store(self) -> CredentialStore:
        return self._store

    @property
    def consecutive_read_failures(self) -> int:
        return self._consecutive_read_failures

    def create(self, secret: str) -> str:
        """Mint a ref and store the secret; returns the new ref."""
        if not secret:
            raise CredentialError("refusing to store an empty secret")
        ref = generate_credential_ref()
        self._store.store(ref, secret)
        return ref

    def rotate(self, ref: str, secret: str) -> None:
        """Overwrite in place — ref stable; failed write leaves the old
        secret intact (store raises, never partial state — S0-06 §4)."""
        _check_ref(ref)
        if not secret:
            raise CredentialError("refusing to store an empty secret", ref=ref)
        self._store.store(ref, secret)

    def read(self, ref: str) -> str | None:
        """Return the stored secret, or ``None`` if absent.

        Narrow by design: used only to keep the previous secret during a key
        replacement, so it can be restored if the configuration save fails
        (F1). It does not touch the transient-failure counter used by
        :meth:`preflight`. The value must never be logged or shown.
        """
        _check_ref(ref)
        return self._store.load(ref)

    def delete(self, ref: str) -> None:
        _check_ref(ref)
        self._store.delete(ref)

    def list_refs(self) -> list[str]:
        return self._store.list_refs()

    def preflight(self, ref: str) -> str:
        """Resolve *ref* before any HTTP (S0-06 §7).

        Returns the secret for transport binding. Raises:
        - ``CredentialError`` — malformed ref (config bug, not missing);
        - ``CredentialNotFoundError`` — genuinely absent (re-entry);
        - ``CredentialReadError`` / ``CredentialStoreUnavailableError``
          — transient store trouble (retry/backoff; never marked
          missing; N consecutive failures escalate).
        """
        _check_ref(ref)
        try:
            secret = self._store.load(ref)
        except CredentialReadError as exc:
            self._consecutive_read_failures += 1
            if self._consecutive_read_failures >= self._unavailable_threshold:
                logger.warning(
                    "credential_store_unavailable",
                    ref=ref,
                    consecutive_failures=self._consecutive_read_failures,
                )
                raise CredentialStoreUnavailableError(
                    f"credential store unavailable after "
                    f"{self._consecutive_read_failures} consecutive read failures",
                    ref=ref,
                ) from exc
            raise
        if secret is None:
            logger.warning("provider_credential_missing", ref=ref)  # ref only — no secret
            raise CredentialNotFoundError("credential not found", ref=ref)
        self._consecutive_read_failures = 0
        return secret

    def find_dangling(self, config_refs: Iterable[str]) -> list[str]:
        """Config refs with no credential on this machine (reported —
        connection → ``credential_missing``; never auto-deleted)."""
        dangling: list[str] = []
        for ref in sorted(set(config_refs)):
            try:
                if self._store.load(ref) is None:
                    dangling.append(ref)
            except CredentialReadError:
                continue  # transient — cannot claim missing
        return dangling

    def find_orphans(self, config_refs: Iterable[str]) -> list[str]:
        """Store refs absent from config — reported, never auto-deleted
        (a user may have intentionally kept a key — S0-06 §4)."""
        configured = set(config_refs)
        return [ref for ref in self._store.list_refs() if ref not in configured]


def select_credential_store(
    *,
    environment: Literal["development", "production"],
    platform: str | None = None,
) -> CredentialStore:
    """Dependency-injected store selection (S0-06 §3).

    Windows → :class:`WindowsCredentialManager` (any environment);
    non-Windows + development → :class:`FileCredentialStore`; anything
    else → ``CredentialStoreError`` (no production-grade store here).
    """
    current_platform = sys.platform if platform is None else platform
    if current_platform == "win32":
        return WindowsCredentialManager()
    if environment == "development":
        return FileCredentialStore(environment=environment, platform=current_platform)
    raise CredentialStoreError(
        "no credential store for this environment: the file store is "
        "development-only and Windows Credential Manager requires Windows (S0-06 §3)"
    )
