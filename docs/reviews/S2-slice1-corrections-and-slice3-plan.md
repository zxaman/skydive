# Phase 3 S2: Slice 1 corrections, Slice 3 design proposal, deferred-items tracker

Status: **proposal and tracking only.** No implementation in this document.
Slice 2 (transport wiring) is not started and remains blocked on B3.

Scope of the corrections commit (`36cbac7` on top of `34c9b05`):
A1 deep-immutable `ToolSchema.parameters`; A2 request JSON round-trip test;
A3 real leak-path test for the classifier; A4 narrowed 401/403 mapping;
B transport phase derived from an attempt's state.

## C. Slice 3 design proposal: assistant tool-call history in `Message`

### C.1 Problem

`Message` (canonical.py) holds `content: tuple[ContentPart, ...]` where
`ContentPart = TextPart | ImagePart`, plus `tool_call_id` for tool results.
The model can *emit* tool calls (`ProviderResponse.tool_calls`, a tuple of
`ToolCall`), but there is no place to put them back into conversation
history. A multi-turn tool loop therefore cannot be represented: the
assistant turn that requested `open_app` cannot be stored, so the following
`tool` result has no visible parent call.

### C.2 Proposed schema

Add one additive field to `Message`:

```python
tool_calls: tuple[ToolCall, ...] = ()
```

Validation rules (model validator, same style as `_tool_result_needs_id`):

1. `tool_calls` is non-empty only when `role is Role.ASSISTANT`.
2. `tool_call_id` is set only when `role is Role.TOOL`. (Existing rule kept.)
3. Within one message, every `ToolCall.id` is unique.
4. An assistant message may have empty `content` if it has `tool_calls`.
5. `ToolCall.arguments_json` stays an opaque string. It is never parsed in
   the canonical layer, so the bytes the model produced are preserved.

Alternative considered and rejected for Slice 3: a `ToolCallPart` inside
`content`. It would reuse the existing `ToolCall` type and keep the tool
call next to `ProviderResponse.tool_calls`, which is the same shape. A
content part would instead mix tool calls into the ordered text/image
sequence, which has no meaning for providers that carry tool calls as a
separate field.

### C.3 Compatibility

- Additive and defaulted. Every existing `Message` keeps the same meaning and
  the same JSON output when `tool_calls` is empty (`exclude_defaults` is not
  required; the test below pins the dump).
- `extra="forbid"` is set on messages. An **older reader** rejects a payload
  that contains `tool_calls`. So new payloads must be produced only after all
  readers of canonical messages are updated. Nothing persists canonical
  messages yet (checkpoints are S5), so the risk is confined to in-process
  code today.
- Provider mapping is adapter work (S3). Adapters must map
  `Message(role=ASSISTANT, tool_calls=...)` to each dialect's assistant
  tool-call shape, and map tool results back by `tool_call_id`. Whether each
  dialect requires a call id, and how an adapter synthesises one when it does
  not, must be checked against that provider's documentation during S3. It is
  **not** verified in this document.

### C.4 Serialization

- `model_dump_json` / `model_validate_json` round-trip for a full history
  (system, user, assistant with two tool calls, two tool results, assistant
  final text).
- `arguments_json` survives byte-for-byte, including non-canonical spacing,
  because it is never parsed.
- Deserialisation applies the same validators as construction. A tampered
  payload (e.g. `tool_calls` on a `user` message) is rejected.

### C.5 Test list (for the Slice 3 PR)

| # | Test | Asserts |
|---|---|---|
| 1 | assistant with tool_calls is valid | constructs, ids kept |
| 2 | tool_calls on user/system/tool role | ValidationError |
| 3 | duplicate tool_call id in one message | ValidationError |
| 4 | empty id or name in a ToolCall | ValidationError |
| 5 | assistant with tool_calls and empty content | valid |
| 6 | history round-trip (JSON) | equal after round-trip; byte-stable dump |
| 7 | arguments_json with unusual spacing | preserved exactly |
| 8 | message without tool_calls | JSON output unchanged from Slice 1 |
| 9 | tampered payload on deserialisation | ValidationError |
| 10 | frozen | assignment raises; `tool_calls` is a tuple |

Adapter-side tests (dialect mapping, tool-result ordering) are S3 and
offline-only, with fixtures and no network.

### C.6 Open questions for review

1. Confirm the separate-field design over a `ToolCallPart` in `content`.
2. Confirm that synthesised call ids are an adapter concern and are not
   stored in the canonical layer.

## D. Deferred spec items: tracking

| Item | Spec source | Current state (after `36cbac7`) | Intended slice | Acceptance criteria |
|---|---|---|---|---|
| **D1 `classification_ambiguous` event** | S0-02 §5 condition 4; S0-08 §6 ambiguous rows | The classifier returns `ClassifiedFailure(ambiguous=True)` but emits no event. Nothing is logged. | **S5** (refutation gate). Emission can move earlier if you want it sooner. | When an ambiguous classification happens, exactly one `classification_ambiguous` event is emitted. It carries metadata only: status, allowlisted error code, provider kind, connection id. It never carries a body or message. It never refutes. A log-capture test verifies this. |
| **D2 Confidence ladder** (`certain` / `probable` / `heuristic`) | S0-08 §6 intro; S0-02 §5 conditions 2 and 4 | Not modelled. The classifier only has a boolean `ambiguous`. There is no confidence and no message allowlist. | **S5**, because the ladder depends on body and message matching, which the classifier docstring places in S5. | A `Confidence` enum exists. Refutation requires a status in {400, 404, 422}, an allowlist match at `certain` or `probable`, an exercised capability, and no `heuristic`. `heuristic` never refutes. **Open decision:** whether `ambiguous=True` should mean exactly `heuristic`. |
| **D3 Streaming error classification** | S0-08 §8 test list ("Streaming"); §3 stream chunks | `ProviderChunk` types exist. No stream error handling exists in the classifier, and no adapter decodes streams yet. | **S3** (adapter stream decode), with the classifier hook in the same slice. | (a) An in-stream error frame classifies the same as the equivalent initial HTTP response, verified with fixtures. (b) A bare mid-stream disconnect becomes `TimeoutError(outcome_unknown=True)`, because bytes were delivered. It halts the request, discards staging, and refutes nothing. |

Items I'm still tracking that are not in this table, from the Slice 1 review:
- Ambiguous 404 without `model_not_found` maps to `InvalidRequestError(ambiguous)`. S0-08 has no row for it. Needs your confirmation.
- Body-code and message allowlist matching: S5.
- `UnsupportedCapabilityError` production: S5, behind the four-condition gate.

## Remaining limitations after the corrections

- `TransportAttempt` is a state machine only. Nothing in the repository uses it
  yet, so no real transport is wired. This is correct for Slice 1, and B3 and
  Slice 2 decide the wiring.
- A bare 401/403 now gives an ambiguous `ProviderError`. An account that really
  has a bad key but returns a bare 401 will not fail over automatically. This is
  intentional and conservative, but it may need an explicit rule once real
  provider error bodies are known.
- Error codes outside the allowlist are dropped. A real provider code that is
  not on the list will show as ambiguous until the allowlist is extended.
- Mypy does not check the test files (the repo config covers `src` only).
  Two pre-existing test-file errors remain: `test_request_is_immutable` (an
  unused ignore) and the `raw_meta` payload test (a dict type). They predate
  this commit.
