"""Explicit Task State Machine & Structured Stage-Level Execution Tracing for A3MELY Control.

Every autonomous control task transitions explicitly through `TaskState` and records a
privacy-safe `ControlTrace` with per-step `StepTrace` entries (observation source,
detected UI element count, selected target, action, expected vs actual state transition,
verification result, stage timings, and recovery attempts).
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from enum import Enum
import time
from typing import Any

_RECENT_TRACES: deque[dict[str, Any]] = deque(maxlen=64)


class TaskState(str, Enum):
    PLANNING = "PLANNING"
    OBSERVING = "OBSERVING"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RECOVERING = "RECOVERING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    CANCELLED = "CANCELLED"


@dataclass
class StepTrace:
    step_idx: int
    state: str
    app: str = ""
    observation_source: str = ""  # "uia+vision" | "a11y+vision" | "uia_only" | "a11y_only"
    elements_count: int = 0
    loading_detected: bool = False
    selected_target: str = ""
    selection_reason: str = ""
    action: str = ""
    exec_ok: bool = False
    exec_summary: str = ""
    expected_transition: str = ""
    actual_transition: str = ""
    verified: bool = False
    observe_ms: float = 0.0
    decide_ms: float = 0.0
    execute_ms: float = 0.0
    verify_ms: float = 0.0
    recovery_note: str = ""


@dataclass
class ControlTrace:
    platform: str
    goal: str
    interpreted_objective: str = ""
    state: str = TaskState.PLANNING.value
    t_start: float = field(default_factory=time.perf_counter)
    ttfa_ms: float | None = None
    total_ms: float = 0.0
    llm_calls: int = 0
    llm_stream_calls: int = 0
    llm_ttft_ms: list[float] = field(default_factory=list)
    llm_total_ms: float = 0.0
    capture_calls: int = 0
    capture_ms: float = 0.0
    som_ms: float = 0.0
    device_rtts: int = 0
    device_ms: float = 0.0
    fast_path_tier: str = ""  # "instant" | "direct_ui" | ""
    recovery_events: int = 0
    blocked_repeats: int = 0
    done_rechecks: int = 0
    verification_failures: int = 0
    success: bool = False
    final_reason: str = ""
    steps: list[StepTrace] = field(default_factory=list)

    def set_state(self, new_state: TaskState) -> None:
        self.state = new_state.value

    def mark_first_action(self) -> None:
        if self.ttfa_ms is None:
            self.ttfa_ms = round((time.perf_counter() - self.t_start) * 1000.0, 2)

    def add_step(self, step: StepTrace) -> None:
        self.steps.append(step)

    def finish(self, final_state: TaskState, reason: str = "") -> dict[str, Any]:
        self.state = final_state.value
        self.success = final_state == TaskState.COMPLETED
        self.final_reason = (reason or "")[:200]
        self.total_ms = round((time.perf_counter() - self.t_start) * 1000.0, 2)
        if self.ttfa_ms is None:
            self.ttfa_ms = self.total_ms
        rec = asdict(self)
        rec.pop("t_start", None)
        _RECENT_TRACES.append(rec)
        return rec


def get_recent_control_traces(limit: int = 20) -> list[dict[str, Any]]:
    items = list(_RECENT_TRACES)
    return items[-max(1, int(limit)) :]


def get_last_control_trace() -> dict[str, Any] | None:
    return _RECENT_TRACES[-1] if _RECENT_TRACES else None
