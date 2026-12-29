"""Regression tests for the Windows SID lookup used in the ORB socket name.

The Windows branch cannot run on POSIX. Its real behaviour is covered by the
``win32`` test below, which runs on the user's Windows machine. Off Windows,
the function must return None without touching ctypes.windll.
"""

from __future__ import annotations

import re
import sys

import pytest

from pc_agent.ui import single_instance

SID_PATTERN = re.compile(r"^S-1-\d+(-\d+)+$")


def test_windows_sid_is_none_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":
        pytest.skip("Windows-only path; covered by test_windows_sid_resolves")
    assert single_instance._windows_sid() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only SID lookup")
def test_windows_sid_resolves_to_string_sid() -> None:
    sid = single_instance._windows_sid()
    assert sid is not None, "SID lookup failed; ORB would use the hash fallback"
    assert SID_PATTERN.match(sid), sid


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only SID lookup")
def test_identity_suffix_uses_sid_not_fallback() -> None:
    sid = single_instance._windows_sid()
    assert sid is not None
    assert single_instance._identity_suffix() == sid
