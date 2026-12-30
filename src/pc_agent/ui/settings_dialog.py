"""Provider Settings dialog (MVP M2, multi-provider). Same process as orb and panel.

- Left: the provider catalogue. Each entry shows its real state: not added,
  primary, secondary, or "not available yet" (no adapter in this build).
- Right: details for the selected provider. The API key is never shown. After
  a save, the field shows only "API key saved". Replace, Remove, Test, model
  choice, and Set as primary are available once a provider is added.

The connection test runs on a QThread, so the UI never waits on the network.
Its result is reported in fixed text, including the HTTP status code.
The dialog cannot be closed while a test is running, so the thread is never
destroyed mid-run.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pc_agent.config.settings import provider_list_override_vars
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig, primary_connection
from pc_agent.providers.setup import ConnectionTestResult, SetupError
from pc_agent.ui.activity_state import (
    ActivityStatus,
    connecting,
    connection_failed,
    idle,
    ready_or_idle,
)
from pc_agent.ui.provider_rows import (
    UNAVAILABLE_IN_VERSION,
    build_provider_rows,
    find_spec,
    quarantined_connection,
)
from pc_agent.ui.settings_controller import SettingsController, provider_list_locked_message

__all__ = ["SettingsDialog"]

_CUSTOM_MODEL_LABEL = "Custom model..."
_PLACEHOLDER = "Test connection to load models"


class _ConnectionTestWorker(QThread):
    """Runs the blocking connection test off the UI thread."""

    finished_with = Signal(object)

    def __init__(self, controller: SettingsController, connection_id: str) -> None:
        super().__init__()
        self._controller = controller
        self._connection_id = connection_id

    def run(self) -> None:
        try:
            result = self._controller.test_connection(self._connection_id)
        except Exception as exc:  # reported as fixed text; the detail is dropped
            result = ConnectionTestResult(
                status="provider_error",
                message=f"Connection test failed ({type(exc).__name__}).",
            )
        self.finished_with.emit(result)


class SettingsDialog(QDialog):
    """Add, configure, test, and choose providers."""

    #: Emitted with an :class:`ActivityStatus` so the panel can show progress.
    provider_status_changed = Signal(object)

    def __init__(self, controller: SettingsController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._worker: _ConnectionTestWorker | None = None
        self._testing_id: str | None = None
        self._busy = False
        self._selected_kind: str | None = None
        self._test_result: ConnectionTestResult | None = None
        self._key_mode = False  # True while the key field is shown (add or replace)
        self.setWindowTitle("PC Agent: provider settings")
        self.setObjectName("providerSettings")
        self.setMinimumSize(560, 460)

        # -- left: catalogue ------------------------------------------------
        self._list = QListWidget()
        self._list.setObjectName("providerList")
        self._list.setMinimumWidth(190)
        self._list.currentItemChanged.connect(self._on_selection_changed)
        self._add = QPushButton("Add Provider")
        self._add.setObjectName("btnAddProvider")
        self._add.clicked.connect(self._on_add_provider)
        left = QVBoxLayout()
        left.addWidget(QLabel("Providers"))
        left.addWidget(self._list, 1)
        left.addWidget(self._add)

        # -- right: details -------------------------------------------------
        self._name = QLabel("")
        self._name.setObjectName("providerName")
        self._role = QLabel("")
        self._role.setObjectName("providerRole")
        self._notice = QLabel("")
        self._notice.setObjectName("providerNotice")
        self._notice.setWordWrap(True)

        self._key_status = QLabel("")
        self._key_status.setObjectName("keyStatus")
        self._key_status.setWordWrap(True)
        self._key_input = QLineEdit()
        self._key_input.setObjectName("apiKeyInput")
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("Paste API key (hidden after saving)")
        self._key_input.setMaxLength(512)
        self._key_save = QPushButton("Save key")
        self._key_save.setObjectName("btnSaveKey")
        self._key_save.clicked.connect(self._on_save_key)
        self._key_replace = QPushButton("Replace API key")
        self._key_replace.setObjectName("btnReplaceKey")
        self._key_replace.clicked.connect(self._on_replace_key)
        key_row = QHBoxLayout()
        key_row.addWidget(self._key_input, 1)
        key_row.addWidget(self._key_save)

        self._test = QPushButton("Test connection")
        self._test.setObjectName("btnTestConnection")
        self._test.clicked.connect(self._on_test)
        self._test_status = QLabel("Not tested in this session.")
        self._test_status.setObjectName("testStatus")
        self._test_status.setWordWrap(True)

        self._model = QComboBox()
        self._model.setObjectName("modelSelect")
        self._model.currentIndexChanged.connect(self._on_model_choice_changed)
        self._custom = QLineEdit()
        self._custom.setObjectName("customModelInput")
        self._custom.setPlaceholderText("Model ID, for example gpt-4o-mini")
        self._custom.setVisible(False)
        self._save_model = QPushButton("Save model")
        self._save_model.setObjectName("btnSaveModel")
        self._save_model.clicked.connect(self._on_save_model)

        self._make_primary = QPushButton("Set as primary")
        self._make_primary.setObjectName("btnSetPrimary")
        self._make_primary.clicked.connect(self._on_set_primary)
        self._remove = QPushButton("Remove provider")
        self._remove.setObjectName("btnRemoveProvider")
        self._remove.clicked.connect(self._on_remove)

        self._message = QLabel("")
        self._message.setObjectName("settingsMessage")
        self._message.setWordWrap(True)

        self._close = QPushButton("Close")
        self._close.setObjectName("btnCloseSettings")
        self._close.clicked.connect(self.accept)

        right = QVBoxLayout()
        right.addWidget(self._name)
        right.addWidget(self._role)
        right.addWidget(self._notice)
        right.addWidget(QLabel("API key"))
        right.addWidget(self._key_status)
        right.addLayout(key_row)
        right.addWidget(self._key_replace)
        right.addWidget(QLabel("Connection"))
        right.addWidget(self._test)
        right.addWidget(self._test_status)
        right.addWidget(QLabel("Model"))
        right.addWidget(self._model)
        right.addWidget(self._custom)
        right.addWidget(self._save_model)
        right.addWidget(self._make_primary)
        right.addWidget(self._remove)
        right.addStretch(1)
        right.addWidget(self._message)

        body = QHBoxLayout()
        body.addLayout(left)
        body.addLayout(right, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self._close)

        self._env_notice = QLabel("")
        self._env_notice.setObjectName("providerEnvNotice")
        self._env_notice.setWordWrap(True)
        self._env_notice.setVisible(False)
        root = QVBoxLayout(self)
        root.addWidget(self._env_notice)  # the lock notice sits above the providers
        root.addLayout(body, 1)
        root.addLayout(footer)

        self._refresh_list()
        self._refresh_details()
        self._apply_lock()

    # -- helpers -------------------------------------------------------------

    def _current_config(self) -> ProvidersConfig:
        return self._controller.load()

    def _config_readable(self) -> bool:
        """False when the configuration cannot be loaded. The dialog then goes read-only.

        Editing from an empty view could overwrite the user's real providers,
        so every control stays disabled until the file is fixed.
        """
        try:
            self._current_config()
        except SetupError as exc:
            self._list.setEnabled(False)
            self._add.setEnabled(False)
            self._set_configured_controls(visible=False)
            self._name.setText("Provider settings are unavailable")
            self._role.setText("")
            self._notice.setText("")
            self._show_message(str(exc))
            return False
        self._list.setEnabled(not self._busy)
        return True

    def _connection(self) -> ConnectionConfig | None:
        if self._selected_kind is None:
            return None
        spec = find_spec(self._selected_kind)
        if spec is None:
            # AC-5.4: a kind outside the catalogue has no actions. Every
            # handler already returns when this is None.
            return None
        return self._controller.connection_for(spec.default_connection_id)

    def _show_message(self, text: str) -> None:
        self._message.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (
            self._test,
            self._key_save,
            self._key_replace,
            self._save_model,
            self._make_primary,
            self._remove,
            self._add,
        ):
            widget.setEnabled(not busy)
        self._list.setEnabled(not busy)
        self._apply_lock()

    # -- environment lock (F2) -----------------------------------------------

    def _write_widgets(self) -> tuple[QWidget, ...]:
        return (
            self._add,
            self._key_input,
            self._key_save,
            self._key_replace,
            self._model,
            self._custom,
            self._save_model,
            self._make_primary,
            self._remove,
        )

    def _apply_lock(self) -> None:
        """While the environment sets the provider list, show why and disable every write.

        Connection tests stay available: they send nothing to the settings file.
        """
        names = provider_list_override_vars()
        self._env_notice.setText(provider_list_locked_message(names) if names else "")
        self._env_notice.setVisible(bool(names))
        if names:
            for widget in self._write_widgets():
                widget.setEnabled(False)

    def _refuse_if_locked(self) -> bool:
        """Show the lock message and return True when writes are refused."""
        names = provider_list_override_vars()
        if not names:
            return False
        self._show_message(provider_list_locked_message(names))
        return True

    def _emit(self, status: ActivityStatus) -> None:
        self.provider_status_changed.emit(status)

    # -- list ----------------------------------------------------------------

    def _refresh_list(self) -> None:
        if not self._config_readable():
            return
        config = self._current_config()
        rows = build_provider_rows(SettingsController.catalog(), config.items)
        keep = self._selected_kind
        self._list.blockSignals(True)
        self._list.clear()
        for row in rows:
            item = QListWidgetItem(f"{row.name}: {row.status}")
            item.setData(Qt.ItemDataRole.UserRole, row.kind)
            self._list.addItem(item)
            if row.kind == keep:
                self._list.setCurrentItem(item)
        if keep is None and self._list.count():
            self._list.setCurrentRow(0)
            self._selected_kind = self._list.item(0).data(Qt.ItemDataRole.UserRole)
        self._list.blockSignals(False)

    def _on_selection_changed(self, current: QListWidgetItem | None, _previous: object) -> None:
        if current is None:
            return
        self._selected_kind = current.data(Qt.ItemDataRole.UserRole)
        self._test_result = None
        self._key_mode = False
        self._refresh_details()

    # -- details -------------------------------------------------------------

    def _refresh_details(self) -> None:
        self._render_details()
        self._apply_lock()

    def _render_details(self) -> None:
        if self._selected_kind is None or not self._config_readable():
            return
        spec = find_spec(self._selected_kind)
        if spec is None:
            self._show_quarantined(self._selected_kind)
            return
        conn = self._connection()
        self._name.setText(spec.display_name)
        self._message.setText("")

        if not spec.adapter_available:
            self._role.setText("Status: not available yet")
            self._notice.setText(spec.unavailable_reason)
            self._set_configured_controls(visible=False)
            self._add.setEnabled(False)
            return

        self._notice.setText("")
        if conn is None:
            self._role.setText("Status: not added")
            self._add.setEnabled(True)
            self._set_configured_controls(visible=False)
            return

        self._add.setEnabled(False)
        primary_conn = primary_connection(self._current_config().items)
        role_word = (
            "primary" if primary_conn is not None and primary_conn.id == conn.id else "secondary"
        )
        self._role.setText(f"Role: {role_word}" + ("" if conn.enabled else " (disabled)"))
        has_key = conn.credential_ref is not None
        self._key_status.setText(
            "API key saved in Windows Credential Manager. The key is hidden."
            if has_key
            else "No API key saved. Paste the key below and press Save key."
        )
        self._set_configured_controls(visible=True)
        # Key widgets are set after the generic show, so they win.
        self._key_input.setVisible(not has_key or self._key_mode)
        self._key_save.setVisible(not has_key or self._key_mode)
        self._key_replace.setVisible(has_key and not self._key_mode)
        self._test.setEnabled(has_key)
        primary = primary_connection(self._current_config().items)
        is_primary = primary is not None and primary.id == conn.id
        self._make_primary.setEnabled(not is_primary and conn.enabled)
        self._fill_model_choices(conn)
        if self._test_result is not None:
            self._test_status.setText(self._test_result.message)
        elif conn.selected_model:
            self._test_status.setText(f"Saved model: {conn.selected_model}.")
        else:
            self._test_status.setText("Not tested in this session.")

    def _show_quarantined(self, kind: str) -> None:
        """AC-5.4 details: the saved connection is kept but cannot be used or changed."""
        saved = quarantined_connection(self._current_config().items, kind)
        self._name.setText(saved.label if saved is not None and saved.label else kind)
        self._message.setText("")
        self._role.setText(f"Status: {UNAVAILABLE_IN_VERSION}")
        self._notice.setText(
            "This saved connection is kept in your settings, but this version cannot use it. "
            "Nothing is sent to it, and its key is not shown."
        )
        self._set_configured_controls(visible=False)
        self._add.setEnabled(False)

    def _set_configured_controls(self, *, visible: bool) -> None:
        for widget in (
            self._key_status,
            self._key_input,
            self._key_save,
            self._key_replace,
            self._test,
            self._test_status,
            self._model,
            self._custom,
            self._save_model,
            self._make_primary,
            self._remove,
        ):
            widget.setVisible(visible)
        if not visible:
            self._custom.setVisible(False)

    def _fill_model_choices(self, conn: ConnectionConfig) -> None:
        models = [m.model_id for m in conn.models]
        if conn.selected_model and conn.selected_model not in models:
            models.append(conn.selected_model)
        self._model.blockSignals(True)
        self._model.clear()
        if not models:
            self._model.addItem(_PLACEHOLDER)
            self._model.setEnabled(False)
        else:
            self._model.setEnabled(True)
            for model_id in models:
                self._model.addItem(model_id)
            self._model.addItem(_CUSTOM_MODEL_LABEL)
            if conn.selected_model:
                self._model.setCurrentText(conn.selected_model)
        self._model.blockSignals(False)
        self._custom.setVisible(False)
        self._custom.clear()

    def _populate_models_from_test(self, models: tuple[str, ...], conn: ConnectionConfig) -> None:
        choices = sorted(set(models) | ({conn.selected_model} if conn.selected_model else set()))
        self._model.blockSignals(True)
        self._model.clear()
        if not choices:
            self._model.addItem(_PLACEHOLDER)
            self._model.setEnabled(False)
        else:
            self._model.setEnabled(True)
            for model_id in choices:
                self._model.addItem(model_id)
            self._model.addItem(_CUSTOM_MODEL_LABEL)
            if conn.selected_model:
                self._model.setCurrentText(conn.selected_model)
        self._model.blockSignals(False)

    def _on_model_choice_changed(self, _index: int) -> None:
        self._custom.setVisible(self._model.currentText() == _CUSTOM_MODEL_LABEL)

    # -- handlers ------------------------------------------------------------

    def _on_add_provider(self) -> None:
        if self._refuse_if_locked() or self._selected_kind is None:
            return
        try:
            self._controller.add_provider(self._selected_kind)
        except SetupError as exc:
            self._show_message(str(exc))
            return
        self._key_mode = True
        self._refresh_list()
        self._refresh_details()
        self._show_message("Provider added. Paste its API key to continue.")

    def _on_replace_key(self) -> None:
        if self._refuse_if_locked():
            return
        self._key_mode = True
        self._key_input.setVisible(True)
        self._key_save.setVisible(True)
        self._key_replace.setVisible(False)
        self._key_status.setText("Paste the new API key. The old key is replaced.")

    def _on_save_key(self) -> None:
        if self._refuse_if_locked():
            return
        conn = self._connection()
        if conn is None:
            return
        secret = self._key_input.text()
        # Clear the field first. The key must not stay on screen after the save attempt.
        self._key_input.clear()
        try:
            if conn.credential_ref is None:
                self._controller.save_api_key(conn.id, secret)
            else:
                self._controller.replace_api_key(conn.id, secret)
        except SetupError as exc:
            self._show_message(str(exc))
            self._key_status.setText("The key was not saved. Paste it again.")
            return
        self._key_mode = False
        self._test_result = None
        self._show_message("API key saved. Next, test the connection.")
        self._refresh_details()

    def _on_test(self) -> None:
        conn = self._connection()
        if conn is None or conn.credential_ref is None:
            return
        self._set_busy(True)
        self._testing_id = conn.id
        self._test_status.setText("Testing connection...")
        self._emit(connecting(conn.label or conn.kind))
        self._worker = _ConnectionTestWorker(self._controller, conn.id)
        self._worker.finished_with.connect(self._on_test_finished)
        self._worker.start()

    def _on_test_finished(self, result: object) -> None:
        self._set_busy(False)
        tested_id, self._testing_id = self._testing_id, None
        conn = self._controller.connection_for(tested_id) if tested_id else None
        if not isinstance(result, ConnectionTestResult) or conn is None:
            self._emit(
                connection_failed(ConnectionTestResult("provider_error", "Connection test failed."))
            )
            if conn is not None and conn.kind == self._selected_kind:
                self._test_status.setText("Connection test failed.")
            return
        label = conn.label or conn.kind
        if result.ok:
            self._emit(ready_or_idle(label, conn.selected_model, result))
        else:
            self._emit(connection_failed(result))
        # Apply the result only to the provider that was tested.
        if conn.kind == self._selected_kind:
            self._test_result = result
            self._test_status.setText(result.message)
            if result.ok:
                self._populate_models_from_test(result.models, conn)
        self._refresh_list()

    def _on_save_model(self) -> None:
        if self._refuse_if_locked():
            return
        conn = self._connection()
        if conn is None:
            return
        choice = self._model.currentText()
        model_id = self._custom.text() if choice == _CUSTOM_MODEL_LABEL else choice
        try:
            self._controller.choose_model(conn.id, model_id.strip())
        except SetupError as exc:
            self._show_message(str(exc))
            return
        self._show_message(f"Model saved: {model_id.strip()}.")
        self._refresh_details()

    def _on_set_primary(self) -> None:
        if self._refuse_if_locked():
            return
        conn = self._connection()
        if conn is None:
            return
        try:
            self._controller.set_primary(conn.id)
        except SetupError as exc:
            self._show_message(str(exc))
            return
        self._show_message(f"{conn.label or conn.kind} is now the primary provider.")
        self._refresh_list()
        self._refresh_details()

    def _on_remove(self) -> None:
        if self._refuse_if_locked():
            return
        conn = self._connection()
        if conn is None:
            return
        label = conn.label or conn.kind
        answer = QMessageBox.question(
            self,
            "Remove provider",
            f"Remove {label}? Its API key will be deleted from Windows Credential Manager.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._controller.remove_provider(conn.id)
        except SetupError as exc:
            self._show_message(str(exc))
            return
        self._test_result = None
        self._key_mode = False
        self._refresh_list()
        self._refresh_details()
        self._show_message(f"{label} was removed.")
        self._emit(idle())

    # -- closing -------------------------------------------------------------

    def _test_running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def accept(self) -> None:
        if self._test_running():
            self._show_message("Please wait for the connection test to finish.")
            return
        super().accept()

    def reject(self) -> None:
        if self._test_running():
            self._show_message("Please wait for the connection test to finish.")
            return
        super().reject()
