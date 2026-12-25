"""Unit tests for Study Room voice fallback (mic VAD/STT, captions/recap events, recent_turns)."""
from __future__ import annotations

import array
import asyncio
import base64
import json
import sys
import types
import unittest
from unittest.mock import patch

try:
    from fastapi import WebSocketDisconnect  # type: ignore
except ImportError:
    class WebSocketDisconnect(Exception):
        pass

    _fake_fastapi = types.ModuleType("fastapi")
    _fake_fastapi.APIRouter = object
    _fake_fastapi.HTTPException = Exception
    _fake_fastapi.Request = object
    _fake_fastapi.WebSocket = object
    _fake_fastapi.WebSocketDisconnect = WebSocketDisconnect
    sys.modules["fastapi"] = _fake_fastapi

try:
    import pydantic  # noqa: F401
except ImportError:
    _fake_pydantic = types.ModuleType("pydantic")

    class _BaseModel:
        pass

    _fake_pydantic.BaseModel = _BaseModel
    _fake_pydantic.Field = lambda default=None, **_kw: default
    sys.modules["pydantic"] = _fake_pydantic

from core.study_live_ws import _append_recent_turn
from core.study_voice_fallback import run_classic_voice_fallback
from core.study_voice_stt import StudyPcmVadBuffer, is_stt_hallucination, pcm16_to_wav_bytes


def _make_pcm_chunk(amplitude: int, duration_ms: int = 120) -> bytes:
    n = int(16000 * duration_ms / 1000)
    return array.array("h", [amplitude] * n).tobytes()


class _FakeWebSocket:
    def __init__(self, incoming: list[dict]) -> None:
        self._incoming = [json.dumps(m) for m in incoming]
        self.sent: list[dict] = []

    async def receive_text(self) -> str:
        if not self._incoming:
            await asyncio.sleep(0.05)
            raise WebSocketDisconnect()
        return self._incoming.pop(0)

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)


class TestStudyVoiceFallback(unittest.TestCase):
    def test_vad_detects_speech_barge_in_and_silence_end(self) -> None:
        vad = StudyPcmVadBuffer(rms_threshold=500, silence_end_sec=0.4, min_speech_sec=0.25)
        quiet = _make_pcm_chunk(20, 120)
        loud = _make_pcm_chunk(2500, 120)

        barge, done = vad.feed_pcm(quiet)
        self.assertFalse(barge)
        self.assertIsNone(done)

        barge1, done1 = vad.feed_pcm(loud)
        self.assertFalse(barge1)
        self.assertIsNone(done1)

        barge2, done2 = vad.feed_pcm(loud)
        self.assertTrue(barge2)
        self.assertIsNone(done2)

        barge3, done3 = vad.feed_pcm(loud)
        self.assertFalse(barge3)
        self.assertIsNone(done3)

        completed = None
        for _ in range(5):
            _, completed = vad.feed_pcm(quiet)
            if completed:
                break
        self.assertIsNotNone(completed)
        wav = pcm16_to_wav_bytes(completed)
        self.assertTrue(wav.startswith(b"RIFF"))

    def test_vad_rejects_short_click(self) -> None:
        vad = StudyPcmVadBuffer(rms_threshold=500, silence_end_sec=0.3, min_speech_sec=0.35)
        quiet = _make_pcm_chunk(10, 120)
        click = _make_pcm_chunk(2000, 100)
        vad.feed_pcm(click)
        for _ in range(4):
            _, done = vad.feed_pcm(quiet)
            self.assertIsNone(done)

    def test_hallucination_filter(self) -> None:
        self.assertTrue(is_stt_hallucination("شكراً للمشاهدة"))
        self.assertTrue(is_stt_hallucination("Thank you for watching."))
        self.assertTrue(is_stt_hallucination("..."))
        self.assertFalse(is_stt_hallucination("ممكن تشرحلي السؤال التاني؟"))

    def test_fallback_processes_mic_audio_and_emits_user_text_and_text(self) -> None:
        loud_b64 = base64.b64encode(_make_pcm_chunk(2500, 200)).decode("ascii")
        quiet_b64 = base64.b64encode(_make_pcm_chunk(10, 250)).decode("ascii")
        incoming = [
            {"type": "audio", "data": loud_b64},
            {"type": "audio", "data": loud_b64},
            {"type": "audio", "data": quiet_b64},
            {"type": "audio", "data": quiet_b64},
            {"type": "audio", "data": quiet_b64},
            {"type": "audio", "data": quiet_b64},
        ]
        ws = _FakeWebSocket(incoming)
        recent_turns: list[str] = []

        async def _fake_vision(*_a, **_kw) -> str:
            return ""

        with (
            patch("core.study_voice_fallback.transcribe_pcm16_sync", return_value="اشرحلي القانون ده"),
            patch(
                "core.study_voice_fallback._generate_tutor_turn_sync",
                return_value=(
                    "حاضر، بص القانون ده بيقول...",
                    [{"type": "whiteboard", "item": {"title": "قانون أوم", "kind": "formula", "content": "الجهد", "latex": "V=IR"}}],
                ),
            ) as mock_turn,
            patch("core.study_voice_fallback._synthesize_gemini_tts_pcm_sync", return_value=b"\x01\x02\x03\x04"),
        ):
            asyncio.run(
                run_classic_voice_fallback(
                    ws,
                    uid=123,
                    mode="explain",
                    topic="فيزياء",
                    last_frame={},
                    vision_state={"hash": "", "desc": "", "ts": 0.0, "busy": False},
                    recent_turns=recent_turns,
                    ensure_vision_fn=_fake_vision,
                    memory_context="نقطة ضعف سابقة: قانون أوم",
                )
            )

        types_sent = [m.get("type") for m in ws.sent]
        self.assertIn("ready", types_sent)
        self.assertIn("interrupted", types_sent)
        self.assertIn("user_text", types_sent)
        self.assertIn("whiteboard", types_sent)
        self.assertIn("text", types_sent)
        self.assertNotIn("transcript", types_sent)
        self.assertIn("audio", types_sent)
        self.assertIn("turn_complete", types_sent)
        self.assertEqual(mock_turn.call_args.kwargs.get("memory_context"), "نقطة ضعف سابقة: قانون أوم")
        self.assertEqual(recent_turns, ["الطالب: اشرحلي القانون ده", "اعملي: حاضر، بص القانون ده بيقول..."])

    def test_execute_study_tool_call_covers_visual_tools(self) -> None:
        from core.study_tools import execute_study_tool_call

        ev_wb, resp_wb = execute_study_tool_call(
            "write_whiteboard",
            {"title": "القاعدة", "kind": "formula", "content": "شرح", "latex": "E=mc^2"},
            call_id="c1",
        )
        self.assertEqual(ev_wb["type"], "whiteboard")
        self.assertEqual(resp_wb["id"], "c1")

        ev_draw, _ = execute_study_tool_call("draw_on_board", {"shape": "circle", "x": 400, "y": 300})
        self.assertEqual(ev_draw["type"], "draw")

        ev_laser, _ = execute_study_tool_call("laser_point", {"x": 200, "y": 250, "label": "هنا"})
        self.assertEqual(ev_laser["type"], "laser")

    def test_append_recent_turn_merges_streaming_chunks(self) -> None:
        turns: list[str] = []
        _append_recent_turn(turns, "اعملي", "أهلاً")
        _append_recent_turn(turns, "اعملي", "بيك يا بطل")
        _append_recent_turn(turns, "الطالب", "عايز أذاكر")
        _append_recent_turn(turns, "الطالب", "المشتقات")
        self.assertEqual(turns, ["اعملي: أهلاً بيك يا بطل", "الطالب: عايز أذاكر المشتقات"])


if __name__ == "__main__":
    unittest.main()
