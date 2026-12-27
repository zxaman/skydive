"""S1 — Windows Credential Manager smoke test (S0-06 §3, §9).

Runs only on Windows. On any other platform the whole module is skipped,
so a skip here is NOT Windows verification. Uses a unique throwaway ref
and always deletes it.
"""

from __future__ import annotations

import sys

import pytest

from pc_agent.providers.credentials import (
    CredentialService,
    WindowsCredentialManager,
    generate_credential_ref,
)
from pc_agent.providers.errors import CredentialNotFoundError

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows Credential Manager smoke test — requires Windows (not executed off-Windows)",
)


def test_credman_round_trip_rotate_and_delete() -> None:
    service = CredentialService(WindowsCredentialManager())
    ref = generate_credential_ref()
    try:
        service.store.store(ref, "smoke-initial-value")
        assert service.preflight(ref) == "smoke-initial-value"
        service.rotate(ref, "smoke-rotated-value")
        assert service.preflight(ref) == "smoke-rotated-value"
        assert ref in service.list_refs()
    finally:
        service.store.delete(ref)
    with pytest.raises(CredentialNotFoundError):
        service.preflight(ref)
