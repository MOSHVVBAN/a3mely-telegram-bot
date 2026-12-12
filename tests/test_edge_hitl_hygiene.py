"""Automated tests for Session & Environment Hygiene (Edge-First, Persistent Profiles, Jitter/Cache)
and Interactive Human-in-the-Loop (HITL) CAPTCHA Handoff across Android v53.0, Windows PC v1.6, and Server."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

_ROOT = Path(__file__).resolve().parent.parent
_PC_AGENT_DIR = _ROOT / "pc-agent"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_PC_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_PC_AGENT_DIR))


class TestEdgeHygieneAndHitlHandoff(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = str(Path(self._tmpdir.name) / "test_hitl.db")
        from core.db import close_db, init_db
        from core.web_hygiene import clear_web_hygiene_state
        from pc.pc_bridge import init_pc_tables
        from phone.android_bridge import init_device_tables

        clear_web_hygiene_state()
        await close_db()
        await init_db()
        await init_device_tables()
        await init_pc_tables()

    async def asyncTearDown(self) -> None:
        from core.db import close_db
        from core.web_hygiene import clear_web_hygiene_state

        clear_web_hygiene_state()
        await close_db()
        if self._old_db is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._old_db
        self._tmpdir.cleanup()

    async def test_web_hygiene_jitter_cache_cooldown_and_edge_first(self) -> None:
        from core.web_hygiene import (
            compute_jittered_delay,
            fetch_via_user_edge_first,
            get_cached_web_response,
            is_domain_in_cooldown,
            mark_domain_challenge_cooldown,
            set_cached_web_response,
        )

        # 1. Human-like jitter stays strictly within ±ratio bounds
        samples = [compute_jittered_delay(10.0, 0.25) for _ in range(25)]
        self.assertTrue(all(7.5 <= s <= 12.5 for s in samples))
        self.assertGreater(len(set(samples)), 5)

        # 2. TTL cache stores & retrieves snapshots cleanly
        set_cached_web_response("feed:mostaql", [{"id": "m_1"}], ttl_sec=120.0)
        self.assertEqual(get_cached_web_response("feed:mostaql"), [{"id": "m_1"}])

        # 3. Domain challenge cooldown tracks challenged hosts cleanly
        self.assertFalse(is_domain_in_cooldown("https://www.fiverr.com/inbox"))
        mark_domain_challenge_cooldown("https://www.fiverr.com/inbox", cooldown_sec=300.0)
        self.assertTrue(is_domain_in_cooldown("https://fiverr.com/login"))

        # 4. Edge-First execution prefers user's residential Phone/PC IP over cloud datacenter!
        both_dec = {"chosen": "phone", "phone_online": True, "pc_online": True}
        with (
            patch("pc.device_orchestrator.choose_best_device", new=AsyncMock(return_value=both_dec)),
            patch(
                "phone.android_bridge.send_command_to_phone",
                new=AsyncMock(return_value=(True, "TITLE: Fiverr\n\nTEXT:\nWelcome back Mohamed! You have 2 new messages from clients.")),
            ) as mock_ph,
        ):
            raw, src = await fetch_via_user_edge_first(701, "https://www.fiverr.com/inbox")
        mock_ph.assert_awaited_once()
        self.assertEqual(src, "phone")
        self.assertIn("2 new messages", raw or "")

    def test_windows_persistent_cookie_jar_profile_and_hitl_router(self) -> None:
        from a3mely_pc import PC_AGENT_VERSION, PC_AGENT_VERSION_NAME
        from a3mely_pc.clipboard_watcher import SmartClipboardWatcher
        from a3mely_pc.command_router import PcCommandRouter
        from a3mely_pc.config import AgentConfig
        from a3mely_pc.pc_edge_session import (
            detect_blocking_challenge_html,
            load_persistent_cookie_jar,
            save_persistent_cookie_jar,
        )
        from a3mely_pc.system_control import FocusModeGuard
        from pc.pc_bridge import LATEST_PC_AGENT_VERSION

        self.assertEqual(PC_AGENT_VERSION, 8)
        self.assertEqual(PC_AGENT_VERSION_NAME, "1.7")
        self.assertEqual(LATEST_PC_AGENT_VERSION, 8)

        # False-positive-free challenge detector
        normal_login = "<html><script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script><form><input type='password'/></form></html>"
        cf_wall = "<html><title>Just a moment...</title><body>Checking your browser before accessing... Verify you are human</body></html>"
        self.assertFalse(detect_blocking_challenge_html(normal_login))
        self.assertTrue(detect_blocking_challenge_html(cf_wall))

        # Persistent disk cookie jar roundtrip
        jar_file = Path(self._tmpdir.name) / "cookies.lwp"
        jar = load_persistent_cookie_jar(jar_file)
        save_persistent_cookie_jar(jar)
        self.assertTrue(jar_file.is_file())

        # Router `web_hitl_handoff` opens real default browser and wires persistent 3-min 1-click resume popup
        popups: list[tuple] = []
        done_events: list[tuple] = []
        cfg = AgentConfig(workspace_dir=str(Path(self._tmpdir.name) / "ws"))
        router = PcCommandRouter(
            cfg,
            FocusModeGuard(),
            SmartClipboardWatcher(is_enabled=lambda: False, on_interesting_clip=lambda *_: None),
            on_popup=lambda *a, **kw: popups.append((a, kw)),
            on_hitl_done=lambda tid, u: done_events.append((tid, u)),
        )
        with patch(
            "a3mely_pc.pc_edge_session.open_url_for_hitl_on_pc",
            return_value=(True, "opened", {"url": "https://www.fiverr.com/inbox", "browser": "default"}),
        ):
            ok, msg, data = router.execute(
                "web_hitl_handoff",
                {"url": "https://www.fiverr.com/inbox", "task_id": "h_abc123", "reason": "التحقق من فايفر"},
            )
        self.assertTrue(ok, msg)
        self.assertTrue(data.get("hitl_opened"))
        self.assertEqual(len(popups), 1)
        self.assertEqual(popups[0][1].get("timeout_ms"), 180_000)
        # Simulate user clicking "تم التحقق — كمّل ✅" on the Windows popup
        popups[0][1]["on_action"]()
        self.assertEqual(done_events, [("h_abc123", "https://www.fiverr.com/inbox")])

    async def test_interactive_hitl_handoff_and_auto_resume_phone_and_pc(self) -> None:
        from features.web_hitl_handoff import trigger_human_handoff
        from pc.pc_inbox_sync import deliver_pc_inbox_item
        from phone.firebase_media_sync import _deliver_inbox_item

        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()

        # 1. Phone HITL handoff -> Android WebPortalActivity sends `web_hitl_done` -> auto-resumes & delivers extracted text!
        phone_dec = {"chosen": "phone", "phone_online": True, "pc_online": False}
        with (
            patch("pc.device_orchestrator.choose_best_device", new=AsyncMock(return_value=phone_dec)),
            patch("phone.android_bridge.send_command_to_phone", new=AsyncMock(return_value=(True, "opened"))) as mock_ph,
        ):
            res = await trigger_human_handoff(
                fake_bot,
                811,
                811,
                "https://www.fiverr.com/inbox",
                action_kind="read",
                fields_json='[{"target":"textarea","value":"hello"}]',
            )
        self.assertIn("HITL_HANDOFF_OPENED (phone)", res)
        mock_ph.assert_awaited_once()
        sent_params = mock_ph.await_args.args[2]
        tid_phone = sent_params["task_id"]
        self.assertTrue(tid_phone.startswith("h_"))
        # Telegram message includes the 1-tap hitl_done callback button
        kb = fake_bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, f"hitl_done:{tid_phone}")

        # Now simulate Android WebPortalActivity pushing `web_hitl_done` automatically when CAPTCHA disappears!
        fake_bot.send_message.reset_mock()
        await _deliver_inbox_item(
            fake_bot,
            811,
            {
                "type": "web_hitl_done",
                "task_id": tid_phone,
                "url": "https://www.fiverr.com/inbox",
                "extracted_text": "URL: https://www.fiverr.com/inbox\n\nTEXT:\nرسالة جديدة من العميل Omar بخصوص مشروع موقع.",
            },
        )
        fake_bot.send_message.assert_awaited_once()
        resumed_txt = fake_bot.send_message.await_args.kwargs["text"]
        self.assertIn("تم اجتياز التحقق بنجاح", resumed_txt)
        self.assertIn("Omar", resumed_txt)

        # 2. Windows PC HITL handoff -> PC Tray Agent pushes `pc_hitl_done` -> auto-resumes via PC visual reader without reopening tab!
        fake_bot.send_message.reset_mock()
        pc_dec = {"chosen": "pc", "phone_online": False, "pc_online": True}
        with (
            patch("pc.device_orchestrator.choose_best_device", new=AsyncMock(return_value=pc_dec)),
            patch("pc.pc_bridge.send_command_to_pc", new=AsyncMock(return_value=(True, "opened", {}))) as mock_pc,
        ):
            res_pc = await trigger_human_handoff(fake_bot, 812, 812, "https://www.upwork.com/messages", action_kind="read")
        self.assertIn("HITL_HANDOFF_OPENED (pc)", res_pc)
        tid_pc = mock_pc.await_args.args[2]["task_id"]

        fake_bot.send_message.reset_mock()
        with patch(
            "pc.pc_web_auth_helper.handle_auth_wall_read",
            new=AsyncMock(return_value="[تمت القراءة مباشرة من متصفح الكمبيوتر المسجّل 💻]\n\nعندك دعوة لمشروع Python على Upwork."),
        ) as mock_resume:
            await deliver_pc_inbox_item(
                fake_bot,
                812,
                {"type": "pc_hitl_done", "task_id": tid_pc, "url": "https://www.upwork.com/messages"},
            )
        mock_resume.assert_awaited_once()
        self.assertFalse(mock_resume.await_args.kwargs.get("reopen_tab", True))
        fake_bot.send_message.assert_awaited_once()
        self.assertIn("Upwork", fake_bot.send_message.await_args.kwargs["text"])

    async def test_universal_vision_captcha_to_hitl_and_open_hitl_modes(self) -> None:
        import base64
        from zoneinfo import ZoneInfo
        from pc.pc_smart_tools import build_pc_smart_tools
        from pc.pc_web_auth_helper import handle_auth_wall_read
        from phone.tools.apps_and_sites import resolve_website_homepage_url

        # 1. Universal Arabic/English site homepage resolution (not /login!)
        self.assertEqual(resolve_website_homepage_url("فايفر"), "https://www.fiverr.com/")
        self.assertEqual(resolve_website_homepage_url("اب وورك"), "https://www.upwork.com/")
        self.assertEqual(resolve_website_homepage_url("https://example.com/shop"), "https://example.com/shop")

        # 2. Vision Co-Pilot seeing CAPTCHA on ANY site automatically launches HITL handoff (already_opened_on_pc=True)
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        dummy_b64 = base64.b64encode(b"fakejpg").decode("ascii")
        pc_dec = {"chosen": "pc", "phone_online": False, "pc_online": True}
        with (
            patch(
                "pc.pc_web_auth_helper.send_command_to_pc",
                new=AsyncMock(side_effect=[
                    (True, "opened", {}),
                    (True, "captured", {"image_b64": dummy_b64, "window_title": "Brave"}),
                ]),
            ),
            patch(
                "pc.pc_web_auth_helper.run_pc_screen_copilot",
                new=AsyncMock(return_value={"report": "CAPTCHA_SCREEN_VISIBLE: Press & Hold to confirm you are human"}),
            ),
            patch("pc.device_orchestrator.choose_best_device", new=AsyncMock(return_value=pc_dec)),
            patch("pc.pc_bridge.send_command_to_pc", new=AsyncMock(return_value=(True, "popup", {}))) as mock_hitl_pc,
        ):
            out = await handle_auth_wall_read(
                fake_bot, 815, 815, "https://any-protected-site.com/dashboard", pc_online=True, render_wait_sec=0.0
            )
        self.assertIn("HITL_HANDOFF_OPENED (pc)", out)
        self.assertTrue(mock_hitl_pc.await_args.args[2].get("already_open"))

        # 3. `browse_or_open_website_smart(mode='hitl')` & Android `mode='open'` (`intent_action`, NOT invalid `open_url`)
        tools = {fn.__name__: fn for fn in build_pc_smart_tools(816, ZoneInfo("Africa/Cairo"), lambda *a, **kw: None, bot=fake_bot, chat_id=816)}
        smart_web = tools["browse_or_open_website_smart"]
        ph_only = {"chosen": "phone", "phone_online": True, "pc_online": False}
        with (
            patch("pc.pc_smart_tools.choose_best_device", new=AsyncMock(return_value=ph_only)),
            patch("pc.pc_smart_tools.send_command_to_phone", new=AsyncMock(return_value=(True, "opened"))) as mock_ph_open,
        ):
            res_open = await smart_web(url="فايفر", mode="open")
        self.assertEqual(res_open, "opened")
        self.assertEqual(mock_ph_open.await_args.args[1], "intent_action")
        self.assertEqual(mock_ph_open.await_args.args[2]["target"], "https://www.fiverr.com/")

        with patch("features.web_hitl_handoff.trigger_human_handoff", new=AsyncMock(return_value="HITL_HANDOFF_OPENED (pc)")) as mock_th:
            res_hitl = await smart_web(url="اب وورك", mode="hitl")
        self.assertIn("HITL_HANDOFF_OPENED", res_hitl)
        self.assertEqual(mock_th.await_args.args[3], "https://www.upwork.com/")

    def test_android_v54_hitl_java_integrity_and_balanced_braces(self) -> None:
        java_dir = _ROOT / "android-app" / "src" / "ai" / "vora" / "a3mely"
        bg = (java_dir / "BackgroundWebReader.java").read_text(encoding="utf-8")
        portal = (java_dir / "WebPortalActivity.java").read_text(encoding="utf-8")
        exec_j = (java_dir / "DeviceExecutor.java").read_text(encoding="utf-8")
        bridge = (java_dir / "BridgeService.java").read_text(encoding="utf-8")

        self.assertIn("CAPTCHA_CHECK_JS", bg)
        self.assertIn("CAPTCHA_CHALLENGE_DETECTED", bg)
        self.assertIn("EXTRA_TASK_ID", portal)
        self.assertIn("pollHitlResolution", portal)
        self.assertIn("web_hitl_done", portal)
        self.assertIn('case "web_hitl_handoff":', exec_j)
        self.assertIn('case "open_url":', exec_j)
        self.assertIn("a3mely_hitl_prompt", exec_j)
        self.assertIn("WebPortalActivity.EXTRA_MODE", bridge)
        self.assertIn("WebPortalActivity.EXTRA_URL", bridge)

        for name, src in (
            ("BackgroundWebReader.java", bg),
            ("WebPortalActivity.java", portal),
            ("DeviceExecutor.java", exec_j),
            ("BridgeService.java", bridge),
        ):
            self.assertEqual(src.count("{"), src.count("}"), f"Unbalanced braces in {name}")
            self.assertEqual(src.count("("), src.count(")"), f"Unbalanced parens in {name}")


if __name__ == "__main__":
    unittest.main()
