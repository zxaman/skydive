"""Activity status model (MVP F). Qt-free. Verified provider is never a running task."""

from __future__ import annotations

from pc_agent.providers.setup import ConnectionTestResult
from pc_agent.ui.activity_state import (
    ActivityState,
    connecting,
    connection_failed,
    idle,
    ready_or_idle,
    task_completed,
    task_failed,
    task_running,
)

OK = ConnectionTestResult(status="ok", message="Connected.", models=("gpt-x",))
BAD = ConnectionTestResult(
    status="auth_failed", message="The provider rejected this API key (HTTP 401)."
)


def test_idle_is_the_default_truthful_state() -> None:
    status = idle()
    assert status.label == "Idle"
    assert status.detail == "No task running."


def test_a_successful_test_with_a_model_is_ready_not_running() -> None:
    status = ready_or_idle("OpenAI", "gpt-x", OK)
    assert status.state is ActivityState.READY
    assert status.state is not ActivityState.RUNNING


def test_a_successful_test_without_a_model_stays_idle_with_guidance() -> None:
    status = ready_or_idle("OpenAI", None, OK)
    assert status.state is ActivityState.IDLE
    assert "Choose a model" in status.detail


def test_a_failed_test_is_failed_with_the_safe_message() -> None:
    status = ready_or_idle("OpenAI", "gpt-x", BAD)
    assert status.state is ActivityState.FAILED
    assert status.detail == BAD.message


def test_connecting_names_the_provider() -> None:
    status = connecting("OpenAI")
    assert status.state is ActivityState.CONNECTING
    assert "OpenAI" in status.detail


def test_nothing_but_real_tasks_produce_running_or_completed() -> None:
    assert task_running("Open Notepad").state is ActivityState.RUNNING
    assert task_completed("Open Notepad").state is ActivityState.COMPLETED
    assert task_failed("Open Notepad").state is ActivityState.FAILED
    assert connection_failed(BAD).state is ActivityState.FAILED
