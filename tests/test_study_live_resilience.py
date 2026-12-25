"""Automated resilience & protocol tests for the A3MELY Live Study Room."""
from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
from unittest.mock import patch

if "fastapi" not in sys.modules:
    _fa = types.ModuleType("fastapi")
    _fa.APIRouter = type("APIRouter", (), {"__init__": lambda self, *a, **k: None})
    _fa.HTTPException = type("HTTPException", (Exception,), {})
    _fa.Request = object
    _fa.WebSocket = object
    _fa.WebSocketDisconnect = type("WebSocketDisconnect", (Exception,), {})
    sys.modules["fastapi"] = _fa

from core.study_live_protocol import (
    _build_setup_message,
    _client_to_gemini_payload,
    _parse_gemini_event,
    build_reconnect_restore_payload,
    extract_recap_title_and_body,
)
from core.study_voice_fallback import run_classic_voice_fallback


class _FakeWs:
    def __init__(self, incoming: list[str]) -> None:
        self._in = list(incoming)
        self.sent: list[dict] = []

    async def send_json(self, obj: dict) -> None:
        self.sent.append(obj)

    async def receive_text(self) -> str:
        if not self._in:
            from fastapi import WebSocketDisconnect

            raise WebSocketDisconnect()
        item = self._in.pop(0)
        if item == "__WAIT__":
            await asyncio.sleep(0.15)
            return await self.receive_text()
        return item


class TestStudyLiveResilience(unittest.TestCase):
    def test_setup_message_handles_resume_and_flags(self) -> None:
        s1 = _build_setup_message(
            mode="explain",
            topic="Calculus",
            model_name="models/gemini-2.5-flash-native-audio-preview-12-2025",
            resume_handle="h_abc",
            enable_compression=True,
            enable_tools=True,
        )["setup"]
        self.assertEqual(s1["sessionResumption"], {"handle": "h_abc"})
        self.assertIn("tools", s1)
        self.assertIn("contextWindowCompression", s1)

        s2 = _build_setup_message(
            mode="quiz",
            topic="",
            model_name="models/gemini-3.1-flash-live-preview",
            resume_handle="",
            enable_compression=False,
            enable_tools=False,
        )["setup"]
        self.assertEqual(s2["sessionResumption"], {})
        self.assertNotIn("tools", s2)
        self.assertNotIn("contextWindowCompression", s2)

    def test_reconnect_restore_payload_with_and_without_pending(self) -> None:
        p1 = build_reconnect_restore_payload(
            vision_desc="x^2 + 1 = 0",
            recent_turns=["الطالب: اشرح المعادلة"],
            pending_user_text="يعني إيه الجذر؟",
        )
        self.assertIsNotNone(p1)
        self.assertTrue(p1["clientContent"]["turnComplete"])
        self.assertIn("يعني إيه الجذر؟", p1["clientContent"]["turns"][0]["parts"][0]["text"])

        p2 = build_reconnect_restore_payload(vision_desc="x^2", recent_turns=[], pending_user_text="")
        self.assertIsNotNone(p2)
        self.assertFalse(p2["clientContent"]["turnComplete"])

    def test_extract_recap_title_and_body(self) -> None:
        title, body = extract_recap_title_and_body("TITLE: حل معادلات الدرجة الثانية\n1. القانون العام")
        self.assertEqual(title, "حل معادلات الدرجة الثانية")
        self.assertEqual(body, "1. القانون العام")

        title2, _ = extract_recap_title_and_body("1. مقدمة في التفاضل", fallback_topic="التفاضل")
        self.assertEqual(title2, "التفاضل")

    def test_parse_gemini_event_strips_noise_and_extracts_audio_and_tools(self) -> None:
        raw = json.dumps(
            {
                "serverContent": {
                    "inputTranscription": {"text": "<noise> سلام عليكم"},
                    "outputTranscription": {"text": "<ctrl46> أهلاً بيك"},
                    "modelTurn": {
                        "parts": [
                            {"thought": True, "text": "internal thought"},
                            {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": "AAAA"}},
                        ]
                    },
                    "turnComplete": True,
                }
            }
        )
        events, _ = _parse_gemini_event(raw, user_id=1, topic="Math")
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds, ["user_text", "text", "audio", "turn_complete"])
        self.assertNotIn("<noise>", events[0]["text"])
        self.assertNotIn("<ctrl46>", events[1]["text"])

    def test_client_to_gemini_payload_mappings(self) -> None:
        self.assertIn("realtimeInput", _client_to_gemini_payload({"type": "audio", "data": "AA=="}))
        self.assertIn("realtimeInput", _client_to_gemini_payload({"type": "image", "data": "BB==", "mime": "image/jpeg"}))
        self.assertIn("clientContent", _client_to_gemini_payload({"type": "text", "text": "مرحباً"}))
        self.assertIsNone(_client_to_gemini_payload({"type": "ping"}))

    def test_fallback_skips_system_nudges_from_recent_turns_and_handles_vision_timeout(self) -> None:
        async def _slow_vision(*_a, **_kw) -> str:
            await asyncio.sleep(0.05)
            return "Equation: E = mc^2"

        ws = _FakeWs(
            [
                json.dumps({"type": "text", "text": "[المكالمة بدأت للتو — رحّب بالطالب]"}),
                "__WAIT__",
                json.dumps({"type": "text", "text": "اشرحلي القانون ده"}),
                "__WAIT__",
            ]
        )
        recent: list[str] = []
        with patch("core.study_voice_fallback._generate_tutor_turn_sync", return_value=("أهلاً بيك!", [])), \
             patch("core.study_voice_fallback._synthesize_gemini_tts_pcm_sync", return_value=b"\x01\x02"), \
             patch("core.study_voice_fallback.format_weak_points_for_prompt", return_value=""):
            asyncio.run(
                run_classic_voice_fallback(
                    ws,
                    uid=123,
                    mode="explain",
                    topic="Physics",
                    last_frame={"data": "img", "mime": "image/jpeg"},
                    vision_state={"hash": "", "desc": "", "ts": 0.0, "busy": False},
                    recent_turns=recent,
                    ensure_vision_fn=_slow_vision,
                )
            )
        # System nudge must NOT pollute recent_turns
        self.assertFalse(any("[المكالمة بدأت للتو" in t for t in recent))
        self.assertTrue(any("اشرحلي القانون ده" in t for t in recent))


if __name__ == "__main__":
    unittest.main()
