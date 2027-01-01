"""AC-5.4 Qt tests: a quarantined connection is shown, selectable, and inert.

These need PySide6 widgets. They skip where the Qt runtime is missing (for
example the Linux sandbox without libGL.so.1). A skip is not a pass: run them on
Windows, where they must report as passed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytestqt", exc_type=ImportError)
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import Qt

from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.ui.settings_controller import SettingsController
from pc_agent.ui.settings_dialog import SettingsDialog

REF = "cred_" + "5" * 32


def _write_config(path: Path) -> bytes:
    document: dict[str, Any] = {
        "providers": {
            "items": [
                {
                    "id": "old-claude",
                    "kind": "anthropic",
                    "label": "Claude work",
                    "credential_ref": REF,
                    "priority": 0,
                    "models": [],
                }
            ]
        }
    }
    raw = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


@pytest.fixture
def dialog(tmp_path: Path, qtbot: Any) -> tuple[SettingsDialog, Path]:
    path = tmp_path / "config.json"
    _write_config(path)
    controller = SettingsController(path, CredentialService(InMemoryCredentialStore()))
    widget = SettingsDialog(controller)
    qtbot.addWidget(widget)
    return widget, path


def _row_index(widget: SettingsDialog, kind: str) -> int:
    for index in range(widget._list.count()):
        if widget._list.item(index).data(Qt.ItemDataRole.UserRole) == kind:
            return index
    raise AssertionError(f"no row for {kind!r}")


def test_quarantined_connection_is_listed_with_the_exact_status(
    dialog: tuple[SettingsDialog, Path],
) -> None:
    widget, _path = dialog
    texts = [widget._list.item(i).text() for i in range(widget._list.count())]
    assert "Claude work: not available in this version" in texts


def test_selecting_the_quarantined_row_does_not_raise_and_disables_actions(
    dialog: tuple[SettingsDialog, Path], qtbot: Any
) -> None:
    widget, _path = dialog
    widget._list.setCurrentRow(_row_index(widget, "anthropic"))
    assert widget._name.text() == "Claude work"
    assert "not available in this version" in widget._role.text()
    assert widget._add.isEnabled() is False
    # F3: Remove is offered for the quarantined connection; every other action is hidden.
    assert widget._remove.isHidden() is False
    assert widget._remove.isEnabled() is True
    for control in (
        widget._key_input,
        widget._key_save,
        widget._key_replace,
        widget._test,
        widget._model,
        widget._save_model,
        widget._make_primary,
    ):
        assert control.isHidden()


def test_quarantined_connection_has_no_action_target(dialog: tuple[SettingsDialog, Path]) -> None:
    widget, _path = dialog
    widget._list.setCurrentRow(_row_index(widget, "anthropic"))
    assert widget._connection() is None
    # Handlers return early when there is no connection, so Save and Test do nothing.
    widget._on_save_key()
    widget._on_test()
    # Catalogue-bound actions have no target; only Remove resolves the saved entry.
    widget._on_set_primary()
    widget._on_save_model()
    assert widget._removable_connection() is not None


def test_showing_the_quarantined_row_does_not_change_the_file_or_credential_ref(
    dialog: tuple[SettingsDialog, Path],
) -> None:
    widget, path = dialog
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    widget._list.setCurrentRow(_row_index(widget, "anthropic"))
    widget._refresh_details()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert REF in path.read_text(encoding="utf-8")


# -- F3: Remove a quarantined connection from the dialog ----------------------


def test_remove_quarantined_connection_from_the_dialog_deletes_and_reports(
    dialog: tuple[SettingsDialog, Path], qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    widget, path = dialog
    widget._list.setCurrentRow(_row_index(widget, "anthropic"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    widget._on_remove()

    saved = json.loads(path.read_text(encoding="utf-8"))["providers"]["items"]
    assert saved == []  # the quarantined entry is removed from the file
    assert "Claude work" not in [widget._list.item(i).text() for i in range(widget._list.count())]
    assert "Claude work was removed" in widget._message.text()


def test_remove_quarantined_failure_is_reported_not_as_deleted(
    dialog: tuple[SettingsDialog, Path], qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from pc_agent.providers.errors import CredentialError

    widget, _path = dialog
    store = widget._controller._credentials.store  # the in-memory store used by the fixture

    def refuse(_ref: str) -> None:
        raise CredentialError("simulated failure")

    monkeypatch.setattr(store, "delete", refuse)
    widget._list.setCurrentRow(_row_index(widget, "anthropic"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    widget._on_remove()

    text = widget._message.text()
    assert "could not be deleted" in text
    assert "was removed" in text
    assert "No API key for it remains" not in text


# -- F4: no Custom Model UI; the dropdown offers only listed models ------------


def test_there_is_no_custom_model_input_or_label(dialog: tuple[SettingsDialog, Path]) -> None:
    widget, _path = dialog
    assert not hasattr(widget, "_custom")
    assert widget.findChild(object, "customModelInput") is None
    texts = [widget._model.itemText(i) for i in range(widget._model.count())]
    assert not any("Custom" in text for text in texts)
