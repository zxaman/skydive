"""Activity status model for the orb panel (MVP F). Qt-free and pure.

States and their meaning:

- ``IDLE``: no task running and no provider check in progress.
- ``CONNECTING``: a provider connection test is in progress.
- ``READY``: a provider was verified this session and has a model selected.
- ``RUNNING``: a user task is executing. Nothing sets this yet: task
  execution arrives with the Brain (M4).
- ``COMPLETED`` / ``FAILED``: a task finished or failed (also M4).

A saved key or a successful connection test is never ``RUNNING``.
Detail text is fixed, safe, and never contains a key or provider text.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pc_agent.providers.setup import ConnectionTestResult

__all__ = [
    "ActivityState",
    "ActivityStatus",
    "connecting",
    "connection_failed",
    "idle",
    "ready_or_idle",
    "task_completed",
    "task_failed",
    "task_running",
]


class ActivityState(Enum):
    IDLE = "Idle"
    CONNECTING = "Connecting"
    READY = "Ready"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"


@dataclass(frozen=True, slots=True)
class ActivityStatus:
    state: ActivityState
    detail: str

    @property
    def label(self) -> str:
        return self.state.value


def idle() -> ActivityStatus:
    return ActivityStatus(ActivityState.IDLE, "No task running.")


def connecting(provider_name: str) -> ActivityStatus:
    return ActivityStatus(ActivityState.CONNECTING, f"Testing connection to {provider_name}...")


def ready_or_idle(
    provider_name: str, model_id: str | None, result: ConnectionTestResult
) -> ActivityStatus:
    """Status after a connection test that succeeded. Verified is not running."""
    if not result.ok:
        return connection_failed(result)
    if model_id is None:
        return ActivityStatus(
            ActivityState.IDLE,
            f"Connected to {provider_name}. Choose a model to get ready.",
        )
    return ActivityStatus(
        ActivityState.READY,
        f"{provider_name} connected. Model: {model_id}.",
    )


def connection_failed(result: ConnectionTestResult) -> ActivityStatus:
    return ActivityStatus(ActivityState.FAILED, result.message)


def task_running(task_label: str) -> ActivityStatus:
    """Reserved for M4: a real user task has started."""
    return ActivityStatus(ActivityState.RUNNING, task_label)


def task_completed(task_label: str) -> ActivityStatus:
    """Reserved for M4: a task finished and its outcome was verified."""
    return ActivityStatus(ActivityState.COMPLETED, task_label)


def task_failed(task_label: str) -> ActivityStatus:
    """Reserved for M4: a task failed."""
    return ActivityStatus(ActivityState.FAILED, task_label)
