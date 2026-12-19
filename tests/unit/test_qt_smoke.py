"""Qt import smoke tests (Phase 2, Sprint 2.1, task S0).

Guards the dependency decision from the Phase 2 Technical Plan (Rev 2,
decision 1): PySide6-Essentials must provide every Qt module Phase 2
relies on — QtCore (threads/timers), QtGui (screens/painting), QtWidgets
(orb/tray/menus) and QtNetwork (QLocalServer single-instance IPC).
"""

from __future__ import annotations

import importlib

import pytest
from pytestqt.qtbot import QtBot


def test_pyside6_version_reported() -> None:
    import PySide6

    assert PySide6.__version__, "PySide6.__version__ must be set"


def test_essentials_policy_no_webengine() -> None:
    # Dependency policy (ADR-003 addendum): the Essentials wheel must NOT
    # bundle heavyweight Addons modules. If a future phase legitimately
    # needs them, this policy test is updated consciously with that phase.
    with pytest.raises(ImportError):
        importlib.import_module("PySide6.QtWebEngineWidgets")


def test_qt_runtime_is_qt6() -> None:
    from PySide6 import QtCore

    assert QtCore.qVersion().startswith("6.")


def test_qtcore_classes_available() -> None:
    from PySide6 import QtCore

    for name in ("QThread", "QTimer", "QEvent", "QCoreApplication"):
        assert hasattr(QtCore, name), f"QtCore missing {name}"


def test_qtgui_classes_available() -> None:
    from PySide6 import QtGui

    for name in ("QScreen", "QPainter", "QIcon", "QMouseEvent", "QGuiApplication"):
        assert hasattr(QtGui, name), f"QtGui missing {name}"


def test_qtwidgets_classes_available() -> None:
    from PySide6 import QtWidgets

    for name in ("QApplication", "QWidget", "QSystemTrayIcon", "QMenu", "QLabel"):
        assert hasattr(QtWidgets, name), f"QtWidgets missing {name}"


def test_qtnetwork_local_ipc_classes_available() -> None:
    # The single-instance design (Technical Plan Rev 2, section 1) depends
    # on QLocalServer/QLocalSocket living in QtNetwork — Essentials must
    # ship them.
    from PySide6 import QtNetwork

    for name in ("QLocalServer", "QLocalSocket"):
        assert hasattr(QtNetwork, name), f"QtNetwork missing {name}"


def test_offscreen_widget_smoke(qtbot: QtBot) -> None:
    # Proves the pytest-qt + offscreen harness works end-to-end: a real
    # QApplication event loop creates and inspects a widget with no
    # display server (QT_QPA_PLATFORM=offscreen set in conftest).
    from PySide6.QtWidgets import QLabel

    label = QLabel("s0")
    qtbot.addWidget(label)
    assert label.text() == "s0"
