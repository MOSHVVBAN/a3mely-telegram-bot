"""Tests for smart post-open settle wait and total exec_ms in voice traces."""
from __future__ import annotations

import asyncio
import time
import unittest

from core.screen_settle import settle_after_open
from core.voice_call_trace import VoiceTurnTracer

_LOADING = "APP: com.google.android.apps.maps | ELEMENTS:\n[#1] [TXT] Loading... @(10,10)"
_READY = (
    "APP: com.google.android.apps.maps | ELEMENTS:\n"
    "[#1] [TXT] قصر الكبابجي @(119,592)\n[#2] [BTN] Directions @(200,700)\n"
    "[#3] [BTN] Call @(300,700)\n[#4] [TXT] Open now @(120,640)"
)


class TestScreenSettle(unittest.TestCase):
    def test_waits_past_loading_until_stable_new_screen(self) -> None:
        seq = [_LOADING, _LOADING, _READY, _READY, _READY]
        calls = {"n": 0}

        async def read_fn():
            i = min(calls["n"], len(seq) - 1)
            calls["n"] += 1
            return True, "CURRENT_SCREEN:\n" + seq[i]

        ok, raw = asyncio.run(settle_after_open(read_fn, "APP: ai.vora.a3mely", asyncio.Event(), "old", poll_sec=0.01))
        self.assertTrue(ok)
        self.assertIn("Open now", raw)
        self.assertGreaterEqual(calls["n"], 4)

    def test_abort_returns_immediately(self) -> None:
        ev = asyncio.Event()
        ev.set()

        async def read_fn():
            return True, _READY

        ok, _ = asyncio.run(settle_after_open(read_fn, "", ev, ""))
        self.assertFalse(ok)


class TestTraceTotalExec(unittest.TestCase):
    def test_exec_ms_covers_full_tool_duration_not_single_step(self) -> None:
        tr = VoiceTurnTracer(1)
        tr.start_turn("t1", source="text")
        tr.mark_tool_calls(["phone_screen_action"])
        tr.record_device_timing(100, 200, transport="ws_local")
        tr.record_device_timing(100, 300, transport="ws_local")
        time.sleep(0.9)
        tr.mark_tools_done()
        tr.mark_tts_or_reply()
        summary = tr.finish_turn()
        self.assertEqual(summary["device_dispatch_ms"], 200)
        self.assertGreaterEqual(summary["device_exec_ms"], 650)
        self.assertLessEqual(summary["device_exec_ms"] + summary["device_dispatch_ms"], summary["total_ms"] + 5)


if __name__ == "__main__":
    unittest.main()
