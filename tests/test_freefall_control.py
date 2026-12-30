"""Zero-dependency tests for Freefall-grade Line-Command Control & Native COM UIA."""
from pathlib import Path
import unittest

from core.freefall_commands import parse_freefall_lines, check_destructive_step_guard
from core.freefall_instant import is_open_only_goal, match_instant_command, resolve_site_fallback_url
from core.som_annotator import parse_screen_elements
from core.autonomous_brain import (
    build_freefall_system_prompt,
    _parse_decider_reply,
    _default_thinking_config,
    _supports_temperature,
    _get_fast_decider_model_chain,
    extract_send_signature,
)

ROOT = Path(__file__).resolve().parent.parent


class TestFreefallControl(unittest.TestCase):
    def test_line_command_parser_windows_batch(self):
        raw = (
            "<think>internal reasoning</think>\n"
            "1. press #4\n"
            '2. type #4 "hello world\\n"\n'
            "3. press ctrl+l\n"
            "4. click 500 320\n"
            "5. scroll 500 500 360\n"
            'done "تم بنجاح"\n'
        )
        res = parse_freefall_lines(raw, platform="Windows Desktop (UIA)")
        self.assertEqual(res["status"], "continue")
        self.assertTrue(res.get("finish_after"))
        self.assertEqual(res["reason"], "تم بنجاح")
        ops = [s["op"] for s in res["steps"]]
        self.assertEqual(ops, ["click", "type", "press_keys", "tap_xy", "scroll_xy"])
        self.assertEqual(res["steps"][0]["target"], "#4")
        self.assertEqual(res["steps"][1]["text"], "hello world")
        self.assertTrue(res["steps"][1]["submit"])
        self.assertEqual(res["steps"][2]["keys"], "ctrl+l")
        self.assertEqual((res["steps"][3]["x"], res["steps"][3]["y"]), (500, 320))
        self.assertEqual(res["steps"][4]["dy"], 360)

    def test_line_command_parser_android_pixel_scaling(self):
        raw = 'open "WhatsApp"\nclick 500 250\ndrag 500 800 500 200\n'
        res = parse_freefall_lines(raw, platform="Android", screen_dims=(1080, 2400))
        self.assertEqual(res["status"], "continue")
        self.assertEqual(res["steps"][0], {"op": "open", "target": "WhatsApp"})
        self.assertEqual(res["steps"][1], {"op": "tap_xy", "x": 540, "y": 600})
        self.assertEqual(res["steps"][2]["op"], "drag")
        self.assertEqual((res["steps"][2]["x1"], res["steps"][2]["y1"]), (540, 1920))
        self.assertEqual((res["steps"][2]["x2"], res["steps"][2]["y2"]), (540, 480))

    def test_guide_only_blocks_mutating_commands(self):
        raw = 'press #1\ntype "secret"\nclick 500 500\nsay "اضغط على الزر العلوي"\n'
        res = parse_freefall_lines(raw, platform="Windows", guide_only=True)
        self.assertEqual(res["steps"], [])
        self.assertEqual(res["status"], "done")
        self.assertIn("اضغط", res["reason"])

    def test_decider_reply_accepts_both_freefall_and_json(self):
        p1 = _parse_decider_reply("press #9\n", "Windows", (1000, 1000))
        self.assertEqual(p1["steps"][0], {"op": "click", "target": "#9"})
        p2 = _parse_decider_reply('{"status":"done","reason":"ok"}', "Windows", (1000, 1000))
        self.assertEqual(p2["status"], "done")
        self.assertIn("ctrl+l", build_freefall_system_prompt("Windows Desktop (UIA)"))
        self.assertIn("long #N", build_freefall_system_prompt("Android"))

    def test_instant_commands_and_gemini_thinking_config(self):
        # 0-LLM instant commands (Arabic + English)
        self.assertEqual(match_instant_command("انزل تحت", "Windows")[0], [{"op": "scroll_down"}])
        self.assertEqual(match_instant_command("تاب جديد", "Windows")[0], [{"op": "press_keys", "keys": "ctrl+t"}])
        self.assertEqual(match_instant_command("ارجع ورا", "Android")[0], [{"op": "back"}])
        self.assertEqual(resolve_site_fallback_url("جيميناي"), "https://gemini.google.com")
        self.assertEqual(resolve_site_fallback_url("Gemini"), "https://gemini.google.com")
        self.assertEqual(resolve_site_fallback_url("ChatGPT"), "https://chatgpt.com")
        # Fast real-time GUI decider chain must start with sub-second flash-lite & keep flagship fallback
        gui_chain = _get_fast_decider_model_chain()
        self.assertTrue(gui_chain and "flash-lite" in gui_chain[0].lower())
        self.assertTrue(any("gemini-4-hydrogen" in m.lower() for m in gui_chain))
        # Set-of-Mark element parser extracts #N + coordinates cleanly
        som_els = parse_screen_elements("[#12] [BTN] أعجبني @(240,1450)\n[#13] [INPUT] بحث @(500,120)")
        self.assertEqual(len(som_els), 2)
        self.assertEqual((som_els[0]["id"], som_els[0]["x"], som_els[0]["y"]), (12, 240, 1450))
        # SafetyGate must refuse clicking 'غير مهتم' / 'Hide' / 'Delete' unless requested
        screen = "[#12] [BTN] غير مهتم @(900,300)\n[#15] [BTN] أعجبني @(200,900)"
        self.assertTrue(check_destructive_step_guard([{"op": "click", "target": "#12"}], screen, "اعمل رياكت على أول بوست"))
        self.assertEqual(check_destructive_step_guard([{"op": "click", "target": "#15"}], screen, "اعمل رياكت على أول بوست"), "")
        self.assertEqual(check_destructive_step_guard([{"op": "click", "target": "#12"}], screen, "اضغط غير مهتم"), "")
        # Search submit must NEVER be mistaken for a final message send
        _, is_search_send = extract_send_signature([{"op": "type", "target": "#2 Search", "text": "earbuds", "submit": True}])
        self.assertFalse(is_search_send)
        _, is_real_send = extract_send_signature([{"op": "click", "target": "Send"}])
        self.assertTrue(is_real_send)
        # Open-only detection must NEVER cut off compound Arabic goals with attached `و`
        self.assertTrue(is_open_only_goal("افتح فيس", "فيس"))
        self.assertFalse(is_open_only_goal("افتح فيس واعمل رياكت", "فيس"))
        self.assertFalse(is_open_only_goal("افتح جيميناي وافتح آخر شات", "جيميناي"))
        # Multi-step tasky goals must NOT match instant commands
        self.assertIsNone(match_instant_command("انزل تحت وافتح أول فيديو", "Windows"))
        self.assertIsNone(match_instant_command("scroll down and click send", "Windows"))
        # Freefall Gemini thinking & temperature rules
        self.assertEqual(_default_thinking_config("gemini-2.5-flash-lite"), {"thinking_budget": 0})
        self.assertEqual(_default_thinking_config("gemini-3.5-flash-lite"), {"thinking_level": "minimal"})
        self.assertEqual(_default_thinking_config("gemini-4-hydrogen"), {"thinking_level": "low"})
        self.assertFalse(_supports_temperature("gemini-3.5-flash-lite"))
        self.assertFalse(_supports_temperature("gemini-4-hydrogen"))
        self.assertTrue(_supports_temperature("gemini-2.5-flash"))

    def test_native_com_uia_has_zero_powershell_and_stays_modular(self):
        win_uia = (ROOT / "desktop-tauri/src-tauri/src/win_uia.rs").read_text(encoding="utf-8")
        win_com = (ROOT / "desktop-tauri/src-tauri/src/win_uia_com.rs").read_text(encoding="utf-8")
        self.assertNotIn("powershell.exe", win_uia)
        self.assertNotIn("SetWindowsHookEx", win_uia)
        self.assertNotIn("SetWindowsHookEx", win_com)
        self.assertIn("ensure_target_window_focused", win_uia)
        self.assertIn("capture_inline_frame_fields", win_uia)
        self.assertIn("ElementFromHandleBuildCache", win_com)
        self.assertIn("IUIAutomationInvokePattern", win_com)
        for rel in (
            "desktop-tauri/src-tauri/src/win_uia.rs",
            "desktop-tauri/src-tauri/src/win_uia_com.rs",
            "core/som_annotator.py",
            "core/freefall_instant.py",
            "core/freefall_commands.py",
            "core/autonomous_brain.py",
            "core/autonomous_device_executor.py",
        ):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            self.assertLess(len(lines), 500, f"{rel} has {len(lines)} lines (must be < 500)")

    def test_e2e_compound_mobile_task_does_not_stop_after_open(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from core.autonomous_device_executor import run_autonomous_mobile_task

        calls = []
        async def _fake_send(uid, cmd, params, timeout_sec=10.0):
            calls.append(cmd)
            if cmd == "open_and_read":
                return True, "APP: com.facebook.katana\nELEMENTS:\n[#15] [BTN] أعجبني @(200,900)"
            if cmd == "screen_capture":
                return False, ""
            if cmd == "screen_automate":
                return True, "STEPS_EXECUTED (1/1) | SCREEN_CHANGED: true\n• click(#15): OK\n\nCURRENT_SCREEN:\nAPP: com.facebook.katana\nELEMENTS:\n[#15] [BTN] أعجبني [checked] @(200,900)"
            return True, "OK"

        import sys
        import types
        fake_plan = {"status": "continue", "steps": [{"op": "click", "target": "#15"}], "finish_after": True, "reason": "تم التفاعل ✅"}
        fake_bridge = types.SimpleNamespace(send_command_to_phone=AsyncMock(side_effect=_fake_send))
        with (
            patch.dict(sys.modules, {"phone.android_bridge": fake_bridge}),
            patch("core.autonomous_device_executor.decide_next_ui_action_sync", return_value=fake_plan),
        ):
            ok, msg = asyncio.run(run_autonomous_mobile_task(1, "افتح فيس واعمل رياكت", app_name="فيس"))
        self.assertTrue(ok)
        self.assertIn("open_and_read", calls)
        self.assertIn("screen_automate", calls)
        self.assertIn("تم التفاعل", msg)


if __name__ == "__main__":
    unittest.main()
