"""Unit tests for the A3MELY Normal Voice Call (low-latency parallel multi-command)."""
from __future__ import annotations

import asyncio
import json
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.voice_call_executors import resolve_call_url
from core.voice_call_protocol import build_voice_call_setup, parse_voice_call_event
from core.voice_call_tools import execute_voice_call_tools_parallel


class TestVoiceCall(unittest.TestCase):
    def test_setup_uses_low_latency_vad_and_tools(self) -> None:
        payload = build_voice_call_setup(user_name="محمد", devices_summary="PC online")
        setup = payload["setup"]
        vad = setup["realtimeInputConfig"]["automaticActivityDetection"]
        self.assertEqual(vad["startOfSpeechSensitivity"], "START_SENSITIVITY_HIGH")
        self.assertEqual(vad["endOfSpeechSensitivity"], "END_SENSITIVITY_HIGH")
        self.assertEqual(vad["silenceDurationMs"], 350)
        self.assertEqual(vad["prefixPaddingMs"], 180)
        self.assertIn("tools", setup)
        names = {d["name"] for d in setup["tools"][0]["functionDeclarations"]}
        self.assertTrue({"open_website", "open_app", "play_media_or_video", "manage_alarm_or_timer", "manage_tasks_and_notes", "device_quick_control", "see_screen"}.issubset(names))

    def test_parse_event_extracts_multiple_parallel_tool_calls(self) -> None:
        raw = json.dumps({
            "toolCall": {
                "functionCalls": [
                    {"id": "c1", "name": "open_website", "args": {"url_or_name": "youtube.com"}},
                    {"id": "c2", "name": "device_quick_control", "args": {"action": "toggle_theme"}},
                ]
            }
        })
        events, fn_calls = parse_voice_call_event(raw)
        self.assertEqual(events, [])
        self.assertEqual(len(fn_calls), 2)
        self.assertEqual([c["id"] for c in fn_calls], ["c1", "c2"])

    def test_resolve_call_url_universal(self) -> None:
        url1, label1 = resolve_call_url("https://github.com/openai")
        self.assertEqual(url1, "https://github.com/openai")
        self.assertEqual(label1, "github.com")

        url2, label2 = resolve_call_url("notion.so")
        self.assertEqual(url2, "https://notion.so")
        self.assertEqual(label2, "notion.so")

        url3, _ = resolve_call_url("سعر الدولار اليوم")
        self.assertTrue(url3.startswith("https://www.google.com/search?q="))

    def test_parallel_multi_command_execution_runs_concurrently(self) -> None:
        async def _slow_site(user_id: int, args: dict):
            await asyncio.sleep(0.08)
            return {"type": "call_action", "action": "open_url", "url": "https://example.com", "label": "example.com"}, "تم فتح example.com."

        async def _slow_task(user_id: int, args: dict):
            await asyncio.sleep(0.08)
            return {"type": "call_action", "action": "badge", "label": "مهمة #1"}, "تم إضافة المهمة."

        async def _slow_ctrl(user_id: int, args: dict, **_kw):
            await asyncio.sleep(0.08)
            return {"type": "call_action", "action": "toggle_theme", "label": "تم تبديل المظهر"}, "تم التبديل."

        calls = [
            {"id": "1", "name": "open_website", "args": {"url_or_name": "example.com"}},
            {"id": "2", "name": "manage_tasks_and_notes", "args": {"action": "add_task", "title": "إنهاء التقرير"}},
            {"id": "3", "name": "device_quick_control", "args": {"action": "toggle_theme"}},
        ]

        async def _run():
            with (
                patch("core.voice_call_tools.exec_open_website", new=AsyncMock(side_effect=_slow_site)),
                patch("core.voice_call_tools.exec_tasks_and_notes", new=AsyncMock(side_effect=_slow_task)),
                patch("core.voice_call_tools.exec_device_quick_control", new=AsyncMock(side_effect=_slow_ctrl)),
            ):
                t0 = time.monotonic()
                actions, resp = await execute_voice_call_tools_parallel(calls, user_id=1001)
                elapsed = time.monotonic() - t0
                return actions, resp, elapsed

        actions, resp, elapsed = asyncio.run(_run())
        self.assertEqual(len(actions), 3)
        self.assertIsNotNone(resp)
        fn_resps = resp["toolResponse"]["functionResponses"]
        self.assertEqual([r["id"] for r in fn_resps], ["1", "2", "3"])
        # 3 x 0.08s in parallel should finish well under sequential 0.24s
        self.assertLess(elapsed, 0.20)

    def test_open_app_shows_telegram_free_download_and_pair_codes_when_unpaired(self) -> None:
        import sys
        import types
        from core.voice_call_executors import exec_open_app

        fake_orch = types.SimpleNamespace(
            choose_best_device=AsyncMock(return_value={"chosen": "none", "pc_online": False, "phone_online": False})
        )
        fake_pc = types.SimpleNamespace(create_pc_pairing_code=AsyncMock(return_value="123456"))
        fake_ph = types.SimpleNamespace(create_pairing_code=AsyncMock(return_value="654321"))

        async def _run():
            with patch.dict(
                sys.modules,
                {
                    "pc.device_orchestrator": fake_orch,
                    "pc.pc_bridge": fake_pc,
                    "phone.android_bridge": fake_ph,
                },
            ):
                return await exec_open_app(1001, {"app_name": "Brave"})

        action, reply = asyncio.run(_run())
        self.assertIsNotNone(action)
        self.assertEqual(action["action"], "device_setup")
        self.assertEqual(action["pc_download"], "/download/a3mely-pc-agent.exe")
        self.assertEqual(action["phone_download"], "/download/a3mely-companion.apk")
        self.assertEqual(action["pc_code"], "123456")
        self.assertEqual(action["phone_code"], "654321")
        self.assertIn("تلقائياً", reply)

    def test_strict_modularity_under_500_lines(self) -> None:
        root = Path(__file__).resolve().parent.parent
        files = [
            root / "core/voice_call_prompts.py",
            root / "core/voice_call_executors.py",
            root / "core/voice_call_media.py",
            root / "core/voice_call_tools.py",
            root / "core/voice_call_protocol.py",
            root / "core/voice_call_ws.py",
            root / "core/voice_call_trace.py",
            root / "web-app/css/voice-call.css",
            root / "web-app/js/call/call-template.js",
            root / "web-app/js/call/call-actions.js",
            root / "web-app/js/call/voice-call.js",
            root / "web-app/js/call/voice-trace.js",
        ]
        for path in files:
            self.assertTrue(path.exists(), f"Missing {path}")
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLess(line_count, 500, f"{path.name} exceeded 500 lines ({line_count})")

    def test_desktop_voice_call_uses_local_pc_fast_path(self) -> None:
        from core.voice_call_tools import execute_voice_call_tools_parallel

        calls = [
            {"id": "d1", "name": "open_app", "args": {"app_name": "VS Code", "action": "open"}},
            {"id": "d2", "name": "device_quick_control", "args": {"action": "set_volume", "value": "45"}},
            {"id": "d3", "name": "device_quick_control", "args": {"action": "snap_left", "value": "Chrome"}},
            {"id": "d4", "name": "device_quick_control", "args": {"action": "system_stats"}},
            {"id": "d5", "name": "see_screen", "args": {}},
        ]
        events, resp = asyncio.run(execute_voice_call_tools_parallel(calls, user_id=99, is_desktop=True))
        self.assertEqual(len(events), 5)
        self.assertTrue(all(ev["action"] == "pc_local_exec" for ev in events))
        pc_actions = {ev["pc_action"] for ev in events}
        self.assertEqual(pc_actions, {"app_launch", "media_control", "window_control", "system_stats", "capture_screen"})
        self.assertEqual(len(resp["toolResponse"]["functionResponses"]), 5)

    def test_voice_turn_tracer_end_to_end_summary(self) -> None:
        from core.voice_call_trace import VoiceTurnTracer, record_device_relay_timing

        # No-op outside active trace context
        record_device_relay_timing(50, 120)

        tracer = VoiceTurnTracer(user_id=42, emit_stdout=False)
        tok = tracer.bind_context()
        try:
            tid = tracer.start_turn("ab12cd", vad_ms=350, source="voice")
            self.assertEqual(tid, "ab12cd")
            tracer.mark_stt()
            tracer.mark_tool_calls(["open_app"])
            record_device_relay_timing(140, 820, transport="firebase_pc")
            tracer.mark_tools_done()
            tracer.mark_tts_or_reply()
            with self.assertLogs("a3mely.voice_trace", level="INFO") as cm:
                summary = tracer.finish_turn()
        finally:
            tracer.reset_context(tok)

        self.assertIsNotNone(summary)
        self.assertEqual(summary["type"], "trace_summary")
        self.assertEqual(summary["trace_id"], "ab12cd")
        self.assertEqual(summary["vad_ms"], 350)
        self.assertEqual(summary["device_dispatch_ms"], 140)
        self.assertEqual(summary["device_exec_ms"], 820)
        self.assertEqual(summary["tool"], "open_app")
        self.assertEqual(summary["transport"], "firebase_pc")
        self.assertGreaterEqual(summary["total_ms"], 350 + 820)
        line = summary["summary"]
        self.assertIn("[VOICE_TRACE id=ab12cd]", line)
        self.assertIn("dispatch=140ms", line)
        self.assertIn("exec=820ms", line)
        self.assertIn("tool=open_app", line)
        self.assertTrue(any("[VOICE_TRACE id=ab12cd]" in rec for rec in cm.output))

    def test_android_device_first_routing_and_universal_open_uri(self) -> None:
        from core.voice_call_mobile import exec_open_uri, exec_phone_screen_action

        setup_ph = build_voice_call_setup(is_android=True, pc_available=False)["setup"]
        names_ph = {d["name"] for d in setup_ph["tools"][0]["functionDeclarations"]}
        self.assertNotIn("computer_action", names_ph)
        self.assertNotIn("see_screen", names_ph)
        self.assertNotIn("open_file_or_project", names_ph)
        self.assertIn("open_uri", names_ph)
        self.assertIn("phone_screen_action", names_ph)
        sys_txt = setup_ph["systemInstruction"]["parts"][0]["text"]
        self.assertIn("تطبيق الأندرويد", sys_txt)
        self.assertIn("open_uri", sys_txt)

        setup_both = build_voice_call_setup(is_android=True, pc_available=True)["setup"]
        comp_decl = next(d for d in setup_both["tools"][0]["functionDeclarations"] if d["name"] == "computer_action")
        self.assertIn("ONLY use when the user EXPLICITLY says PC/Laptop/Windows", comp_decl["description"])

        ev, _ = asyncio.run(
            exec_open_uri(
                1001,
                {"uri": "geo:0,0?q=قصر+الكبابجي", "package": "com.google.android.apps.maps"},
                is_android=True,
            )
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev["action"], "android_local_exec")
        self.assertEqual(ev["android_action"], "open_uri")
        self.assertEqual(ev["params"]["uri"], "geo:0,0?q=قصر+الكبابجي")
        self.assertEqual(ev["params"]["package"], "com.google.android.apps.maps")

        ev_read, _ = asyncio.run(exec_phone_screen_action(1001, {"action": "read"}, is_android=True))
        self.assertEqual(ev_read["action"], "android_local_exec")
        self.assertEqual(ev_read["android_action"], "screen_read")

        ev_auto, _ = asyncio.run(
            exec_phone_screen_action(1001, {"action": "automate", "steps_json": '[{"type":"click","text":"بحث"}]'}, is_android=True)
        )
        self.assertEqual(ev_auto["action"], "android_local_exec")
        self.assertEqual(ev_auto["android_action"], "screen_automate")


if __name__ == "__main__":
    unittest.main()
