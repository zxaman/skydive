"""S4.1 integration tests — floating orb window in an offscreen subprocess.

The shared pytest process must never create a QApplication, QGuiApplication
or QCoreApplication (S2/S3 invariant), so every window check runs in a
fresh interpreter with Qt's offscreen platform — the established
integration pattern (ADR-007 test strategy, S3 adapter test).
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

CONSTRUCT_AND_FLAGS_SCRIPT = """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from pc_agent.ui.orb_window import ORB_WINDOW_SIZE, OrbWindow

    # Importing the module must not create an application either.
    assert QApplication.instance() is None, "module import created a QApplication"
    app = QApplication([])

    window = OrbWindow()
    assert ORB_WINDOW_SIZE == 64, f"central size constant is {ORB_WINDOW_SIZE}, expected 64"
    assert window.width() == 64 and window.height() == 64, (
        f"window is {window.width()}x{window.height()}, expected 64x64 logical px"
    )
    flags = window.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint, "missing FramelessWindowHint"
    assert flags & Qt.WindowType.WindowStaysOnTopHint, "missing WindowStaysOnTopHint"
    assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground), (
        "missing WA_TranslucentBackground"
    )
    print("CONSTRUCT_OK")
"""

SECOND_APP_SCRIPT = """
    from PySide6.QtWidgets import QApplication
    from pc_agent.ui.orb_window import OrbWindow

    app = QApplication([])
    before = QApplication.instance()
    assert before is app
    window = OrbWindow()
    after = QApplication.instance()
    assert after is before, "window construction must not create or replace the QApplication"
    print("SINGLE_APP_OK")
"""

RENDER_SCRIPT = """
    from PySide6.QtWidgets import QApplication
    from pc_agent.ui.orb_window import ORB_WINDOW_SIZE, OrbWindow

    app = QApplication([])
    window = OrbWindow()
    window.show()
    app.processEvents()

    pixmap = window.grab()
    assert not pixmap.isNull(), "offscreen grab returned a null pixmap"
    assert pixmap.width() == ORB_WINDOW_SIZE and pixmap.height() == ORB_WINDOW_SIZE
    image = pixmap.toImage()
    center = image.pixelColor(32, 32)
    assert center.alpha() > 0, f"circle center not painted (alpha={center.alpha()})"
    corner = image.pixelColor(1, 1)
    assert corner.alpha() == 0, (
        f"window corner must stay transparent, got alpha={corner.alpha()} ({corner.name()})"
    )
    print("RENDER_OK")
"""


def _run_offscreen(script: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_orb_window_constructs_with_expected_flags_and_size() -> None:
    result = _run_offscreen(CONSTRUCT_AND_FLAGS_SCRIPT)
    assert result.returncode == 0, (
        f"construction script failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "CONSTRUCT_OK" in result.stdout


def test_orb_window_renders_offscreen() -> None:
    result = _run_offscreen(RENDER_SCRIPT)
    assert result.returncode == 0, (
        f"render script failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "RENDER_OK" in result.stdout


def test_orb_window_does_not_create_second_qapplication() -> None:
    result = _run_offscreen(SECOND_APP_SCRIPT)
    assert result.returncode == 0, (
        f"single-app script failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "SINGLE_APP_OK" in result.stdout
