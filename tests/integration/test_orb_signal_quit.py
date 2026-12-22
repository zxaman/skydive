"""Signal-before-loop shutdown regression (Phase 2 — found defect fix).

A SIGTERM/SIGINT landing between ``_install_signal_handlers()`` and
``QCoreApplication::exec()`` runs the Python handler while ``in_exec``
is still false: ``quit()`` silently no-ops, the signal is consumed, and
the event loop would run forever (observed as lifecycle tests hanging
under load — the child ignored SIGTERM for 10 s and was killed).

The production heartbeat now re-issues the requested quit on its first
tick inside the loop (``_pump_quit``). This test deterministically
reproduces the pre-exec signal window in an offscreen subprocess and
asserts the loop still exits with the signal's reason — with a sentinel
safety exit so a regression fails fast instead of hanging the suite.

Signal delivery is platform-native: ``os.kill`` self-signals on POSIX;
on Windows ``os.kill`` would ``TerminateProcess`` the child (exit code
== signal number, handlers never run), so the registered handler is
invoked via ``signal.raise_signal`` instead.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

SAFETY_EXIT_CODE = 42  # sentinel: the pump failed to stop the loop


def _run(script: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_sigterm_before_event_loop_still_shuts_down() -> None:
    # Deterministic reproduction: install the real handlers, deliver
    # SIGTERM to this very process while NOT in the loop (quit() is a
    # no-op there), then enter the loop — the heartbeat pump must stop
    # it with the signal's reason instead of the 5s sentinel firing.
    script = textwrap.dedent(
        f"""
        import os
        import signal
        import sys
        import time
        from functools import partial

        from PySide6.QtCore import QCoreApplication, QTimer

        from pc_agent.ui.application import (
            _exec_event_loop,
            _install_signal_handlers,
            _pump_quit,
        )

        app = QCoreApplication([])
        state = {{"done": False, "reason": "event_loop_end"}}
        previous = _install_signal_handlers(app, state)

        # Production heartbeat wiring (the pump replaces the old no-op).
        heartbeat = QTimer()
        heartbeat.setInterval(50)
        heartbeat.timeout.connect(partial(_pump_quit, state, app))
        heartbeat.start()

        # Safety net: if the pump is broken, exit with the sentinel so
        # the test fails fast instead of hanging the suite.
        QTimer.singleShot(5000, lambda: app.exit({SAFETY_EXIT_CODE}))

        # Deliver SIGTERM while OUTSIDE the loop: the handler runs at
        # the next bytecode, quit() no-ops (in_exec false), the signal
        # is consumed — exactly the production race window.
        if sys.platform == "win32":
            # os.kill(pid, SIGTERM) is TerminateProcess on Windows
            # (CPython posixmodule.c os_kill_impl): it hard-kills the
            # process with exit code == the signal number and handlers
            # never run. raise_signal() goes through CRT raise() and
            # PyErr_CheckSignals(), invoking the handler registered
            # above synchronously — the same pre-exec state under test.
            signal.raise_signal(signal.SIGTERM)
        else:
            os.kill(os.getpid(), signal.SIGTERM)
        deadline = time.monotonic() + 2.0
        while not state.get("quit_requested") and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        assert state.get("quit_requested"), "SIGTERM handler never ran"
        assert state["reason"].startswith("signal:"), state["reason"]

        t0 = time.monotonic()
        rc = int(_exec_event_loop(app))
        elapsed = time.monotonic() - t0
        print(f"RESULT rc={{rc}} elapsed={{elapsed:.2f}} reason={{state['reason']}}")
        ok = rc == 0 and elapsed < 4.0 and state["reason"].startswith("signal:")
        for sig in previous:
            signal.signal(sig, previous[sig])
        raise SystemExit(0 if ok else 1)
        """
    )
    result = _run(script)
    out = (result.stdout + result.stderr).strip()
    assert result.returncode == 0, f"pre-exec SIGTERM not recovered\n{out}"
    assert "RESULT rc=0" in out, out
    assert "elapsed=" in out, out


def test_sigint_before_event_loop_also_recovered() -> None:
    # Same window for SIGINT (Ctrl+C during startup) — same pump path.
    script = textwrap.dedent(
        f"""
        import signal
        import time
        from functools import partial

        from PySide6.QtCore import QCoreApplication, QTimer

        from pc_agent.ui.application import (
            _exec_event_loop,
            _install_signal_handlers,
            _pump_quit,
        )

        app = QCoreApplication([])
        state = {{"done": False, "reason": "event_loop_end"}}
        _install_signal_handlers(app, state)

        heartbeat = QTimer()
        heartbeat.setInterval(50)
        heartbeat.timeout.connect(partial(_pump_quit, state, app))
        heartbeat.start()
        QTimer.singleShot(5000, lambda: app.exit({SAFETY_EXIT_CODE}))

        # Deliver SIGINT while OUTSIDE the loop to our installed handler
        # (same pre-exec window as the SIGTERM test).
        import os
        import sys

        if sys.platform == "win32":
            # See the SIGTERM test: os.kill() would TerminateProcess
            # this child on Windows; raise_signal() runs the handler
            # registered above instead.
            signal.raise_signal(signal.SIGINT)
        else:
            os.kill(os.getpid(), signal.SIGINT)

        deadline = time.monotonic() + 2.0
        while not state.get("quit_requested") and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        assert state.get("quit_requested"), "SIGINT handler never ran"

        rc = int(_exec_event_loop(app))
        print(f"RESULT rc={{rc}} reason={{state['reason']}}")
        raise SystemExit(0 if rc == 0 and state["reason"].startswith("signal:") else 1)
        """
    )
    result = _run(script)
    out = (result.stdout + result.stderr).strip()
    assert result.returncode == 0, f"pre-exec SIGINT not recovered\n{out}"
    assert "RESULT rc=0" in out, out
