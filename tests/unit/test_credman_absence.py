"""Credential Manager absence semantics (S0-06 §7), exercised without Windows.

The Cred* calls are replaced by a stub that reports ``ERROR_NOT_FOUND`` (1168),
the code Windows returns for an absent credential. This pins the absent path
on every platform; the real-store round trip is still in
``test_provider_windows_credman.py`` and runs only on Windows.
"""

from __future__ import annotations

from typing import Any

import pytest

from pc_agent.providers import credentials as cred
from pc_agent.providers.errors import CredentialError, CredentialReadError

_REF = "cred_" + "a" * 32


class _StubApi:
    """Stand-in for advapi32: every read, delete and enumerate fails with ``code``."""

    def __init__(self, code: int) -> None:
        self._code = code
        self.calls: list[str] = []

    def CredReadW(self, *args: Any) -> int:
        self.calls.append("CredReadW")
        return 0

    def CredDeleteW(self, *args: Any) -> int:
        self.calls.append("CredDeleteW")
        return 0

    def CredEnumerateW(self, *args: Any) -> int:
        self.calls.append("CredEnumerateW")
        return 0

    def last_error(self) -> int:
        return self._code


@pytest.fixture
def windows_stub(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Make the Windows code path run on any OS, with a configurable error code."""

    def install(code: int) -> _StubApi:
        api = _StubApi(code)
        monkeypatch.setattr(cred, "_require_windows", lambda: None)
        monkeypatch.setattr(cred, "_cred_api", lambda: api)
        monkeypatch.setattr(cred, "_last_error", api.last_error)
        return api

    return install


def test_not_found_constant_is_winerror_1168() -> None:
    assert cred._ERROR_NOT_FOUND == 1168
    assert cred._ERROR_NOT_FOUND != 2  # ERROR_FILE_NOT_FOUND, the old wrong value


def test_load_of_absent_credential_returns_none(windows_stub: Any) -> None:
    windows_stub(1168)
    assert cred.WindowsCredentialManager().load(_REF) is None


def test_delete_of_absent_credential_is_a_no_op(windows_stub: Any) -> None:
    windows_stub(1168)
    cred.WindowsCredentialManager().delete(_REF)  # must not raise


def test_list_refs_with_no_credentials_is_empty(windows_stub: Any) -> None:
    windows_stub(1168)
    assert cred.WindowsCredentialManager().list_refs() == []


def test_load_other_error_still_raises_read_failure(windows_stub: Any) -> None:
    """ERROR_ACCESS_DENIED (5) is unavailability, not absence: it must not read as None."""
    windows_stub(5)
    with pytest.raises(CredentialReadError, match="winerror=5"):
        cred.WindowsCredentialManager().load(_REF)


def test_delete_other_error_still_raises(windows_stub: Any) -> None:
    windows_stub(5)
    with pytest.raises(CredentialError, match="winerror=5"):
        cred.WindowsCredentialManager().delete(_REF)


def test_old_wrong_code_2_is_not_treated_as_absent(windows_stub: Any) -> None:
    """Regression for round 7: winerror 2 must not be mistaken for absence."""
    windows_stub(2)
    with pytest.raises(CredentialReadError, match="winerror=2"):
        cred.WindowsCredentialManager().load(_REF)
