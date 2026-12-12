"""Automated tests for A3MELY PC Companion v1.5: PC Apps, Web, Alarms, Notes, Study & Cross-Device Orchestrator."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

_ROOT = Path(__file__).resolve().parent.parent
_PC_AGENT_DIR = _ROOT / "pc-agent"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_PC_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_PC_AGENT_DIR))


class TestPcSmartV15(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = str(Path(self._tmpdir.name) / "test_v15.db")
        from core.db import close_db, init_db
        from knowledge.fts_store import init_knowledge_tables
        from pc.pc_bridge import init_pc_tables
        from phone.android_bridge import init_device_tables
        from phone.smart_routines import init_routines_table

        await close_db()
        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_routines_table()
        await init_pc_tables()

    async def asyncTearDown(self) -> None:
        from core.db import close_db

        await close_db()
        if self._old_db is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._old_db
        self._tmpdir.cleanup()

    def test_pc_app_discovery_arabic_english_fuzzy_matching(self) -> None:
        from a3mely_pc.app_discovery import search_installed_apps

        catalog = [
            {"name": "Visual Studio Code", "source": "shortcut", "target": "C:\\VSCode.lnk", "app_id": "", "exe_hint": "Code.exe"},
            {"name": "Google Chrome", "source": "shortcut", "target": "C:\\Chrome.lnk", "app_id": "", "exe_hint": "chrome.exe"},
            {"name": "Adobe Photoshop 2025", "source": "registry", "target": "C:\\PS.exe", "app_id": "", "exe_hint": "Photoshop.exe"},
            {"name": "WhatsApp", "source": "startapps", "target": "", "app_id": "5319275A.WhatsAppDesktop!App", "exe_hint": ""},
            {"name": "Discord", "source": "shortcut", "target": "C:\\Discord.lnk", "app_id": "", "exe_hint": "Discord.exe"},
        ]
        self.assertEqual(search_installed_apps("في اس كود", catalog=catalog)[0]["name"], "Visual Studio Code")
        self.assertEqual(search_installed_apps("كروم", catalog=catalog)[0]["name"], "Google Chrome")
        self.assertEqual(search_installed_apps("فوتوشوب", catalog=catalog)[0]["name"], "Adobe Photoshop 2025")
        self.assertEqual(search_installed_apps("واتساب", catalog=catalog)[0]["name"], "WhatsApp")
        self.assertEqual(search_installed_apps("ديسكورد", catalog=catalog)[0]["name"], "Discord")

    async def test_pc_alarms_persistence_firing_and_telegram_alert(self) -> None:
        from a3mely_pc.pc_alarms import PcAlarmManager
        from pc.pc_inbox_sync import deliver_pc_inbox_item

        fired_events: list[dict] = []
        popups: list[tuple] = []
        store = Path(self._tmpdir.name) / "alarms.json"
        mgr = PcAlarmManager(
            storage_path=store,
            on_alarm_fired=lambda item: fired_events.append(item),
            on_popup=lambda *args, **kwargs: popups.append((args, kwargs)),
        )

        # Set alarm + timer and verify JSON persistence across reload
        al = mgr.set_alarm(7, 30, label="صحيان الجامعة", repeat_daily=True, now_dt=datetime(2026, 5, 10, 6, 0))
        tm = mgr.set_timer(60, label="مراجعة شبكات", kind="study", now_ts=1_700_000_000)
        self.assertTrue(store.is_file())

        mgr_reloaded = PcAlarmManager(
            storage_path=store,
            on_alarm_fired=lambda item: fired_events.append(item),
            on_popup=lambda *args, **kwargs: popups.append((args, kwargs)),
        )
        self.assertEqual(len(mgr_reloaded.list_alarms(now_ts=1_700_000_010)), 2)

        # Trigger due timer
        due = mgr_reloaded.check_due_now(now_ts=tm["trigger_ts"] + 2)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["label"], "مراجعة شبكات")
        self.assertEqual(len(fired_events), 1)
        self.assertEqual(len(popups), 1)

        # Cancel remaining alarm by label
        removed = mgr_reloaded.cancel_alarm("الجامعة")
        self.assertEqual(removed, 1)
        self.assertEqual(len(mgr_reloaded.list_alarms()), 0)

        # Verify server-side Telegram delivery for pc_alarm_fired inbox event
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        await deliver_pc_inbox_item(
            fake_bot,
            444222,
            {"type": "pc_alarm_fired", "kind": "study", "label": "مراجعة شبكات", "time_str": "18:30", "device_name": "MyLaptop"},
        )
        fake_bot.send_message.assert_awaited_once()
        sent = fake_bot.send_message.await_args.kwargs["text"]
        self.assertIn("انتهت جلسة المذاكرة", sent)
        self.assertIn("مراجعة شبكات", sent)

    def test_pc_web_extractor_notes_sandbox_and_command_router(self) -> None:
        from a3mely_pc.clipboard_watcher import SmartClipboardWatcher
        from a3mely_pc.command_router import PcCommandRouter
        from a3mely_pc.config import AgentConfig
        from a3mely_pc.pc_alarms import PcAlarmManager
        from a3mely_pc.pc_web_and_media import extract_structured_webpage, manage_pc_notes
        from a3mely_pc.system_control import FocusModeGuard

        sample_html = (
            "<html><head><title>مشاريع مستقل</title><script>var x=1;</script></head>"
            "<body><h1>مطلوب مطور بايثون</h1>"
            "<a href='/project/123'>تطوير بوت تليجرام</a>"
            "<form><input name='cost' type='text' placeholder='السعر'/><button>إرسال العرض</button></form>"
            "</body></html>"
        )
        structured = extract_structured_webpage(sample_html, "https://mostaql.com/projects")
        self.assertIn("TITLE: مشاريع مستقل", structured)
        self.assertIn("مطلوب مطور بايثون", structured)
        self.assertIn("https://mostaql.com/project/123", structured)
        self.assertIn('input[name="cost"]', structured)
        self.assertIn("إرسال العرض", structured)

        ws = Path(self._tmpdir.name) / "ws"
        ws.mkdir()
        ok_w, _, _ = manage_pc_notes(ws, "write", title="مذاكرة", content="مراجعة الفصل الأول")
        self.assertTrue(ok_w)
        ok_a, _, _ = manage_pc_notes(ws, "append", title="مذاكرة", content="حل شيت 2")
        self.assertTrue(ok_a)
        ok_r, _, data_r = manage_pc_notes(ws, "read", title="مذاكرة")
        self.assertTrue(ok_r)
        self.assertIn("حل شيت 2", data_r["content"])
        ok_l, _, data_l = manage_pc_notes(ws, "list")
        self.assertTrue(ok_l)
        self.assertEqual(len(data_l["notes"]), 1)

        # Router integration check for study_session + alarms + notes
        cfg = AgentConfig(workspace_dir=str(ws))
        fg = FocusModeGuard()
        cw = SmartClipboardWatcher(is_enabled=lambda: False, on_interesting_clip=lambda *_: None)
        am = PcAlarmManager(storage_path=Path(self._tmpdir.name) / "r_alarms.json")
        router = PcCommandRouter(cfg, fg, cw, alarm_manager=am)

        ok_s, msg_s, _ = router.execute("study_session", {"mode": "start", "minutes": 30, "label": "مذاكرة AI"})
        self.assertTrue(ok_s, msg_s)
        self.assertTrue(fg.is_active)
        self.assertEqual(len(am.list_alarms()), 1)
        fg.deactivate()

    async def test_smart_cross_device_orchestrator_and_web_failover(self) -> None:
        from pc.device_orchestrator import choose_best_device
        from phone.tools.web_browser_tool import build_web_browser_tool

        both_online_pc = {"device_token": "pc_tok", "device_name": "Lap", "last_seen": 9999999999, "online": True}
        both_online_ph = {"device_token": "ph_tok", "device_name": "Galaxy", "last_seen": 9999999999, "online": True}
        offline_ph = {"device_token": "ph_tok", "device_name": "Galaxy", "last_seen": 100, "online": False}

        # 1. Both online -> picks smartest device per task
        with (
            patch("pc.device_orchestrator.get_paired_pc", new=AsyncMock(return_value=both_online_pc)),
            patch("pc.device_orchestrator.get_paired_device", new=AsyncMock(return_value=both_online_ph)),
        ):
            self.assertEqual((await choose_best_device(1, "web_open"))["chosen"], "pc")
            self.assertEqual((await choose_best_device(1, "web_read", hint="https://mostaql.com/projects"))["chosen"], "phone")
            self.assertEqual((await choose_best_device(1, "web_read", hint="https://docs.python.org"))["chosen"], "pc")
            self.assertEqual((await choose_best_device(1, "alarm"))["chosen"], "both")
            self.assertEqual((await choose_best_device(1, "study"))["chosen"], "both")
            self.assertEqual((await choose_best_device(1, "app_launch", hint="VS Code"))["chosen"], "pc")
            self.assertEqual((await choose_best_device(1, "app_launch", hint="Uber"))["chosen"], "phone")

        # 2. Only PC online -> ALWAYS picks PC even for Mostaql or alarms
        with (
            patch("pc.device_orchestrator.get_paired_pc", new=AsyncMock(return_value=both_online_pc)),
            patch("pc.device_orchestrator.get_paired_device", new=AsyncMock(return_value=offline_ph)),
        ):
            self.assertEqual((await choose_best_device(1, "web_read", hint="https://mostaql.com"))["chosen"], "pc")
            self.assertEqual((await choose_best_device(1, "alarm"))["chosen"], "pc")

        # 3. browse_website_via_phone transparently fails over to online PC when phone is offline!
        tools = {fn.__name__: fn for fn in build_web_browser_tool(101, lambda *a, **k: None)}
        browse_fn = tools["browse_website_via_phone"]
        with (
            patch("phone.tools.web_browser_tool.send_command_to_phone", new=AsyncMock(return_value=(False, "الموبايل غير متصل"))),
            patch("pc.pc_bridge.get_paired_pc", new=AsyncMock(return_value=both_online_pc)),
            patch(
                "pc.pc_bridge.send_command_to_pc",
                new=AsyncMock(return_value=(True, "ok", {"content": "TITLE: Python Docs\n\nTEXT:\nWelcome to Python 3.12"})),
            ) as mock_pc,
        ):
            res = await browse_fn(url="https://docs.python.org/3/", mode="read")
        mock_pc.assert_awaited_once()
        self.assertIn("عبر الكمبيوتر", res)
        self.assertIn("Welcome to Python 3.12", res)

    async def test_smart_tools_routing_and_execution(self) -> None:
        from core.tool_router import detect_tool_domains
        from pc.pc_tools import build_pc_agent_tools

        self.assertIn("pc_control", detect_tool_domains("ايه البرامج اللي عندي على الكمبيوتر"))
        self.assertIn("alarms", detect_tool_domains("اظبط منبه الساعة 7 الصبح"))
        self.assertIn("study", detect_tool_domains("عايز أذاكر 45 دقيقة واقفل المشتتات"))

        tools = {fn.__name__: fn for fn in build_pc_agent_tools(None, 77, 77, ZoneInfo("Africa/Cairo"), lambda *a, **k: None)}
        for expected in (
            "find_installed_pc_apps",
            "launch_or_close_pc_app",
            "browse_or_open_website_smart",
            "manage_pc_alarms_and_timers",
            "control_pc_media_notes_and_study",
        ):
            self.assertIn(expected, tools)

        # Alarm set with both online -> executes on BOTH PC and Phone
        both_dec = {"chosen": "both", "pc_online": True, "phone_online": True}
        with (
            patch("pc.pc_smart_tools.choose_best_device", new=AsyncMock(return_value=both_dec)),
            patch("pc.pc_smart_tools.send_command_to_pc", new=AsyncMock(return_value=(True, "تم ضبط منبه اللاب", {}))) as m_pc,
            patch("pc.pc_smart_tools.send_command_to_phone", new=AsyncMock(return_value=(True, "تم ضبط منبه الموبايل"))) as m_ph,
        ):
            out = await tools["manage_pc_alarms_and_timers"](action="set_alarm", hour=7, minute=0, label="شغل", target="auto")
        m_pc.assert_awaited_once()
        m_ph.assert_awaited_once()
        self.assertIn("الكمبيوتر", out)
        self.assertIn("الموبايل", out)

    async def test_website_login_always_uses_dedicated_vercel_secure_portal(self) -> None:
        from core.local_brain import try_local_brain
        from features.secure_login_vault import SECURE_LOGIN_WEB_URL
        from pc.pc_tools import build_pc_agent_tools
        from phone.tools.web_browser_tool import build_web_browser_tool

        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()

        # 1. Local brain direct login ("سجل دخول في مستقل") returns Vercel Secure Login Portal button (NEVER raw mostaql.com/login!)
        with patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()) as mock_bg:
            res = await try_local_brain(fake_bot, 881, 881, "سجل دخول في مستقل", ZoneInfo("Africa/Cairo"))
        self.assertIsNotNone(res)
        txt, kb = res
        self.assertIn("بوابة الدخول الآمن", txt)
        self.assertNotIn("mostaql.com/login", txt)
        btn_url = kb.inline_keyboard[0][0].url
        self.assertTrue(btn_url.startswith(f"{SECURE_LOGIN_WEB_URL}/#s="))
        mock_bg.assert_called_once()

        # 2. browse_website_via_phone(mode='login') with bot sends Vercel Secure Login Portal button
        fake_bot.send_message.reset_mock()
        web_tools = {fn.__name__: fn for fn in build_web_browser_tool(881, lambda *a, **k: None, bot=fake_bot, chat_id=881)}
        with patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()):
            out_ph = await web_tools["browse_website_via_phone"](url="fiverr", mode="login")
        self.assertIn("بوابة الدخول الآمن", out_ph)
        self.assertNotIn("fiverr.com/login", out_ph)
        sent_kb = fake_bot.send_message.await_args.kwargs["reply_markup"]
        self.assertTrue(sent_kb.inline_keyboard[0][0].url.startswith(f"{SECURE_LOGIN_WEB_URL}/#s="))

        # 3. browse_or_open_website_smart(mode='login') with bot sends Vercel Secure Login Portal button
        fake_bot.send_message.reset_mock()
        pc_tools = {fn.__name__: fn for fn in build_pc_agent_tools(fake_bot, 881, 881, ZoneInfo("Africa/Cairo"), lambda *a, **k: None)}
        with patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()):
            out_pc = await pc_tools["browse_or_open_website_smart"](url="خمسات", mode="login")
        self.assertIn("بوابة الدخول الآمن", out_pc)
        sent_kb2 = fake_bot.send_message.await_args.kwargs["reply_markup"]
        self.assertTrue(sent_kb2.inline_keyboard[0][0].url.startswith(f"{SECURE_LOGIN_WEB_URL}/#s="))

    async def test_honest_login_diagnostics_and_auto_retry_button(self) -> None:
        from features.browser_agent import start_background_secure_login_consumer
        from features.login_diagnostics import (
            diagnose_login_outcome,
            is_blocking_captcha_interstitial,
        )
        from features.secure_login_vault import SECURE_LOGIN_WEB_URL

        # 1. Passive reCAPTCHA / Turnstile script tags on a normal login form MUST NOT trigger false CAPTCHA block
        fiverr_wrong_pwd_html = (
            "<html><head><script src='https://www.google.com/recaptcha/api.js'></script>"
            "<script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script></head>"
            "<body><form><input type='email'/><input type='password'/>"
            "<div role='alert'>Wrong email or password. Please try again.</div></form></body></html>"
        )
        self.assertFalse(
            is_blocking_captcha_interstitial(
                fiverr_wrong_pwd_html,
                "Sign in to Fiverr\nWrong email or password. Please try again.",
                has_password_input=True,
            )
        )
        diag = diagnose_login_outcome(
            final_url="https://www.fiverr.com/login",
            login_url="https://www.fiverr.com/login",
            html_text=fiverr_wrong_pwd_html,
            visible_text="Sign in to Fiverr\nWrong email or password. Please try again.",
            error_banners=["Wrong email or password. Please try again."],
            has_password_input=True,
        )
        self.assertEqual(diag["status"], "wrong_credentials")
        self.assertIn("Wrong email or password", diag["site_message"])

        # 2. Genuine Cloudflare interstitial without password input IS detected as captcha_blocked
        cf_wall_html = "<html><head><title>Just a moment...</title></head><body>Verify you are human</body></html>"
        self.assertTrue(is_blocking_captcha_interstitial(cf_wall_html, "Just a moment... Verify you are human", has_password_input=False))

        # 3. On LOGIN_FAILED, background consumer reports the honest site error AND sends a fresh retry Vercel Secure Login Portal button!
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        with (
            patch("features.browser_agent.wait_and_consume_credentials", new=AsyncMock(return_value=("user@test.com", "wrong123"))),
            patch(
                "features.browser_agent._run_playwright_login",
                new=AsyncMock(return_value="LOGIN_FAILED: الإيميل أو كلمة المرور غير صحيحة — الرسالة الظاهرة من الموقع: «Wrong email or password»"),
            ),
            patch("features.browser_agent.start_background_secure_login_consumer", wraps=start_background_secure_login_consumer),
        ):
            # Prevent infinite recursion by patching nested consumer creation via retry_depth=2 -> spawns depth 3? Instead patch asyncio.create_task on nested call
            orig_spawn = start_background_secure_login_consumer
            with patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()) as mock_respawn:
                task = orig_spawn(fake_bot, 901, 901, "sid_init", "Fiverr", "https://www.fiverr.com/login", target_url="https://www.fiverr.com/inbox")
                await task
        mock_respawn.assert_called_once()
        # Last Telegram message must contain the honest error AND the retry Secure Login Portal button
        last_call = fake_bot.send_message.await_args_list[-1].kwargs
        self.assertIn("Wrong email or password", last_call["text"])
        self.assertNotIn("Cloudflare", last_call["text"])
        retry_btn = last_call["reply_markup"].inline_keyboard[0][0]
        self.assertIn("إعادة المحاولة", retry_btn.text)
        self.assertTrue(retry_btn.url.startswith(f"{SECURE_LOGIN_WEB_URL}/#s="))

    async def test_auth_wall_reads_logged_in_pc_browser_or_sends_portal(self) -> None:
        import base64
        from features.secure_login_vault import SECURE_LOGIN_WEB_URL
        from pc.pc_tools import build_pc_agent_tools

        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()
        pc_tools = {fn.__name__: fn for fn in build_pc_agent_tools(fake_bot, 902, 902, ZoneInfo("Africa/Cairo"), lambda *a, **k: None)}
        browse_smart = pc_tools["browse_or_open_website_smart"]

        fake_jpg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0FAKEJPEG").decode("ascii")
        pc_only_dec = {"chosen": "pc", "pc_online": True, "phone_online": False}

        # Case A: Fiverr /inbox cookie-less web_read redirects to /login -> PC is online & Brave is logged in -> reads actual messages visually!
        async def _fake_pc_cmd(uid, action, params, timeout_sec=20.0):
            if action == "web_read":
                return True, "ok", {"content": "URL: https://www.fiverr.com/login\n\nTITLE: Sign In to Fiverr\n\nTEXT:\nSign in to your account"}
            if action == "web_open":
                return True, "opened", {}
            if action == "capture_screen":
                return True, "captured", {"image_b64": fake_jpg_b64, "window_title": "Fiverr Inbox - Brave"}
            return False, "unknown", {}

        with (
            patch("pc.pc_smart_tools.choose_best_device", new=AsyncMock(return_value=pc_only_dec)),
            patch("pc.pc_smart_tools.send_command_to_pc", new=AsyncMock(side_effect=_fake_pc_cmd)),
            patch("pc.pc_web_auth_helper.send_command_to_pc", new=AsyncMock(side_effect=_fake_pc_cmd)),
            patch("pc.pc_web_auth_helper.asyncio.sleep", new=AsyncMock()),
            patch(
                "pc.pc_web_auth_helper.run_pc_screen_copilot",
                new=AsyncMock(return_value={"report": "عندك رسالة جديدة من العميل Alex بيسأل عن سعر موقع React.", "analysis": {}}),
            ),
        ):
            out_visual = await browse_smart(url="https://www.fiverr.com/inbox", mode="read")
        self.assertIn("متصفح الكمبيوتر المسجّل", out_visual)
        self.assertIn("Alex", out_visual)

        # Case B: PC browser shows LOGIN_SCREEN_VISIBLE -> automatically sends dedicated Vercel Secure Login Portal button!
        fake_bot.send_message.reset_mock()
        with (
            patch("pc.pc_smart_tools.choose_best_device", new=AsyncMock(return_value=pc_only_dec)),
            patch("pc.pc_smart_tools.send_command_to_pc", new=AsyncMock(side_effect=_fake_pc_cmd)),
            patch("pc.pc_web_auth_helper.send_command_to_pc", new=AsyncMock(side_effect=_fake_pc_cmd)),
            patch("pc.pc_web_auth_helper.asyncio.sleep", new=AsyncMock()),
            patch(
                "pc.pc_web_auth_helper.run_pc_screen_copilot",
                new=AsyncMock(return_value={"report": "LOGIN_SCREEN_VISIBLE: الصفحة تعرض تسجيل الدخول.", "analysis": {}}),
            ),
            patch("features.browser_agent.start_background_secure_login_consumer", return_value=MagicMock()) as mock_bg,
        ):
            out_portal = await browse_smart(url="https://www.fiverr.com/inbox", mode="read")
        self.assertIn("AUTH_WALL_PORTAL_SENT", out_portal)
        mock_bg.assert_called_once()
        # Verify consumer queued target_url='https://www.fiverr.com/inbox' and login_url='https://www.fiverr.com/login'
        bg_args, bg_kwargs = mock_bg.call_args
        self.assertEqual(bg_args[5], "https://www.fiverr.com/login")
        self.assertEqual(bg_kwargs["target_url"], "https://www.fiverr.com/inbox")
        sent_kb = fake_bot.send_message.await_args.kwargs["reply_markup"]
        self.assertTrue(sent_kb.inline_keyboard[0][0].url.startswith(f"{SECURE_LOGIN_WEB_URL}/#s="))


if __name__ == "__main__":
    unittest.main()
