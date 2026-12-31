# M3a — Local conversation storage (standalone milestone)

- **Status:** Implemented on branch `arena/83f5be34-skydive` at `e5da9eb`. Agent-run (Linux sandbox) verification is in §7. **Owner-run Windows verification on `e5da9eb` (owner-reported, not executed by Arena):** M3a tests 38 passed; full `tests/unit` 1,725 passed, 19 skipped, 1 xfailed, 0 failed; Ruff passed; `mypy --platform win32` passed (44 source files).
- **Authorisation:** owner written authorisation for M3a implementation, with this specification as the scope.
- **Placement:** standalone roadmap milestone. It is **not** a sprint in the S0-09 sequence (S0 → S1 → S2 → S3/S4 → S5). It does not alter S0-09.
- **Decision records:** this milestone does not amend, accept or reject any ADR. ADR-008 (D1–D10, D4, D6(b), D7) and ADR-009 are untouched. A1-01 is untouched.

## 1. Purpose

Persist the user's text conversations on this PC, so the later Brain (M4a) and panel (M5a) can use them. M3a stores text only. It does not call any AI provider.

## 2. Scope

In scope:
- Create, read, list, update one message's status, delete one conversation, and clear all conversations.
- One UUID-named JSON file per conversation, under `%LOCALAPPDATA%\PCAgent\conversations\`.
- Atomic writes. The previous valid file is kept if a write fails.
- Corrupt and oversized files are left untouched and reported as unreadable.
- Brain package boundary at `src/pc_agent/brain/`, with storage in `brain/history.py`.

Out of scope (explicit):
- AI requests, provider calls, billing enforcement, billing consent changes.
- `trust_env=False` or any transport change; proxy support.
- Credentials: the storage module never reads or writes keys.
- Long-term memory, summaries, search, export, encryption.
- Tool execution, screen observation, computer control.
- UI, confirmation dialogs, panel changes.
- Voice.
- Any change to ADRs, S0-09, PR #18 or `main`.

## 3. Requirements

| # | Requirement |
|---|---|
| R1 | Storage root: `%LOCALAPPDATA%\PCAgent\conversations\` (fallback when the variable is unset: `<home>\AppData\Local\PCAgent\conversations`). Tests inject a temporary root and never touch the real folder |
| R2 | One file per conversation, named `<uuid4>.json` (canonical lowercase form). File names never contain user text |
| R3 | Writes are atomic: temp file in the same folder, `fsync`, `os.replace`. A failed write leaves the previous content intact and removes its temp file |
| R4 | Reads and listing never change file content, file names, or modification times, and never create, rename or delete anything. Loading never writes. (Operating-system access-time updates are outside the application's control and are not a write) |
| R5 | Files larger than the size cap are not parsed and are not modified. Corrupt, invalid or oversize files are reported as **unreadable** |
| R6 | Writing a conversation that would exceed the size cap is refused before any write |
| R7 | Conversations persist until the user clears them. No automatic expiry |
| R8 | Only `brain/history.py` writes conversation files or references the conversations folder name |
| R9 | `pc_agent.brain` imports no PySide6 and no `pc_agent.ui` module. It also imports no provider, credential or key-handling module |
| R10 | Conversation text never appears in logs, exception messages or file names |
| R11 | Concurrent writers in one process are serialised by a lock |
| R12 | No network code |

## 4. Data model

- `Conversation`: `schema_version` (= 1), `id` (UUID), `created_at`, `updated_at`, `messages` (ordered).
- `Message`: `id` (UUID), `role` (`user` or `assistant`), `text`, `created_at`, `status` (`complete`, `cancelled`, `unknown`, `error`).
- There is **no title field**. Listings therefore contain no conversation text.
- Caps: `MAX_MESSAGE_CHARS = 32000`, `MAX_MESSAGES = 1000`, `MAX_FILE_BYTES = 5 MiB`.

## 5. Public API (planned)

- `ConversationStore(root: Path)`: performs no I/O at construction.
- `create_conversation() -> Conversation` (writes an empty conversation).
- `list_conversations() -> list[ConversationSummary]` (read-only; unreadable entries are included with a reason code only).
- `load_conversation(id) -> Conversation` (read-only).
- `append_message(id, role, text, status="complete") -> Message` (writes).
- `set_message_status(id, message_id, status) -> None` (writes).
- `delete_conversation(id) -> None` (removes one file, readable or not).
- `delete_all() -> int` (removes only `<uuid>.json` files and this module's temp files; returns the count).

Errors: `StoreError` and subclasses `ConversationNotFoundError`, `ConversationUnreadableError` (reason: `corrupt`, `invalid`, `too_large`), `ConversationTooLargeError`, `StoreWriteError`. Messages are fixed text. Exceptions are raised `from None` so that no input content is carried in tracebacks.

## 6. Acceptance criteria

1. Create, append, status update, list, load, delete and clear behave as in §5.
2. A failed replace or failed fsync leaves the previous file byte-identical and leaves no temp file.
3. Listing and loading never write, rename or delete (verified by a before/after snapshot and by blocking the write primitives).
4. Corrupt, invalid-schema and oversize files are untouched and listed as unreadable; they do not crash the app.
5. Writing past the size or message caps is refused, and the previous file is unchanged.
6. Concurrent appends from several threads lose no message.
7. A canary string placed in a message never appears in captured logs, exception `str`, exception traceback text, or file names.
8. `pc_agent.brain` has no Qt/UI/provider/credential imports (AST test).
9. Only `brain/history.py` references the conversations folder name (AST/text test).
10. Tests run without Qt and without the real user profile.

## 7. Verification plan

- **Agent-run (Linux sandbox):** pytest for the new tests; Ruff; mypy native and `--platform win32` on `src`. Reported as agent-run.
- **Owner-run (Windows, owner-reported, not executed by Arena) on `e5da9eb`:** M3a tests 38 passed; full `tests/unit` 1,725 passed, 19 skipped, 1 xfailed, 0 failed; Ruff passed; `mypy --platform win32` passed (44 source files).

## 8. Risks accepted

- Conversations are readable by any process running as the user, and may be included in user-level backups. This follows the owner's decision (A3/A4). The UI copy in M5a must say so.
- "Clear" removes files but does not promise secure erase.
- A crash between temp-file creation and replace can leave a temp file containing content. Such files are ignored by listing and removed by `delete_all`.
- Locking is per process. Two processes writing the same conversation are not supported in M3a (the Brain is a single process).
