"""Zero-dependency tests for Freefall-grade Line-Command Control & Native COM UIA."""
from pathlib import Path
import unittest

from core.freefall_commands import parse_freefall_lines
from core.autonomous_brain import build_freefall_system_prompt, _parse_decider_reply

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

    def test_native_com_uia_has_zero_powershell_and_stays_modular(self):
        win_uia = (ROOT / "desktop-tauri/src-tauri/src/win_uia.rs").read_text(encoding="utf-8")
        win_com = (ROOT / "desktop-tauri/src-tauri/src/win_uia_com.rs").read_text(encoding="utf-8")
        self.assertNotIn("powershell.exe", win_uia)
        self.assertNotIn("SetWindowsHookEx", win_uia)
        self.assertNotIn("SetWindowsHookEx", win_com)
        self.assertIn("ElementFromHandleBuildCache", win_com)
        self.assertIn("IUIAutomationInvokePattern", win_com)
        for rel in (
            "desktop-tauri/src-tauri/src/win_uia.rs",
            "desktop-tauri/src-tauri/src/win_uia_com.rs",
            "core/freefall_commands.py",
            "core/autonomous_brain.py",
            "core/autonomous_device_executor.py",
        ):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            self.assertLess(len(lines), 500, f"{rel} has {len(lines)} lines (must be < 500)")


if __name__ == "__main__":
    unittest.main()
