# Report B — Microphone button: root cause, phase placement, and status

**Status:** analysis only. No microphone code was written. The button stays disabled.
**Branch:** `arena/83f5be34-skydive`. **Date:** 2026-12-30.

## 1. Trace (read-only, Linux sandbox)

| Layer | Location | Finding |
|---|---|---|
| UI | `src/pc_agent/ui/orb_panel.py` (~lines 277–293, `btnMicrophone`) | Button is created **disabled**, with tooltip "Voice input is not available in this build". No click handler is connected |
| Controller | none | No microphone controller exists |
| Backend | `src/pc_agent/voice/__init__.py` | Docstring only, names Phase 8. No audio code |
| Dependencies | `pyproject.toml` | No audio, speech or device library |
| Config | none | No microphone setting, permission or device model |

**Root-cause category: missing implementation (intentional).** The button is not broken. The feature is
not implemented, and the UI says so. There is no permission, device, Windows audio or capture failure,
because no capture code runs.

## 2. Phase placement

- ADR-008 D9 names microphone capture as a future local component (Phases 5–8).
- `PROJECT_STATUS.md` lists Phase 8 voice intelligence as "Not started".
- Phase 3 (provider configuration, credentials, transport, capability registry, selection and
  failover; ADR-008 D10) has no voice scope.
- Earlier owner decision: microphone stays disabled and in Phase 8.
- Proposed on 2026-12-30 (OD-19 to OD-22, not approved): an earlier milestone **M5b — Push-to-Talk** between M5 and M6,
  with written responses only and no TTS. See [voice proposal](../roadmap/VOICE-PUSH-TO-TALK-PROPOSAL.md). If approved,
  this section's phase placement changes. Until then the microphone stays disabled.

Enabling the button now would violate the phase boundary and the owner decision. It would also
imply a capability that does not exist.

## 3. Requirements for a future implementation (not started; proposal in the voice document)

- **Local capture.** Windows microphone access through a local component. Raw audio is not sent
  externally by default.
- **Any transcription** (local or remote) follows the configured provider, privacy and consent rules.
  No provider receives audio without an explicit, recorded consent for that provider.
- **State model.** Microphone state (unavailable, permission denied, no device, idle, listening,
  cancelled, error) is separate from provider readiness and from task state.
- **Tests (when implemented):** permission-denied, no-device, success, cancellation and error paths.
  Mocked tests do not count as evidence of real capture.
- **Windows verification:** owner-run steps on a real Windows PC, reported separately from Linux results.
- **No placeholder.** No fake "listening" state, no fake transcript, and no audio dependency until
  Phase 8 is approved.

## 4. Files changed in this round

None for the microphone. The button remains disabled with its existing tooltip.

## 5. Tests and verification

- Mocked tests: none added for the microphone (nothing to test).
- Real Windows verification: none. Not applicable while the feature is absent.

## 6. Limitations

- The `pyproject.toml` and `src/pc_agent/voice/` placeholder were read, not executed.
- Phase 8 planning does not exist in the repository. The requirements in §3 are proposals, not approved
  design.

## 7. Decision requested

Confirm that the microphone stays disabled until M5b (or Phase 8) is approved and implemented, and that no audio
dependency is added before then (OD-19 to OD-21).
