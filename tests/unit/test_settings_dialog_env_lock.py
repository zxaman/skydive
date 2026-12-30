"""F2 Qt tests: the Settings dialog is read-only while the environment sets the provider list.

These need PySide6 widgets and skip where the Qt runtime is missing (for example
the Linux sandbox without libGL.so.1). A skip is not a pass: run them on Windows,
where they must report as passed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytestqt", exc_type=ImportError)
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from pc_agent.providers.credentials import CredentialService, InMemoryCredentialStore
from pc_agent.ui.settings_controller import SettingsController
from pc_agent.ui.settings_dialog import SettingsDialog

ENV_REF = "cred_" + "3" * 32
ENV_LABEL = "ENV-ONLY LABEL"
ENV_VAR = "PC_AGENT_PROVIDERS__ITEMS"


def _env_list() -> str:
    item: dict[str, Any] = {
        "id": "openai-default",
        "kind": "openai",
        "label": ENV_LABEL,
        "enabled": True,
        "priority": 0,
        "credential_ref": ENV_REF,
        "models": [],
        "routing_models": [],
    }
    return json.dumps([item])


def _make_dialog(tmp_path: Path, qtbot: Any) -> tuple[SettingsDialog, Path, bytes]:
    path = tmp_path / "config.json"
    raw = json.dumps({"app_name": "x"}).encode("utf-8")
    path.write_bytes(raw)
    store = InMemoryCredentialStore()
    store.store(ENV_REF, "sk-ENVDIALOG-" + "d" * 30)
    controller = SettingsController(path, CredentialService(store))
    dialog = SettingsDialog(controller)
    qtbot.addWidget(dialog)
    return dialog, path, raw


@pytest.fixture
def locked(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[SettingsDialog, Path, bytes]:
    monkeypatch.setenv(ENV_VAR, _env_list())
    return _make_dialog(tmp_path, qtbot)


def test_notice_names_the_variable_and_is_visible(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, _path, _raw = locked
    assert not dialog._env_notice.isHidden()
    assert ENV_VAR in dialog._env_notice.text()
    assert "read-only" in dialog._env_notice.text()
    assert ENV_LABEL not in dialog._env_notice.text()


def test_every_provider_write_control_is_disabled(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, _path, _raw = locked
    for widget in dialog._write_widgets():
        assert not widget.isEnabled(), widget.objectName()


def test_write_controls_stay_disabled_after_a_busy_cycle(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, _path, _raw = locked
    dialog._set_busy(True)
    dialog._set_busy(False)  # a finished test must not re-enable writes
    for widget in dialog._write_widgets():
        assert not widget.isEnabled(), widget.objectName()


def test_environment_only_connection_is_listed(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, _path, _raw = locked
    kinds = [
        dialog._list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dialog._list.count())
    ]
    assert "openai" in kinds
    connection = dialog._connection()
    assert connection is not None
    assert connection.label == ENV_LABEL


def test_test_connection_stays_available_while_locked(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, _path, _raw = locked
    assert dialog._test.isEnabled()


def test_remove_is_refused_before_the_confirmation_prompt(
    locked: tuple[SettingsDialog, Path, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, path, raw = locked

    def must_not_prompt(*_: object, **__: object) -> None:
        raise AssertionError("confirmation shown for a locked list")

    monkeypatch.setattr(QMessageBox, "question", must_not_prompt)
    dialog._selected_kind = "openai"
    dialog._on_remove()
    assert ENV_VAR in dialog._message.text()
    assert path.read_bytes() == raw


def test_replace_and_save_key_are_refused_and_keep_the_typed_text(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, path, raw = locked
    dialog._selected_kind = "openai"
    dialog._on_replace_key()
    assert not dialog._key_mode
    dialog._key_input.setText("sk-typed-but-refused")
    dialog._on_save_key()
    assert dialog._key_input.text() == "sk-typed-but-refused"
    assert path.read_bytes() == raw


def test_set_primary_and_model_save_are_refused(
    locked: tuple[SettingsDialog, Path, bytes],
) -> None:
    dialog, path, raw = locked
    dialog._selected_kind = "openai"
    dialog._on_set_primary()
    dialog._on_save_model()
    assert ENV_VAR in dialog._message.text()
    assert path.read_bytes() == raw


def test_no_notice_and_normal_controls_without_an_override(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.delenv("PC_AGENT_PROVIDERS", raising=False)
    dialog, _path, _raw = _make_dialog(tmp_path, qtbot)
    assert dialog._env_notice.isHidden()
    dialog._selected_kind = "openai"
    dialog._refresh_details()
    assert dialog._add.isEnabled()  # not added yet, so Add is available
