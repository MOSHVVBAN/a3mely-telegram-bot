"""Comprehensive verification tests for the overhauled A3MELY Computer & Phone Control System."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.control_telemetry import get_recent_control_traces
from core.fast_decision_layer import (
    compute_screen_diff,
    needs_visual_grounding,
    resolve_direct_ui_action,
    verify_done_claim,
)
from core.freefall_recovery import (
    IncrementalLineParser,
    RecoveryTracker,
    StreamGuard,
    TurnOutcome,
    step_action_key,
)


class TestControlOverhaul(unittest.TestCase):
    def test_direct_ui_resolution_and_safety_boundaries(self):
        screen = (
            "APP: Google Chrome\nELEMENTS:\n"
            "[#1] [field] Address and search bar @(450,60)\n"
            "[#2] [button] Submit @(720,60)\n"
            "[#3] [button] Delete account @(800,60)\n"
        )
        res = resolve_direct_ui_action("click Submit", screen)
        self.assertIsNotNone(res)
        self.assertEqual(res[0], [{"op": "click", "target": "#2"}])

        res_search = resolve_direct_ui_action("click the search bar", screen)
        self.assertIsNotNone(res_search)
        self.assertEqual(res_search[0], [{"op": "click", "target": "#1"}])

        # Compound multi-step request MUST NOT shortcut
        self.assertIsNone(resolve_direct_ui_action("click Submit and open settings", screen))
        # Dialog blocking screen MUST NOT shortcut unrelated clicks
        dialog_screen = (
            "APP: Chrome\nELEMENTS:\n"
            "[#1] [button] Close (in dialog) @(500,500)\n"
            "[#2] [button] Submit @(720,60)\n"
        )
        self.assertIsNone(resolve_direct_ui_action("click Submit", dialog_screen))
        # Direct typing into focused note field
        note_screen = "APP: Notepad\nELEMENTS:\n[#1] [field] Text Editor [focused] @(500,500)\n"
        res_type = resolve_direct_ui_action("type Hello world in the note", note_screen)
        self.assertIsNotNone(res_type)
        self.assertEqual(res_type[0][0]["op"], "type")
        self.assertEqual(res_type[0][0]["target"], "#1")
        self.assertEqual(res_type[0][0]["text"], "Hello world")

    def test_adaptive_visual_gating(self):
        rich = (
            "APP: Chrome\nELEMENTS:\n"
            "[#1] [field] Search @(500,100)\n"
            "[#2] [button] Submit @(700,100)\n"
        )
        sparse = "APP: Game\nELEMENTS:\n[#1] [text] Score: 10 @(100,100)\n"
        self.assertFalse(needs_visual_grounding(rich, "click Submit", stagnant_count=0, turn_idx=1))
        self.assertTrue(needs_visual_grounding(sparse, "click Play", stagnant_count=0, turn_idx=1))
        self.assertTrue(needs_visual_grounding(rich, "click the red heart icon", stagnant_count=0, turn_idx=1))
        self.assertTrue(needs_visual_grounding(rich, "click Submit", stagnant_count=1, turn_idx=2))
        self.assertTrue(needs_visual_grounding(rich, "click Submit", stagnant_count=0, turn_idx=4))

    def test_stream_guard_and_incremental_parser(self):
        g = StreamGuard()
        self.assertEqual(g.feed("press #1\n", offset=0, attempt=0), "press #1\n")
        # Duplicate chunk dropped
        self.assertEqual(g.feed("press #1\n", offset=0, attempt=0), "")
        self.assertEqual(g.repeats, 1)
        # Out-of-order chunk buffered then drained in order
        self.assertEqual(g.feed('done "ok"\n', offset=18, attempt=0), "")
        self.assertEqual(g.feed("press #2\n", offset=9, attempt=0), 'press #2\ndone "ok"\n')
        # Divergent retry stops stream
        g.feed("click 10 20\n", offset=0, attempt=1)
        self.assertIsNotNone(g.diverged)

        p = IncrementalLineParser(platform="Windows", screen_dims=(1000, 1000))
        self.assertEqual(p.feed("<think>plan\n</think>\npress #4\n"), [{"op": "click", "target": "#4"}])
        self.assertEqual(p.feed('done "تم"\n'), [])
        self.assertEqual(p.status, "done")
        self.assertEqual(p.reason, "تم")

    def test_recovery_tracker_blocks_dead_actions_and_stops_loops(self):
        rec = RecoveryTracker()
        k1 = step_action_key({"op": "click", "target": "#7"})
        v1 = rec.end_turn(TurnOutcome(acts=[k1], verbs=["click"], changed=False, front="Chrome"))
        self.assertIsNone(v1.stuck)
        self.assertFalse(rec.blocks("click", k1))
        # Second no-progress turn marks k1 dead and emits diagnostic feedback
        v2 = rec.end_turn(TurnOutcome(acts=[k1], verbs=["click"], changed=False, front="Chrome"))
        self.assertTrue(rec.blocks("click", k1))
        self.assertTrue(v2.feedback and "RECOVERY REQUIRED" in v2.feedback[0])
        # Two consecutive fully-skipped turns terminate cleanly as stuck
        v3 = rec.end_turn(TurnOutcome(acts=[k1], verbs=["click"], changed=False, not_run={k1}, skipped_here=1))
        self.assertIsNone(v3.stuck)
        v4 = rec.end_turn(TurnOutcome(acts=[k1], verbs=["click"], changed=False, not_run={k1}, skipped_here=1))
        self.assertIsNotNone(v4.stuck)

    def test_done_verification_rejects_premature_done(self):
        self.assertIsNotNone(verify_done_claim("open Python course", "Search results are showing", last_turn_succeeded=True, rechecks_used=0))
        self.assertIsNone(verify_done_claim("open Python course", "Search results are showing", last_turn_succeeded=True, rechecks_used=1))
        self.assertIsNotNone(verify_done_claim("click Submit", "Done", last_turn_succeeded=False, rechecks_used=0))

    def test_streaming_executes_first_line_before_second_and_stops_stale_plan(self):
        from core.autonomous_device_executor import (
            register_pc_local_runner,
            run_autonomous_pc_task,
            unregister_pc_local_runner,
        )

        events: list[str] = []

        def _stream_gen(prompt: str, **kwargs):
            events.append("yield_1")
            yield "press #1\n"
            # Give event loop a chance to execute line 1 before line 2 arrives
            import time
            time.sleep(0.05)
            events.append("yield_2")
            yield "click 900 900\n"
            yield 'done "تم بنجاح"\n'

        async def _fake_pc(act: str, params: dict, timeout_sec: float):
            if act == "ui_read":
                return True, "APP: Browser\nELEMENTS:\n[#1] [link] Course 1 @(200,300)\n[#2] [button] Help @(800,100)", {}
            if act == "ui_automate":
                steps = json.loads(params.get("steps_json") or "[]")
                events.append(f"exec:{steps[0]['op']}:{steps[0].get('target', '')}")
                return True, (
                    "STEPS_EXECUTED (1/1) | SCREEN_CHANGED: true\n• click(#1): OK\n\n"
                    "CURRENT_SCREEN:\nAPP: Browser\nELEMENTS:\n[#1] [text] Course 1 Page @(500,200)"
                ), {}
            return True, "OK", {}

        register_pc_local_runner(777, _fake_pc)
        try:
            with patch("core.autonomous_device_executor.stream_next_ui_action_chunks", side_effect=_stream_gen):
                ok, msg = asyncio.run(run_autonomous_pc_task(777, "open the first relevant course", max_steps=3))
        finally:
            unregister_pc_local_runner(777)

        self.assertTrue(ok)
        # Line 1 was executed, and stale `click 900 900` was NEVER executed because screen changed!
        self.assertIn("exec:click:#1", events)
        self.assertFalse(any(e.startswith("exec:tap_xy") for e in events))
        # Telemetry recorded
        traces = get_recent_control_traces(5)
        self.assertTrue(any(t["goal"] == "open the first relevant course" and t["success"] for t in traces))

    def test_abort_cancels_immediately_and_native_client_optimizations_present(self):
        from core.autonomous_device_executor import (
            register_pc_local_runner,
            request_abort_autonomous_task,
            run_autonomous_pc_task,
            unregister_pc_local_runner,
        )

        async def _slow_pc(act: str, params: dict, timeout_sec: float):
            if act == "ui_read":
                request_abort_autonomous_task(778)
                return True, "APP: Browser\nELEMENTS:\n[#1] [button] Go @(200,200)", {}
            return True, "OK", {}

        register_pc_local_runner(778, _slow_pc)
        try:
            ok, msg = asyncio.run(run_autonomous_pc_task(778, "do complex multi-step workflow", max_steps=3))
        finally:
            unregister_pc_local_runner(778)
        self.assertFalse(ok)
        self.assertIn("إيقاف", msg)

        # Static checks on transport & native optimizations
        fb_relay = (ROOT / "phone/firebase_relay.py").read_text(encoding="utf-8")
        self.assertIn("_FB_SESSION = requests.Session()", fb_relay)
        bridge_java = (ROOT / "android-app/src/ai/vora/a3mely/BridgeService.java").read_text(encoding="utf-8")
        self.assertIn("asyncNetExec.execute", bridge_java)
        self.assertIn("seenCmdIds", bridge_java)
        agent_java = (ROOT / "android-app/src/ai/vora/a3mely/A3melyScreenAgentService.java").read_text(encoding="utf-8")
        self.assertIn("waitForUiSettle", agent_java)
        self.assertIn("uiChangeSeq", agent_java)
        win_uia = (ROOT / "desktop-tauri/src-tauri/src/win_uia.rs").read_text(encoding="utf-8")
        self.assertIn("ui_read_opts", win_uia)
        self.assertIn("ui_automate_opts", win_uia)

    def test_facebook_open_scroll_like_verify_and_no_false_success(self):
        """Test F: Open Facebook -> feed loading -> scroll to first post -> Like -> verify [checked] -> COMPLETED.
        Also proves that clicking an unrelated button that does NOT change state is REJECTED (never false success!)."""
        from core.autonomous_device_executor import run_autonomous_mobile_task
        from core.control_telemetry import get_last_control_trace, TaskState

        state = {"phase": "loading", "liked": False, "captures": 0}
        fake_img = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

        async def _fake_phone(uid, cmd, params, timeout_sec=10.0):
            if cmd == "open_and_read":
                state["phase"] = "top_bar"
                return True, (
                    "APP: com.facebook.katana\nELEMENTS:\n"
                    "[#1] [BTN] Home @(100,120)\n[#2] [BTN] Reels @(300,120)\n"
                    "[#3] [BTN] Friends @(500,120)\n[#4] [BTN] Create post @(500,300)\n"
                    "[#5] [BTN] Add to story @(200,500)"
                )
            if cmd == "screen_capture":
                state["captures"] += 1
                return True, f"SCREENSHOT_B64:1080x2400:{fake_img}"
            if cmd == "screen_automate":
                st = json.loads(params.get("steps_json") or "[]")[0]
                op = st.get("op")
                if op == "scroll_down":
                    state["phase"] = "first_post"
                    return True, (
                        "STEPS_EXECUTED (1/1) | SCREEN_CHANGED: true\n• scroll_down: OK\n\nCURRENT_SCREEN:\n"
                        "APP: com.facebook.katana\nELEMENTS:\n"
                        "[#1] [TXT] Ahmed posted a photo @(400,400)\n"
                        "[#2] [BTN] Like @(200,1200)\n[#3] [BTN] Comment @(540,1200)\n[#4] [BTN] Share @(880,1200)"
                    )
                if op == "click" and st.get("target") == "#2" and state["phase"] == "first_post":
                    state["liked"] = True
                    return True, (
                        "STEPS_EXECUTED (1/1) | SCREEN_CHANGED: true\n• click(#2): OK\n\nCURRENT_SCREEN:\n"
                        "APP: com.facebook.katana\nELEMENTS:\n"
                        "[#1] [TXT] Ahmed posted a photo @(400,400)\n"
                        "[#2] [BTN] Like [checked] @(200,1200)\n[#3] [BTN] Comment @(540,1200)"
                    )
                return False, "STEPS_EXECUTED (0/1) | SCREEN_CHANGED: false\n• click: NOT_FOUND"
            return True, "OK"

        def _stream_fb(prompt, **kwargs):
            if "Like @(200,1200)" not in prompt:
                yield "scroll down\n"
            else:
                yield "press #2\n"
                yield 'done "تم الإعجاب بأول منشور ✅"\n'

        fake_bridge = types.SimpleNamespace(send_command_to_phone=_fake_phone)
        with (
            patch.dict(sys.modules, {"phone.android_bridge": fake_bridge}),
            patch("core.autonomous_device_executor.stream_next_ui_action_chunks", side_effect=_stream_fb),
        ):
            ok, msg = asyncio.run(run_autonomous_mobile_task(888, "Open Facebook and Like the first post", app_name="Facebook"))

        self.assertTrue(ok)
        self.assertTrue(state["liked"])
        self.assertGreaterEqual(state["captures"], 1)  # Vision WAS active (not blind!)
        tr = get_last_control_trace()
        self.assertEqual(tr["state"], TaskState.COMPLETED.value)
        self.assertTrue(any(s["verified"] for s in tr["steps"]))

    def test_false_success_impossible_on_unverified_click_or_max_steps(self):
        """Proves the agent NEVER returns True when clicks don't change state or max_steps is exhausted."""
        from core.autonomous_device_executor import (
            register_pc_local_runner,
            run_autonomous_pc_task,
            unregister_pc_local_runner,
        )
        from core.control_telemetry import get_last_control_trace, TaskState

        async def _stuck_pc(act, params, timeout_sec):
            if act == "ui_read":
                return True, "APP: UnknownApp\nELEMENTS:\n[#1] [button] Widget A @(200,200)\n[#2] [button] Widget B @(400,200)", {}
            if act == "ui_automate":
                # Action returns OK but screen DOES NOT CHANGE at all!
                return True, (
                    "STEPS_EXECUTED (1/1) | SCREEN_CHANGED: false\n• click(#1): OK\n\nCURRENT_SCREEN:\n"
                    "APP: UnknownApp\nELEMENTS:\n[#1] [button] Widget A @(200,200)\n[#2] [button] Widget B @(400,200)"
                ), {}
            return True, "OK", {}

        def _lying_model(prompt, **kwargs):
            yield "press #1\n"
            yield 'done "تم بنجاح"\n'

        register_pc_local_runner(889, _stuck_pc)
        try:
            with patch("core.autonomous_device_executor.stream_next_ui_action_chunks", side_effect=_lying_model):
                ok, msg = asyncio.run(run_autonomous_pc_task(889, "complete unknown workflow", max_steps=3))
        finally:
            unregister_pc_local_runner(889)

        self.assertFalse(ok)  # MUST NOT falsely report success!
        tr = get_last_control_trace()
        self.assertEqual(tr["state"], TaskState.FAILED.value)
        self.assertGreaterEqual(tr["verification_failures"], 1)


if __name__ == "__main__":
    unittest.main()
