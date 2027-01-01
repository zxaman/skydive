# Voice input (Push-to-Talk) — roadmap proposal

- **Status: PROPOSED. NOT APPROVED.** Nothing here is implemented. The microphone stays disabled in the current build.
- **Raised by:** owner product intent, 2026-12-30. The owner's recommended answers are recorded as proposed decisions
  (OD-19 to OD-22, [owner approval package](../phase3/OWNER-APPROVAL-PACKAGE.md)). Final approval needs implementation approval.
- **Related:** [ADR-008 D9](../adr/ADR-008-cloud-first-multi-provider-llm-architecture.md) (microphone is a future local component),
  [Report B](../phase3/REPORT-B-microphone.md), [Implementation plan §0](../phase3/IMPLEMENTATION-PLAN-A1.md).

---

## 1. Product scope

**In scope (proposed):**
- **Push-to-Talk (PTT)** input: the user presses and holds a control or hotkey; capture runs only while it is held.
- **Multilingual speech recognition** for English, Hindi and Hinglish (code-mixed Hindi and English).
- Converting the captured speech into **text**, and passing that text to the Brain as a normal user request.
- **Written AI responses only.**

**Out of scope (product rule, not a phase choice):**
- **No TTS** and no spoken AI responses. Not in any milestone unless the owner adds it later in writing.
- **No continuous microphone listening.** No always-on or open-mic mode.
- **No wake word.** Not in the first voice release.
- **No interruption** of AI output by voice. Not in the first voice release.
- **No automatic reopening** of the microphone after a task completes.

## 2. Proposed placement: milestone M5b

Phase 8 in the current roadmap bundles Faster-Whisper, Silero VAD, TTS, wake word and interruption. The owner's
intent is to bring Push-to-Talk input forward, after the Brain and the desktop UI exist, and to keep voice out of the
core before then.

Proposed: **M5b — Voice input (Push-to-Talk)**, between **M5** (desktop panel integration) and **M6** (safe desktop actions).

| Entry condition | Why |
|---|---|
| M4 Brain accepts plain text from any source | Voice adds an input channel only. The Brain must already work on text |
| M5 panel provides a PTT control, a capture-state indicator and error messages | The UI must show the microphone state, which is separate from provider readiness and task state |
| Owner approval of the audio dependency (OD-21) | Dependencies require approval first (project rule) |
| Windows verification plan agreed | Microphone permission and devices can only be checked on Windows |

**Why before M6:** M5b adds input only. It does not add desktop actions, so it does not widen the permission and security
boundary. M6 (safe desktop actions) keeps its own permission design.

**Phase 8 after this proposal (proposed, OD-22):** remove TTS, wake word and interruption from the product scope. VAD
is not needed for Push-to-Talk, because the capture ends when the user releases the control. Phase 8 would then hold only
voice-quality work that the owner approves separately.

## 3. Capture state machine (proposed)

```
Idle ──PTT pressed──▶ Capturing (mic open, indicator on)
Capturing ──PTT released or max duration──▶ Closing (capture stopped, mic closed)
Capturing ──user cancels──▶ Closing (audio discarded)
Closing ──────────────────▶ Transcribing (no capture running)
Transcribing ──text ready──▶ Sent to Brain (no capture running)
Transcribing ──error──▶ Idle (error shown; no capture running)
Sent to Brain ──task completes or fails──▶ Idle
Idle ──────────────────────▶ (no transition back to Capturing except a new PTT press)
```

Rules:
1. **Capture stops before any AI processing.** The microphone is closed at "Closing", before "Transcribing" and before the
   Brain receives the text.
2. **No automatic reopening.** After a task completes, the microphone stays closed until a new user press.
3. **Cancel at any state** closes the microphone and discards the audio.
4. **Errors close the microphone.** Permission denied, no device, device removed, timeout and recognition failure all end in "Closing".
5. **Microphone state is separate** from provider readiness and from task state. The panel shows each separately.

## 4. Privacy and provider rules (proposed)

- **Audio stays on the PC.** Speech recognition runs locally. No audio is sent to any provider or any Skydive service.
- **Raw audio is not stored.** It lives in memory only for the duration of the capture and is discarded after transcription.
- **Transcript handling.** The transcript is text. It is sent to a model only as the user's request, under the same provider,
  key and consent rules as typed text (ADR-008 D2, D7, A1-13). If the selected model is a cloud provider, the transcript
  leaves the PC in that request, as typed text would.
- **Logs.** Logs never contain audio, and never contain transcripts by default (same rule as prompts, FO-7).
- **Cloud speech recognition** is excluded from the proposal. Adding it would need a separate, explicit owner decision.

## 5. Language support (proposed, not verified)

- English, Hindi and Hinglish are required.
- Hinglish is code-mixed speech in Roman script and Devanagari. The recogniser's output must be checked on
  owner-supplied sample utterances.
- **Acceptance** (measurable): a recorded test set per language with a stated word error rate, reviewed by the owner.
  No claim of language support is made until those results exist.

## 6. Engine and dependency (not chosen)

- The roadmap names Faster-Whisper for Phase 8. It is a candidate only.
- **Not verified in this work:** its Windows installation, licence, model sizes, CPU or GPU needs, and Hindi and Hinglish
  accuracy. Each needs a verified source and the owner's approval before any dependency is added (OD-21).
- No audio or speech package is in `pyproject.toml`. None is added by this proposal.

## 7. Windows behaviour (required when implemented)

- Windows microphone privacy settings: the app shows a clear message if access is denied, and does not retry silently.
- No device: a clear message. No fallback to a different device without the user choosing it.
- Device change during capture: the capture ends and the user is told.
- Visible indicator while the microphone is open.

## 8. Acceptance criteria (proposed, measurable)

| # | Criterion | Test type |
|---|---|---|
| V1 | Capture runs only while the PTT control is held | Unit with fake audio source |
| V2 | Capture closes within 100 ms of release (target, to be measured on Windows) | Windows timing run |
| V3 | No capture after a task completes until a new press (count open streams after N tasks = 0) | Unit |
| V4 | No TTS or audio output code path exists (static check of imports and calls) | Static test |
| V5 | Permission denied, no device, cancellation, timeout and recognition error each close the microphone | Unit with fakes, then Windows |
| V6 | Transcript and audio absent from logs | Redaction test |
| V7 | Language accuracy per language on the owner's test set | Owner-run evaluation |
| V8 | Microphone state shown separately from provider readiness and task state | UI test (Qt; Windows run) |

Mocked tests do not prove real capture. V2, V5 (real devices) and V7 need Windows runs and are reported separately.

## 9. Dependencies and sequence

1. Brain (M4) accepts text from any source.
2. Desktop panel (M5) provides the PTT control and state surfaces.
3. Owner approves the audio dependency and engine (OD-21), and the voice scope (OD-20, OD-22).
4. M5b implementation, with tests V1 to V6 and V8 on mocks, then Windows runs for V2, V5, V7.
5. M6 (safe desktop actions) starts after M5b, with its own approval.

Until these steps are approved, the microphone button stays disabled with its current explanation.
