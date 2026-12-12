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


if __name__ == "__main__":
    unittest.main()
