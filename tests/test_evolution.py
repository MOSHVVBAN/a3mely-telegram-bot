"""Automated verification suite for A3MELY Evolution (Phases 1-3).

Runs cleanly both in the full production virtualenv (with aiosqlite/aiogram)
and in minimal Python 3.11+ environments by providing a real sqlite3-backed
async shim when aiosqlite is unavailable.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

# Ensure project root is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def _install_minimal_shims_if_needed() -> None:
    """Provide real sqlite3-backed aiosqlite & lightweight aiogram stubs only if missing."""
    try:
        import aiosqlite  # noqa: F401
    except ImportError:
        class _AsyncCursor:
            def __init__(self, cur: sqlite3.Cursor):
                self._cur = cur

            @property
            def lastrowid(self):
                return self._cur.lastrowid

            @property
            def rowcount(self):
                return self._cur.rowcount

            async def fetchone(self):
                return self._cur.fetchone()

            async def fetchall(self):
                return self._cur.fetchall()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _AsyncConn:
            def __init__(self, path: str):
                self._conn = sqlite3.connect(path)

            @property
            def row_factory(self):
                return self._conn.row_factory

            @row_factory.setter
            def row_factory(self, val):
                self._conn.row_factory = val

            async def execute(self, sql: str, params=()):
                cur = self._conn.execute(sql, params)
                return _AsyncCursor(cur)

            async def executescript(self, sql: str):
                self._conn.executescript(sql)

            async def commit(self):
                self._conn.commit()

            async def close(self):
                self._conn.close()

        async def _connect(path: str, **kwargs):
            return _AsyncConn(path)

        mod = types.ModuleType("aiosqlite")
        mod.Row = sqlite3.Row
        mod.Connection = _AsyncConn
        mod.connect = _connect
        mod.OperationalError = sqlite3.OperationalError
        mod.IntegrityError = sqlite3.IntegrityError
        mod.Error = sqlite3.Error
        sys.modules["aiosqlite"] = mod

    try:
        import aiogram  # noqa: F401
    except ImportError:
        aiogram_mod = types.ModuleType("aiogram")
        aiogram_mod.__path__ = []

        class _Bot:
            pass

        aiogram_mod.Bot = _Bot
        types_mod = types.ModuleType("aiogram.types")

        class _InlineKeyboardButton:
            def __init__(self, text="", callback_data=None, url=None):
                self.text = text
                self.callback_data = callback_data
                self.url = url

        class _InlineKeyboardMarkup:
            def __init__(self, inline_keyboard=None):
                self.inline_keyboard = inline_keyboard or []

        class _BufferedInputFile:
            def __init__(self, data: bytes, filename: str):
                self.data = data
                self.filename = filename

        types_mod.InlineKeyboardButton = _InlineKeyboardButton
        types_mod.InlineKeyboardMarkup = _InlineKeyboardMarkup
        types_mod.BufferedInputFile = _BufferedInputFile

        exc_mod = types.ModuleType("aiogram.exceptions")

        class _TelegramForbiddenError(Exception):
            pass

        class _TelegramRetryAfter(Exception):
            retry_after = 1

        exc_mod.TelegramForbiddenError = _TelegramForbiddenError
        exc_mod.TelegramRetryAfter = _TelegramRetryAfter

        aiogram_mod.types = types_mod
        aiogram_mod.exceptions = exc_mod
        sys.modules["aiogram"] = aiogram_mod
        sys.modules["aiogram.types"] = types_mod
        sys.modules["aiogram.exceptions"] = exc_mod

    try:
        import apscheduler  # noqa: F401
    except ImportError:
        aps = types.ModuleType("apscheduler")
        aps.__path__ = []
        sched_pkg = types.ModuleType("apscheduler.schedulers")
        sched_pkg.__path__ = []
        async_mod = types.ModuleType("apscheduler.schedulers.asyncio")

        class _DummyScheduler:
            def __init__(self, *args, **kwargs):
                pass

            def add_job(self, *args, **kwargs):
                pass

            def remove_job(self, *args, **kwargs):
                pass

            def get_job(self, *args, **kwargs):
                return None

            def start(self):
                pass

        async_mod.AsyncIOScheduler = _DummyScheduler
        trig_pkg = types.ModuleType("apscheduler.triggers")
        trig_pkg.__path__ = []
        cron_mod = types.ModuleType("apscheduler.triggers.cron")
        date_mod = types.ModuleType("apscheduler.triggers.date")
        int_mod = types.ModuleType("apscheduler.triggers.interval")
        cron_mod.CronTrigger = lambda **kw: kw
        date_mod.DateTrigger = lambda **kw: kw
        int_mod.IntervalTrigger = lambda **kw: kw

        sys.modules["apscheduler"] = aps
        sys.modules["apscheduler.schedulers"] = sched_pkg
        sys.modules["apscheduler.schedulers.asyncio"] = async_mod
        sys.modules["apscheduler.triggers"] = trig_pkg
        sys.modules["apscheduler.triggers.cron"] = cron_mod
        sys.modules["apscheduler.triggers.date"] = date_mod
        sys.modules["apscheduler.triggers.interval"] = int_mod

    try:
        import fastapi  # noqa: F401
    except ImportError:
        fa = types.ModuleType("fastapi")

        class _APIRouter:
            def __init__(self, *args, **kwargs):
                pass

            def _dec(self, *args, **kwargs):
                return lambda fn: fn

            get = post = put = delete = _dec

        class _HTTPException(Exception):
            def __init__(self, status_code=400, detail=""):
                self.status_code = status_code
                self.detail = detail

        fa.APIRouter = _APIRouter
        fa.Header = lambda default=None, **kw: default
        fa.HTTPException = _HTTPException
        sys.modules["fastapi"] = fa

    try:
        import pydantic  # noqa: F401
    except ImportError:
        pd = types.ModuleType("pydantic")

        class _BaseModel:
            def __init__(self, **kw):
                for k, v in kw.items():
                    setattr(self, k, v)

        pd.BaseModel = _BaseModel
        sys.modules["pydantic"] = pd

    try:
        import requests  # noqa: F401
    except ImportError:
        req = types.ModuleType("requests")
        req.get = req.post = req.put = req.delete = lambda *a, **k: None
        sys.modules["requests"] = req

    try:
        import huggingface_hub  # noqa: F401
    except ImportError:
        hf = types.ModuleType("huggingface_hub")
        hf.HfApi = lambda *a, **k: None
        hf.hf_hub_download = lambda *a, **k: ""
        sys.modules["huggingface_hub"] = hf

    try:
        import httpx  # noqa: F401
    except ImportError:
        hx = types.ModuleType("httpx")
        hx.AsyncClient = object
        hx.Client = object
        sys.modules["httpx"] = hx


_install_minimal_shims_if_needed()


class _FakeSentMsg:
    _next_id = 1000

    def __init__(self, text: str):
        _FakeSentMsg._next_id += 1
        self.message_id = _FakeSentMsg._next_id
        self.text = text
        self.edits: list[str] = []
        self.deleted = False

    async def edit_text(self, text: str, **kwargs):
        self.text = text
        self.edits.append(text)

    async def delete(self):
        self.deleted = True


class _FakeBot:
    def __init__(self):
        self.sent_messages: list[dict] = []
        self.sent_documents: list[dict] = []
        self._msgs_by_id: dict[int, _FakeSentMsg] = {}

    async def send_message(self, chat_id: int, text: str, **kwargs):
        msg = _FakeSentMsg(text)
        self._msgs_by_id[msg.message_id] = msg
        self.sent_messages.append({"chat_id": chat_id, "text": text, "kwargs": kwargs, "msg": msg})
        return msg

    async def edit_message_text(self, chat_id: int, message_id: int, text: str, **kwargs):
        msg = self._msgs_by_id[message_id]
        await msg.edit_text(text, **kwargs)

    async def delete_message(self, chat_id: int, message_id: int):
        msg = self._msgs_by_id[message_id]
        await msg.delete()

    async def send_document(self, chat_id: int, document, **kwargs):
        self.sent_documents.append({"chat_id": chat_id, "document": document, "kwargs": kwargs})
        return _FakeSentMsg("doc")


class TestA3melyEvolution(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._tmpdir.name, "test_a3mely.db")
        os.environ["A3MELY_DB_PATH"] = self._db_path

        import core.db as db_mod
        if getattr(db_mod, "_db_conn", None) is not None:
            try:
                await db_mod._db_conn.close()
            except Exception:
                pass
            db_mod._db_conn = None
        db_mod.DB_PATH = self._db_path
        await db_mod.init_db()

        from core.action_confirm import init_action_confirmations_table
        from core.session_store import init_user_sessions_table
        from phone.smart_fallback import init_deferred_commands_table
        from phone.context_triggers import init_context_triggers_table
        from features.web_workflows import init_web_workflows_table

        await init_action_confirmations_table()
        await init_user_sessions_table()
        await init_deferred_commands_table()
        await init_context_triggers_table()
        await init_web_workflows_table()

    async def asyncTearDown(self):
        import core.db as db_mod
        if getattr(db_mod, "_db_conn", None) is not None:
            await db_mod._db_conn.close()
            db_mod._db_conn = None
        self._tmpdir.cleanup()

    # 1. Dynamic Tool Routing
    def test_tool_router_reduces_tools_accurately(self):
        from core.tool_router import detect_tool_domains, filter_tools_for_message

        domains = detect_tool_domains("اعمل منبه الساعة 7 الصبح واقفل الموبايل")
        self.assertIn("phone_hw", domains)
        self.assertIn("alarms", domains)

        names = [
            "add_user_task", "create_reminder", "list_user_tasks", "save_personal_memory",
            "control_phone_screen_or_hardware", "set_phone_native_alarm", "browse_website_via_phone",
            "web_search", "read_webpage", "send_or_draft_gmail", "schedule_google_meet",
            "log_expense", "get_expense_report", "compare_product_prices_egypt",
            "generate_excel_or_pdf_file", "generate_ats_cv_pdf", "generate_formal_letter_pdf",
            "add_user_habit", "start_pomodoro_timer", "configure_islamic_chat_azkar",
            "take_remote_phone_photo", "add_user_medication", "save_to_personal_vault",
            "manage_scheduled_web_workflow", "unknown_custom_tool",
        ]
        funcs = []
        for n in names:
            def _make(fn_name):
                def _fn():
                    return fn_name
                _fn.__name__ = fn_name
                return _fn
            funcs.append(_make(n))

        routed_phone = filter_tools_for_message(funcs, "وطي صوت الموبايل وخليه صامت")
        routed_names = {f.__name__ for f in routed_phone}
        self.assertIn("control_phone_screen_or_hardware", routed_names)
        self.assertIn("save_personal_memory", routed_names)  # core always included
        self.assertIn("unknown_custom_tool", routed_names)  # forward compatibility
        self.assertNotIn("generate_ats_cv_pdf", routed_names)
        self.assertNotIn("configure_islamic_chat_azkar", routed_names)
        self.assertLess(len(routed_phone), len(funcs))

        # Media messages include photo-workflow domains
        routed_photo = filter_tools_for_message(funcs, "دي روشتة الدكتور", has_media=True)
        photo_names = {f.__name__ for f in routed_photo}
        self.assertIn("add_user_medication", photo_names)
        self.assertIn("save_to_personal_vault", photo_names)

    # 2. Action Confirmation & Undo Gate
    async def test_action_confirmation_approve_cancel_and_isolation(self):
        from core.action_confirm import (
            create_pending_confirmation,
            execute_confirmed_action,
            cancel_confirmed_action,
            get_pending_confirmation,
        )

        bot = _FakeBot()
        token, status = await create_pending_confirmation(
            bot,
            user_id=101,
            chat_id=101,
            action_type="lock_phone",
            payload={"reason": "test"},
            preview_text="🔒 قفل الشاشة الآن",
        )
        self.assertTrue(token)
        self.assertIn("confirmation", status.lower())
        self.assertEqual(len(bot.sent_messages), 1)

        # Other user cannot read or execute user 101's token
        self.assertIsNone(await get_pending_confirmation(token, user_id=202))
        ok_wrong, _ = await execute_confirmed_action(bot, user_id=202, token=token)
        self.assertFalse(ok_wrong)

        # User 101 confirms -> executes send_command_to_phone
        with patch("phone.android_bridge.send_command_to_phone", new=AsyncMock(return_value=(True, "تم قفل الشاشة"))) as mock_cmd:
            ok, msg = await execute_confirmed_action(bot, user_id=101, token=token)
            self.assertTrue(ok)
            self.assertIn("قفل", msg)
            mock_cmd.assert_awaited_once()

        # Re-executing already executed token must fail
        ok_again, _ = await execute_confirmed_action(bot, user_id=101, token=token)
        self.assertFalse(ok_again)

        # Cancel flow
        token2, _ = await create_pending_confirmation(
            bot, 101, 101, "send_gmail", {"to_email": "a@b.com", "subject": "Hi", "body": "Body"}, "preview"
        )
        cmsg = await cancel_confirmed_action(101, token2)
        self.assertIn("إلغاء", cmsg)

    # 3. Unified Multi-Step Live Progress Tracker
    async def test_live_progress_tracker(self):
        from core.progress_tracker import LiveProgressTracker

        bot = _FakeBot()
        tracker = LiveProgressTracker(bot, chat_id=55)
        await tracker.start_step("compare_product_prices_egypt")
        self.assertEqual(len(bot.sent_messages), 1)
        self.assertIn("1/1", bot.sent_messages[0]["text"])

        tracker._last_edit_ts = 0.0
        await tracker.start_step("monitor_webpage_or_price")
        self.assertGreaterEqual(len(bot.sent_messages[0]["msg"].edits), 1)
        self.assertIn("2/2", bot.sent_messages[0]["msg"].text)
        self.assertIn("✅", bot.sent_messages[0]["msg"].text)

        await tracker.finish_all(delete_message=True)
        self.assertTrue(bot.sent_messages[0]["msg"].deleted)

    # 4. Smart Disambiguation
    async def test_smart_disambiguation_uses_saved_memories(self):
        from core.db import add_memory
        from core.disambiguation import try_smart_disambiguation

        await add_memory(303, "رقم أحمد الشغل 01012345678")
        await add_memory(303, "رقم أحمد أخويا 01198765432")

        res = await try_smart_disambiguation(303, "افتح شات احمد", "افتح شات أحمد")
        self.assertIsNotNone(res)
        text, kb = res
        self.assertIn("أكتر من خيار", text)
        self.assertGreaterEqual(len(kb.inline_keyboard), 2)

        # Already explicit phone number -> no disambiguation needed
        res_explicit = await try_smart_disambiguation(303, "افتح شات 01012345678", "افتح شات 01012345678")
        self.assertIsNone(res_explicit)

    # 5. Smart Offline Alarm Fallback & Deferred Queue
    async def test_smart_fallback_offline_queues_and_flushes(self):
        from phone.smart_fallback import set_alarm_with_smart_fallback, flush_deferred_commands_for_user

        bot = _FakeBot()
        tz = ZoneInfo("Africa/Cairo")
        run_at = datetime(2026, 12, 9, 7, 30, tzinfo=tz)

        with (
            patch("phone.android_bridge.get_paired_device", new=AsyncMock(return_value={"device_name": "Pixel"})),
            patch("phone.android_bridge.send_command_to_phone", new=AsyncMock(return_value=(False, "OFFLINE"))),
            patch("phone.smart_fallback.schedule_reminder", return_value=None),
        ):
            handled, reply = await set_alarm_with_smart_fallback(
                bot, 404, 404, tz, 7, 30, "مذاكرة", daily=False, run_at=run_at
            )
            self.assertTrue(handled)
            self.assertIn("تلقائياً", reply)
            self.assertEqual(len(bot.sent_documents), 1)  # .ics fallback sent

        # Now phone comes back online -> flush deferred queue
        with patch("phone.android_bridge.send_command_to_phone", new=AsyncMock(return_value=(True, "تم ضبط المنبه"))):
            flushed = await flush_deferred_commands_for_user(bot, 404)
            self.assertEqual(flushed, 1)
            self.assertTrue(any("رجع أونلاين" in m["text"] for m in bot.sent_messages))

    # 6. SQLite Session Persistence (survives memory clear / restart)
    def test_sqlite_session_persistence_roundtrip(self):
        from core.session_store import save_session_sync, load_session_sync, delete_session_sync, encode_bytes_list, decode_bytes_list

        payload = {"cards": [{"q": "سؤال", "a": "إجابة"}], "index": 0, "score": 1}
        save_session_sync(505, "flashcards", payload)
        loaded = load_session_sync(505, "flashcards")
        self.assertEqual(loaded, payload)

        encoded = encode_bytes_list([b"img1", b"img2"])
        self.assertEqual(decode_bytes_list(encoded), [b"img1", b"img2"])

        delete_session_sync(505, "flashcards")
        self.assertIsNone(load_session_sync(505, "flashcards"))

    # 7. Proactive Daily Negotiator
    async def test_daily_negotiator_reschedules_open_tasks(self):
        from core.db import add_task, get_tasks
        from features.daily_negotiator import build_evening_negotiator_payload, reschedule_open_tasks_to_tomorrow

        await add_task(606, "مذاكرة شابتر 4", due_date="2026-12-08")
        await add_task(606, "تسليم شيت الشبكات", due_date="2026-12-08")

        payload = await build_evening_negotiator_payload(606, "محمد")
        self.assertIsNotNone(payload)
        text, kb = payload
        self.assertIn("محمد", text)
        self.assertIn("2", text)
        self.assertGreaterEqual(len(kb.inline_keyboard), 2)

        moved = await reschedule_open_tasks_to_tomorrow(606)
        self.assertEqual(moved, 2)
        tasks = await get_tasks(606, include_done=False)
        self.assertEqual(len(tasks), 2)
        self.assertTrue(all(t["due_date"] != "2026-12-08" for t in tasks))

    # 8. Scheduled Personal Web-Agent Workflows
    async def test_web_workflows_add_list_and_run_due(self):
        from features.web_workflows import add_web_workflow, list_web_workflows, run_due_web_workflows

        bot = _FakeBot()
        wf_id, msg = await add_web_workflow(
            707, 707, "https://example.com/portal", label="بوابة الجامعة", check_hour=9, check_minute=0, watch_keyword="نتيجة"
        )
        self.assertGreater(wf_id, 0)
        self.assertIn("09:00", msg)

        listing = await list_web_workflows(707)
        self.assertIn("بوابة الجامعة", listing)
        self.assertIn("09:00", listing)

        tz = ZoneInfo("Africa/Cairo")
        due_time = datetime(2026, 12, 8, 9, 0, tzinfo=tz)
        with (
            patch("features.web_workflows.get_paired_device", new=AsyncMock(return_value={"device_name": "Pixel"})),
            patch("features.web_workflows.send_command_to_phone", new=AsyncMock(return_value=(True, "TEXT: ظهرت نتيجة الترم الأول بنجاح"))),
        ):
            ran = await run_due_web_workflows(bot, now=due_time)
            self.assertEqual(ran, 1)
            self.assertTrue(any("بوابة الجامعة" in m["text"] or "نتيجة" in m["text"] for m in bot.sent_messages))

    # 9. Smart Context Triggers
    async def test_context_triggers_save_and_fire(self):
        from phone.context_triggers import save_context_trigger, list_context_triggers, handle_phone_context_event

        bot = _FakeBot()
        msg = await save_context_trigger(808, "battery_low", "قلل الإضاءة وافتح توفير الطاقة")
        self.assertIn("تم حفظ", msg)

        listing = await list_context_triggers(808)
        self.assertIn("قلل الإضاءة", listing)

        with patch("phone.context_triggers.try_local_routine", new=AsyncMock(return_value="تم تنفيذ الروتين ✅")):
            await handle_phone_context_event(bot, 808, "battery_low", {"battery_pct": 14})
            self.assertTrue(any("أتمتة تلقائية" in m["text"] for m in bot.sent_messages))

    # 10. Photo-to-Workflow Structured Visual Pipelines
    def test_photo_workflow_prompt_routing(self):
        from features.photo_workflows import PHOTO_WORKFLOW_PIPELINE_PROMPT, build_photo_workflow_prompt

        self.assertIn("add_user_medication", PHOTO_WORKFLOW_PIPELINE_PROMPT)
        self.assertIn("log_expense", PHOTO_WORKFLOW_PIPELINE_PROMPT)
        self.assertIn("save_to_personal_vault", PHOTO_WORKFLOW_PIPELINE_PROMPT)

        p_med = build_photo_workflow_prompt("دي روشتة الدكتور")
        self.assertIn("Photo-to-Workflow", p_med)
        self.assertIn("روشتة", p_med)


if __name__ == "__main__":
    unittest.main()
