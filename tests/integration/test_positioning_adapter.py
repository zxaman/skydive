"""S3 integration test — Qt screen adapter in a real offscreen subprocess.

``screens_from_qgui()`` must run against a live ``QGuiApplication``.
Creating one inside the shared pytest process would break S2's
``QCoreApplication.instance() is None`` branches (and every test that
depends on them), so the adapter is verified in a fresh interpreter —
the established integration pattern (ADR-007 test strategy).
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

ADAPTER_SCRIPT = """
    from PySide6.QtGui import QGuiApplication
    from pc_agent.ui.positioning import ScreenMetrics, screens_from_qgui

    # Phase 1: no application yet -> explicit misuse error, not a Qt crash.
    try:
        screens_from_qgui()
    except RuntimeError:
        print("NOAPP_OK")
    else:
        raise SystemExit("expected RuntimeError without a QGuiApplication")

    app = QGuiApplication([])

    # Phase 2: the adapter mirrors the live screens exactly.
    raw = QGuiApplication.screens()
    snap = screens_from_qgui()
    assert len(snap) >= 1, "offscreen platform must expose at least one screen"
    assert len(snap) == len(raw), "adapter must snapshot every screen"
    assert sum(1 for s in snap if s.is_primary) == 1, "exactly one primary screen"
    primary = QGuiApplication.primaryScreen()
    for screen, metrics in zip(raw, snap, strict=True):
        assert isinstance(metrics, ScreenMetrics)
        area = screen.availableGeometry()
        geom = screen.geometry()
        assert metrics.name == screen.name()
        assert (metrics.x, metrics.y, metrics.width, metrics.height) == (
            area.x(), area.y(), area.width(), area.height(),
        )
        assert metrics.is_primary == (screen is primary)
        # Work area never exceeds the full geometry (logical pixels).
        assert area.x() >= geom.x() and area.y() >= geom.y()
        assert area.right() <= geom.right() and area.bottom() <= geom.bottom()
        ints = (metrics.x, metrics.y, metrics.width, metrics.height)
        assert all(isinstance(v, int) for v in ints)
    print("ADAPTER_OK")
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


def test_screens_from_qgui_offscreen_subprocess() -> None:
    result = _run_offscreen(ADAPTER_SCRIPT)
    assert result.returncode == 0, (
        f"adapter script failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "NOAPP_OK" in result.stdout
    assert "ADAPTER_OK" in result.stdout
