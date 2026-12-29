"""Stage-level latency & accuracy telemetry for A3MELY autonomous device control."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
import time
from typing import Any

_RECENT_TRACES: deque[dict[str, Any]] = deque(maxlen=64)


@dataclass
class ControlTrace:
    platform: str
    goal: str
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
    success: bool = False

    def mark_first_action(self) -> None:
        if self.ttfa_ms is None:
            self.ttfa_ms = round((time.perf_counter() - self.t_start) * 1000.0, 2)

    def finish(self, success: bool) -> dict[str, Any]:
        self.success = bool(success)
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
