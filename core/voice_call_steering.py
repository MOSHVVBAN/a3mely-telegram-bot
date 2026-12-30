"""Real-time mid-task voice steering listener for A3MELY Voice Call.

While a synchronous tool call or autonomous device task is running, Gemini Live
cannot accept a new turn until `toolResponse` is sent. This listener captures
the user's live microphone PCM stream via `StudyPcmVadBuffer`, transcribes it
in ~200ms via Groq Whisper / Gemini fallback, and immediately either:
  1. Aborts the active autonomous task (`وقف` / `الغي` / `stop` / ...),
  2. Injects a live mid-task correction (`LIVE_USER_UPDATE`) into the next step, or
  3. Forwards the spoken utterance straight to Gemini Live if the task just finished,
     guaranteeing zero dead-zone and zero lost syllables during/after task completion.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from core.study_live_protocol import _append_recent_turn
from core.study_voice_stt import StudyPcmVadBuffer, transcribe_pcm16_sync

logger = logging.getLogger("a3mely.voice_steering")

_STEERING_STT_PROMPT = (
    "أوامر تحكم وتوجيه سريع باللهجة المصرية للموبايل والكمبيوتر مع أسماء تطبيقات وأماكن ومواقع."
)


class MidTaskVoiceListener:
    """Non-blocking VAD + STT listener active during `tool_busy` and transition boundaries."""

    def __init__(self) -> None:
        self._vad = StudyPcmVadBuffer(
            rms_threshold=560.0,
            silence_end_sec=0.62,
            min_speech_sec=0.26,
            max_utterance_sec=10.0,
        )
        self._tasks: set[asyncio.Task] = set()

    @property
    def is_capturing(self) -> bool:
        return bool(self._vad._in_speech)

    def reset(self) -> None:
        self._vad.reset()

    def feed_base64(self, b64_data: str) -> tuple[bool, bytes | None]:
        return self._vad.feed_base64(b64_data)

    def spawn_handle(
        self,
        pcm_bytes: bytes,
        *,
        uid: int,
        recent_turns: list[str],
        websocket: Any,
        send_to_gemini_fn: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        task = asyncio.create_task(
            self._process(
                pcm_bytes,
                uid=uid,
                recent_turns=recent_turns,
                websocket=websocket,
                send_to_gemini_fn=send_to_gemini_fn,
            )
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def cancel_all(self) -> None:
        for t in list(self._tasks):
            if not t.done():
                t.cancel()
        self._tasks.clear()

    async def _process(
        self,
        pcm_bytes: bytes,
        *,
        uid: int,
        recent_turns: list[str],
        websocket: Any,
        send_to_gemini_fn: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        try:
            txt = (await asyncio.to_thread(transcribe_pcm16_sync, pcm_bytes, _STEERING_STT_PROMPT) or "").strip()
            if not txt:
                return
            _append_recent_turn(recent_turns, "المستخدم", txt)
            try:
                await websocket.send_json({"type": "user_transcript", "text": txt})
            except Exception:
                pass

            from core.autonomous_device_executor import inject_user_steering

            sr = inject_user_steering(uid, txt)
            if sr == "abort":
                try:
                    await websocket.send_json({"type": "call_progress", "text": ""})
                    await websocket.send_json({"type": "call_feedback", "ok": True, "message": "تم إيقاف المهمة فوراً."})
                except Exception:
                    pass
                return
            if sr == "steered":
                try:
                    await websocket.send_json({"type": "call_progress", "text": "وصلت ملاحظتك — جاري التعديل..."})
                    await websocket.send_json({"type": "call_feedback", "ok": True, "message": f"وصلت ملاحظتك: {txt[:90]}"})
                except Exception:
                    pass
                return

            # Task already finished (or quick tool ended) while user was speaking:
            # forward their complete utterance directly to Gemini Live with zero lost words!
            await send_to_gemini_fn({
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": txt[:1600]}]}],
                    "turnComplete": True,
                }
            })
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("mid-task voice steering failed: %s", exc)
