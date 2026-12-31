"""Local conversation storage (M3a).

One JSON file per conversation, named ``<uuid4>.json``, under
``%LOCALAPPDATA%\\PCAgent\\conversations\\``. Only this module writes these files.

Rules enforced here (see ``docs/roadmap/M3A-CONVERSATION-STORAGE.md``):

- Reads and listing never modify files. Loading never writes.
- Writes are atomic: temp file, ``fsync``, ``os.replace``. A failed write keeps
  the previous file and removes its temp file.
- Corrupt, invalid and oversize files are left untouched and reported as
  unreadable. Writes never overwrite an unreadable file.
- Conversation text never appears in log events, exception messages or file
  names. Exceptions are raised ``from None``.
- Conversations persist until the user clears them. Nothing expires.
- This module imports no Qt, UI, provider or credential code.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SCHEMA_VERSION: Final[Literal[1]] = 1
MAX_MESSAGE_CHARS = 32_000
MAX_MESSAGES = 1000
MAX_FILE_BYTES = 5 * 1024 * 1024

APP_DIR_NAME = "PCAgent"
CONVERSATIONS_DIR_NAME = "conversations"
_TEMP_PREFIX = ".conv-"
_TEMP_SUFFIX = ".tmp"
_FILE_RE = re.compile(r"^([0-9a-f-]{36})\.json$")

REASON_CORRUPT = "corrupt"
REASON_INVALID = "invalid"
REASON_TOO_LARGE = "too_large"
REASON_IO = "io"

Role = Literal["user", "assistant"]
Status = Literal["complete", "cancelled", "unknown", "error"]

_log = structlog.get_logger("pc_agent.brain.history")
# One lock per process: serialises read-modify-write across store instances.
_LOCK = threading.RLock()


class StoreError(Exception):
    """Base error. Messages are fixed text and never contain conversation content."""


class ConversationNotFoundError(StoreError):
    """No conversation (or message) matches the request."""


class ConversationUnreadableError(StoreError):
    """The file exists but cannot be used. It is left untouched."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"conversation is unreadable ({reason})")
        self.reason = reason


class ConversationTooLargeError(StoreError):
    """A write would exceed the size or message limits. Nothing was written."""


class StoreWriteError(StoreError):
    """A write or delete failed. The previous content is preserved where applicable."""


def _is_canonical_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _now() -> datetime:
    return datetime.now(UTC)


class Message(BaseModel):
    """One conversation message. Text is user content and is never logged."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    role: Role
    text: str = Field(max_length=MAX_MESSAGE_CHARS)
    created_at: datetime
    status: Status

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not _is_canonical_uuid(value):
            raise ValueError("invalid id")
        return value


class Conversation(BaseModel):
    """Stored conversation. There is deliberately no title field."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    id: str
    created_at: datetime
    updated_at: datetime
    messages: list[Message] = Field(max_length=MAX_MESSAGES)

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not _is_canonical_uuid(value):
            raise ValueError("invalid id")
        return value


@dataclass(frozen=True)
class ConversationSummary:
    """Listing entry. Contains no conversation text."""

    id: str
    updated_at: datetime | None
    message_count: int | None
    unreadable_reason: str | None


def default_conversations_root() -> Path:
    """Return ``%LOCALAPPDATA%\\PCAgent\\conversations`` (used by the app, not tests)."""
    base = os.environ.get("LOCALAPPDATA")
    local = Path(base) if base else Path.home() / "AppData" / "Local"
    return local / APP_DIR_NAME / CONVERSATIONS_DIR_NAME


def _id_from_filename(name: str) -> str | None:
    match = _FILE_RE.match(name)
    if match is None or not _is_canonical_uuid(match.group(1)):
        return None
    return match.group(1)


def _is_our_temp(name: str) -> bool:
    return name.startswith(_TEMP_PREFIX) and name.endswith(_TEMP_SUFFIX)


def _read_bounded(path: Path) -> bytes:
    """Read a file without modifying it. Refuses files over the size cap before reading."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ConversationUnreadableError(REASON_TOO_LARGE)
    with path.open("rb") as handle:
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ConversationUnreadableError(REASON_TOO_LARGE)
    return data


def _parse(data: bytes, expected_id: str) -> Conversation:
    try:
        raw = json.loads(data)
    except ValueError:  # includes UnicodeDecodeError and JSONDecodeError
        raise ConversationUnreadableError(REASON_CORRUPT) from None
    try:
        conversation = Conversation.model_validate(raw)
    except ValidationError:
        raise ConversationUnreadableError(REASON_INVALID) from None
    if conversation.id != expected_id:
        raise ConversationUnreadableError(REASON_INVALID)
    return conversation


def _serialise(conversation: Conversation) -> bytes:
    payload = conversation.model_dump_json().encode("utf-8")
    if len(payload) > MAX_FILE_BYTES:
        raise ConversationTooLargeError("conversation exceeds the size limit")
    return payload


def _atomic_write(target: Path, payload: bytes) -> None:
    """Temp file in the same folder, fsync, then replace. Cleans up the temp file on failure."""
    fd, tmp_name = tempfile.mkstemp(prefix=_TEMP_PREFIX, suffix=_TEMP_SUFFIX, dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


class ConversationStore:
    """Conversation storage rooted at one folder. Performs no I/O at construction."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root

    # ----- read-only operations -------------------------------------------------

    def list_conversations(self) -> list[ConversationSummary]:
        """List conversations. Read-only. Unreadable files are listed with a reason."""
        with _LOCK:
            if not self._root.is_dir():
                return []
            try:
                entries = list(self._root.iterdir())
            except OSError:
                raise StoreWriteError("conversation folder could not be listed") from None
            readable: list[ConversationSummary] = []
            unreadable: list[ConversationSummary] = []
            for entry in entries:
                conv_id = _id_from_filename(entry.name)
                if conv_id is None or not entry.is_file():
                    continue
                try:
                    conversation = _parse(_read_bounded(entry), conv_id)
                except ConversationUnreadableError as exc:
                    _log.warning(
                        "conversation_unreadable", conversation_id=conv_id, reason=exc.reason
                    )
                    unreadable.append(ConversationSummary(conv_id, _mtime(entry), None, exc.reason))
                except OSError:
                    _log.warning(
                        "conversation_unreadable", conversation_id=conv_id, reason=REASON_IO
                    )
                    unreadable.append(ConversationSummary(conv_id, _mtime(entry), None, REASON_IO))
                else:
                    readable.append(
                        ConversationSummary(
                            conv_id, conversation.updated_at, len(conversation.messages), None
                        )
                    )
            readable.sort(
                key=lambda s: s.updated_at or datetime.min.replace(tzinfo=UTC), reverse=True
            )
            unreadable.sort(key=lambda s: s.id)
            return readable + unreadable

    def load_conversation(self, conversation_id: str) -> Conversation:
        """Load one conversation. Read-only."""
        path = self._path_for(conversation_id)
        with _LOCK:
            try:
                data = _read_bounded(path)
            except FileNotFoundError:
                raise ConversationNotFoundError("conversation not found") from None
            except OSError:
                raise ConversationUnreadableError(REASON_IO) from None
            return _parse(data, conversation_id)

    # ----- writing operations ---------------------------------------------------

    def create_conversation(self) -> Conversation:
        """Create and persist an empty conversation."""
        now = _now()
        conversation = Conversation(
            schema_version=SCHEMA_VERSION,
            id=str(uuid.uuid4()),
            created_at=now,
            updated_at=now,
            messages=[],
        )
        with _LOCK:
            self._write(conversation)
        _log.info("conversation_created", conversation_id=conversation.id)
        return conversation

    def append_message(
        self,
        conversation_id: str,
        role: Role,
        text: str,
        status: Status = "complete",
    ) -> Message:
        """Append one message and persist it. Refuses to write over an unreadable file."""
        if not isinstance(text, str) or len(text) > MAX_MESSAGE_CHARS:
            raise ConversationTooLargeError("message exceeds the size limit")
        with _LOCK:
            conversation = self.load_conversation(conversation_id)
            if len(conversation.messages) >= MAX_MESSAGES:
                raise ConversationTooLargeError("conversation has reached the message limit")
            now = _now()
            message = _build_message(role=role, text=text, status=status, now=now)
            updated = _rebuild(conversation, [*conversation.messages, message], now)
            self._write(updated)
        _log.info(
            "message_appended",
            conversation_id=conversation_id,
            message_id=message.id,
            role=role,
            status=status,
        )
        return message

    def set_message_status(self, conversation_id: str, message_id: str, status: Status) -> None:
        """Change one message's status. No write if the status is unchanged."""
        if not _is_canonical_uuid(message_id):
            raise ConversationNotFoundError("message not found")
        with _LOCK:
            conversation = self.load_conversation(conversation_id)
            current = next((m for m in conversation.messages if m.id == message_id), None)
            if current is None:
                raise ConversationNotFoundError("message not found")
            if current.status == status:
                return
            replaced = [
                _with_status(m, status) if m.id == message_id else m for m in conversation.messages
            ]
            self._write(_rebuild(conversation, replaced, _now()))
        _log.info(
            "message_status_set",
            conversation_id=conversation_id,
            message_id=message_id,
            status=status,
        )

    def delete_conversation(self, conversation_id: str) -> None:
        """Remove one conversation file, readable or not. Requires an exact id."""
        path = self._path_for(conversation_id)
        with _LOCK:
            try:
                path.unlink()
            except FileNotFoundError:
                raise ConversationNotFoundError("conversation not found") from None
            except OSError:
                raise StoreWriteError("conversation could not be deleted") from None
        _log.info("conversation_deleted", conversation_id=conversation_id)

    def delete_all(self) -> int:
        """Remove every conversation file and this module's temp files. Returns the count.

        Other files and folders are never touched. Failures are reported by count only.
        """
        with _LOCK:
            if not self._root.is_dir():
                return 0
            try:
                entries = list(self._root.iterdir())
            except OSError:
                raise StoreWriteError("conversation folder could not be listed") from None
            removed = 0
            failed = 0
            for entry in entries:
                if not entry.is_file():
                    continue
                if _id_from_filename(entry.name) is None and not _is_our_temp(entry.name):
                    continue
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    failed += 1
        _log.info("conversations_cleared", removed=removed, failed=failed)
        if failed:
            raise StoreWriteError(f"{failed} conversation file(s) could not be removed")
        return removed

    # ----- internals -------------------------------------------------------------

    def _path_for(self, conversation_id: str) -> Path:
        if not _is_canonical_uuid(conversation_id):
            raise ConversationNotFoundError("conversation not found")
        return self._root / f"{conversation_id}.json"

    def _write(self, conversation: Conversation) -> None:
        payload = _serialise(conversation)
        target = self._path_for(conversation.id)
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            _atomic_write(target, payload)
        except OSError:
            raise StoreWriteError("conversation could not be saved") from None


def _mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return None


def _build_message(*, role: Role, text: str, status: Status, now: datetime) -> Message:
    try:
        return Message(
            id=str(uuid.uuid4()),
            role=role,
            text=text,
            created_at=now,
            status=status,
        )
    except ValidationError:
        raise StoreError("invalid message fields") from None


def _with_status(message: Message, status: Status) -> Message:
    try:
        return Message.model_validate({**message.model_dump(), "status": status})
    except ValidationError:
        raise StoreError("invalid message fields") from None


def _rebuild(conversation: Conversation, messages: list[Message], now: datetime) -> Conversation:
    try:
        return Conversation(
            schema_version=SCHEMA_VERSION,
            id=conversation.id,
            created_at=conversation.created_at,
            updated_at=now,
            messages=messages,
        )
    except ValidationError:
        raise ConversationTooLargeError("conversation exceeds the limits") from None
