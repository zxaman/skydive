"""Provider Settings dialog (MVP M2). Runs in the same process as the orb and panel.

Communication: the dialog calls :class:`SettingsController` directly
(in-process; no IPC). The connection test runs on a ``QThread`` so the UI
never blocks on the network. The worker emits one signal with a fixed-text
result.

Key handling: the key field is a password field. It is cleared after every
save attempt, success or failure, and the key is never shown, logged, or
placed in a label.
"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pc_agent.providers.setup import (
    DEFAULT_OPENAI_CONNECTION_ID,
    ConnectionTestResult,
    SetupError,
)
from pc_agent.ui.settings_controller import SettingsController

__all__ = ["SettingsDialog"]


class _ConnectionTestWorker(QThread):
    """Runs the blocking connection test off the UI thread."""

    finished_with = Signal(object)

    def __init__(self, controller: SettingsController, connection_id: str) -> None:
        super().__init__()
        self._controller = controller
        self._connection_id = connection_id

    def run(self) -> None:
        try:
            result: ConnectionTestResult | None = self._controller.test_connection(
                self._connection_id
            )
        except Exception as exc:  # reported as fixed text; detail dropped
            # The exception text may contain provider or path detail, so only its type is kept.
            result = ConnectionTestResult(
                status="provider_error",
                message=f"Connection test failed ({type(exc).__name__}).",
            )
        self.finished_with.emit(result)


class SettingsDialog(QDialog):
    """Provider, API key, model selection, and connection test."""

    def __init__(
        self,
        controller: SettingsController,
        parent: QWidget | None = None,
        connection_id: str = DEFAULT_OPENAI_CONNECTION_ID,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._connection_id = connection_id
        self._worker: _ConnectionTestWorker | None = None
        self.setWindowTitle("PC Agent — Provider settings")
        self.setObjectName("providerSettings")

        self._provider = QLabel("OpenAI (cloud, your own API key)")
        self._provider.setObjectName("providerName")

        self._key = QLineEdit()
        self._key.setObjectName("apiKeyInput")
        self._key.setEchoMode(QLineEdit.EchoMode.Password)
        self._key.setPlaceholderText("Paste API key")
        self._key.setMaxLength(512)

        self._save_key = QPushButton("Save key")
        self._save_key.setObjectName("btnSaveKey")
        self._key_status = QLabel("")
        self._key_status.setObjectName("keyStatus")

        self._test = QPushButton("Test connection")
        self._test.setObjectName("btnTestConnection")
        self._test_status = QLabel("Not tested yet.")
        self._test_status.setObjectName("testStatus")
        self._test_status.setWordWrap(True)

        self._model = QComboBox()
        self._model.setObjectName("modelSelect")
        self._model.setEditable(True)
        self._use_model = QPushButton("Use this model")
        self._use_model.setObjectName("btnUseModel")

        self._close = QPushButton("Close")
        self._close.setObjectName("btnCloseSettings")

        self._save_key.clicked.connect(self._on_save_key)
        self._test.clicked.connect(self._on_test)
        self._use_model.clicked.connect(self._on_use_model)
        self._close.clicked.connect(self.accept)

        key_row = QHBoxLayout()
        key_row.addWidget(self._key, 1)
        key_row.addWidget(self._save_key)
        model_row = QHBoxLayout()
        model_row.addWidget(self._model, 1)
        model_row.addWidget(self._use_model)

        layout = QVBoxLayout(self)
        layout.addWidget(self._provider)
        layout.addWidget(QLabel("API key"))
        layout.addLayout(key_row)
        layout.addWidget(self._key_status)
        layout.addWidget(QLabel("Model"))
        layout.addLayout(model_row)
        layout.addWidget(self._test)
        layout.addWidget(self._test_status)
        layout.addWidget(self._close)

        self._refresh_key_status()

    # -- state helpers ------------------------------------------------------

    def _refresh_key_status(self) -> None:
        providers = self._controller.load_providers()
        conn = next((c for c in providers.items if c.id == self._connection_id), None)
        if conn is None or conn.credential_ref is None:
            self._key_status.setText("No API key stored.")
        else:
            self._key_status.setText("An API key is stored in Windows Credential Manager.")

    def _set_busy(self, busy: bool) -> None:
        self._test.setEnabled(not busy)
        self._save_key.setEnabled(not busy)
        self._use_model.setEnabled(not busy)

    # -- handlers (also called directly by tests) ---------------------------

    def _on_save_key(self) -> None:
        secret = self._key.text()
        # Clear the widget first: the secret must not stay on screen whatever happens next.
        self._key.clear()
        try:
            self._controller.save_api_key(self._connection_id, secret)
        except SetupError as exc:
            self._key_status.setText(str(exc))
            return
        self._refresh_key_status()

    def _on_test(self) -> None:
        self._set_busy(True)
        self._test_status.setText("Testing connection…")
        self._worker = _ConnectionTestWorker(self._controller, self._connection_id)
        self._worker.finished_with.connect(self._on_test_finished)
        self._worker.start()

    def _on_test_finished(self, result: object) -> None:
        self._set_busy(False)
        if not isinstance(result, ConnectionTestResult):
            self._test_status.setText("Connection test failed.")
            return
        self._test_status.setText(result.message)
        if result.models:
            self._model.clear()
            self._model.addItems(sorted(result.models))

    def _on_use_model(self) -> None:
        model_id = self._model.currentText().strip()
        if not model_id:
            self._test_status.setText("Choose a model first.")
            return
        try:
            self._controller.choose_model(self._connection_id, model_id)
        except SetupError as exc:
            self._test_status.setText(str(exc))
            return
        self._test_status.setText(f"Model set to {model_id}.")
