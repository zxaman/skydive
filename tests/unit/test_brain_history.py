"""M3a conversation storage tests. No Qt, no real user profile, no network.

Every test uses a temporary root. The storage root is always injected.
"""

from __future__ import annotations

import json
import os
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any

import pytest
from structlog.testing import capture_logs

from pc_agent.brain import history
from pc_agent.brain.history import (
    ConversationNotFoundError,
    ConversationStore,
    ConversationTooLargeError,
    ConversationUnreadableError,
    StoreError,
    StoreWriteError,
    default_conversations_root,
)

CANARY = "CANARY-7f3a91-PRIVATE-TEXT"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "PCAgent" / "conversations"


@pytest.fixture
def store(root: Path) -> ConversationStore:
    return ConversationStore(root)


def _snapshot(folder: Path) -> dict[str, tuple[bytes, int]]:
    """Name -> (bytes, mtime_ns) for every file under *folder*."""
    if not folder.exists():
        return {}
    out: dict[str, tuple[bytes, int]] = {}
    for entry in sorted(folder.iterdir()):
        if entry.is_file():
            out[entry.name] = (entry.read_bytes(), entry.stat().st_mtime_ns)
    return out


def _fail(*_args: Any, **_kwargs: Any) -> None:
    raise AssertionError("write primitive must not be called on a read path")


def _block_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "replace", _fail)
    monkeypatch.setattr(os, "unlink", _fail)
    monkeypatch.setattr(os, "rename", _fail)
    monkeypatch.setattr(Path, "unlink", _fail)
    monkeypatch.setattr(Path, "rename", _fail)
    monkeypatch.setattr(Path, "write_bytes", _fail)
    monkeypatch.setattr(Path, "write_text", _fail)
    monkeypatch.setattr(history.tempfile, "mkstemp", _fail)


def _temp_files(folder: Path) -> list[str]:
    if not folder.exists():
        return []
    return [p.name for p in folder.iterdir() if p.name.startswith(".conv-")]


# ----- round trip and layout -------------------------------------------------------


def test_create_append_load_round_trip(store: ConversationStore) -> None:
    conv = store.create_conversation()
    first = store.append_message(conv.id, "user", "hello")
    second = store.append_message(conv.id, "assistant", "hi there", status="complete")

    loaded = store.load_conversation(conv.id)

    assert loaded.id == conv.id
    assert loaded.schema_version == 1
    assert [m.id for m in loaded.messages] == [first.id, second.id]
    assert [(m.role, m.text, m.status) for m in loaded.messages] == [
        ("user", "hello", "complete"),
        ("assistant", "hi there", "complete"),
    ]


def test_one_uuid_named_json_file_per_conversation(store: ConversationStore, root: Path) -> None:
    a = store.create_conversation()
    b = store.create_conversation()
    store.append_message(a.id, "user", CANARY)

    names = sorted(p.name for p in root.iterdir())

    assert names == sorted([f"{a.id}.json", f"{b.id}.json"])
    assert all(CANARY not in name for name in names)


def test_file_names_never_contain_conversation_text(store: ConversationStore, root: Path) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", CANARY)
    for entry in root.iterdir():
        assert CANARY not in entry.name


def test_listing_contains_no_conversation_text(store: ConversationStore) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", CANARY)
    summaries = store.list_conversations()
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary.id == conv.id
    assert summary.message_count == 1
    assert summary.unreadable_reason is None
    assert CANARY not in repr(summary)


def test_listing_orders_readable_by_recency_then_unreadable(
    store: ConversationStore, root: Path
) -> None:
    older = store.create_conversation()
    newer = store.create_conversation()
    store.append_message(newer.id, "user", "later")
    bad_id = str(uuid.uuid4())
    (root / f"{bad_id}.json").write_bytes(b"{not json")

    ids = [s.id for s in store.list_conversations()]

    assert ids[0] == newer.id
    assert ids[1] == older.id
    assert ids[2] == bad_id


def test_default_root_uses_localappdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_conversations_root() == tmp_path / "PCAgent" / "conversations"
    assert not (tmp_path / "PCAgent").exists()  # resolving the path creates nothing


def test_store_construction_and_missing_folder_create_nothing(root: Path) -> None:
    store = ConversationStore(root)
    assert store.list_conversations() == []
    with pytest.raises(ConversationNotFoundError):
        store.load_conversation(str(uuid.uuid4()))
    assert not root.exists()


# ----- atomic writes -----------------------------------------------------------------


def test_failed_replace_preserves_previous_content(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "first")
    before = (root / f"{conv.id}.json").read_bytes()

    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(StoreWriteError):
        store.append_message(conv.id, "user", "second")

    monkeypatch.undo()
    assert (root / f"{conv.id}.json").read_bytes() == before
    assert _temp_files(root) == []
    assert [m.text for m in store.load_conversation(conv.id).messages] == ["first"]


def test_failed_fsync_removes_temp_file_and_keeps_previous(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "kept")
    before = (root / f"{conv.id}.json").read_bytes()

    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("simulated fsync failure")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(StoreWriteError):
        store.append_message(conv.id, "user", "lost")

    monkeypatch.undo()
    assert (root / f"{conv.id}.json").read_bytes() == before
    assert _temp_files(root) == []


def test_failed_create_leaves_no_partial_file(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(StoreWriteError):
        store.create_conversation()
    monkeypatch.undo()
    assert [p for p in root.iterdir() if p.suffix == ".json"] == []
    assert _temp_files(root) == []


# ----- read-only guarantees ----------------------------------------------------------


def test_reads_and_listing_never_modify_files(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = store.create_conversation()
    store.append_message(good.id, "user", CANARY)
    corrupt_id = str(uuid.uuid4())
    (root / f"{corrupt_id}.json").write_bytes(b'{"text": "' + CANARY.encode())
    big_id = str(uuid.uuid4())
    with (root / f"{big_id}.json").open("wb") as handle:
        handle.truncate(history.MAX_FILE_BYTES + 1)

    before = _snapshot(root)
    _block_writes(monkeypatch)

    summaries = store.list_conversations()
    store.load_conversation(good.id)
    with pytest.raises(ConversationUnreadableError):
        store.load_conversation(corrupt_id)
    with pytest.raises(ConversationUnreadableError):
        store.load_conversation(big_id)

    monkeypatch.undo()
    assert _snapshot(root) == before
    assert {s.id for s in summaries} == {good.id, corrupt_id, big_id}


def test_no_write_on_load_of_valid_conversation(
    store: ConversationStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "x")
    _block_writes(monkeypatch)
    loaded = store.load_conversation(conv.id)
    assert len(loaded.messages) == 1


def test_status_update_without_change_does_not_write(
    store: ConversationStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = store.create_conversation()
    msg = store.append_message(conv.id, "assistant", "partial")
    calls: list[int] = []
    real = history._atomic_write

    def spy(target: Path, payload: bytes) -> None:
        calls.append(1)
        real(target, payload)

    monkeypatch.setattr(history, "_atomic_write", spy)
    store.set_message_status(conv.id, msg.id, "complete")  # unchanged
    assert calls == []
    store.set_message_status(conv.id, msg.id, "unknown")  # changed
    assert len(calls) == 1
    assert store.load_conversation(conv.id).messages[0].status == "unknown"


# ----- corrupt, invalid and oversize files -------------------------------------------


def _write_raw(root: Path, conv_id: str, payload: bytes) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{conv_id}.json"
    path.write_bytes(payload)
    return path


def test_corrupt_file_is_untouched_listed_unreadable_and_not_overwritten(
    store: ConversationStore, root: Path
) -> None:
    conv_id = str(uuid.uuid4())
    path = _write_raw(root, conv_id, b"{definitely not json")
    before = path.read_bytes()

    summaries = store.list_conversations()
    assert [(s.id, s.unreadable_reason) for s in summaries] == [(conv_id, "corrupt")]

    with pytest.raises(ConversationUnreadableError) as info:
        store.load_conversation(conv_id)
    assert info.value.reason == "corrupt"

    with pytest.raises(ConversationUnreadableError):
        store.append_message(conv_id, "user", "must not overwrite")
    with pytest.raises(ConversationUnreadableError):
        store.set_message_status(conv_id, str(uuid.uuid4()), "error")

    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "document",
    [
        {
            "schema_version": 2,
            "id": "PLACEHOLDER",
            "created_at": "2026-12-19T00:00:00Z",
            "updated_at": "2026-12-19T00:00:00Z",
            "messages": [],
        },
        {
            "schema_version": 1,
            "id": "PLACEHOLDER",
            "created_at": "2026-12-19T00:00:00Z",
            "updated_at": "2026-12-19T00:00:00Z",
            "messages": [],
            "title": "extra",
        },
        {
            "schema_version": 1,
            "id": "PLACEHOLDER",
            "created_at": "2026-12-19T00:00:00Z",
            "updated_at": "2026-12-19T00:00:00Z",
            "messages": [
                {
                    "id": "PLACEHOLDER",
                    "role": "system",
                    "text": "x",
                    "created_at": "2026-12-19T00:00:00Z",
                    "status": "complete",
                }
            ],
        },
        {
            "schema_version": 1,
            "id": "00000000-0000-4000-8000-000000000000",
            "created_at": "2026-12-19T00:00:00Z",
            "updated_at": "2026-12-19T00:00:00Z",
            "messages": [],
        },
    ],
    ids=["wrong-schema", "extra-field", "bad-role", "id-mismatch-with-filename"],
)
def test_invalid_documents_are_unreadable(
    store: ConversationStore, root: Path, document: dict[str, Any]
) -> None:
    conv_id = str(uuid.uuid4())
    text = json.dumps(document).replace("PLACEHOLDER", conv_id)
    path = _write_raw(root, conv_id, text.encode())
    before = path.read_bytes()

    summaries = store.list_conversations()
    assert summaries[0].unreadable_reason == "invalid"
    with pytest.raises(ConversationUnreadableError):
        store.load_conversation(conv_id)
    assert path.read_bytes() == before


def test_oversize_file_is_never_parsed_and_stays_untouched(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv_id = str(uuid.uuid4())
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{conv_id}.json"
    with path.open("wb") as handle:
        handle.truncate(history.MAX_FILE_BYTES + 1)
    before = _snapshot(root)

    def no_parse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("oversize file must not be parsed")

    monkeypatch.setattr(history.json, "loads", no_parse)
    summaries = store.list_conversations()
    assert summaries[0].unreadable_reason == "too_large"
    with pytest.raises(ConversationUnreadableError) as info:
        store.load_conversation(conv_id)
    assert info.value.reason == "too_large"
    monkeypatch.undo()
    assert _snapshot(root) == before


def test_write_refused_when_serialised_file_would_exceed_cap(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "small")
    before = (root / f"{conv.id}.json").read_bytes()
    monkeypatch.setattr(history, "MAX_FILE_BYTES", 1500)

    with pytest.raises(ConversationTooLargeError):
        store.append_message(conv.id, "user", "x" * 1400)

    monkeypatch.undo()
    assert (root / f"{conv.id}.json").read_bytes() == before


def test_message_text_cap_is_enforced(store: ConversationStore) -> None:
    conv = store.create_conversation()
    with pytest.raises(ConversationTooLargeError):
        store.append_message(conv.id, "user", "x" * (history.MAX_MESSAGE_CHARS + 1))
    assert store.load_conversation(conv.id).messages == []


def test_message_count_cap_is_enforced(
    store: ConversationStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "MAX_MESSAGES", 2)
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "1")
    store.append_message(conv.id, "assistant", "2")
    with pytest.raises(ConversationTooLargeError):
        store.append_message(conv.id, "user", "3")
    assert len(store.load_conversation(conv.id).messages) == 2


# ----- delete, clear and identifiers -------------------------------------------------


def test_delete_one_and_clear_all_touch_only_conversation_files(
    store: ConversationStore, root: Path, tmp_path: Path
) -> None:
    a = store.create_conversation()
    b = store.create_conversation()
    c = store.create_conversation()
    (root / "notes.txt").write_text("keep me")
    (root / "keepdir").mkdir()
    (root / "keepdir" / "inner.json").write_text("{}")
    outside = tmp_path / "outside.json"
    outside.write_text("outside")

    store.delete_conversation(a.id)
    assert not (root / f"{a.id}.json").exists()
    assert (root / f"{b.id}.json").exists()

    stale_temp = root / ".conv-stale.tmp"
    stale_temp.write_bytes(b"leftover")
    removed = store.delete_all()

    assert removed == 3  # b, c and the stale temp file
    assert not (root / f"{b.id}.json").exists()
    assert not (root / f"{c.id}.json").exists()
    assert not stale_temp.exists()
    assert (root / "notes.txt").read_text() == "keep me"
    assert (root / "keepdir" / "inner.json").exists()
    assert outside.read_text() == "outside"
    assert store.list_conversations() == []


def test_delete_removes_unreadable_files(store: ConversationStore, root: Path) -> None:
    conv_id = str(uuid.uuid4())
    _write_raw(root, conv_id, b"garbage")
    store.delete_conversation(conv_id)
    assert not (root / f"{conv_id}.json").exists()


def test_unknown_or_malformed_ids_are_not_found_and_touch_nothing_outside(
    store: ConversationStore, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "victim.json"
    outside.write_text("do not delete")
    for bad in [
        "../victim",
        str(outside),
        "not-a-uuid",
        "",
        "00000000-0000-0000-0000-000000000000",
    ]:
        with pytest.raises(ConversationNotFoundError):
            store.load_conversation(bad)
        with pytest.raises(ConversationNotFoundError):
            store.delete_conversation(bad)
    assert outside.read_text() == "do not delete"


def test_unknown_message_status_update_is_not_found(store: ConversationStore) -> None:
    conv = store.create_conversation()
    with pytest.raises(ConversationNotFoundError):
        store.set_message_status(conv.id, str(uuid.uuid4()), "complete")
    with pytest.raises(ConversationNotFoundError):
        store.set_message_status(conv.id, "../x", "complete")


def test_temp_files_are_not_listed_as_conversations(store: ConversationStore, root: Path) -> None:
    store.create_conversation()
    (root / f".conv-{uuid.uuid4().hex}.tmp").write_text("{}")
    assert len(store.list_conversations()) == 1


# ----- retention -----------------------------------------------------------------------


def test_no_automatic_expiry_for_old_conversations(store: ConversationStore, root: Path) -> None:
    conv = store.create_conversation()
    store.append_message(conv.id, "user", "old")
    ten_years = 10 * 365 * 24 * 3600
    path = root / f"{conv.id}.json"
    old = path.stat().st_mtime - ten_years
    os.utime(path, (old, old))

    assert [s.id for s in store.list_conversations()] == [conv.id]
    assert store.load_conversation(conv.id).messages[0].text == "old"
    assert path.exists()


# ----- concurrency ----------------------------------------------------------------------


def test_concurrent_appends_to_one_conversation_lose_no_message(store: ConversationStore) -> None:
    conv = store.create_conversation()
    errors: list[BaseException] = []

    def worker(tag: int) -> None:
        try:
            for i in range(10):
                store.append_message(conv.id, "user", f"{tag}-{i}")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    texts = {m.text for m in store.load_conversation(conv.id).messages}
    assert len(texts) == 80


def test_concurrent_writers_with_separate_store_instances_are_serialised(root: Path) -> None:
    first = ConversationStore(root)
    second = ConversationStore(root)
    conv = first.create_conversation()
    errors: list[BaseException] = []

    def worker(store: ConversationStore, tag: str) -> None:
        try:
            for i in range(10):
                store.append_message(conv.id, "user", f"{tag}-{i}")
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(first, "a")),
        threading.Thread(target=worker, args=(second, "b")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(first.load_conversation(conv.id).messages) == 20


def test_concurrent_writes_to_different_conversations_do_not_interfere(
    store: ConversationStore,
) -> None:
    ids = [store.create_conversation().id for _ in range(4)]

    def worker(conv_id: str) -> None:
        for i in range(5):
            store.append_message(conv_id, "user", str(i))

    threads = [threading.Thread(target=worker, args=(cid,)) for cid in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    for cid in ids:
        assert len(store.load_conversation(cid).messages) == 5


# ----- no conversation content in logs or exceptions ----------------------------------


CANARY_FRAGMENTS = [CANARY[i : i + 8] for i in range(len(CANARY) - 7)]


def _leaks_canary(text: str) -> bool:
    """True if any 8-character fragment of the canary appears (catches partial leaks too)."""
    return any(fragment in text for fragment in CANARY_FRAGMENTS)


def _exception_texts(exc: BaseException) -> str:
    parts = [str(exc), repr(exc)]
    parts.extend(traceback.format_exception(exc))
    cause = exc.__cause__ or exc.__context__
    if cause is not None:
        parts.append(str(cause))
        parts.append(repr(cause))
    return "\n".join(parts)


def test_canary_text_never_reaches_logs_or_exception_text(
    store: ConversationStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[BaseException] = []
    with capture_logs() as events:
        conv = store.create_conversation()
        store.append_message(conv.id, "user", CANARY)
        store.append_message(conv.id, "assistant", CANARY, status="unknown")

        # Corrupt file that contains the canary.
        bad_id = str(uuid.uuid4())
        _write_raw(root, bad_id, b'{"text": "' + CANARY.encode() + b'"')
        store.list_conversations()
        try:
            store.load_conversation(bad_id)
        except StoreError as exc:
            raised.append(exc)

        # Invalid role carrying the canary.
        try:
            store.append_message(conv.id, "system", CANARY)  # type: ignore[arg-type]
        except StoreError as exc:
            raised.append(exc)

        # Too large carrying the canary.
        try:
            store.append_message(conv.id, "user", CANARY + "x" * history.MAX_MESSAGE_CHARS)
        except StoreError as exc:
            raised.append(exc)

        # Write failure while the canary is in the payload.
        def boom(*_a: Any, **_k: Any) -> None:
            raise OSError("simulated")

        monkeypatch.setattr(os, "replace", boom)
        try:
            store.append_message(conv.id, "user", CANARY)
        except StoreError as exc:
            raised.append(exc)
        monkeypatch.undo()

    assert len(raised) == 4
    assert events, "expected structured log events to be captured"
    for exc in raised:
        assert not _leaks_canary(_exception_texts(exc))
    for event in events:
        assert not _leaks_canary(json.dumps(event, default=str))
    names = [p.name for p in root.iterdir()]
    assert not any(_leaks_canary(name) for name in names)


def test_exceptions_are_raised_without_chained_content(
    store: ConversationStore, root: Path
) -> None:
    bad_id = str(uuid.uuid4())
    _write_raw(root, bad_id, b'{"text": "' + CANARY.encode() + b'"')
    with pytest.raises(ConversationUnreadableError) as info:
        store.load_conversation(bad_id)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
