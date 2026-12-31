"""End-to-End Latency Tracer for A3MELY Voice Call (`/api/web/call/live`).

Tracks per-command millisecond timings across:
  vad_ms -> upload_stt_ms -> llm_route_ms -> device_dispatch_ms -> device_exec_ms -> tts_ms -> total_ms

Emits a single scannable summary line to HF Space logs:
  [VOICE_TRACE id=xxxx] stt=420ms | llm=980ms | dispatch=150ms | exec=1200ms | tts=380ms | total=3130ms | tool=open_app
"""
from __future__ import annotations

import contextvars
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("a3mely.voice_trace")
logger.setLevel(logging.INFO)

_ACTIVE_TRACER: contextvars.ContextVar["VoiceTurnTracer | None"] = contextvars.ContextVar(
    "a3mely_voice_turn_tracer", default=None
)


def new_trace_id() -> str:
    """Return a short 6-char hex trace identifier."""
    return secrets.token_hex(3)


def record_device_relay_timing(
    dispatch_ms: int,
    exec_ms: int,
    *,
    transport: str = "firebase_relay",
) -> None:
    """Record remote device dispatch/exec timing into the active voice trace (if any)."""
    tracer = _ACTIVE_TRACER.get()
    if tracer is not None:
        tracer.record_device_timing(dispatch_ms, exec_ms, transport=transport)


@dataclass
class _TurnSpan:
    trace_id: str
    t_start: float
    vad_ms: int = 0
    source: str = "voice"
    t_stt: float | None = None
    t_llm: float | None = None
    t_tools_start: float | None = None
    t_tools_done: float | None = None
    t_tts: float | None = None
    dispatch_ms: int = 0
    exec_ms: int = 0
    tool_names: list[str] = field(default_factory=list)
    transport: str = "server"
    flushed: bool = False


class VoiceTurnTracer:
    """Stateful per-WebSocket-session tracer for voice command turns."""

    def __init__(self, user_id: int, *, emit_stdout: bool = False) -> None:
        self.user_id = int(user_id)
        self._emit_stdout = emit_stdout
        self._span: _TurnSpan | None = None
        self._local_sent_at: dict[str, float] = {}

    @property
    def current_trace_id(self) -> str:
        return self._span.trace_id if self._span else ""

    def bind_context(self) -> contextvars.Token:
        return _ACTIVE_TRACER.set(self)

    def reset_context(self, token: contextvars.Token) -> None:
        try:
            _ACTIVE_TRACER.reset(token)
        except Exception:
            pass

    def _ensure_span(self, *, source: str = "voice") -> _TurnSpan:
        if self._span is None or self._span.flushed:
            self._span = _TurnSpan(
                trace_id=new_trace_id(),
                t_start=time.monotonic(),
                vad_ms=350 if source == "voice" else 0,
                source=source,
            )
        return self._span

    def start_turn(
        self,
        trace_id: str = "",
        *,
        vad_ms: int = 0,
        source: str = "voice",
    ) -> str:
        """Start (or replace) a trace span when client signals end-of-speech or text submit."""
        if self._span and not self._span.flushed and (self._span.t_llm or self._span.t_tts):
            self.finish_turn()
        tid = (str(trace_id or "").strip()[:16]) or new_trace_id()
        self._span = _TurnSpan(
            trace_id=tid,
            t_start=time.monotonic(),
            vad_ms=max(0, int(vad_ms or 0)),
            source=source,
        )
        return tid

    def mark_stt(self) -> None:
        span = self._ensure_span(source="voice")
        if span.t_stt is None:
            span.t_stt = time.monotonic()

    def mark_tool_calls(self, names: list[str]) -> str:
        span = self._ensure_span(source="voice")
        now = time.monotonic()
        if span.t_llm is None:
            span.t_llm = now
        if span.t_tools_start is None:
            span.t_tools_start = now
        for n in names:
            clean = str(n or "").strip()
            if clean and clean not in span.tool_names:
                span.tool_names.append(clean)
        return span.trace_id

    def mark_local_dispatch(self, exec_id: str) -> None:
        self._ensure_span(source="voice")
        self._local_sent_at[exec_id] = time.monotonic()

    def mark_local_result(self, exec_id: str, client_exec_ms: int | None = None) -> None:
        sent_at = self._local_sent_at.pop(exec_id, None)
        if sent_at is None:
            return
        rtt_ms = max(0, int((time.monotonic() - sent_at) * 1000))
        if client_exec_ms is not None and client_exec_ms >= 0:
            exec_ms = int(client_exec_ms)
            dispatch_ms = max(0, rtt_ms - exec_ms)
        else:
            dispatch_ms = 0
            exec_ms = rtt_ms
        self.record_device_timing(dispatch_ms, exec_ms, transport="ws_local")

    def record_device_timing(
        self,
        dispatch_ms: int,
        exec_ms: int,
        *,
        transport: str = "firebase_relay",
    ) -> None:
        span = self._span
        if span is None or span.flushed:
            return
        span.dispatch_ms += max(0, int(dispatch_ms))
        span.exec_ms += max(0, int(exec_ms))
        span.transport = transport

    def mark_tools_done(self) -> None:
        span = self._span
        if span is None or span.flushed:
            return
        now = time.monotonic()
        span.t_tools_done = now
        self._fold_tool_wall_time(span, now)

    @staticmethod
    def _fold_tool_wall_time(span: _TurnSpan, end_ts: float) -> None:
        """exec_ms = TOTAL tool duration (all steps of e.g. phone_screen_action), not one device step."""
        if span.t_tools_start is None:
            return
        tool_wall_ms = max(0, int((end_ts - span.t_tools_start) * 1000))
        span.exec_ms = max(span.exec_ms, tool_wall_ms - span.dispatch_ms)

    def mark_tts_or_reply(self) -> None:
        span = self._span
        if span is None or span.flushed:
            return
        now = time.monotonic()
        if span.t_llm is None:
            span.t_llm = now
        if span.t_tts is None:
            span.t_tts = now

    def finish_turn(self) -> dict[str, Any] | None:
        """Finalize the current span, log the single-line summary, and return WS summary event."""
        span = self._span
        if span is None or span.flushed:
            return None
        if span.t_stt is None and span.t_llm is None and span.t_tts is None:
            return None
        span.flushed = True
        now = time.monotonic()
        if span.t_tools_done is None:
            self._fold_tool_wall_time(span, now)

        stt_ms = max(0, int((span.t_stt - span.t_start) * 1000)) if span.t_stt is not None else 0
        llm_base = span.t_stt or span.t_start
        llm_ms = max(0, int(((span.t_llm or now) - llm_base) * 1000)) if span.t_llm is not None else 0
        dispatch_ms = max(0, int(span.dispatch_ms))
        exec_ms = max(0, int(span.exec_ms))
        tts_base = span.t_tools_done or span.t_llm or span.t_start
        tts_ms = max(0, int((span.t_tts - tts_base) * 1000)) if (span.t_tts and span.t_tts >= tts_base) else 0
        end_ts = max(t for t in (span.t_tts, span.t_tools_done, now) if t is not None)
        wall_total = max(0, int((end_ts - span.t_start) * 1000)) + span.vad_ms
        total_ms = max(wall_total, span.vad_ms + stt_ms + llm_ms + exec_ms + tts_ms)
        tool_str = ",".join(span.tool_names) if span.tool_names else "none"

        line = (
            f"[VOICE_TRACE id={span.trace_id}] "
            f"stt={stt_ms}ms | llm={llm_ms}ms | dispatch={dispatch_ms}ms | "
            f"exec={exec_ms}ms | tts={tts_ms}ms | total={total_ms}ms | tool={tool_str}"
        )
        logger.info("%s", line)
        if self._emit_stdout:
            print(line, flush=True)

        return {
            "type": "trace_summary",
            "trace_id": span.trace_id,
            "vad_ms": span.vad_ms,
            "upload_stt_ms": stt_ms,
            "llm_route_ms": llm_ms,
            "device_dispatch_ms": dispatch_ms,
            "device_exec_ms": exec_ms,
            "tts_ms": tts_ms,
            "total_ms": total_ms,
            "tool": tool_str,
            "transport": span.transport,
            "summary": line,
        }


__all__ = [
    "VoiceTurnTracer",
    "new_trace_id",
    "record_device_relay_timing",
]
