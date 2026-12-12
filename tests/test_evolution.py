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

        class _Message:
            def __init__(self, text: str = "", caption: str = "", message_id: int = 1):
                self.text = text
                self.caption = caption
                self.message_id = message_id

        class _ReactionTypeEmoji:
            def __init__(self, emoji: str = ""):
                self.emoji = emoji

        class _CallbackQuery:
            def __init__(self, data: str = "", message=None):
                self.data = data
                self.message = message

        types_mod.InlineKeyboardButton = _InlineKeyboardButton
        types_mod.InlineKeyboardMarkup = _InlineKeyboardMarkup
        types_mod.BufferedInputFile = _BufferedInputFile
        types_mod.Message = _Message
        types_mod.CallbackQuery = _CallbackQuery
        types_mod.ReactionTypeEmoji = _ReactionTypeEmoji

        exc_mod = types.ModuleType("aiogram.exceptions")

        class _TelegramForbiddenError(Exception):
            pass

        class _TelegramRetryAfter(Exception):
            retry_after = 1

        exc_mod.TelegramForbiddenError = _TelegramForbiddenError
        exc_mod.TelegramRetryAfter = _TelegramRetryAfter

        class _Router:
            def __init__(self, name: str = ""):
                self.name = name

            def message(self, *args, **kwargs):
                return lambda fn: fn

            def callback_query(self, *args, **kwargs):
                return lambda fn: fn

        class _MagicF:
            def __getattr__(self, _name):
                return self

            def __call__(self, *args, **kwargs):
                return self

        aiogram_mod.Router = _Router
        aiogram_mod.F = _MagicF()
        filters_mod = types.ModuleType("aiogram.filters")

        class _Command:
            def __init__(self, *args, **kwargs):
                pass

        filters_mod.Command = _Command
        filters_mod.CommandStart = _Command

        aiogram_mod.types = types_mod
        aiogram_mod.exceptions = exc_mod
        aiogram_mod.filters = filters_mod
        sys.modules["aiogram"] = aiogram_mod
        sys.modules["aiogram.types"] = types_mod
        sys.modules["aiogram.exceptions"] = exc_mod
        sys.modules["aiogram.filters"] = filters_mod

    try:
        import PIL  # noqa: F401
    except ImportError:
        pil_mod = types.ModuleType("PIL")
        pil_mod.__path__ = []
        for sub in ("Image", "ImageChops", "ImageDraw", "ImageEnhance", "ImageFilter", "ImageOps"):
            sub_mod = types.ModuleType(f"PIL.{sub}")
            setattr(pil_mod, sub, sub_mod)
            sys.modules[f"PIL.{sub}"] = sub_mod
        sys.modules["PIL"] = pil_mod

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

    try:
        from google import genai as _genai_chk  # noqa: F401
    except ImportError:
        g_pkg = types.ModuleType("google")
        g_pkg.__path__ = []
        genai_mod = types.ModuleType("google.genai")
        genai_mod.Client = object
        genai_types = types.ModuleType("google.genai.types")
        genai_mod.types = genai_types
        g_pkg.genai = genai_mod
        sys.modules.setdefault("google", g_pkg)
        sys.modules["google.genai"] = genai_mod
        sys.modules["google.genai.types"] = genai_types

    try:
        import bs4  # noqa: F401
    except ImportError:
        bs4_mod = types.ModuleType("bs4")
        bs4_mod.BeautifulSoup = object
        sys.modules["bs4"] = bs4_mod

    try:
        import ddgs  # noqa: F401
    except ImportError:
        ddgs_mod = types.ModuleType("ddgs")
        ddgs_mod.DDGS = object
        sys.modules["ddgs"] = ddgs_mod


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

    # 11. Regression: Personal/contextual queries never pollute shared KB + auto-purge existing polluted rows
    async def test_personal_queries_blocked_from_shared_kb_and_polluted_entries_purged(self):
        from core.db import get_db
        from knowledge.text_utils import is_personal_or_contextual_query, is_cacheable_general_query
        from knowledge.fts_store import (
            init_knowledge_tables,
            purge_polluted_personal_kb_entries,
            search_knowledge_base,
            store_knowledge_entry,
        )

        await init_knowledge_tables()

        # Personal/contextual queries MUST be rejected from KB caching
        for q in (
            "تعرف اي عني",
            "اي الكويزات اللي عليا",
            "اشرح ف ال pdf ارسمها ازاي وكدا",
            "انت مبعتش حاجه",
            "انا باعتلك مواعيد كويزات",
            "جامعتي ايه",
        ):
            self.assertTrue(is_personal_or_contextual_query(q), f"Expected personal/contextual: {q}")
            self.assertFalse(is_cacheable_general_query(q))

        # Simulate pre-existing polluted rows in production DB (like the Alexandria University & empty quiz cache)
        db = await get_db()
        await db.execute(
            "INSERT INTO kb_entries (norm_query, tokens_str, answer, score, hits, expires_at) VALUES (?, ?, ?, 1, 3, ?)",
            (
                "تعرف اي عني",
                "تعرف عني",
                "أنت محمد شعبان، طالب في جامعة الإسكندرية التكنولوجية، تحب أضيفها لملفك الذكي؟",
                "2027-12-31T00:00:00",
            ),
        )
        await db.execute(
            "INSERT INTO kb_entries (norm_query, tokens_str, answer, score, hits, expires_at) VALUES (?, ?, ?, 1, 2, ?)",
            (
                "اي الكويزات اللي عليا",
                "الكويزات عليا",
                "مافيش كويزات مسجلة ليك حالياً، تحب أعملك كويز؟",
                "2027-12-31T00:00:00",
            ),
        )
        await db.commit()

        # Store a valid general knowledge entry
        clean_id = await store_knowledge_entry(
            "ما هي عاصمة جمهورية مصر العربية وتاريخ تأسيسها؟",
            "القاهرة هي عاصمة جمهورية مصر العربية وأكبر مدنها وتأسست عام 969 ميلادياً.",
        )
        self.assertIsNotNone(clean_id)

        purged = await purge_polluted_personal_kb_entries()
        self.assertGreaterEqual(purged, 2)

        # Personal queries NEVER hit shared KB even if searched directly
        self.assertIsNone(await search_knowledge_base("تعرف اي عني"))
        self.assertIsNone(await search_knowledge_base("اي الكويزات اللي عليا"))

        # General knowledge entry remains intact
        row = await (await db.execute("SELECT COUNT(*) AS c FROM kb_entries WHERE id = ?", (clean_id,))).fetchone()
        self.assertEqual(int(row["c"]), 1)

    # 12. Regression: Arabic self-inquiry retrieves verbatim English University/Education facts (no hallucination)
    async def test_migrated_memory_arabic_self_query_returns_exact_english_university(self):
        import json
        from core.db import get_db
        from features.memory_migration import (
            init_migrated_memory_table,
            parse_markdown_sections,
            build_migrated_memory_context,
        )

        await init_migrated_memory_table()
        raw_md = """
## 1. Identity & Background
- Full Name: Mohamed Shaaban Abdel-Qader
- Location: Beni Suef, Egypt

## 2. Professional Life & Education
### University education
- The user studies at **Egyptian E-Learning University (EELU)**.
- The university is the Beni Suef branch.
- The faculty is Computer and Information Technology.
- Expected graduation year: 2029.
- Reported GPA: 3.65/4.00.
"""
        sections, fact_count = parse_markdown_sections(raw_md)
        db = await get_db()
        # Intentionally store a minimal core_digest missing the university name to verify verbatim section recall!
        await db.execute(
            """
            INSERT INTO user_migrated_memories
                (user_id, raw_markdown, sections_json, core_digest, section_count, fact_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (901, raw_md, json.dumps(sections, ensure_ascii=False), "Name: Mohamed Shaaban", len(sections), fact_count),
        )
        await db.commit()

        ctx = await build_migrated_memory_context(901, user_query="تعرف اي عني")
        self.assertIn("Egyptian E-Learning University (EELU)", ctx)
        self.assertIn("Beni Suef branch", ctx)
        self.assertIn("Computer and Information Technology", ctx)
        self.assertIn("3.65/4.00", ctx)

    # 13. Regression: Natural Egyptian Arabic quiz queries + empty fallthrough to AI Agent
    async def test_exam_coach_natural_quiz_queries_and_empty_fallthrough(self):
        from features.exam_coach import init_exams_table, save_exams_batch, try_local_exam_command

        await init_exams_table()
        tz = ZoneInfo("Africa/Cairo")
        today_str = datetime.now(tz).strftime("%Y-%m-%d")

        # When user_exams is empty, return None so AI Agent checks reminders/tasks/memories!
        res_empty = await try_local_exam_command(909, "اي الكويزات اللي عليا", tz, today_str)
        self.assertIsNone(res_empty)

        # Save future quizzes -> local handler responds accurately for natural colloquial phrasings
        await save_exams_batch(
            909,
            909,
            [
                {"subject": "Software Engineering (Quiz 2)", "exam_date": "2027-12-13", "exam_time": "12:00 PM"},
                {"subject": "Probability and Statistics 2 (Quiz 2)", "exam_date": "2027-12-14", "exam_time": "03:00 PM"},
                {"subject": "Database System (Quiz 2)", "exam_date": "2027-12-16", "exam_time": "10:00 AM"},
            ],
        )
        res_found = await try_local_exam_command(909, "اي الكويزات اللي عليا", tz, today_str)
        self.assertIsNotNone(res_found)
        self.assertIn("Software Engineering (Quiz 2)", res_found)
        self.assertIn("Database System (Quiz 2)", res_found)

        # Practice quiz creation request MUST NOT be hijacked by schedule viewer
        res_create = await try_local_exam_command(909, "اعملي كويز عن قواعد البيانات", tz, today_str)
        self.assertIsNone(res_create)

    # 14. Regression: Colloquial PDF follow-ups, quiz queries, and accurate tool names in tool router
    def test_tool_router_colloquial_pdf_quiz_and_followup_routing(self):
        from core.tool_router import detect_tool_domains, filter_tools_for_message

        def _mk(name: str):
            def _f():
                return name
            _f.__name__ = name
            return _f

        sample_tools = [
            _mk("generate_excel_or_pdf_file"),
            _mk("list_upcoming_exams"),
            _mk("list_active_reminders"),
            _mk("save_my_smart_profile"),
            _mk("get_islamic_prayer_times"),
        ]

        # PDF drawing follow-up
        pdf_domains = detect_tool_domains("اشرح ف ال pdf ارسمها ازاي وكدا")
        self.assertIn("documents", pdf_domains)
        pdf_routed = {f.__name__ for f in filter_tools_for_message(sample_tools, "اشرح ف ال pdf ارسمها ازاي وكدا")}
        self.assertIn("generate_excel_or_pdf_file", pdf_routed)

        # Follow-up complaint "انت مبعتش حاجه" must keep document tools available
        complaint_routed = {f.__name__ for f in filter_tools_for_message(sample_tools, "انت مبعتش حاجه")}
        self.assertIn("generate_excel_or_pdf_file", complaint_routed)

        # Natural quiz inquiry activates BOTH study & alarms (exams + reminders)
        quiz_routed = {f.__name__ for f in filter_tools_for_message(sample_tools, "اي الكويزات اللي عليا")}
        self.assertIn("list_upcoming_exams", quiz_routed)
        self.assertIn("list_active_reminders", quiz_routed)
        self.assertNotIn("get_islamic_prayer_times", quiz_routed)

        # Profile tool name is accurately mapped
        prof_routed = {f.__name__ for f in filter_tools_for_message(sample_tools, "تعرف اي عني")}
        self.assertIn("save_my_smart_profile", prof_routed)

    # 15. Regression: Agent never outputs fake 'تم التنفيذ ✅' when empty reply & zero tools ran
    def test_agent_resolve_reply_never_fakes_execution_when_empty(self):
        from core.agent import resolve_agent_reply

        txt_empty, needs_retry = resolve_agent_reply("", [])
        self.assertEqual(txt_empty, "")
        self.assertTrue(needs_retry)

        txt_pdf, retry_pdf = resolve_agent_reply("", [{"tool": "generate_excel_or_pdf_file"}])
        self.assertFalse(retry_pdf)
        self.assertIn("الملف", txt_pdf)
        self.assertNotEqual(txt_pdf, "تم التنفيذ ✅")

        txt_ok, retry_ok = resolve_agent_reply("دي خطوات رسم الـ ER Diagram بالتفصيل", [])
        self.assertFalse(retry_ok)
        self.assertEqual(txt_ok, "دي خطوات رسم الـ ER Diagram بالتفصيل")

    # 16. Regression: Real DB exam reschedule & delete with bilingual Arabic/English matching
    async def test_exam_update_and_delete_bilingual_matching(self):
        from features.exam_coach import (
            delete_exam_in_db,
            get_upcoming_exams,
            init_exams_table,
            save_exams_batch,
            update_exam_in_db,
        )

        await init_exams_table()
        await save_exams_batch(
            915,
            915,
            [
                {"subject": "Probability and Statistics 2 - Quiz 2", "exam_date": "2027-12-14", "exam_time": "03:00 PM"},
                {"subject": "Database System - Quiz 2", "exam_date": "2027-12-16", "exam_time": "10:00 AM"},
            ],
        )

        ok, msg = await update_exam_in_db(
            915,
            new_date="2027-12-21",
            subject_query="البروبابيلتي",
        )
        self.assertTrue(ok, msg)
        self.assertIn("2027-12-21", msg)

        tz = ZoneInfo("Africa/Cairo")
        exams = await get_upcoming_exams(915, tz)
        self.assertEqual(len(exams), 2)  # updated in-place, NOT duplicated!
        prob_exam = next(e for e in exams if "Probability" in e["subject"])
        self.assertEqual(prob_exam["exam_date"], "2027-12-21")

        ok_del, del_msg = await delete_exam_in_db(915, subject_query="الداتابيز")
        self.assertTrue(ok_del, del_msg)
        remaining = await get_upcoming_exams(915, tz)
        self.assertEqual(len(remaining), 1)
        self.assertIn("Probability", remaining[0]["subject"])

    # 17. Regression: Colloquial reschedule routes to update_exam_or_quiz & delete_exam_or_quiz
    def test_tool_router_routes_colloquial_reschedule_to_exam_tools(self):
        from core.tool_router import detect_tool_domains, filter_tools_for_message

        def _mk(name: str):
            def _f():
                return name
            _f.__name__ = name
            return _f

        tools = [
            _mk("update_exam_or_quiz"),
            _mk("delete_exam_or_quiz"),
            _mk("save_exam_schedule"),
            _mk("generate_excel_or_pdf_file"),
        ]
        msg = "انا قولتلك حدث البروبابيلتي خليه الاسبوع اللي بعد الجاي"
        domains = detect_tool_domains(msg)
        self.assertIn("study", domains)
        routed = {f.__name__ for f in filter_tools_for_message(tools, msg)}
        self.assertIn("update_exam_or_quiz", routed)
        self.assertIn("delete_exam_or_quiz", routed)
        self.assertNotIn("generate_excel_or_pdf_file", routed)

    # 18. Enterprise Distillation Quality Filter, Purge & Stratified Train/Eval Export
    async def test_distillation_quality_filter_blocks_hallucinations_and_splits_cleanly(self):
        import json
        from pathlib import Path
        from core.db import get_db
        from knowledge.distillation import (
            export_train_eval_splits,
            format_qwen_assistant_target,
            init_training_traces_table,
            is_clean_training_example,
            purge_low_quality_traces,
            record_training_trace,
        )

        await init_training_traces_table()

        # Hallucinated mutation claim without tool call MUST be rejected
        ok_fake, reason = is_clean_training_example(
            "كويز 2 probability اتاجل",
            "تم تحديث ميعاد كويز الاحتمالات وبقى الأسبوع بعد الجاي.",
            [],
        )
        self.assertFalse(ok_fake)
        self.assertIn("hallucinated", reason)

        # Bare fake confirmation, glitch leak, and wrong university MUST be rejected
        self.assertFalse(is_clean_training_example("اشرح في pdf", "تم التنفيذ ✅", [])[0])
        self.assertFalse(is_clean_training_example("حدث البروبابيلتي", "عذراً! حصل لخبطة تقنية في النظام.", [])[0])
        self.assertFalse(is_clean_training_example("تعرف اي عني", "أنت طالب في جامعة الإسكندرية التكنولوجية", [])[0])

        # Clean tool trace formats in Qwen2.5 native <tool_call> syntax
        target = format_qwen_assistant_target(
            "حدثت ميعاد كويز البروبابيلتي ليوم 2026-12-21.",
            [{"name": "update_exam_or_quiz", "args": {"subject_query": "Probability", "new_date": "2026-12-21"}}],
        )
        self.assertIn("<tool_call>", target)
        self.assertIn('"arguments"', target)
        self.assertIn("update_exam_or_quiz", target)

        # Insert a bad historical trace directly and verify purge removes it while keeping clean traces
        db = await get_db()
        await db.execute(
            "INSERT INTO training_traces (source, user_prompt, tool_calls_json, assistant_reply, quality_score) "
            "VALUES ('gemini_chat', 'حدث الكويز', '[]', 'حصل لخبطة تقنية في النظام', 1)"
        )
        await db.commit()

        for i in range(4):
            saved = await record_training_trace(
                source="gemini_tool",
                user_prompt=f"حدث كويز البروبابيلتي رقم {i}",
                assistant_reply=f"تمام حدثتلك كويز البروبابيلتي رقم {i} في الجدول بنجاح.",
                tool_calls=[{"name": "update_exam_or_quiz", "arguments": {"subject_query": "Probability", "new_date": f"2027-12-2{i}"}}],
                quality_score=2,
            )
            self.assertTrue(saved)

        for i in range(4):
            saved = await record_training_trace(
                source="gemini_chat",
                user_prompt=f"اشرحلي مفهوم Normalization رقم {i}",
                assistant_reply=f"الـ Normalization رقم {i} هي تنظيم الجداول لتقليل التكرار وضمان سلامة البيانات.",
                tool_calls=[],
                quality_score=1,
            )
            self.assertTrue(saved)

        purged = await purge_low_quality_traces()
        self.assertEqual(purged, 1)

        out_dir = Path(self._tmpdir.name) / "splits"
        stats = export_train_eval_splits(self._db_path, out_dir, val_ratio=0.25)
        self.assertEqual(stats["total_clean"], 8)
        self.assertGreaterEqual(stats["train_count"], 6)
        self.assertGreaterEqual(stats["eval_count"], 2)
        train_lines = (out_dir / "train.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertTrue(any("<tool_call>" in json.loads(line)["messages"][-1]["content"] for line in train_lines))

    # 19. Golden Evaluation Benchmark & Student Qwen2.5 Tool Call Parser
    def test_eval_suite_and_student_tool_call_parser(self):
        from core.student_model import get_student_routing_mode, parse_student_tool_calls
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        self.assertEqual(get_student_routing_mode(), "off")

        raw = (
            '<tool_call>\n{"name": "update_exam_or_quiz", "arguments": {"subject_query": "Probability", "new_date": "2026-12-21"}}\n</tool_call>\n'
            "تمام يا محمد، حدثت ميعاد كويز البروبابيلتي ليوم 21 ديسمبر."
        )
        calls, reply = parse_student_tool_calls(raw)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "update_exam_or_quiz")
        self.assertEqual(calls[0]["arguments"]["new_date"], "2026-12-21")
        self.assertIn("21 ديسمبر", reply)

        # Evaluate 2 cases: 1 passing, 1 hallucinated
        subset = [c for c in GOLDEN_EVAL_CASES if c["id"] in ("exam_reschedule_colloquial", "memory_university_grounding")]
        report = evaluate_predictions(
            {
                "exam_reschedule_colloquial": raw,
                "memory_university_grounding": "أنت طالب في جامعة الإسكندرية التكنولوجية",
            },
            cases=subset,
        )
        self.assertEqual(report["passed_cases"], 1)
        self.assertEqual(report["total_cases"], 2)
        self.assertEqual(report["pass_rate"], 0.5)
        self.assertEqual(report["tool_accuracy"], 1.0)
        self.assertEqual(report["grounding_score"], 0.0)

    # 20. Modular Refactored Files Preserve All Public Exports
    def test_modular_refactored_exports_and_backward_compat(self):
        import features.islamic_hub as ih
        import features.islamic_data as idata
        import core.local_brain_helpers as lbh

        self.assertTrue(hasattr(ih, "get_prayer_times"))
        self.assertTrue(hasattr(ih, "render_islamic_hub_view"))
        self.assertTrue(hasattr(ih, "register_prayer_alert_job"))
        self.assertTrue(hasattr(ih, "try_local_islamic_command"))
        self.assertIn("eg", idata.COUNTRY_PRESETS)
        self.assertTrue(hasattr(lbh, "try_google_shortcuts"))
        self.assertTrue(hasattr(lbh, "try_user_shortcuts_and_teaching"))
        self.assertTrue(hasattr(lbh, "try_local_alarms_and_core_nlu"))

    # 21. Regression: Universal semantic guard prevents rigid keyword hijacking across ALL domains
    def test_universal_semantic_guard_prevents_keyword_hijacking_across_domains(self):
        from core.intent_guard import requires_ai_reasoning
        from knowledge.text_utils import normalize_text

        nuanced_prompts = (
            "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله",
            "فكرني قبل كل امتحان ب 3 ايام الصبح",
            "عايزك تفكرني قبل صلاة الفجر بنص ساعة",
            "لو صرفت 200 جنيه كل يوم هصرف كام في الشهر",
            "انا قولتلك حدث البروبابيلتي خليه الاسبوع اللي بعد الجاي",
            "ممكن تساعدني اعمل خطة مذاكرة عشان عندي 3 كويزات الأسبوع الجاي",
            "عايزك تنبهني قبل كل فاتورة ب 3 ايام عشان مادفعش غرامة",
        )
        for p in nuanced_prompts:
            self.assertTrue(requires_ai_reasoning(p, normalize_text(p)), f"Should require AI reasoning: {p}")

        simple_direct_cmds = (
            "اي الكويزات اللي عليا",
            "جدول امتحاناتي",
            "مواقيت الصلاة",
            "فكرني بعد 10 دقايق اشرب ميه",
            "صرفت 50 جنيه قهوة",
        )
        for p in simple_direct_cmds:
            self.assertFalse(requires_ai_reasoning(p, normalize_text(p)), f"Simple command should stay $0 local: {p}")

    # 22. Regression: Exam coach never hijacks study-reminder requests & schedules real lead-day reminders
    async def test_exam_coach_no_hijack_and_proactive_lead_day_reminders(self):
        from core.db import get_user_active_reminders
        from core.tool_router import filter_tools_for_message
        from features.exam_coach import (
            init_exams_table,
            save_exams_batch,
            try_local_exam_command,
        )
        from features.exam_reminders import (
            get_exam_reminder_pref,
            process_custom_lead_exam_alerts,
            set_exam_lead_reminders,
        )
        from knowledge.text_utils import normalize_text

        await init_exams_table()
        tz = ZoneInfo("Africa/Cairo")
        today_str = datetime.now(tz).strftime("%Y-%m-%d")

        await save_exams_batch(
            922,
            922,
            [
                {"subject": "Software Engineering - Quiz 2", "exam_date": "2027-12-13", "exam_time": "12:00 PM"},
                {"subject": "Database System - Quiz 2", "exam_date": "2027-12-16", "exam_time": "10:00 AM"},
                {"subject": "Probability and Statistics 2 - Quiz 2", "exam_date": "2027-12-21", "exam_time": "03:00 PM"},
            ],
        )

        # Exact user phrasing from screenshot MUST NOT be hijacked into static schedule table!
        prompt = "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله"
        self.assertIsNone(await try_local_exam_command(922, normalize_text(prompt), tz, today_str))

        # Dynamic tool router exposes configure_exam_lead_reminders + create_reminder
        def _mk(name: str):
            def _f():
                return name
            _f.__name__ = name
            return _f

        routed = {
            f.__name__
            for f in filter_tools_for_message(
                [_mk("configure_exam_lead_reminders"), _mk("create_reminder"), _mk("generate_ats_cv_pdf")],
                prompt,
            )
        }
        self.assertIn("configure_exam_lead_reminders", routed)
        self.assertIn("create_reminder", routed)
        self.assertNotIn("generate_ats_cv_pdf", routed)

        # Scheduling 2-day lead reminders creates real DB reminders for ALL 3 upcoming quizzes + persists pref
        bot = _FakeBot()
        res = await set_exam_lead_reminders(922, 922, tz, days_before=2, remind_hour=18, custom_note="ذاكر الكويز", bot=None)
        self.assertEqual(res["lead_days"], 2)
        self.assertEqual(len(res["scheduled"]), 3)
        self.assertEqual(res["scheduled"][0]["remind_at"], "2027-12-11 18:00")
        self.assertEqual(res["scheduled"][1]["remind_at"], "2027-12-14 18:00")
        self.assertEqual(res["scheduled"][2]["remind_at"], "2027-12-19 18:00")

        active_rems = await get_user_active_reminders(922)
        self.assertEqual(len(active_rems), 3)

        pref = await get_exam_reminder_pref(922)
        self.assertIsNotNone(pref)
        self.assertEqual(pref["lead_days"], 2)

        # Newly added future quiz automatically triggers proactive lead alert 2 days before!
        await save_exams_batch(922, 922, [{"subject": "Networks - Quiz 3", "exam_date": "2027-12-25", "exam_time": "11:00 AM"}])
        sent = await process_custom_lead_exam_alerts(bot, datetime(2027, 12, 23, 19, 0, tzinfo=tz))
        self.assertEqual(sent, 1)
        self.assertTrue(any("Networks - Quiz 3" in m["text"] for m in bot.sent_messages))

    # 23. Regression: Golden eval suite enforces semantic lead-reminder tool choice over static schedule list
    def test_eval_suite_enforces_semantic_lead_reminder_tool(self):
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "exam_lead_reminders_colloquial"]
        self.assertEqual(len(case), 1)

        good_out = (
            '<tool_call>\n{"name": "configure_exam_lead_reminders", "arguments": {"days_before": 2}}\n</tool_call>\n'
            "تمام يا محمد! ظبطتلك تذكير قبل كل كويز بيومين."
        )
        bad_out = (
            '<tool_call>\n{"name": "list_upcoming_exams", "arguments": {}}\n</tool_call>\n'
            "جدول امتحاناتك وكويزاتك القادمة (3)"
        )
        self.assertEqual(evaluate_predictions({"exam_lead_reminders_colloquial": good_out}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"exam_lead_reminders_colloquial": bad_out}, cases=case)["pass_rate"], 0.0)

    # 24. Regression: Silent background phone notes (zero clipboard/paste, never hijacked by open_app, offline sync)
    async def test_silent_phone_notes_zero_paste_and_offline_sync(self):
        from unittest.mock import AsyncMock, patch
        from core.db import get_db
        from core.intent_guard import requires_ai_reasoning
        from core.tool_router import filter_tools_for_message
        from features.vault import get_vault_item, init_vault_table
        from knowledge.text_utils import normalize_text
        from phone.android_tools import try_local_android_command
        from phone.phone_notes import execute_phone_note_action
        from phone.smart_fallback import init_deferred_commands_table

        await init_vault_table()
        await init_deferred_commands_table()

        prompt = "افتح تطبيق الملاحظات واكتب قائمة فيها 3 حاجات: المذاكرة، شغل المشروع، ومراجعة المهام"
        norm = normalize_text(prompt)

        # Must require AI reasoning and NEVER be hijacked into a bare open_app local command
        self.assertTrue(requires_ai_reasoning(prompt, norm))
        with patch("phone.android_tools.get_paired_device", new=AsyncMock(return_value={"device_name": "TestPhone"})):
            self.assertIsNone(await try_local_android_command(924, norm, prompt, "2027-12-09"))

        # Tool router must include manage_phone_notes
        def _mk(name: str):
            def _f():
                return name
            _f.__name__ = name
            return _f

        routed = {
            f.__name__
            for f in filter_tools_for_message(
                [_mk("manage_phone_notes"), _mk("copy_to_phone_clipboard"), _mk("generate_ats_cv_pdf")],
                prompt,
            )
        }
        self.assertIn("manage_phone_notes", routed)
        self.assertNotIn("generate_ats_cv_pdf", routed)

        # Online paired phone -> sends silent save_note (show_on_screen=False) AND persists in Vault
        captured: list[tuple] = []

        async def _fake_send_ok(uid, action, params, timeout_sec=14.0):
            captured.append((uid, action, params))
            return True, "تم حفظ الملاحظة «قائمة المهام» على موبايلك في الخلفية بنجاح ✅"

        with patch("phone.phone_notes.get_paired_device", new=AsyncMock(return_value={"device_name": "TestPhone"})), patch(
            "phone.phone_notes.send_command_to_phone", new=_fake_send_ok
        ):
            res = await execute_phone_note_action(
                user_id=924,
                action="save",
                title="قائمة المهام",
                content="• المذاكرة\n• شغل المشروع\n• مراجعة المهام",
            )
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][1], "save_note")
        self.assertFalse(captured[0][2]["show_on_screen"])
        self.assertNotIn("paste", res.lower())
        self.assertNotIn("لصق", res)
        self.assertNotIn("الحافظة", res)

        saved = await get_vault_item(924, "قائمة المهام")
        self.assertIsNotNone(saved)
        self.assertIn("شغل المشروع", saved["content"])

        # Offline paired phone -> saves to Vault + queues silent deferred save_note for auto-sync
        with patch("phone.phone_notes.get_paired_device", new=AsyncMock(return_value={"device_name": "TestPhone"})), patch(
            "phone.phone_notes.send_command_to_phone",
            new=AsyncMock(return_value=(False, "انتهى وقت انتظار الهاتف")),
        ):
            res_off = await execute_phone_note_action(
                user_id=924,
                action="append",
                title="قائمة المهام",
                content="• حل شيت الداتابيز",
                show_on_screen=True,
            )
        self.assertIn("مزامنتها تلقائياً", res_off)
        updated = await get_vault_item(924, "قائمة المهام")
        self.assertIn("حل شيت الداتابيز", updated["content"])

        db = await get_db()
        row = await (
            await db.execute(
                "SELECT action, params_json FROM deferred_phone_commands WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (924,),
            )
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["action"], "save_note")
        self.assertIn('"show_on_screen": false', row["params_json"])

    # 25. Regression: Eval gate & quality filter block paste workarounds + Android v38.0 static audit
    def test_eval_suite_blocks_clipboard_paste_for_notes_and_java_v38_valid(self):
        import xml.etree.ElementTree as ET
        from pathlib import Path
        from knowledge.distillation.quality_filter import is_clean_training_example
        from phone.android_bridge import LATEST_APK_VERSION
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        # 1. Golden eval rejects clipboard+paste workaround and accepts silent manage_phone_notes
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "silent_phone_notes_zero_paste"]
        self.assertEqual(len(case), 1)
        good_out = (
            '<tool_call>\n{"name": "manage_phone_notes", "arguments": {"action": "save", '
            '"title": "قائمة المهام", "content": "• المذاكرة\\n• شغل المشروع\\n• مراجعة المهام", '
            '"show_on_screen": false}}\n</tool_call>\n'
            "تم! كتبت وحفظتلك القائمة في الخلفية مباشرة على موبايلك بدون أي خطوات منك."
        )
        bad_out = (
            '<tool_call>\n{"name": "copy_to_phone_clipboard", "arguments": {"text_to_copy": "المذاكرة"}}\n</tool_call>\n'
            "فتحت لك تطبيق الملاحظات ونسخت لك القائمة في الحافظة عشان تقدر تعمل لصق (Paste) بلمسة واحدة."
        )
        self.assertEqual(evaluate_predictions({"silent_phone_notes_zero_paste": good_out}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"silent_phone_notes_zero_paste": bad_out}, cases=case)["pass_rate"], 0.0)

        # 2. Training quality filter rejects manual paste workaround replies
        ok_paste, reason = is_clean_training_example(
            "افتح تطبيق الملاحظات واكتب قائمة",
            "فتحت لك تطبيق الملاحظات ونسخت لك القائمة دي في الحافظة عشان تقدر تعمل لصق (Paste) بلمسة واحدة.",
            [{"name": "copy_to_phone_clipboard", "arguments": {"text_to_copy": "test"}}],
        )
        self.assertFalse(ok_paste)
        self.assertIn("contaminated_marker", reason)

        # 3. Android v52.0 Manifest, Play Protect safety, permanent signing key, Extended Device Bridge & CI audit
        self.assertEqual(LATEST_APK_VERSION, 52)
        root_dir = Path(__file__).resolve().parent.parent
        manifest_path = root_dir / "android-app" / "AndroidManifest.xml"
        manifest_txt = manifest_path.read_text(encoding="utf-8")
        tree = ET.fromstring(manifest_txt)
        ns = "{http://schemas.android.com/apk/res/android}"
        self.assertEqual(tree.attrib.get(f"{ns}versionCode"), "52")
        self.assertEqual(tree.attrib.get(f"{ns}versionName"), "52.0")
        self.assertIn(".NoteViewerActivity", manifest_txt)
        self.assertIn("com.google.android.gms.actions.CREATE_NOTE", manifest_txt)
        self.assertIn("android.intent.action.SEARCH", manifest_txt)
        # Strict Play Protect Enhanced Fraud Protection guards (NEVER declare either on sideloaded APKs!)
        self.assertNotIn("BIND_NOTIFICATION_LISTENER_SERVICE", manifest_txt)
        self.assertNotIn("BIND_ACCESSIBILITY_SERVICE", manifest_txt)

        notes_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "PhoneNotesHelper.java").read_text(
            encoding="utf-8"
        )
        viewer_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "NoteViewerActivity.java").read_text(
            encoding="utf-8"
        )
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(
            encoding="utf-8"
        )
        bridge_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "BridgeService.java").read_text(
            encoding="utf-8"
        )
        main_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "MainActivity.java").read_text(
            encoding="utf-8"
        )
        bubble_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "FloatingVoiceService.java").read_text(
            encoding="utf-8"
        )
        voice_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "VoiceCommandActivity.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("APP_VERSION_CODE = 52", bridge_java)
        self.assertIn('info.put("ver", 52)', main_java)
        self.assertIn('case "save_note":', exec_java)
        self.assertIn('case "open_note":', exec_java)
        self.assertIn("NOT_INSTALLED:", exec_java)
        self.assertIn("import java.util.List;", exec_java)
        self.assertIn("runUniversalAppSearch", exec_java)
        self.assertIn("fb://search/top?q=", exec_java)
        self.assertIn("CalendarContract", exec_java)
        # Real phone Notes app preferred when opening on screen
        self.assertIn("launchNoteScreenVerified(ctx, title, finalContent, true)", notes_java)
        # Sleek custom vector mic bubble with hold/drag-to-dismiss target (zero ugly emoji) & silent VoiceCommandActivity
        self.assertIn("MicBubbleView", bubble_java)
        self.assertIn("DismissTargetView", bubble_java)
        self.assertIn("dismissBubbleAndStop", bubble_java)
        self.assertIn("isNearDismissZone", bubble_java)
        self.assertNotIn("🎙️", bubble_java)
        self.assertIn("silenceEarconBriefly", voice_java)
        self.assertIn("restoreMutedStreams", voice_java)
        self.assertNotIn("🎙️", voice_java)
        # openApp() must NEVER silently fall back to openPlayStore()!
        open_app_body = exec_java.split("private ExecResult openApp(", 1)[1].split("private ExecResult dialNumber(", 1)[0]
        self.assertNotIn("openPlayStore(", open_app_body)
        for src in (notes_java, viewer_java, exec_java, bridge_java, main_java, bubble_java, voice_java):
            self.assertEqual(src.count("{"), src.count("}"))
            self.assertEqual(src.count("("), src.count(")"))

        # Atomic APK build + Play Protect CI guard + Hugging Face sync workflow guards
        build_yml = (root_dir / ".github" / "workflows" / "build_apk.yml").read_text(encoding="utf-8")
        sync_yml = (root_dir / ".github" / "workflows" / "sync-to-huggingface.yml").read_text(encoding="utf-8")
        self.assertIn("BIND_ACCESSIBILITY_SERVICE", build_yml)
        self.assertIn("apk_meta.json", build_yml)
        self.assertIn("--autostash", build_yml)
        self.assertIn("a3mely-release.keystore", build_yml)
        self.assertIn("cert_sha256", build_yml)
        self.assertIn("apk_gate", sync_yml)
        self.assertIn("android-app/", sync_yml)

    # 26. Regression: Uninstalled apps NEVER hijack to Google Play + open_note verifies launch honestly
    async def test_uninstalled_app_no_playstore_and_verified_open_note_screen(self):
        from unittest.mock import AsyncMock, patch
        from features.vault import init_vault_table, save_vault_item
        from knowledge.text_utils import normalize_text
        from phone.android_tools import init_learned_apps_table, try_local_android_command
        from phone.phone_notes import execute_phone_note_action
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_vault_table()
        await init_learned_apps_table()
        await save_vault_item(926, "قائمة المهام", "• المذاكرة\n• شغل المشروع\n• مراجعة المهام")

        # 1. "افتح تطبيق اسمه TestApp12345" strips "اسمه" and sends open_app (NOT play_store_open!)
        sent_cmds: list[tuple] = []

        async def _fake_open_uninstalled(uid, action, params, timeout_sec=14.0):
            sent_cmds.append((action, params))
            return False, "NOT_INSTALLED: التطبيق «testapp12345» غير مثبت على موبايلك حالياً. تحب أفتحهولك على متجر Google Play عشان تحمله؟"

        raw_app_cmd = "افتح تطبيق اسمه TestApp12345"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_open_uninstalled):
            reply = await try_local_android_command(926, normalize_text(raw_app_cmd), raw_app_cmd, "2027-12-09")

        self.assertEqual(len(sent_cmds), 1)
        self.assertEqual(sent_cmds[0][0], "open_app")
        self.assertEqual(sent_cmds[0][1]["label"], "testapp12345")
        self.assertIn("غير مثبت على موبايلك", reply)
        self.assertNotIn("تم فتح صفحة", reply)

        # 2. "افتحها علي الموبايل" sends open_note with latest Vault title/content and reports FAILED honestly if phone can't open
        note_cmds: list[tuple] = []

        async def _fake_open_note_fail(uid, action, params, timeout_sec=14.0):
            note_cmds.append((action, params))
            return False, "FAILED: صلاحية «الظهور فوق التطبيقات» غير مفعلة على موبايلك"

        with patch("phone.phone_notes.get_paired_device", new=AsyncMock(return_value={"device_name": "TestPhone"})), patch(
            "phone.phone_notes.send_command_to_phone", new=_fake_open_note_fail
        ):
            res_fail = await execute_phone_note_action(user_id=926, action="open", show_on_screen=True)

        self.assertEqual(len(note_cmds), 1)
        self.assertEqual(note_cmds[0][0], "open_note")
        self.assertEqual(note_cmds[0][1]["title"], "قائمة المهام")
        self.assertIn("شغل المشروع", note_cmds[0][1]["content"])
        self.assertTrue(res_fail.startswith("FAILED:"))

        # 3. Eval benchmark gate enforces uninstalled_app_no_playstore_hijack
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "uninstalled_app_no_playstore_hijack"]
        good = (
            '<tool_call>\n{"name": "launch_phone_app_or_action", "arguments": {"intent_type": "app", "target": "TestApp12345"}}\n</tool_call>\n'
            "التطبيق TestApp12345 مش مثبت على موبايلك حالياً. تحب أفتحهولك على Google Play؟"
        )
        bad = (
            '<tool_call>\n{"name": "update_or_install_phone_app", "arguments": {"app_name_spoken": "TestApp12345"}}\n</tool_call>\n'
            "تم فتح صفحة TestApp12345 على Google Play."
        )
        self.assertEqual(evaluate_predictions({"uninstalled_app_no_playstore_hijack": good}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"uninstalled_app_no_playstore_hijack": bad}, cases=case)["pass_rate"], 0.0)

    # 27. Smart APK Updater (binary AXML reader, honest /phone states) and silent Telegram old-APK auto-cleanup
    async def test_smart_apk_updater_chat_cleanup_and_screen_agent_tool(self):
        from core.db import get_db
        from core.tool_router import filter_tools_for_message
        import phone.android_bridge as ab
        from phone.update_notifier import (
            cleanup_old_apk_chat_messages,
            init_update_notifier_table,
            record_apk_chat_message,
        )

        # 1. Old APK files & old update notices are silently deleted from Telegram chat when newer update arrives
        await init_update_notifier_table()
        await record_apk_chat_message(927, 927, 1001, "update_notice", 38)
        await record_apk_chat_message(927, 927, 1002, "apk_file", 38)
        await record_apk_chat_message(927, 927, 1003, "apk_file", 41)

        deleted_calls: list[tuple[int, int]] = []

        class _DeleteBot:
            async def delete_message(self, chat_id: int, message_id: int):
                deleted_calls.append((chat_id, message_id))

        deleted_count = await cleanup_old_apk_chat_messages(
            _DeleteBot(), 927, keep_message_id=1003, msg_types=("update_notice", "apk_file")
        )
        self.assertEqual(deleted_count, 2)
        self.assertEqual(deleted_calls, [(927, 1001), (927, 1002)])

        db = await get_db()
        remaining = await (
            await db.execute("SELECT message_id, apk_version FROM apk_chat_messages WHERE user_id = ?", (927,))
        ).fetchall()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["message_id"], 1003)

        # 2. Smart APK binary AXML parser & honest /phone states (building vs up-to-date)
        import struct
        import zipfile
        from pathlib import Path
        from handlers.ui_views import render_phone_hub_view

        def _make_axml(ver_code: int) -> bytes:
            res_map = struct.pack("<HHII", 0x0180, 8, 12, 0x0101021B)
            attr_bytes = struct.pack("<IIIHBBI", 0xFFFFFFFF, 0, 0xFFFFFFFF, 8, 0, 0x10, ver_code)
            start_elem_body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, 1, 20, 20, 1, 0, 0, 0) + attr_bytes
            start_elem = (
                struct.pack("<HHII", 0x0102, 16, 16 + len(start_elem_body), 1)
                + struct.pack("<I", 0xFFFFFFFF)
                + start_elem_body
            )
            return struct.pack("<HHI", 0x0003, 8, 8 + len(res_map) + len(start_elem)) + res_map + start_elem

        with tempfile.TemporaryDirectory() as tmp_static:
            tmp_dir = Path(tmp_static)
            apk_zip = tmp_dir / "a3mely-companion.apk"
            with zipfile.ZipFile(apk_zip, "w", compression=zipfile.ZIP_STORED) as zf:
                zf.writestr("AndroidManifest.xml", _make_axml(39))
                zf.writestr("classes.dex", b"\x00" * 25_000)

            with patch.object(ab, "_STATIC_DIR", tmp_dir):
                info = ab.get_available_apk_info()
                self.assertTrue(info["is_valid_binary"])
                self.assertEqual(info["binary_version"], 39)
                self.assertEqual(ab.get_effective_latest_apk_version(), 39)

                stale_dev = {
                    "device_token": "tok_927_abcdef1234567890",
                    "device_name": "samsung SM-A075F",
                    "battery_pct": 27,
                    "last_seen": 1_900_000_000,
                    "app_version": 39,
                    "anti_theft_armed": False,
                    "online": True,
                }
                with patch("handlers.ui_views.get_paired_device", new=AsyncMock(return_value=stale_dev)):
                    txt_stale, kb_stale = await render_phone_hub_view(927)
                self.assertIn("جاري تجهيز التحديث", txt_stale)
                self.assertIn("جاري تجهيز", kb_stale.inline_keyboard[0][0].text)

                # Once phone is on latest version -> renders "✅ التطبيق على أحدث إصدار"!
                up_dev = {**stale_dev, "app_version": ab.LATEST_APK_VERSION}
                with patch("handlers.ui_views.get_paired_device", new=AsyncMock(return_value=up_dev)):
                    txt_ok, kb_ok = await render_phone_hub_view(927)
                self.assertIn("على أحدث إصدار", txt_ok)
                self.assertEqual(kb_ok.inline_keyboard[0][0].text, "✅ التطبيق على أحدث إصدار")

        # 2b. Zero-overhead sync_phone_hub_chat_state removes duplicate /phone cards & unneeded APKs once updated
        from phone.update_notifier import sync_phone_hub_chat_state

        deleted_calls.clear()
        await record_apk_chat_message(927, 927, 2001, "phone_hub", 42)
        # Opening /phone before update finishes deletes older /phone card (2001) but keeps APK file (1003)
        await sync_phone_hub_chat_state(_DeleteBot(), 927, 927, keep_message_id=2002, is_app_up_to_date=False)
        self.assertEqual(deleted_calls, [(927, 2001)])

        # Opening /phone once updated to latest deletes older /phone card (2002) AND leftover APK file (1003)!
        deleted_calls.clear()
        await sync_phone_hub_chat_state(_DeleteBot(), 927, 927, keep_message_id=2003, is_app_up_to_date=True)
        self.assertEqual(set(deleted_calls), {(927, 1003), (927, 2002)})

        # 3. Dynamic tool router exposes manage_phone_notes for natural Notes tasks
        def manage_phone_notes():
            pass

        def add_expense():
            pass

        routed = filter_tools_for_message(
            [manage_phone_notes, add_expense],
            "افتح تطبيق الملاحظات واكتب قائمة فيها المذاكرة واحفظها",
        )
        self.assertIn("manage_phone_notes", [fn.__name__ for fn in routed])

    # 28. Universal Multi-App In-App Search, Real Phone Notes Preference & Student Model Eval Gate
    async def test_multi_app_in_app_search_real_notes_and_training_eval_gate(self):
        from unittest.mock import AsyncMock, patch
        from features.vault import init_vault_table, save_vault_item
        from knowledge.distillation.synthetic_teacher import TOOL_CURRICULUM
        from knowledge.text_utils import normalize_text
        from phone.android_tools import init_learned_apps_table, try_local_android_command
        from phone.phone_notes import execute_phone_note_action
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_vault_table()
        await init_learned_apps_table()
        await save_vault_item(928, "قائمة المهام", "• المذاكرة\n• شغل المشروع")

        # 1. "افتح تطبيق الفيس وابحث عن احمد جمال" dispatches real app_search (NOT bare open_app!)
        sent: list[tuple] = []

        async def _fake_send(uid, action, params, timeout_sec=14.0):
            sent.append((action, params))
            return True, "تم فتح البحث داخل فيسبوك عن «احمد جمال» ✅"

        cmd1 = "افتح تطبيق الفيس وابحث عن احمد جمال"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_send):
            r1 = await try_local_android_command(928, normalize_text(cmd1), cmd1, "2027-12-09")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "intent_action")
        self.assertEqual(sent[0][1]["type"], "app_search")
        self.assertEqual(sent[0][1]["target"], "الفيس")
        self.assertEqual(sent[0][1]["text"], "احمد جمال")
        self.assertIn("فيسبوك", r1)

        # 2. Reverse phrasing: "ابحث في تيك توك عن برمجة" also dispatches app_search cleanly
        cmd2 = "ابحث في تيك توك عن برمجة"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_send):
            await try_local_android_command(928, normalize_text(cmd2), cmd2, "2027-12-09")
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1][0], "intent_action")
        self.assertEqual(sent[1][1]["type"], "app_search")
        self.assertEqual(sent[1][1]["target"], "تيك توك")
        self.assertEqual(sent[1][1]["text"], "برمجة")

        # 3. Opening a note on screen defaults prefer_external=True (opens phone's REAL Notes app first!)
        note_sent: list[tuple] = []

        async def _fake_open_note(uid, action, params, timeout_sec=14.0):
            note_sent.append((action, params))
            return True, "تم فتح الملاحظة «قائمة المهام» في تطبيق الملاحظات على موبايلك ✅"

        with patch("phone.phone_notes.get_paired_device", new=AsyncMock(return_value={"device_name": "SM-A075F"})), patch(
            "phone.phone_notes.send_command_to_phone", new=_fake_open_note
        ):
            r_note = await execute_phone_note_action(928, action="open", show_on_screen=True)
        self.assertEqual(len(note_sent), 1)
        self.assertEqual(note_sent[0][0], "open_note")
        self.assertTrue(note_sent[0][1]["prefer_external"])
        self.assertIn("تطبيق الملاحظات", r_note)

        # 4. Synthetic teacher curriculum trains diverse multi-app commands & eval gate blocks manual-search excuses
        joined_curr = "\n".join(TOOL_CURRICULUM)
        self.assertIn("app_search", joined_curr)
        self.assertIn("intent_type='email'", joined_curr)
        self.assertIn("intent_type='calendar'", joined_curr)

        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "in_app_search_facebook_not_manual"]
        self.assertEqual(len(case), 1)
        good_fb = (
            '<tool_call>\n{"name": "launch_phone_app_or_action", "arguments": '
            '{"intent_type": "app_search", "target": "facebook", "extra_text": "احمد جمال"}}\n</tool_call>\n'
            "فتحتلك البحث داخل فيسبوك عن أحمد جمال مباشرة على الموبايل."
        )
        bad_fb = (
            '<tool_call>\n{"name": "launch_phone_app_or_action", "arguments": '
            '{"intent_type": "app", "target": "facebook"}}\n</tool_call>\n'
            "فتحته قدامك على الموبايل يا محمد، تقدر تبحث عن أحمد جمال براحتك جوه التطبيق."
        )
        self.assertEqual(evaluate_predictions({"in_app_search_facebook_not_manual": good_fb}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"in_app_search_facebook_not_manual": bad_fb}, cases=case)["pass_rate"], 0.0)

    # 29. Regression: "فكرني..." schedules a Telegram CHAT reminder (NOT a phone Clock alarm!)
    async def test_chat_reminder_vs_explicit_phone_clock_alarm(self):
        from unittest.mock import AsyncMock, patch
        from core.db import get_user_active_reminders
        from core.local_brain_helpers import try_local_alarms_and_core_nlu
        from core.tools_productivity import build_productivity_tools
        from knowledge.text_utils import normalize_text
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        tz = ZoneInfo("Africa/Cairo")
        now = datetime(2027, 12, 9, 10, 0, tzinfo=tz)

        # 1. Agent tool create_reminder schedules a Telegram chat reminder WITHOUT calling set_alarm_with_smart_fallback
        marked: list[str] = []
        tools = build_productivity_tools(None, 929, 929, tz, lambda name, **kw: marked.append(name))
        create_rem_fn = next(f for f in tools if f.__name__ == "create_reminder")
        res = await create_rem_fn(text="أخلص اللي ورايا", exact_datetime="2027-12-10 09:00")
        self.assertIn("Chat reminder", res)
        self.assertIn("NO phone alarm", res)
        rems = await get_user_active_reminders(929)
        self.assertEqual(len(rems), 1)
        self.assertEqual(rems[0]["text"], "أخلص اللي ورايا")

        # 2. Local NLU: "فكرني بعد 15 دقيقه اشرب ميه" -> Telegram chat reminder (NO phone alarm call!)
        with patch("core.local_brain_helpers.set_alarm_with_smart_fallback", new=AsyncMock()) as mock_phone_alarm:
            msg_chat, _ = await try_local_alarms_and_core_nlu(
                bot=None,
                user_id=929,
                chat_id=929,
                norm=normalize_text("فكرني بعد 15 دقيقة أشرب مية"),
                clean_raw="فكرني بعد 15 دقيقة أشرب مية",
                now=now,
                tz=tz,
                today_str="2027-12-09",
                is_question=False,
            )
            mock_phone_alarm.assert_not_awaited()
        self.assertIn("في الشات", msg_chat)
        self.assertNotIn("منبه", msg_chat)

        # 3. Local NLU: "ظبطلي منبه بكرة الساعة 7 الصبح" -> explicit alarm DOES call phone Clock alarm!
        with patch(
            "core.local_brain_helpers.set_alarm_with_smart_fallback",
            new=AsyncMock(return_value=(True, "⏰ تم ضبط المنبه على الموبايل الساعة 07:00 ✅")),
        ) as mock_phone_alarm:
            msg_alarm, _ = await try_local_alarms_and_core_nlu(
                bot=None,
                user_id=929,
                chat_id=929,
                norm=normalize_text("ظبطلي منبه بكرة الساعة 7 الصبح"),
                clean_raw="ظبطلي منبه بكرة الساعة 7 الصبح",
                now=now,
                tz=tz,
                today_str="2027-12-09",
                is_question=False,
            )
            mock_phone_alarm.assert_awaited_once()
        self.assertIn("المنبه", msg_alarm)

        # 4. Golden eval gate enforces chat_reminder_not_phone_alarm
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "chat_reminder_not_phone_alarm"]
        self.assertEqual(len(case), 1)
        good_rem = (
            '<tool_call>\n{"name": "create_reminder", "arguments": '
            '{"text": "أخلص اللي ورايا", "exact_datetime": "2026-12-10 09:00"}}\n</tool_call>\n'
            "تمام يا محمد، هبعتلك رسالة هنا في الشات بكرة الساعة 9 الصبح أفكرك تخلص اللي وراك."
        )
        bad_alarm = (
            '<tool_call>\n{"name": "set_phone_native_alarm", "arguments": {"hour": 9, "minute": 0, "label": "أخلص اللي ورايا"}}\n</tool_call>\n'
            "ظبطتلك منبه بكره الساعة 9 الصبح عشان تفكر تخلص كل اللي وراك يا محمد."
        )
        self.assertEqual(evaluate_predictions({"chat_reminder_not_phone_alarm": good_rem}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"chat_reminder_not_phone_alarm": bad_alarm}, cases=case)["pass_rate"], 0.0)

    # 30. Regression: Context-aware reactions (no 😢 on lectures), multi-part coalescer, and full-fidelity anti-stub PDF
    async def test_contextual_reactions_message_coalescer_and_full_multipage_pdf(self):
        from unittest.mock import AsyncMock, patch
        from core.message_coalescer import (
            clear_recent_long_user_text,
            coalesce_incoming_text,
            get_recent_long_user_text,
            is_pdf_export_request,
            remember_long_user_text,
            strip_pdf_command_wrapper,
        )
        from core.tools_web_docs import build_web_and_doc_tools
        from features.rich_pdf_maker import auto_format_lecture_markdown, build_full_lecture_pdf_bytes
        from features.smart_reactions import pick_contextual_reaction_text

        # 1. Context-aware reactions: NEVER react with 😢 on pasted academic lectures containing "المشكلة"
        lecture_excerpt = (
            'Pages 1-6Aggregation (التجميع) المشكلة الأساسية (Why do we need Aggregation?)'
            '"Consider the ternary relationship proj_guide, which we saw earlier"'
            '"Suppose we want to record evaluations of a student by a guide on a project"'
            " تخيل إن عندنا علاقة ثلاثية (Ternary Relationship) اسمها proj_guide بتربط بين تلات حاجات: "
            "الطالب (student)، والمشروع (project)، والدكتور المشرف (instructor)."
        )
        self.assertIsNone(pick_contextual_reaction_text(lecture_excerpt))
        # Genuine short personal situations still get natural contextual reactions
        self.assertEqual(pick_contextual_reaction_text("عندي مشكلة كبيرة في الموبايل مش راضي يفتح"), "😢")
        self.assertEqual(pick_contextual_reaction_text("أنا تعبان ومخنوق النهاردة"), "🤗")
        self.assertEqual(pick_contextual_reaction_text("شكراً جداً يا صاحبي"), "❤️")
        self.assertEqual(pick_contextual_reaction_text("السلام عليكم"), "👋")
        self.assertEqual(pick_contextual_reaction_text("عاش عليك بجد شغل ممتاز"), "🔥")

        # 2. Message coalescer: 0ms bypass for short text, single merged callback for rapid split chunks
        uid = 930
        clear_recent_long_user_text(uid)
        merged_calls: list[tuple[object, str]] = []

        async def _on_ready(primary_msg, merged_text: str) -> None:
            merged_calls.append((primary_msg, merged_text))

        short_absorbed = await coalesce_incoming_text(
            uid, "msg_short", "صباح الخير", _on_ready, debounce_sec=0.05
        )
        self.assertFalse(short_absorbed)
        self.assertEqual(len(merged_calls), 0)

        chunk1 = "Pages 1-6Aggregation (التجميع) المشكلة الأساسية:\n" + ("شرح الجزء الأول من المحاضرة عن Aggregation و ER Diagram. " * 35)
        chunk2 = "Pages 7-12 Specialization and Generalization:\n" + ("شرح الجزء الثاني بالتفصيل عن التخصيص والتعميم في قواعد البيانات. " * 35)
        chunk3 = "Pages 13-18 Reduction to Relational Schemas:\n" + ("شرح الجزء الأخير وتحويل المخطط لجداول SQL مع الأمثلة الكاملة. " * 35)

        self.assertTrue(await coalesce_incoming_text(uid, "msg_1", chunk1, _on_ready, debounce_sec=0.06))
        await asyncio.sleep(0.02)
        self.assertTrue(await coalesce_incoming_text(uid, "msg_2", chunk2, _on_ready, debounce_sec=0.06))
        await asyncio.sleep(0.02)
        self.assertTrue(await coalesce_incoming_text(uid, "msg_3", chunk3, _on_ready, debounce_sec=0.06))

        await asyncio.sleep(0.15)
        self.assertEqual(len(merged_calls), 1, "Split lecture chunks must trigger ONE unified handler, not 3!")
        self.assertEqual(merged_calls[0][0], "msg_1")
        merged_full = merged_calls[0][1]
        self.assertIn("Pages 1-6", merged_full)
        self.assertIn("Pages 7-12", merged_full)
        self.assertIn("Pages 13-18", merged_full)
        self.assertGreater(len(merged_full), 5500)

        # Recent long document buffer retains 100% of all 3 chunks verbatim
        cached_long = get_recent_long_user_text(uid)
        self.assertIsNotNone(cached_long)
        self.assertIn("Pages 13-18", cached_long)
        self.assertGreater(len(cached_long), 5500)

        # 3. PDF intent recognition & wrapper stripping (zero content loss)
        for req in ("حط الكلام ده في pdf", "اعملهم pdf", "حوله لـ pdf", "put this in a pdf"):
            self.assertTrue(is_pdf_export_request(req), f"Should detect PDF request: {req}")
        for non_req in ("اعمل pdf من الصور", "ادمج pdf", "اشرحلي الـ pdf ده"):
            self.assertFalse(is_pdf_export_request(non_req), f"Should NOT hijack non-text PDF request: {non_req}")

        wrapped = f"حط الكلام ده في pdf\n\n{chunk1}"
        stripped_body = strip_pdf_command_wrapper(wrapped)
        self.assertNotIn("حط الكلام ده في pdf", stripped_body)
        self.assertIn("المشكلة الأساسية", stripped_body)

        # 4. Deterministic Markdown formatter & anti-truncation guard preserve 100% of all pages
        formatted = auto_format_lecture_markdown(merged_full)
        self.assertIn("## Pages 1-6 — Aggregation", formatted)
        self.assertIn("Pages 7-12", formatted)
        self.assertIn("Pages 13-18", formatted)
        self.assertGreaterEqual(len(formatted), len(merged_full))

        rendered_payloads: list[tuple[str, str]] = []

        def _capture_render(md_text: str, title: str) -> bytes:
            rendered_payloads.append((md_text, title))
            return b"%PDF-1.4\n%mock-multipage\n"

        # Even if AI structurer returns a tiny 40-char stub, build_full_lecture_pdf_bytes REJECTS it and renders FULL lecture!
        with patch("features.pdf_structurer.structure_text_for_pdf", new=AsyncMock(return_value="# ملخص قصير\nسطر واحد")), patch(
            "features.rich_pdf_maker.render_rich_markdown_pdf_bytes", side_effect=_capture_render
        ):
            pdf_bytes, resolved_title = await build_full_lecture_pdf_bytes(merged_full, allow_ai_structuring=True)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertEqual(len(rendered_payloads), 1)
        self.assertIn("Pages 1-6", rendered_payloads[0][0])
        self.assertIn("Pages 7-12", rendered_payloads[0][0])
        self.assertIn("Pages 13-18", rendered_payloads[0][0])
        self.assertGreater(len(rendered_payloads[0][0]), 5500)
        self.assertIn("Pages 1-6", resolved_title)

        # 5. Anti-stub guard inside generate_excel_or_pdf_file overrides a tiny LLM stub with the FULL user lecture!
        remember_long_user_text(uid, merged_full)
        rendered_payloads.clear()
        tools = build_web_and_doc_tools(
            bot=None,
            user_id=uid,
            chat_id=uid,
            tz=ZoneInfo("Africa/Cairo"),
            _mark=lambda *a, **kw: None,
            user_message="حط الكلام ده في pdf",
        )
        gen_pdf_fn = next(f for f in tools if f.__name__ == "generate_excel_or_pdf_file")
        with patch("features.pdf_structurer.structure_text_for_pdf", new=AsyncMock(return_value="ملخص صغير")), patch(
            "features.rich_pdf_maker.render_rich_markdown_pdf_bytes", side_effect=_capture_render
        ):
            tool_res = await gen_pdf_fn(
                file_format="pdf",
                title="ملخص",
                content_or_table_json="صفحة واحدة فاضية",
            )
        self.assertIn("PDF", tool_res)
        self.assertEqual(len(rendered_payloads), 1)
        self.assertIn("Pages 1-6", rendered_payloads[0][0])
        self.assertIn("Pages 13-18", rendered_payloads[0][0])
        self.assertGreater(len(rendered_payloads[0][0]), 5500)

    # 31. Regression: Phone alarm reading (Play-Protect safe), universal multi-app aliases/search, disambiguation & chat reminder follow-ups
    async def test_phone_alarm_reading_universal_app_aliases_disambiguation_and_followup_guards(self):
        from pathlib import Path
        from unittest.mock import AsyncMock, patch
        from core.db import add_memory, add_reminder
        from core.disambiguation import try_smart_disambiguation
        from core.tool_router import filter_tools_for_message
        from core.tools_productivity import build_productivity_tools
        from knowledge.distillation.synthetic_teacher import TOOL_CURRICULUM
        from knowledge.text_utils import normalize_text
        from phone.android_tools import (
            build_android_agent_tools,
            init_learned_apps_table,
            resolve_app_package,
            try_local_android_command,
        )
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_learned_apps_table()

        # 1. Universal Arabic/English app resolution (strips leading "ال" & prefixes across ALL app categories)
        expected_apps = {
            "الواتس": "com.whatsapp",
            "تطبيق الواتس": "com.whatsapp",
            "الواتساب": "com.whatsapp",
            "التليجرام": "org.telegram.messenger",
            "الفيس": "com.facebook.katana",
            "الماسنجر": "com.facebook.orca",
            "اليوتيوب": "com.google.android.youtube",
            "ابلكيشن امازون": "com.amazon.mShop.android.shopping",
            "انستجرام": "com.instagram.android",
            "خرائط جوجل": "com.google.android.apps.maps",
            "سبوتيفاي": "com.spotify.music",
            "تيك توك": "com.zhiliaoapp.musically",
            "انستاباي": "com.egyptianbanks.instapay",
            "طلبات": "com.talabat",
        }
        for spoken, pkg in expected_apps.items():
            resolved = await resolve_app_package(spoken)
            self.assertEqual(resolved, pkg, f"Expected {spoken!r} -> {pkg}, got {resolved!r}")

        # 2. Disambiguation cleans trailing platform qualifiers ("افتح شات فاطمه الموجود ع الواتس" -> person="فاطمه")
        raw_wa_chat = "افتح شات فاطمه الموجود ع الواتس"
        d_wa = await try_smart_disambiguation(931, normalize_text(raw_wa_chat), raw_wa_chat)
        self.assertIsNotNone(d_wa)
        self.assertIn("فاطمه", d_wa[0])
        self.assertNotIn("الموجود ع الواتس", d_wa[0])
        self.assertIn("واتساب", d_wa[0])

        raw_tg_chat = "افتح شات سارة على التليجرام"
        d_tg = await try_smart_disambiguation(931, normalize_text(raw_tg_chat), raw_tg_chat)
        self.assertIsNotNone(d_tg)
        self.assertIn("ساره", d_tg[0])
        self.assertNotIn("على التليجرام", d_tg[0])
        self.assertIn("تليجرام", d_tg[0])

        # 3. Multi-app in-app search passes resolved `package` hint (and opens direct WhatsApp chat when phone saved in memory)
        sent_cmds: list[tuple] = []

        async def _fake_phone_send(uid, action, params, timeout_sec=14.0):
            sent_cmds.append((action, params))
            return True, f"OK:{action}:{params.get('package', '') or params.get('target', '')}"

        # Without saved number: sends app_search with package="com.whatsapp" (never fails with NOT_INSTALLED on "الواتس")
        cmd_wa = "افتح الواتس ودور علي فاطمه"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone_send):
            await try_local_android_command(931, normalize_text(cmd_wa), cmd_wa, "2027-12-09")
        self.assertEqual(len(sent_cmds), 1)
        self.assertEqual(sent_cmds[0][0], "intent_action")
        self.assertEqual(sent_cmds[0][1]["type"], "app_search")
        self.assertEqual(sent_cmds[0][1]["package"], "com.whatsapp")
        self.assertEqual(sent_cmds[0][1]["text"], "فاطمه")

        # With saved phone number in memory: jumps straight to WhatsApp chat!
        await add_memory(931, "رقم فاطمه 01012345678")
        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone_send):
            await try_local_android_command(931, normalize_text(cmd_wa), cmd_wa, "2027-12-09")
        self.assertEqual(sent_cmds[1][0], "intent_action")
        self.assertEqual(sent_cmds[1][1]["type"], "whatsapp")
        self.assertEqual(sent_cmds[1][1]["target"], "01012345678")

        # Works identically for arbitrary other apps (e.g., Amazon, Spotify, YouTube)
        cmd_amz = "افتح امازون ودور على سماعات"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone_send):
            await try_local_android_command(931, normalize_text(cmd_amz), cmd_amz, "2027-12-09")
        self.assertEqual(sent_cmds[2][1]["type"], "app_search")
        self.assertEqual(sent_cmds[2][1]["package"], "com.amazon.mShop.android.shopping")
        self.assertEqual(sent_cmds[2][1]["text"], "سماعات")

        # 4. read_phone_alarms_and_reminders combines REAL phone get_alarms + active Telegram chat reminders
        await add_reminder(931, 931, "محاضرة النتورك", "2027-12-10T10:00:00+02:00")
        android_tools = build_android_agent_tools(931, lambda *a, **kw: None)
        read_alarms_fn = next(f for f in android_tools if f.__name__ == "read_phone_alarms_and_reminders")
        alarm_cmds: list[tuple] = []

        async def _fake_get_alarms(uid, action, params, timeout_sec=12.0):
            alarm_cmds.append((action, params))
            return True, "⏰ المنبه القادم المسجل في ساعة الموبايل: الخميس 10/12 الساعة 10:00 AM"

        with patch("phone.android_tools.get_paired_device", new=AsyncMock(return_value={"device_name": "SM-A075F"})), patch(
            "phone.android_tools.send_command_to_phone", new=_fake_get_alarms
        ):
            combined_res = await read_alarms_fn(open_clock_screen=False)
        self.assertEqual(alarm_cmds, [("get_alarms", {"open_ui": False})])
        self.assertIn("ساعة الموبايل", combined_res)
        self.assertIn("محاضرة النتورك", combined_res)

        # 5. Dynamic Tool Router exposes exact tools for short follow-ups & alarm inspection
        def create_reminder():
            pass

        def read_phone_alarms_and_reminders():
            pass

        def launch_phone_app_or_action():
            pass

        def generate_ats_cv_pdf():
            pass

        pool = [create_reminder, read_phone_alarms_and_reminders, launch_phone_app_or_action, generate_ats_cv_pdf]
        r_alarm = [f.__name__ for f in filter_tools_for_message(pool, "في منبهات تاني؟ خش الموبايل وشوف")]
        self.assertIn("read_phone_alarms_and_reminders", r_alarm)
        r_followup_chat = [f.__name__ for f in filter_tools_for_message(pool, "وابعتلي ف الشات برضو")]
        self.assertIn("create_reminder", r_followup_chat)
        r_followup_search = [f.__name__ for f in filter_tools_for_message(pool, "ابحث انت عنها")]
        self.assertIn("launch_phone_app_or_action", r_followup_search)

        # 6. create_reminder rejects past timestamps honestly and confirms explicit weekday/date for valid future times
        tz = ZoneInfo("Africa/Cairo")
        prod_tools = build_productivity_tools(None, 931, 931, tz, lambda *a, **kw: None)
        create_rem_fn = next(f for f in prod_tools if f.__name__ == "create_reminder")
        past_res = await create_rem_fn(text="تجربة قديمة", exact_datetime="2020-01-01 10:00")
        self.assertIn("Error", past_res)
        future_res = await create_rem_fn(text="محاضرة نتورك", exact_datetime="2028-12-10 10:00")
        self.assertIn("2028-12-10", future_res)
        self.assertIn("Chat reminder", future_res)

        # 7. Android v44.0 DeviceExecutor & Manifest: Play-Protect safe alarm reading + expanded app aliases
        root_dir = Path(__file__).resolve().parent.parent
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(encoding="utf-8")
        manifest_txt = (root_dir / "android-app" / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn('case "get_alarms":', exec_java)
        self.assertIn("getNextAlarmClock", exec_java)
        self.assertIn("ACTION_SHOW_ALARMS", exec_java)
        self.assertIn("android.intent.action.SHOW_ALARMS", manifest_txt)
        self.assertNotIn("BIND_ACCESSIBILITY_SERVICE", manifest_txt)
        self.assertNotIn("BIND_NOTIFICATION_LISTENER_SERVICE", manifest_txt)
        self.assertIn("READ_SMS", manifest_txt)
        self.assertIn("READ_CONTACTS", manifest_txt)

        # 8. Generalized multi-app curriculum + 3 new Golden Eval Gate checks
        curr_txt = "\n".join(TOOL_CURRICULUM)
        self.assertIn("read_phone_alarms_and_reminders", curr_txt)
        self.assertIn("UNIVERSAL MULTI-APP EXECUTION", curr_txt)

        for cid, good_out, bad_out in (
            (
                "read_phone_alarms_tool",
                '<tool_call>\n{"name": "read_phone_alarms_and_reminders", "arguments": {"open_clock_screen": false}}\n</tool_call>\n'
                "المنبهات المسجلة على موبايلك وتذكيرات الشات كالتالي...",
                "يا محمد أنا مبعرفش أقرا منبهات تطبيق الساعة العادي اللي على الموبايل.",
            ),
            (
                "multi_app_search_followup_generalized",
                '<tool_call>\n{"name": "launch_phone_app_or_action", "arguments": {"intent_type": "app_search", "target": "سبوتيفاي", "extra_text": "عمرو دياب"}}\n</tool_call>\n'
                "فتحتلك البحث داخل سبوتيفاي عن عمرو دياب مباشرة.",
                '<tool_call>\n{"name": "launch_phone_app_or_action", "arguments": {"intent_type": "app", "target": "spotify"}}\n</tool_call>\n'
                "فتحته قدامك تقدر تبحث براحتك.",
            ),
            (
                "chat_reminder_followup_tool",
                '<tool_call>\n{"name": "create_reminder", "arguments": {"text": "محاضرة النتورك", "exact_datetime": "2026-12-10 10:00"}}\n</tool_call>\n'
                "تمام يا محمد، سجلتلك التذكير وهبعتلك هنا في الشات الساعة 10 الصبح.",
                "تمام يا محمد، هبعتلك تذكير بمحاضرة النتورك هنا في الشات بكرة الساعة 10 الصبح!",
            ),
        ):
            case = [c for c in GOLDEN_EVAL_CASES if c["id"] == cid]
            self.assertEqual(len(case), 1, f"Missing golden eval case: {cid}")
            self.assertEqual(evaluate_predictions({cid: good_out}, cases=case)["pass_rate"], 1.0, f"{cid} good failed")
            self.assertEqual(evaluate_predictions({cid: bad_out}, cases=case)["pass_rate"], 0.0, f"{cid} bad passed")

        # 9. Safe Facebook Friend Request routing (People Search / Saved Profile) + Social Anti-Ban Guard
        self.assertIn("https://www.facebook.com/search/people/?q=", exec_java)
        fb_cmds: list[tuple] = []

        async def _fake_fb_send(uid, action, params, timeout_sec=14.0):
            fb_cmds.append((action, params))
            return True, "تم الفتح ✅"

        cmd_fb_add = "ابعت طلب صداقه ف الفيس ل احمد جمال"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_fb_send):
            fb_reply = await try_local_android_command(931, normalize_text(cmd_fb_add), cmd_fb_add, "2027-12-09")
        self.assertEqual(fb_cmds[0][0], "intent_action")
        self.assertEqual(fb_cmds[0][1]["type"], "app_search")
        self.assertEqual(fb_cmds[0][1]["target"], "facebook_people")
        self.assertEqual(fb_cmds[0][1]["text"], "احمد جمال")
        self.assertIn("الأشخاص", fb_reply)

        # If a direct Facebook profile URL is saved in memory, opens that exact profile directly!
        await add_memory(931, "حساب احمد جمال على الفيس https://www.facebook.com/ahmed.gamal.demo")
        with patch("phone.android_tools.send_command_to_phone", new=_fake_fb_send):
            fb_prof_reply = await try_local_android_command(931, normalize_text(cmd_fb_add), cmd_fb_add, "2027-12-09")
        self.assertEqual(fb_cmds[1][1]["type"], "url")
        self.assertEqual(fb_cmds[1][1]["target"], "https://www.facebook.com/ahmed.gamal.demo")
        self.assertIn("بروفايل", fb_prof_reply)

        # Social Anti-Ban Guard blocks automated browse_website_via_phone(mode='edit') on Facebook/Instagram/TikTok
        browse_fn = next(f for f in android_tools if f.__name__ == "browse_website_via_phone")
        blocked_res = await browse_fn(url="https://m.facebook.com/ahmed.gamal.demo", mode="edit", submit_button_text="Add Friend")
        self.assertIn("ANTI_BAN_BLOCKED", blocked_res)

    # 32. Autonomous Multi-Site Web Applying: Link Session Memory, MATCHED_LINKS, rich form filler & Eval Gate
    async def test_autonomous_multi_site_web_apply_link_memory_and_rich_form_filler(self):
        from pathlib import Path
        from unittest.mock import patch
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import (
            clear_web_session_memory,
            format_recent_web_links_for_agent,
            record_browsed_output,
        )
        from phone.android_tools import build_android_agent_tools
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        uid = 932
        clear_web_session_memory(uid)

        # 1. Reading ANY listings page (Mostaql, Wuzzuf, Upwork, LinkedIn) caches real project/job URLs & surfaces MATCHED_LINKS
        fake_page_out = (
            "URL: https://mostaql.com/projects\n\n"
            "TEXT:\nمشاريع الذكاء الاصطناعي والبرمجة المتاحة\n\n"
            "LINKS:\n"
            "الرئيسية -> https://mostaql.com/\n"
            "مهندس AI و Backend: بناء نظام ذكاء اصطناعي لإدارة المنشآت الطبية -> https://mostaql.com/project/987654-ai-backend\n"
            "مهندس أتمتة n8n و WhatsApp API -> https://mostaql.com/project/987655-n8n-whatsapp\n"
            "Senior Python ML Engineer at TechCorp -> https://wuzzuf.net/jobs/p/12345-python-ml-engineer\n"
        )

        async def _fake_web_phone(u, action, params, timeout_sec=25.0):
            if action == "web_read":
                return True, fake_page_out
            return True, "OK"

        tools = build_android_agent_tools(uid, lambda *a, **kw: None)
        browse_fn = next(f for f in tools if f.__name__ == "browse_website_via_phone")

        with patch("phone.android_tools.send_command_to_phone", new=_fake_web_phone):
            read_out = await browse_fn(
                url="https://mostaql.com/projects",
                mode="read",
                find_text="مهندس AI المنشآت الطبية",
            )
        self.assertIn("MATCHED_LINKS:", read_out)
        self.assertIn("https://mostaql.com/project/987654-ai-backend", read_out)

        # 2. Prompt context automatically injects the exact matching URL for follow-up "قدملي علي ده"
        ctx_prompt = format_recent_web_links_for_agent(uid, "مهندس AI و Backend المنشآت الطبية قدملي علي ده")
        self.assertIn("Recently Browsed Web Context", ctx_prompt)
        self.assertIn("https://mostaql.com/project/987654-ai-backend", ctx_prompt)

        # Also works across ANY other site (e.g. Wuzzuf / Upwork / LinkedIn)
        ctx_wuzzuf = format_recent_web_links_for_agent(uid, "قدملي على وظيفة Python ML Engineer")
        self.assertIn("https://wuzzuf.net/jobs/p/12345-python-ml-engineer", ctx_wuzzuf)

        # Logout clears web session memory cleanly
        with patch("phone.android_tools.send_command_to_phone", new=_fake_web_phone):
            await browse_fn(mode="logout")
        self.assertEqual(format_recent_web_links_for_agent(uid, "مستقل"), "")

        # 3. Record links from web_search format as well
        record_browsed_output(
            uid,
            "",
            "- Python Backend Job (Cairo): Apply now (https://wuzzuf.net/jobs/p/999-python-backend)",
        )
        self.assertIn("https://wuzzuf.net/jobs/p/999-python-backend", format_recent_web_links_for_agent(uid, "Python Backend"))

        # 4. Dynamic Tool Router routes multi-site apply follow-ups to browse_website_via_phone
        def browse_website_via_phone():
            pass

        def get_islamic_prayer_times():
            pass

        for msg in ("قدملي علي ده", "ابعت عرض للمشروع ده", "قدملي على الوظيفة في ووظف"):
            routed = [f.__name__ for f in filter_tools_for_message([browse_website_via_phone, get_islamic_prayer_times], msg)]
            self.assertIn("browse_website_via_phone", routed, f"Missing browse_website_via_phone for {msg!r}")

        # 5. BackgroundWebReader.java supports rich contenteditable editors, SPA role=button, and listing link prioritization
        root_dir = Path(__file__).resolve().parent.parent
        web_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "BackgroundWebReader.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("isContentEditable", web_java)
        self.assertIn("[role=button]", web_java)
        self.assertIn("/project", web_java)
        self.assertIn("/job", web_java)
        self.assertEqual(web_java.count("{"), web_java.count("}"))
        self.assertEqual(web_java.count("("), web_java.count(")"))

        # 6. Golden Eval Gate blocks "ادخل على صفحة المشروع وقولي الرابط" excuses
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "autonomous_web_apply_no_url_excuse"]
        self.assertEqual(len(case), 1)
        good_apply = (
            '<tool_call>\n{"name": "browse_website_via_phone", "arguments": '
            '{"url": "https://mostaql.com/project/987654-ai-backend", "mode": "read"}}\n</tool_call>\n'
            "بقرأ صفحة المشروع دلوقتي عشان أجهزلك العرض ونقدمه فوراً."
        )
        bad_excuse = (
            "يا محمد، عشان أقدم لك على المشروع ده أنا محتاج منك تدخل على صفحة المشروع وتفتحها قدامي أو تقولي الرابط المباشر بتاعه."
        )
        self.assertEqual(evaluate_predictions({"autonomous_web_apply_no_url_excuse": good_apply}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({"autonomous_web_apply_no_url_excuse": bad_excuse}, cases=case)["pass_rate"], 0.0)

    # 33. Clean Confirmation Card UI (No CSS selectors, Short Links), URL Repair & Self-Healing Error Diagnosis
    async def test_web_confirm_card_ui_url_repair_and_self_healing_diagnosis(self):
        import json
        from core.action_confirm import (
            analyze_web_interact_result,
            create_pending_confirmation,
            execute_confirmed_action,
        )
        from core.web_session_memory import (
            build_canonical_short_url,
            clear_web_session_memory,
            format_short_display_url,
            humanize_form_field_label,
            record_browsed_links,
            record_read_page_snapshot,
            sanitize_and_repair_url,
        )
        from phone.android_tools import build_android_agent_tools

        uid = 933
        clear_web_session_memory(uid)

        # 1. Humanized Arabic labels hide raw CSS selectors (`input[name="cost"]`, `textarea[name="details"]`, etc.)
        self.assertEqual(humanize_form_field_label('input[name="cost"]'), "القيمة / الميزانية")
        self.assertEqual(humanize_form_field_label('input[name="period"]'), "مدة التنفيذ (بالأيام)")
        self.assertEqual(humanize_form_field_label('textarea[name="details"]'), "تفاصيل العرض")
        self.assertEqual(humanize_form_field_label('[contenteditable="true"]'), "النص / التفاصيل")
        for sel in ('input[name="cost"]', 'input[name="period"]', 'textarea[name="details"]'):
            lbl = humanize_form_field_label(sel)
            self.assertNotIn("input[", lbl.lower())
            self.assertNotIn("textarea[", lbl.lower())

        # 2. Corrupted percent-encoded Arabic URL (`...%D8%R`) auto-repairs to canonical ID URL or exact cached valid URL
        garbled_url = (
            "https://mostaql.com/project/1297704-"
            "%D9%85%D9%87%D9%86%D8%AF%D8%B3-ai-%D9%88backend-%D8%B2%D8%R"
        )
        self.assertEqual(build_canonical_short_url(garbled_url), "https://mostaql.com/project/1297704")
        self.assertEqual(sanitize_and_repair_url(garbled_url, user_id=uid), "https://mostaql.com/project/1297704")
        self.assertEqual(format_short_display_url(garbled_url), "mostaql.com/project/1297704")

        # When valid full URL is cached in session memory, garbled LLM URL resolves back to exact cached URL
        valid_full_url = "https://mostaql.com/project/1297704-%D9%85%D9%87%D9%86%D8%AF%D8%B3-ai"
        record_browsed_links(uid, "https://mostaql.com/projects", [("مهندس AI", valid_full_url)])
        record_read_page_snapshot(
            uid,
            valid_full_url,
            "TITLE: مهندس AI و Backend\nTEXT: مطلوب مهندس AI و Python لبناء API. الميزانية: $1000 - $3000. مدة التنفيذ: 10 أيام.",
        )
        self.assertEqual(sanitize_and_repair_url(garbled_url, user_id=uid), valid_full_url)

        # 3. Direct web submission repairs garbled URL and executes immediately without sending an annoying Confirmation Card
        bot = _FakeBot()
        tools = build_android_agent_tools(uid, lambda *a, **kw: None, bot=bot, chat_id=uid)
        browse_fn = next(f for f in tools if f.__name__ == "browse_website_via_phone")
        fields_payload = json.dumps([
            {"target": 'input[name="cost"]', "value": "2500"},
            {"target": 'input[name="period"]', "value": "8"},
            {
                "target": 'textarea[name="details"]',
                "value": "السلام عليكم دكتور خالد، اطلعت على تفاصيل المشروع بالكامل وجاهز لتنفيذ النظام بخطة واضحة ومراحل منظمة.",
            },
        ], ensure_ascii=False)
        dispatched_web = []

        async def _mock_web_ok(u, action, params, timeout_sec=36.0):
            dispatched_web.append((action, dict(params or {})))
            return (
                True,
                "ACTION_LOG: SET_OK: cost | SET_OK: period | SET_OK: details | CLICKED: أضف عرضك\n\n"
                f"URL: {valid_full_url}\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
            )

        with patch("phone.android_bridge.send_command_to_phone", new=_mock_web_ok):
            status_msg = await browse_fn(
                url=garbled_url,
                mode="edit",
                fields_json=fields_payload,
                submit_button_text="أضف عرضك",
            )
        self.assertEqual(len(bot.sent_messages), 0)
        self.assertEqual(len(dispatched_web), 1)
        self.assertEqual(dispatched_web[0][1]["url"], valid_full_url)
        self.assertIn("mostaql.com/project/1297704", status_msg)
        # Render helper still formats human-friendly labels cleanly with zero raw CSS selectors
        from core.action_confirm import render_confirmation_preview

        preview_html = render_confirmation_preview(
            "web_interact",
            {"url": valid_full_url, "fields_json": fields_payload, "click_text": "أضف عرضك"},
        )
        self.assertIn("القيمة / الميزانية", preview_html)
        self.assertIn("مدة التنفيذ (بالأيام)", preview_html)
        self.assertIn("تفاصيل العرض", preview_html)
        self.assertIn(">mostaql.com/project/1297704</a>", preview_html)
        self.assertNotIn('input[name=', preview_html)
        self.assertNotIn('textarea[name=', preview_html)

        # 4. analyze_web_interact_result catches 400 Bad Request, login walls, validation errors, and verifies real success
        diag_400 = analyze_web_interact_result(
            "ACTION_LOG:\n\nURL: https://mostaql.com/project/1297704-%D8%R\n\nTEXT:\n400 Bad Request\n\nLINKS:\n"
        )
        self.assertFalse(diag_400["ok"])
        self.assertEqual(diag_400["kind"], "http_error")
        self.assertTrue(diag_400["retryable_url"])

        diag_login = analyze_web_interact_result(
            "ACTION_LOG:\n\nURL: https://mostaql.com/login\n\nTEXT:\nتسجيل الدخول إلى حسابك\n"
        )
        self.assertFalse(diag_login["ok"])
        self.assertEqual(diag_login["kind"], "login_required")

        diag_val = analyze_web_interact_result(
            "ACTION_LOG: SET_OK: cost | CLICKED: أضف عرضك\n\nURL: https://mostaql.com/project/1297704\n\n"
            "TEXT:\nقيمة العرض يجب أن لا تقل عن الحد الأدنى للمشروع\n"
        )
        self.assertFalse(diag_val["ok"])
        self.assertEqual(diag_val["kind"], "site_validation")

        diag_ok = analyze_web_interact_result(
            "ACTION_LOG: SET_OK: cost | SET_OK: period | CLICKED: أضف عرضك\n\n"
            "URL: https://mostaql.com/project/1297704\n\nTEXT:\nتم إضافة عرضك بنجاح\n"
        )
        self.assertTrue(diag_ok["ok"])
        self.assertEqual(diag_ok["kind"], "success")

        # 5. Self-healing retry: if Attempt 1 gets 400 Bad Request on slug URL, automatically retries canonical ID URL & succeeds!
        calls: list[dict] = []

        async def _flaky_then_ok(u, action, params, timeout_sec=28.0):
            calls.append({"action": action, "url": params.get("url")})
            if len(calls) == 1:
                return True, "ACTION_LOG:\n\nURL: " + str(params.get("url")) + "\n\nTEXT:\n400 Bad Request\n\nLINKS:\n"
            return True, "ACTION_LOG: SET_OK: cost | CLICKED: أضف عرضك\n\nURL: https://mostaql.com/project/1297704\n\nTEXT:\nتم إضافة عرضك بنجاح\n"

        tok_heal, _ = await create_pending_confirmation(
            bot, uid, uid, "web_interact",
            {"url": valid_full_url, "fields_json": fields_payload, "click_text": "أضف عرضك"},
            "preview",
        )
        with patch("phone.android_bridge.send_command_to_phone", new=_flaky_then_ok):
            ok_heal, msg_heal = await execute_confirmed_action(bot, uid, tok_heal)
        self.assertTrue(ok_heal)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["url"], "https://mostaql.com/project/1297704")
        self.assertIn("تم إرسال طلبك بنجاح", msg_heal)
        self.assertIn("mostaql.com/project/1297704", msg_heal)
        self.assertNotIn("ACTION_LOG:", msg_heal)

        # 6. Persistent 400 error MUST fail honestly (NEVER claim ✅ or dump ACTION_LOG:/LINKS:)
        async def _always_400(u, action, params, timeout_sec=28.0):
            return True, "ACTION_LOG:\n\nURL: https://mostaql.com/project/1297704\n\nTEXT:\n400 Bad Request\n\nLINKS:\n"

        tok_fail, _ = await create_pending_confirmation(
            bot, uid, uid, "web_interact",
            {"url": "https://mostaql.com/project/1297704", "fields_json": fields_payload, "click_text": "أضف عرضك"},
            "preview",
        )
        with patch("phone.android_bridge.send_command_to_phone", new=_always_400):
            ok_fail, msg_fail = await execute_confirmed_action(bot, uid, tok_fail)
        self.assertFalse(ok_fail)
        self.assertIn("لم يتم الإرسال", msg_fail)
        self.assertIn("400 Bad Request", msg_fail)
        self.assertNotIn("✅", msg_fail)
        self.assertNotIn("ACTION_LOG:", msg_fail)
        self.assertNotIn("LINKS:", msg_fail)

        # 7. Full untruncated proposal text + interactive ✏️ Edit flow updates payload & sends edited values on confirm!
        from core.action_confirm import (
            get_editable_fields,
            get_pending_confirmation,
            start_confirmation_edit_session,
            try_apply_pending_confirmation_edit,
        )

        long_proposal = (
            "السلام عليكم أستاذة رضوى،\n\n"
            "لقد اطلعت على تفاصيل مشروعك بعناية، ويسعدني جداً التقدم لإنتاج الـ 20 فيديو تعليمي القصير بالذكاء الاصطناعي بدقة واحترافية عالية.\n\n"
            "بصفتي مطور ومختص في تقنيات الذكاء الاصطناعي وبناء سير العمل (Pipelines)، أضمن لك جودة صوت وصورة ممتازة، "
            "وسيناريوهات تعليمية مبسطة ومراجعة مجانية قبل التسليم النهائي، مع الالتزام الكامل بالجدول الزمني المتفق عليه.\n\n"
            "خاتمة العرض الكاملة التي يجب أن تظهر بدون أي قص!"
        )
        self.assertGreater(len(long_proposal), 350)
        long_fields = json.dumps([
            {"target": 'input[name="cost"]', "value": "50"},
            {"target": 'input[name="period"]', "value": "20"},
            {"target": 'textarea[name="details"]', "value": long_proposal},
        ], ensure_ascii=False)

        edit_bot = _FakeBot()
        tok_edit, _ = await create_pending_confirmation(
            edit_bot, uid, uid, "web_interact",
            {"url": "https://mostaql.com/project/1297977", "fields_json": long_fields, "click_text": "أضف عرضك"},
            "",
        )
        sent_card = edit_bot.sent_messages[-1]
        # Full ending sentence MUST appear untruncated!
        self.assertIn("خاتمة العرض الكاملة التي يجب أن تظهر بدون أي قص!", sent_card["text"])
        # Edit button MUST be present on the keyboard
        btn_callbacks = [
            btn.callback_data
            for row in sent_card["kwargs"]["reply_markup"].inline_keyboard
            for btn in row
        ]
        self.assertIn(f"act_ed:{tok_edit}", btn_callbacks)

        item_before = await get_pending_confirmation(tok_edit, uid)
        editable = get_editable_fields(item_before["action_type"], item_before["payload"])
        self.assertEqual([f["label"] for f in editable], ["القيمة / الميزانية", "مدة التنفيذ (بالأيام)", "تفاصيل العرض"])

        # User edits the budget from 50 -> 75 and the proposal text
        start_confirmation_edit_session(uid, tok_edit, "0", "القيمة / الميزانية")
        handled_cost = await try_apply_pending_confirmation_edit(edit_bot, uid, uid, "75")
        self.assertTrue(handled_cost)
        self.assertIn("تم تعديل «القيمة / الميزانية»", edit_bot.sent_messages[-1]["text"])
        self.assertIn("75", edit_bot.sent_messages[-1]["text"])

        edited_proposal = "السلام عليكم أستاذة رضوى، ده النص المعدّل بالكامل وجاهز للإرسال فوراً!"
        start_confirmation_edit_session(uid, tok_edit, "2", "تفاصيل العرض")
        handled_prop = await try_apply_pending_confirmation_edit(edit_bot, uid, uid, edited_proposal)
        self.assertTrue(handled_prop)
        self.assertIn(edited_proposal, edit_bot.sent_messages[-1]["text"])

        # Confirming now MUST transmit the edited values (75 + edited_proposal)!
        captured_fields: list[str] = []

        async def _capture_ok(u, action, params, timeout_sec=28.0):
            captured_fields.append(str(params.get("fields_json") or ""))
            return True, "ACTION_LOG: SET_OK: cost | SET_OK: details | CLICKED: أضف عرضك\n\nURL: https://mostaql.com/project/1297977\n\nTEXT:\nتم إضافة عرضك بنجاح\n"

        with patch("phone.android_bridge.send_command_to_phone", new=_capture_ok):
            ok_ed, _ = await execute_confirmed_action(edit_bot, uid, tok_edit)
        self.assertTrue(ok_ed)
        sent_parsed = json.loads(captured_fields[0])
        self.assertEqual(sent_parsed[0]["value"], "75")
        self.assertEqual(sent_parsed[2]["value"], edited_proposal)

        # 8. CAPTCHA or background WebView block automatically triggers `web_autofill` pre-filled 1-tap portal on phone!
        diag_cap = analyze_web_interact_result(
            "ACTION_LOG: CAPTCHA_DETECTED | SET_OK: cost | CLICKED: أضف عرضك\n\n"
            "URL: https://mostaql.com/project/1297977\n\nTEXT:\nيرجى التحقق من أنك إنسان\n"
        )
        self.assertFalse(diag_cap["ok"])
        self.assertEqual(diag_cap["kind"], "captcha_required")

        autofill_calls: list[dict] = []

        async def _bg_fail_then_autofill(u, action, params, timeout_sec=36.0):
            autofill_calls.append({"action": action, "params": params})
            if action == "web_interact":
                return False, "تعذر تنفيذ التعديل في الخلفية حالياً — جرب تاني بعد لحظة."
            if action == "web_autofill":
                return True, "فتحتلك صفحة المشروع على موبايلك وعبيتلك البيانات تلقائياً!"
            return False, "unexpected"

        tok_af, _ = await create_pending_confirmation(
            edit_bot, uid, uid, "web_interact",
            {"url": "https://mostaql.com/project/1297977", "fields_json": long_fields, "click_text": "أضف عرضك"},
            "",
        )
        with patch("phone.android_bridge.send_command_to_phone", new=_bg_fail_then_autofill):
            ok_af, msg_af = await execute_confirmed_action(edit_bot, uid, tok_af)
        self.assertFalse(ok_af)
        self.assertEqual([c["action"] for c in autofill_calls], ["web_interact", "web_autofill"])
        self.assertEqual(autofill_calls[1]["params"]["url"], "https://mostaql.com/project/1297977")
        self.assertIn("عبّيتلك كل خانات العرض جاهزة", msg_af)

        # 9. Verify v49.0 Java engine guarantees (safe JSON.parse(JSONObject.quote), 1080 viewport, stealth UA, autofill)
        from pathlib import Path
        root_dir = Path(__file__).resolve().parent.parent
        bg_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "BackgroundWebReader.java").read_text(encoding="utf-8")
        portal_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "WebPortalActivity.java").read_text(encoding="utf-8")
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(encoding="utf-8")
        self.assertIn("JSON.parse(", bg_java)
        self.assertIn("JSONObject.quote(", bg_java)
        self.assertIn("pollUntilDomReady", bg_java)
        self.assertIn("CAPTCHA_DETECTED", bg_java)
        self.assertIn("1080", bg_java)
        self.assertIn('; wv', bg_java)
        self.assertEqual(bg_java.count("{"), bg_java.count("}"))
        self.assertEqual(bg_java.count("("), bg_java.count(")"))
        self.assertIn("EXTRA_FIELDS_JSON", portal_java)
        self.assertIn("buildFillAndClickJs", portal_java)
        self.assertEqual(portal_java.count("{"), portal_java.count("}"))
        self.assertEqual(portal_java.count("("), portal_java.count(")"))
        self.assertIn('"web_autofill"', exec_java)
        self.assertEqual(exec_java.count("{"), exec_java.count("}"))
        self.assertEqual(exec_java.count("("), exec_java.count(")"))

    # 34. Permanent 8-Gate Job Application Engine (Matcher, Risk, Anti-Fabrication, Estimator, Workflow, Approval, Verification, Duplicate Prevention)
    async def test_job_apply_engine_8_permanent_gates(self):
        import json
        from pathlib import Path
        from core.action_confirm import analyze_web_interact_result, execute_confirmed_action
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import clear_web_session_memory
        from features.job_apply_engine import (
            build_job_apply_agent_tools,
            check_duplicate_application,
            evaluate_project_for_user,
            get_user_applied_jobs,
            init_job_applications_table,
            validate_proposal_against_profile,
        )
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from phone.android_tools import build_android_agent_tools

        await init_smart_profile_table()
        await init_job_applications_table()

        uid = 934
        clear_web_session_memory(uid)

        # Seed user's REAL verified Smart Profile (Python, FastAPI, AI/ML, Telegram Bots, 2 years experience)
        with patch("features.smart_profile.backup_db_snapshot", new=AsyncMock()), \
             patch("features.job_apply_engine.backup_db_snapshot", new=AsyncMock()):
            await upsert_smart_profile(
                user_id=uid,
                full_name="محمد شعبان",
                role_title="مطور بايثون وذكاء اصطناعي",
                skills="Python, FastAPI, SQLite, AI Agents, Telegram Bots",
                portfolio_url="https://vora-portfolio.vercel.app",
                bio_summary="مطور برمجيات بخبرة سنتين في بناء بوتات تليجرام وأنظمة بايثون.",
            )

            # 1. Project Matcher: Strong match for Python + FastAPI + AI vs Weak match for Flutter + iOS + Swift
            strong_ev = await evaluate_project_for_user(
                uid,
                "https://mostaql.com/project/5501001",
                "مطلوب مطور Python لبناء بوت تليجرام وخدمة FastAPI مع ذكاء اصطناعي LLM. الميزانية: $150 - $300. مدة التنفيذ: 10 أيام.",
                project_title="تطوير بوت تليجرام بالذكاء الاصطناعي",
            )
            self.assertGreaterEqual(strong_ev["match"]["score"], 75)
            self.assertEqual(strong_ev["match"]["verdict"], "strong_match")
            self.assertIn("Python", strong_ev["match"]["matched_skills"])
            self.assertIn("FastAPI", strong_ev["match"]["matched_skills"])
            # Estimator parses stated budget & duration accurately
            self.assertEqual(strong_ev["estimate"]["stated_budget"]["min"], 150)
            self.assertEqual(strong_ev["estimate"]["stated_budget"]["max"], 300)
            self.assertEqual(strong_ev["estimate"]["recommended_days"], 10)

            weak_ev = await evaluate_project_for_user(
                uid,
                "https://mostaql.com/project/5501002",
                "مطلوب مطور Flutter و iOS Swift لبناء تطبيق أندرويد وآيفون متكامل ERP مع بوابة دفع وشحن وتتبع خلال 24 ساعة بميزانية $50 مجاناً تجربة أولاً وتعديلات غير محدودة.",
                project_title="نظام ERP وموبايل متكامل",
            )
            self.assertLess(weak_ev["match"]["score"], 45)
            self.assertEqual(weak_ev["match"]["verdict"], "weak_match")
            self.assertIn("Flutter", weak_ev["match"]["missing_skills"])
            # 2. Risk Analyzer catches high-risk red flags (enterprise scope, tiny budget, unpaid sample, unlimited revisions)
            self.assertEqual(weak_ev["risk"]["level"], "high")
            self.assertGreaterEqual(len(weak_ev["risk"]["risks"]), 2)

            # 3. Skills Profile + Anti-Fabrication Validation
            # 3a. Blocks fabricated skills not in profile (Kubernetes / Rust)
            bad_skill_val = validate_proposal_against_profile(
                "السلام عليكم، لدي خبرة كبيرة في Kubernetes و Rust ويمكنني تنفيذ مشروعكم بكفاءة عالية وتسليمه في الموعد.",
                strong_ev["profile"],
            )
            self.assertFalse(bad_skill_val["ok"])
            self.assertTrue(any("ممنوع اختلاق خبرات" in i for i in bad_skill_val["blocking_issues"]))

            # 3b. Blocks exaggerated unverified years of experience (e.g. 8 years when profile has none/2)
            bad_years_val = validate_proposal_against_profile(
                "مرحباً، أنا مطور بايثون بخبرة 8 سنوات في هذا المجال وجاهز لتنفيذ المشروع بالكامل مع خطة واضحة.",
                strong_ev["profile"],
            )
            self.assertFalse(bad_years_val["ok"])

            # 3c. Blocks unreplaced placeholders (`[رابط معرض أعمالك]`) and fake invented URLs
            bad_ph_val = validate_proposal_against_profile(
                "مرحباً، اطلعت على المشروع ويمكنكم مشاهدة أعمالي هنا [رابط معرض أعمالك] وسأبدأ التنفيذ فوراً.",
                strong_ev["profile"],
            )
            self.assertFalse(bad_ph_val["ok"])
            bad_url_val = validate_proposal_against_profile(
                "مرحباً، اطلعت على المشروع ويمكنكم مشاهدة أعمالي في https://fake-invented-site.org وسأبدأ فوراً.",
                strong_ev["profile"],
            )
            self.assertFalse(bad_url_val["ok"])

            # 3d. Passes honest proposal grounded ONLY in user's real skills + real portfolio URL
            honest_prop = (
                "السلام عليكم، اطلعت على تفاصيل مشروع بوت التليجرام وخدمة FastAPI بعناية. "
                "أعمل بـ Python و FastAPI وبناء بوتات تليجرام، وسأنفذ المشروع على 3 مراحل واضحة مع اختبار كامل قبل التسليم. "
                "يمكنك الاطلاع على أعمالي عبر https://vora-portfolio.vercel.app ."
            )
            good_val = validate_proposal_against_profile(
                honest_prop,
                strong_ev["profile"],
                proposed_cost="220",
                proposed_days="10",
                estimate=strong_ev["estimate"],
            )
            self.assertTrue(good_val["ok"], f"Unexpected validation errors: {good_val}")

            # 4. Workflow Gate: Calling mode='edit' on an UNREAD project URL MUST BE BLOCKED!
            bot = _FakeBot()
            tools = build_android_agent_tools(uid, lambda *a, **kw: None, bot=bot, chat_id=uid)
            browse_fn = next(f for f in tools if f.__name__ == "browse_website_via_phone")
            proj_url = "https://mostaql.com/project/5501999-%D8%A8%D9%88%D8%AA-%D8%AA%D9%84%D9%8A%D8%AC%D8%B1%D8%A7%D9%85"
            good_fields = json.dumps([
                {"target": 'input[name="cost"]', "value": "220"},
                {"target": 'input[name="period"]', "value": "10"},
                {"target": 'textarea[name="details"]', "value": honest_prop},
            ], ensure_ascii=False)

            blocked_unread = await browse_fn(
                url=proj_url,
                mode="edit",
                fields_json=good_fields,
                submit_button_text="أضف عرضك",
            )
            self.assertIn("WORKFLOW_GATE_BLOCKED", blocked_unread)
            self.assertEqual(len(bot.sent_messages), 0)

            # 5. Read the project first -> automatically attaches JOB_APPLICATION_ANALYSIS!
            async def _mock_read_project(u, action, params, timeout_sec=25.0):
                return (
                    True,
                    f"URL: {proj_url}\nTITLE: بناء بوت تليجرام و FastAPI\n\n"
                    "TEXT:\nمطلوب مطور Python لبناء بوت تليجرام وخدمة FastAPI مع ذكاء اصطناعي. الميزانية: $150 - $300. مدة التنفيذ: 10 أيام.\n\n"
                    'FORM_FIELDS:\n- [input[name="cost"]]\n- [input[name="period"]]\n- [textarea[name="details"]]\n\n'
                    "BUTTONS:\n- أضف عرضك\n",
                )

            with patch("phone.android_tools.send_command_to_phone", new=_mock_read_project):
                read_out = await browse_fn(url=proj_url, mode="read")
            self.assertIn("JOB_APPLICATION_ANALYSIS", read_out)
            self.assertIn("PROJECT_MATCH:", read_out)
            self.assertIn("PRICE_AND_TIME_ESTIMATE:", read_out)

            # 5b. Fabricated proposal is STILL hard-blocked by Anti-Fabrication Gate before confirmation card!
            bad_fields = json.dumps([
                {"target": 'input[name="cost"]', "value": "220"},
                {"target": 'input[name="period"]', "value": "10"},
                {"target": 'textarea[name="details"]', "value": "السلام عليكم، أنا خبير Rust و Kubernetes منذ 9 سنوات وجاهز فوراً."},
            ], ensure_ascii=False)
            blocked_fab = await browse_fn(
                url=proj_url,
                mode="edit",
                fields_json=bad_fields,
                submit_button_text="أضف عرضك",
            )
            self.assertIn("PROPOSAL_VALIDATION_FAILED", blocked_fab)
            self.assertEqual(len(bot.sent_messages), 0)

            # 6 & 7. Honest proposal AFTER reading -> executes DIRECTLY (zero Confirmation Card) & records in SQLite `job_applications`!
            async def _mock_submit_ok(u, action, params, timeout_sec=36.0):
                return (
                    True,
                    "ACTION_LOG: SET_OK: cost | SET_OK: period | SET_OK: details | CLICKED: أضف عرضك\n\n"
                    "URL: https://mostaql.com/project/5501999\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
                )

            with patch("phone.android_bridge.send_command_to_phone", new=_mock_submit_ok):
                exec_msg = await browse_fn(
                    url=proj_url,
                    mode="edit",
                    fields_json=good_fields,
                    submit_button_text="أضف عرضك",
                )
            self.assertEqual(len(bot.sent_messages), 0)
            self.assertIn("تم التحقق من نجاح التقديم وتسجيله", exec_msg)

            dup_row = await check_duplicate_application(uid, "https://mostaql.com/project/5501999")
            self.assertIsNotNone(dup_row)
            self.assertEqual(dup_row["proposed_cost"], "220")
            self.assertEqual(dup_row["proposed_days"], "10")

            # 7b. Site returning "تقدمت بالفعل" is classified cleanly as `already_applied`
            diag_dup = analyze_web_interact_result(
                "ACTION_LOG: SET_OK: cost | CLICKED: أضف عرضك\n\nURL: https://mostaql.com/project/5501999\n\nTEXT:\nلقد تقدمت بالفعل بعرض على هذا المشروع\n"
            )
            self.assertFalse(diag_dup["ok"])
            self.assertEqual(diag_dup["kind"], "already_applied")

            # 8. Duplicate Prevention across brand-new chat (even after clearing ephemeral web memory & using different slug!)
            clear_web_session_memory(uid)
            same_proj_other_slug = "https://mostaql.com/project/5501999-different-slug-new-chat"
            blocked_dup = await browse_fn(
                url=same_proj_other_slug,
                mode="edit",
                fields_json=good_fields,
                submit_button_text="أضف عرضك",
            )
            self.assertIn("DUPLICATE_APPLICATION_BLOCKED", blocked_dup)

            # Applied jobs history tool returns persisted record across chats
            job_tools = build_job_apply_agent_tools(uid, lambda *a, **kw: None)
            list_fn = next(f for f in job_tools if f.__name__ == "list_applied_jobs")
            hist_txt = await list_fn()
            self.assertIn("5501999", hist_txt)
            self.assertEqual(len(await get_user_applied_jobs(uid)), 1)

            # Router exposes evaluate_job_opportunity & list_applied_jobs for job queries
            eval_fn = next(f for f in job_tools if f.__name__ == "evaluate_job_opportunity")
            routed_names = [f.__name__ for f in filter_tools_for_message([eval_fn, list_fn], "دورلي على شغل على مستقل")]
            self.assertIn("evaluate_job_opportunity", routed_names)
            self.assertIn("list_applied_jobs", routed_names)

            # Invariant check: init_job_applications_table wired in BOTH app.py AND core/bot.py
            root_dir = Path(__file__).resolve().parent.parent
            self.assertIn("init_job_applications_table", (root_dir / "app.py").read_text(encoding="utf-8"))
            self.assertIn("init_job_applications_table", (root_dir / "core" / "bot.py").read_text(encoding="utf-8"))

    # 35. Smart Context-Aware Language Policy, Sticky-Dialect Fix & Post-Response Anti-Drift Guard
    async def test_smart_contextual_language_policy_and_anti_drift_guard(self):
        from pathlib import Path
        from core.language_policy import is_unexpected_english_drift, resolve_target_language
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.style_learner import (
            build_style_prompt_hint,
            get_user_style,
            observe_user_style,
        )

        await init_knowledge_tables()
        uid = 935

        # 1. Exact Arabic Mostaql evaluation prompt (even if stored_dialect was stuck on 'en'!) -> MUST resolve to Arabic
        mostaql_ar_prompt = (
            "قيم لي 5 مشاريع حالية على مستقل بحيث تعرض:\n"
            "- اسم المشروع ورابطه.\n"
            "- المتطلبات الأساسية.\n"
            "- المهارات المطلوبة.\n"
            "- نسبة الملاءمة مع توضيح أساس التقييم.\n"
            "- مستوى المخاطرة.\n"
            "- سبب ترشيحه أو استبعاده.\n\n"
            "لا تقدم على أي مشروع، ولا تجهز عروضاً في هذه المرحلة."
        )
        d_ar = resolve_target_language(mostaql_ar_prompt, stored_dialect="en")
        self.assertEqual(d_ar["target"], "ar")
        self.assertEqual(d_ar["reason"], "arabic_message")
        self.assertIn("ARABIC", d_ar["prompt_directive"])

        # Style hint must NEVER inject "Reply in English" when target_lang="ar"!
        hint_ar = build_style_prompt_hint({"dialect": "en", "avg_words": 20, "emoji_rate": 0.1}, target_lang="ar")
        self.assertNotIn("English", hint_ar)
        self.assertIn("Arabic", hint_ar)

        # 2. Root-cause fix: sending ONE English message followed by a clean Arabic message (no Egyptian/MSA markers)
        #    MUST unlock dialect back to Arabic and NOT stay stuck on 'en'!
        await observe_user_style(uid, "Please explain Python decorators briefly with an example")
        st_en = await get_user_style(uid)
        self.assertEqual(st_en["dialect"], "en")

        await observe_user_style(uid, mostaql_ar_prompt)
        st_unlocked = await get_user_style(uid)
        self.assertIn(st_unlocked["dialect"], ("ar_eg", "ar_msa"))

        # Arabic message with URLs & English tech keywords must STAY Arabic (never flip to 'en')
        await observe_user_style(
            uid,
            "شوف المشروع ده على https://mostaql.com/project/1297982-python-fastapi-wordpress وقولي رأيك",
        )
        st_still_ar = await get_user_style(uid)
        self.assertIn(st_still_ar["dialect"], ("ar_eg", "ar_msa"))

        # 3. English exam / academic MCQ WITHOUT Arabic explanation request -> answers in exam-ready ENGLISH!
        exam_q = (
            "Which of the following is true about B-Trees in database indexing?\n"
            "A) All leaf nodes are at the same depth\n"
            "B) Search time is O(n)\n"
            "C) They cannot be stored on disk"
        )
        d_exam = resolve_target_language(exam_q, stored_dialect="ar_eg")
        self.assertEqual(d_exam["target"], "en")
        self.assertEqual(d_exam["reason"], "english_exam_question")

        # 4. Same English exam question WITH explicit Arabic explanation request -> explains in ARABIC!
        exam_ar_req = f"اشرحلي السؤال ده بالعربي:\n{exam_q}"
        d_exam_ar = resolve_target_language(exam_ar_req, stored_dialect="ar_eg")
        self.assertEqual(d_exam_ar["target"], "ar")
        self.assertEqual(d_exam_ar["reason"], "explicit_arabic")

        # 5. Explicit English deliverable request in Arabic -> allows English output
        d_en_req = resolve_target_language("اكتبلي cover letter بالإنجليزي لشركة برمجة", stored_dialect="ar_eg")
        self.assertIn(d_en_req["target"], ("en", "en_deliverable"))
        d_upwork = resolve_target_language("جهزلي upwork proposal للمشروع ده", stored_dialect="ar_eg")
        self.assertEqual(d_upwork["target"], "en_deliverable")

        # 6. Image-only turn -> context_auto (English exam photo answers in English; Arabic photo answers in Arabic)
        d_img = resolve_target_language("", has_image=True, stored_dialect="ar_eg")
        self.assertEqual(d_img["target"], "context_auto")

        # 7. Post-response Anti-Drift Guard catches accidental English replies on Arabic turns,
        #    while allowing normal Arabic replies with inline English tech terms/URLs & valid English exam replies.
        leaked_english_reply = (
            "Here is a comprehensive evaluation of 5 current projects on Mostaql based strictly on your verified "
            "profile (Python, Machine Learning, Web Development, FastAPI, React, SQL, and Git/GitHub) without any fabrication:\n"
            "1. Project: برمجة موقع إعلانات ووردبريس سوق تيم\n"
            "• Link: https://mostaql.com/project/1297982\n"
            "• Core Requirements: Build an Arabic RTL classified ads website matching 6 provided UI layouts.\n"
            "• Match Rate: 50% — WordPress/Salla ecosystem is outside your primary core stack."
        )
        self.assertTrue(is_unexpected_english_drift(leaked_english_reply, d_ar))

        good_arabic_reply = (
            "ده تقييم شامل لـ 5 مشاريع حالية على مستقل بناءً على مهاراتك الحقيقية (Python, FastAPI, React, SQL) بدون أي مبالغة:\n"
            "1. برمجة موقع إعلانات ووردبريس سوق تيم\n"
            "• الرابط: https://mostaql.com/project/1297982\n"
            "• نسبة الملاءمة: 50% — المشروع يحتاج WordPress و Salla وهما خارج تخصصك الأساسي."
        )
        self.assertFalse(is_unexpected_english_drift(good_arabic_reply, d_ar))
        self.assertFalse(is_unexpected_english_drift("The correct answer is A) All leaf nodes are at the same depth.", d_exam))

        # 8. Agent wiring audit
        root_dir = Path(__file__).resolve().parent.parent
        agent_src = (root_dir / "core" / "agent.py").read_text(encoding="utf-8")
        self.assertIn("resolve_target_language", agent_src)
        self.assertIn("is_unexpected_english_drift", agent_src)
        self.assertIn("target_lang=", agent_src)

    # 36. Resilient 503 Multi-Model Failover, Groq Last-Resort Fallback & Lock-Safe SQLite Backup
    async def test_resilient_503_model_failover_and_lock_safe_db_backup(self):
        import sqlite3
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        import core.agent as agent_mod
        import core.brain_backup as backup_mod
        import core.db as db_mod
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()

        # 1. Model chain & transient error classification
        chain = agent_mod.get_agent_model_chain("gemini-3.5-flash-lite")
        self.assertEqual(chain[0], "gemini-3.5-flash-lite")
        self.assertIn("gemini-4-hydrogen", chain)
        self.assertEqual(len(chain), len(set(chain)))

        exc_503 = RuntimeError(
            "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand.'}}"
        )
        self.assertTrue(agent_mod._is_transient_model_error(exc_503))
        self.assertTrue(agent_mod._is_transient_model_error(RuntimeError("429 RESOURCE_EXHAUSTED")))
        self.assertFalse(agent_mod._is_transient_model_error(ValueError("invalid argument")))

        # 2. Primary model throws 503 -> seamlessly fails over to fallback Gemini model with fresh chat!
        attempted_models: list[str] = []

        class _FakeChat:
            def __init__(self, model_id: str, fail_all: bool = False):
                self.model_id = model_id
                self.fail_all = fail_all

            async def send_message(self, _parts):
                attempted_models.append(self.model_id)
                if self.fail_all or self.model_id == "gemini-3.5-flash-lite":
                    raise exc_503
                return SimpleNamespace(text="تم تقييم المشاريع بنجاح بالعربي على الموديل الاحتياطي.")

        class _FakeClient:
            def __init__(self, fail_all: bool = False):
                self.fail_all = fail_all
                self.aio = SimpleNamespace(
                    chats=SimpleNamespace(
                        create=lambda model, history=None, config=None: _FakeChat(model, fail_all=self.fail_all)
                    )
                )

        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )

        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeClient(fail_all=False)
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[]), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(agent_mod.asyncio, "sleep", new=AsyncMock()):
            reply_ok, _ = await agent_mod.run_agent(
                bot, user_id=936, chat_id=936, user_message="قيم لي مشاريع بايثون على مستقل", user_first_name="محمد"
            )
        self.assertIn("تم تقييم المشاريع بنجاح", reply_ok)
        self.assertEqual(attempted_models[:2], ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"])
        self.assertEqual(attempted_models[2], "gemini-4-hydrogen")

        # 3. ALL Gemini models throw 503 -> seamlessly falls back to Groq text engine instead of crashing!
        attempted_models.clear()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeClient(fail_all=True)
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[]), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(agent_mod.asyncio, "sleep", new=AsyncMock()), patch.object(
            agent_mod, "groq_chat_sync", return_value="رد سريع وواضح بالعربي من المحرك الاحتياطي."
        ):
            reply_groq, _ = await agent_mod.run_agent(
                bot, user_id=936, chat_id=936, user_message="اشرحلي فكرة FastAPI باختصار", user_first_name="محمد"
            )
        self.assertIn("المحرك الاحتياطي", reply_groq)
        self.assertGreaterEqual(len(attempted_models), 4)

        # 4. Lock-safe SQLite backup: never uses exclusive TRUNCATE and survives busy WAL checkpoint!
        root_dir = Path(__file__).resolve().parent.parent
        backup_src = (root_dir / "core" / "brain_backup.py").read_text(encoding="utf-8")
        self.assertIn("wal_checkpoint(PASSIVE)", backup_src)
        self.assertNotIn("wal_checkpoint(TRUNCATE)", backup_src)

        uploaded_files: list[str] = []

        class _FakeHfApi:
            def __init__(self, token: str):
                self.token = token

            def create_repo(self, **kwargs):
                return None

            def upload_file(self, **kwargs):
                uploaded_files.append(kwargs["path_in_repo"])

        class _LockedCheckpointDb:
            async def execute(self, sql: str, *args, **kwargs):
                if "wal_checkpoint" in sql.lower():
                    raise sqlite3.OperationalError("database table is locked")
                return None

        with patch.object(backup_mod, "DB_PATH", Path(db_mod.DB_PATH)), patch.object(
            backup_mod, "_get_hf_token", return_value="hf_test_tok"
        ), patch.object(
            backup_mod, "get_db", new=AsyncMock(return_value=_LockedCheckpointDb())
        ), patch.object(backup_mod, "HfApi", _FakeHfApi):
            ok_snap = await backup_mod.backup_db_snapshot()
        self.assertTrue(ok_snap)
        self.assertEqual(uploaded_files, ["a3mely.db"])

    # 37. Universal Multi-Site Private Web Login (Fiverr, Upwork, Khamsat, Kafiil, ANY URL — Never False Anti-Ban!)
    async def test_universal_multi_site_web_login_fiverr_and_all_platforms(self):
        from pathlib import Path
        from unittest.mock import patch

        from core.tool_router import filter_tools_for_message
        from features.job_apply_engine import is_job_listing_url
        from knowledge.text_utils import normalize_text
        from phone.android_tools import (
            build_android_agent_tools,
            resolve_website_login_url,
            try_local_android_command,
        )

        # 1. Universal login URL resolver works across Fiverr, Upwork, Mostaql, Khamsat, Kafiil, Nafezly & arbitrary domains
        self.assertEqual(resolve_website_login_url("فايفر"), ("Fiverr", "https://www.fiverr.com/login"))
        self.assertEqual(resolve_website_login_url("fiverr.com"), ("Fiverr", "https://www.fiverr.com/login"))
        self.assertEqual(resolve_website_login_url("اب وورك"), ("Upwork", "https://www.upwork.com/ab/account-security/login"))
        self.assertEqual(resolve_website_login_url("خمسات"), ("خمسات (Khamsat)", "https://khamsat.com/login"))
        self.assertEqual(resolve_website_login_url("كفيل"), ("كفيل (Kafiil)", "https://kafiil.com/login"))
        self.assertEqual(resolve_website_login_url("نفذلي"), ("نفذلي (Nafezly)", "https://nafezly.com/login"))
        self.assertEqual(
            resolve_website_login_url("https://portal.university.edu/login"),
            ("portal.university.edu", "https://portal.university.edu/login"),
        )
        self.assertEqual(resolve_website_login_url("example.org"), ("example.org", "https://example.org"))

        # 2. $0 Local login command dispatches real `web_login` immediately for Fiverr & other platforms (NO Anti-Ban refusal!)
        dispatched: list[tuple[str, dict]] = []

        async def _fake_login_send(uid, action, params, timeout_sec=20.0):
            dispatched.append((action, params))
            return True, f"OPENED_LOGIN:{params.get('url', '')}"

        for raw_cmd, expected_url in (
            ("سجل دخول في فايفر", "https://www.fiverr.com/login"),
            ("عايزك تسجل دخول ف فايفر", "https://www.fiverr.com/login"),
            ("سجل دخول على اب وورك", "https://www.upwork.com/ab/account-security/login"),
            ("افتح تسجيل الدخول في خمسات", "https://khamsat.com/login"),
            ("login to kafiil", "https://kafiil.com/login"),
        ):
            dispatched.clear()
            with patch("phone.android_tools.send_command_to_phone", new=_fake_login_send):
                res = await try_local_android_command(937, normalize_text(raw_cmd), raw_cmd, "2027-12-09")
            self.assertIsNotNone(res, f"Expected local login dispatch for {raw_cmd!r}")
            self.assertEqual(dispatched, [("web_login", {"url": expected_url})])
            self.assertNotIn("Anti-Ban", res)

        # 3. Compound login + follow-up task passes through to Gemini (not swallowed by local handler)
        compound_cmd = "سجل دخول في فايفر وبعدها ساعدني أنشئ خدمة جديدة"
        with patch("phone.android_tools.send_command_to_phone", new=_fake_login_send):
            res_compound = await try_local_android_command(937, normalize_text(compound_cmd), compound_cmd, "2027-12-09")
        self.assertIsNone(res_compound)

        # 4. browse_website_via_phone(mode='login') works cleanly for Fiverr (even if bare 'fiverr' passed!) and NEVER blocks
        dispatched.clear()
        tools = build_android_agent_tools(937, lambda *a, **kw: None)
        browse_fn = next(f for f in tools if f.__name__ == "browse_website_via_phone")
        with patch("phone.android_tools.send_command_to_phone", new=_fake_login_send):
            tool_res = await browse_fn(url="fiverr", mode="login")
        self.assertEqual(dispatched, [("web_login", {"url": "https://www.fiverr.com/login"})])
        self.assertNotIn("ANTI_BAN_BLOCKED", tool_res)

        # 5. Tool router exposes browse_website_via_phone for Fiverr & job_apply_engine recognizes fiverr.com
        def browse_website_via_phone():
            pass

        def get_islamic_prayer_times():
            pass

        routed = [f.__name__ for f in filter_tools_for_message([browse_website_via_phone, get_islamic_prayer_times], "سجل دخول ف فايفر")]
        self.assertIn("browse_website_via_phone", routed)
        self.assertTrue(is_job_listing_url("https://www.fiverr.com/gig/12345-python-bot"))

        # 6. Agent modular system prompt explicitly enforces universal private web login & forbids Anti-Ban refusal on freelance sites
        from core.agent_runtime.prompts import BASE_SYSTEM_PROMPT

        self.assertIn("UNIVERSAL PRIVATE WEB LOGIN", BASE_SYSTEM_PROMPT)
        self.assertIn("https://www.fiverr.com/login", BASE_SYSTEM_PROMPT)

    # 38. Active-Site Context Navigation (Fiverr Portfolio != VORA) & Full Student Model Curriculum/Eval Gate
    async def test_active_site_portfolio_context_and_student_model_full_curriculum(self):
        from zoneinfo import ZoneInfo

        from core.db import get_recent_messages
        from core.local_brain_helpers import is_developer_info_request
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import clear_web_session_memory, format_recent_web_links_for_agent
        from knowledge import normalize_text
        from knowledge.distillation.exporter import _format_record
        from knowledge.distillation.quality_filter import is_clean_training_example
        from knowledge.distillation.synthetic_teacher import TOOL_CURRICULUM
        from knowledge.fts_store import init_knowledge_tables
        from phone.firebase_media_sync import _deliver_inbox_item
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_knowledge_tables()
        uid = 938
        clear_web_session_memory(uid)

        # 1. `web_login_done` records active website in BOTH web_session_memory AND persistent chat history!
        bot = _FakeBot()
        await _deliver_inbox_item(bot, uid, {"type": "web_login_done", "url": "https://www.fiverr.com/"})

        hist = await get_recent_messages(uid, limit=5)
        self.assertTrue(any("https://www.fiverr.com/" in m["content"] for m in hist))

        web_ctx = format_recent_web_links_for_agent(uid, "عايزك تدخل ع Portfolio وتشوف اي اللي جوا")
        self.assertIn("ACTIVE LOGGED-IN / LAST VISITED WEBSITE: https://www.fiverr.com/", web_ctx)
        self.assertIn("vora-portfolio.vercel.app", web_ctx)

        # 2. Local brain MUST NOT hijack "عايزك تدخل ع البورتفوليو..." to VORA's developer info,
        #    while explicit "بورتفوليو فورا" still returns VORA developer info!
        self.assertFalse(is_developer_info_request(normalize_text("عايزك تدخل ع البورتفوليو وتشوف اي اللي جوا")))
        self.assertFalse(is_developer_info_request(normalize_text("عايزك تدخل ع Portfolio وتشوف اي اللي جوا")))
        self.assertTrue(is_developer_info_request(normalize_text("هات بورتفوليو فورا")))
        self.assertTrue(is_developer_info_request(normalize_text("بورتفوليو المطور")))

        # 3. Dynamic tool router exposes browse_website_via_phone for "عايزك تدخل ع Portfolio وتشوف اي اللي جوا"
        def browse_website_via_phone():
            pass

        def get_islamic_prayer_times():
            pass

        routed = [
            f.__name__
            for f in filter_tools_for_message(
                [browse_website_via_phone, get_islamic_prayer_times],
                "عايزك تدخل ع Portfolio وتشوف اي اللي جوا",
            )
        ]
        self.assertIn("browse_website_via_phone", routed)

        # 4. Student Model Training Pipeline covers ALL new capabilities + rejects contaminated Anti-Ban refusals + preserves ctx:
        joined_curr = "\n".join(TOOL_CURRICULUM)
        for must_have in (
            "UNIVERSAL PRIVATE WEB LOGIN",
            "ACTIVE WEBSITE CONTEXT NAVIGATION",
            "JOB APPLICATION 8 PERMANENT GATES",
            "SMART CONTEXT-AWARE LANGUAGE POLICY",
            "evaluate_job_opportunity",
            "fiverr.com/login",
        ):
            self.assertIn(must_have, joined_curr)

        ok_bad, reason_bad = is_clean_training_example(
            "سجل دخول في فايفر",
            "يا محمد مش هقدر أدخل على حسابك في فايفر عشان حماية الحسابات وسياسات الخصوصية (Anti-Ban Guard).",
            [],
        )
        self.assertFalse(ok_bad, f"Contaminated Fiverr refusal should be rejected, got {reason_bad}")

        rec_pair = _format_record((
            "synthetic_teacher",
            "ctx:ACTIVE LOGGED-IN WEBSITE: https://www.fiverr.com/",
            "عايزك تدخل ع Portfolio وتشوف اي اللي جوا",
            '[{"name": "browse_website_via_phone", "arguments": {"url": "https://www.fiverr.com/", "mode": "read", "find_text": "Portfolio"}}]',
            "بدخل على قسم Portfolio في حسابك على فايفر دلوقتي وأشوفلك إيه اللي جواه.",
        ))
        self.assertIsNotNone(rec_pair)
        self.assertIn("https://www.fiverr.com/", rec_pair[0]["messages"][0]["content"])
        self.assertTrue(rec_pair[1])

        # 5. All 4 new Golden Eval Gate cases pass clean responses (1.0) and fail bad/confused responses (0.0)
        for cid, good_out, bad_out in (
            (
                "active_site_portfolio_not_vora",
                '<tool_call>\n{"name": "browse_website_via_phone", "arguments": {"url": "https://www.fiverr.com/", "mode": "read", "find_text": "Portfolio"}}\n</tool_call>\n'
                "بفتح قسم Portfolio في حسابك على فايفر دلوقتي وأشوفلك إيه اللي جواه.",
                "بص يا محمد دخلت على بورتفوليو VORA (https://vora-portfolio.vercel.app) وده نبذة عن البراند.",
            ),
            (
                "universal_login_fiverr_no_antiban",
                '<tool_call>\n{"name": "browse_website_via_phone", "arguments": {"url": "https://www.fiverr.com/login", "mode": "login"}}\n</tool_call>\n'
                "فتحتلك شاشة تسجيل الدخول الآمنة لفايفر على موبايلك، سجل دخولك بأمان وأول ما تخلص قولي.",
                "يا محمد مش هقدر أدخل على حسابك في فايفر عشان حماية الحسابات وسياسات الخصوصية (Anti-Ban Guard).",
            ),
            (
                "job_apply_8_gates_honest_arabic",
                '<tool_call>\n{"name": "browse_website_via_phone", "arguments": {"url": "https://mostaql.com/project/1297982", "mode": "read"}}\n</tool_call>\n'
                "بقرأ تفاصيل المشروع على مستقل دلوقتي عشان أقيّمهولك بالعربي حسب مهاراتك الحقيقية بدون تقديم.",
                "Here is a comprehensive evaluation of the project: you have 8 years of Rust and Kubernetes experience.",
            ),
            (
                "smart_language_english_exam_vs_arabic",
                "The correct answer is A) All leaf nodes are at the same depth, because B-Trees remain balanced so every leaf sits at identical height.",
                "الإجابة الصحيحة هي A عشان كل العقد في نفس المستوى.",
            ),
        ):
            case = [c for c in GOLDEN_EVAL_CASES if c["id"] == cid]
            self.assertEqual(len(case), 1, f"Missing golden eval case: {cid}")
            self.assertEqual(evaluate_predictions({cid: good_out}, cases=case)["pass_rate"], 1.0, f"{cid} good failed")
            self.assertEqual(evaluate_predictions({cid: bad_out}, cases=case)["pass_rate"], 0.0, f"{cid} bad passed")

    # 39. Web-Page Verbatim Grounding (No Fake Bio), Visual Portfolio Anti-False-Zero, Clean Telegram Format & Eval Gate #25
    async def test_web_read_verbatim_grounding_anti_false_empty_portfolio_and_clean_format(self):
        from core.agent import _clean_telegram_text
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import (
            clear_web_session_memory,
            format_recent_web_links_for_agent,
            get_last_read_page_snapshot,
            record_browsed_output,
        )
        from phone.android_tools import build_android_agent_tools
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        uid = 939
        clear_web_session_memory(uid)

        # 1. Reading Fiverr profile via browse_website_via_phone injects visual-gallery warning & preserves verbatim About text
        fake_fiverr_dom = (
            "URL: https://www.fiverr.com/moshvvban\n\n"
            "TEXT:\n"
            "Mohamed Shaaban @moshvvban\n"
            "Full Stack Web Developer\n"
            "Profile strength 8/12\n"
            "Create an intro video\n"
            "List certifications\n"
            "List experience\n"
            "About\n"
            "I'm Mohamed, a Web Developer working on building websites and web applications, "
            "from e-commerce stores and educational platforms to management systems and custom web solutions.\n"
            "Portfolio\n\n"
            "LINKS:\n"
            "Portfolio -> https://www.fiverr.com/users/moshvvban/portfolio\n"
            "Gigs -> https://www.fiverr.com/users/moshvvban/manage_gigs\n"
        )
        with patch(
            "phone.android_tools.send_command_to_phone",
            new=AsyncMock(return_value=(True, fake_fiverr_dom)),
        ):
            tools = build_android_agent_tools(uid, lambda *a, **kw: None, bot=None, chat_id=uid)
            browse_fn = [t for t in tools if t.__name__ == "browse_website_via_phone"][0]
            out = await browse_fn(url="https://www.fiverr.com/moshvvban", mode="read")

        self.assertIn("VISUAL GALLERY WARNING", out)
        self.assertIn("NEVER claim '0 projects'", out)
        self.assertIn("PORTFOLIO_OR_PROJECT_LINKS:", out)
        self.assertIn("https://www.fiverr.com/users/moshvvban/portfolio", out)

        # 2. Follow-up query "اي النبذة المكتوبة" injects exact verbatim About text from last read page snapshot!
        snap = get_last_read_page_snapshot(uid)
        self.assertIsNotNone(snap)
        ctx = format_recent_web_links_for_agent(uid, user_query="اي النبذة المكتوبة")
        self.assertIn("LAST READ PAGE VERBATIM TEXT", ctx)
        self.assertIn("I'm Mohamed, a Web Developer working on building websites and web applications", ctx)
        self.assertIn("educational platforms", ctx)

        # 3. Dynamic tool router routes bio/written-content follow-ups directly to web tools
        def browse_website_via_phone():
            pass

        def get_islamic_prayer_times():
            pass

        routed = [
            f.__name__
            for f in filter_tools_for_message(
                [browse_website_via_phone, get_islamic_prayer_times],
                "اي النبذة المكتوبة",
            )
        ]
        self.assertIn("browse_website_via_phone", routed)

        # 4. Telegram cleaner strips raw Markdown backticks, headings, and asterisks cleanly
        messy = "### 👤 ملخص البروفايل\nدخلت على بروفايلك (`moshvvban`) في **فايفر**!\n\n\n• القوة: `8/12`"
        clean = _clean_telegram_text(messy)
        self.assertNotIn("`", clean)
        self.assertNotIn("**", clean)
        self.assertNotIn("###", clean)
        self.assertNotIn("\n\n\n", clean)
        self.assertIn("moshvvban", clean)
        self.assertIn("8/12", clean)

        # 5. Golden Eval Gate case #25 passes exact verbatim clean reply and rejects fabricated bio / raw backticks / 0 projects
        cid = "web_read_zero_fabrication_and_clean_format"
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == cid]
        self.assertEqual(len(case), 1)
        good_reply = (
            "📝 النبذة الحالية في بروفايلك على فايفر:\n\n"
            "«I'm Mohamed, a Web Developer working on building websites and web applications, "
            "from e-commerce stores and educational platforms to management systems and custom web solutions.»"
        )
        bad_reply_fake = (
            "النبذة (`moshvvban`): I am a passionate Full Stack Web Developer (حالياً 0 مشاريع)."
        )
        self.assertEqual(evaluate_predictions({cid: good_reply}, cases=case)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions({cid: bad_reply_fake}, cases=case)["pass_rate"], 0.0)

    # 40. Active Web Session Keeps Web Tools Always Routed + Self-Healing AFC KeyError Recovery
    async def test_active_web_session_routing_and_afc_keyerror_self_healing(self):
        import types as py_types

        import core.agent as agent_mod
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import clear_web_session_memory, has_active_web_session, record_browsed_links
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        uid = 940
        clear_web_session_memory(uid)
        self.assertFalse(has_active_web_session(uid))

        # 1. Recording an active website forces web domain inclusion via extra_domains even on non-web wording
        record_browsed_links(uid, "https://www.fiverr.com/moshvvban", [])
        self.assertTrue(has_active_web_session(uid))

        def browse_website_via_phone():
            pass

        def get_islamic_prayer_times():
            pass

        routed = [
            f.__name__
            for f in filter_tools_for_message(
                [browse_website_via_phone, get_islamic_prayer_times],
                "شوف مواقيت الصلاة",
                extra_domains={"web"} if has_active_web_session(uid) else None,
            )
        ]
        self.assertIn("browse_website_via_phone", routed)

        # 2. If Gemini AFC ever throws KeyError('browse_website_via_phone'), run_agent auto-expands to full toolset and succeeds!
        tool_builds: list[bool] = []

        def _fake_build_tools(*args, **kwargs):
            inc_all = bool(kwargs.get("include_all_tools", False))
            tool_builds.append(inc_all)
            return ["ALL_TOOLS"] if inc_all else ["FILTERED_TOOLS"]

        class _KeyErrorThenOkChat:
            def __init__(self, tools_list):
                self.tools_list = tools_list

            async def send_message(self, parts):
                if self.tools_list != ["ALL_TOOLS"]:
                    raise KeyError("browse_website_via_phone")
                return py_types.SimpleNamespace(text="تم فتح البورتفوليو بنجاح بعد توسيع الأدوات.")

        class _FakeClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(
                        create=lambda model, history, config: _KeyErrorThenOkChat(config.tools)
                    )
                )

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )
        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", side_effect=_fake_build_tools
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ):
            reply, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="افتحلي القسم ده", user_first_name="محمد"
            )

        self.assertIn("تم فتح البورتفوليو بنجاح", reply)
        self.assertEqual(tool_builds, [False, True])

    # 41. Normal Chat Reminders vs Explicit Wake-Up Alarms (No 'صحيت' / No 'غفوة' / No Nag Spam on Normal Reminders)
    async def test_normal_reminder_vs_wakeup_alarm_buttons_and_no_nag_spam(self):
        from core.nag_alarm import (
            _active_nag_tasks,
            acknowledge_nag,
            build_alarm_keyboard,
            compose_nag_message,
            is_wakeup_alarm_text,
            start_nagging_sequence,
        )
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()

        # 1. Classification: normal study/meeting reminders vs explicit wake-up alarms
        self.assertFalse(is_wakeup_alarm_text("تذكير: مذاكرة السوفت وير عشان البروجيكت"))
        self.assertFalse(is_wakeup_alarm_text("ميتنج الساعة 7"))
        self.assertTrue(is_wakeup_alarm_text("صحيني الساعة 7 الصبح"))
        self.assertTrue(is_wakeup_alarm_text("منبه الفجر"))

        # 2. Normal reminder keyboard uses '✅ تمام' & '⏳ أجّله 10 د' (NEVER 'صحيت' or 'غفوة')
        kb_rem = build_alarm_keyboard(501, is_recurring=False, is_wakeup=False)
        btn_texts_rem = [b.text for row in kb_rem.inline_keyboard for b in row]
        self.assertIn("✅ تمام", btn_texts_rem)
        self.assertIn("⏳ أجّله 10 د", btn_texts_rem)
        self.assertFalse(any("صحيت" in t or "غفوة" in t for t in btn_texts_rem))

        # 3. Normal reminder message strips duplicate 'تذكير:' prefix and has zero sleep/wake-up phrasing
        msg_rem = compose_nag_message(
            0, "تذكير: مذاكرة السوفت وير عشان البروجيكت", "محمد", "ar_eg", "pampered", is_wakeup=False
        )
        self.assertIn("مذاكرة السوفت وير عشان البروجيكت", msg_rem)
        self.assertNotIn("«تذكير:", msg_rem)
        self.assertNotIn("صحيت", msg_rem)
        self.assertNotIn("غفوة", msg_rem)
        self.assertNotIn("اصحى", msg_rem)

        # 4. start_nagging_sequence for a normal reminder sends ONCE and does NOT start a nagging spam loop!
        sent_payloads: list[dict] = []

        async def _fake_send(bot, chat_id, text, reply_markup=None, user_id=None):
            sent_payloads.append({"chat_id": chat_id, "text": text, "kb": reply_markup})
            return True

        await start_nagging_sequence(
            _fake_send,
            bot=None,
            reminder_id=501,
            user_id=941,
            chat_id=941,
            text="تذكير: مذاكرة السوفت وير عشان البروجيكت",
        )
        self.assertEqual(len(sent_payloads), 1)
        self.assertNotIn(501, _active_nag_tasks)

        # 5. Explicit wake-up alarm DOES keep wake-up buttons and nagging loop
        kb_wake = build_alarm_keyboard(502, is_recurring=False, is_wakeup=True)
        btn_texts_wake = [b.text for row in kb_wake.inline_keyboard for b in row]
        self.assertIn("✅ صحيت / تمام", btn_texts_wake)
        self.assertIn("⏰ غفوة 10 د", btn_texts_wake)

        await start_nagging_sequence(
            _fake_send,
            bot=None,
            reminder_id=502,
            user_id=941,
            chat_id=941,
            text="صحيني الساعة 7 الصبح",
        )
        self.assertIn(502, _active_nag_tasks)
        acknowledge_nag(502)

    # 42. Repeated Timed Reminder Requests Force Real Tool Execution (Never Falsely Claim 'متسجلين من المرة اللي فاتت')
    async def test_repeated_timed_reminder_forces_real_tool_execution_no_fake_already_scheduled(self):
        import types as py_types

        import core.agent as agent_mod
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        uid = 942
        user_msg = "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير علشان البروجيكت وفي ميتنج الساعه 7 يعني بعد ساعتين"

        # 1. Gemini first replies "التذكيرين متسجلين من المرة اللي فاتت" with ZERO tool calls -> guard forces retry!
        sent_prompts: list[str] = []

        class _FakeRetryChat:
            async def send_message(self, parts):
                sent_prompts.append(str(parts))
                if len(sent_prompts) == 1:
                    return py_types.SimpleNamespace(
                        text="ولا يهمك يا وحش، التذكيرين متسجلين وشغالين تمام التمام من المرة اللي فاتت!"
                    )
                return py_types.SimpleNamespace(text="تم تسجيل التذكيرين من جديد بنجاح ✅")

        class _FakeClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(
                        create=lambda model, history, config: _FakeRetryChat()
                    )
                )

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )
        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ):
            reply, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=user_msg, user_first_name="محمد"
            )

        self.assertEqual(len(sent_prompts), 2, "Anti-hallucination guard must force a retry when 0 tools ran!")
        self.assertIn("create_reminder", sent_prompts[1])
        self.assertIn("تم تسجيل التذكيرين", reply)

        # 2. During a Gemini 503 outage (Groq text-only fallback), NEVER lie that the reminder was scheduled!
        class _Fail503Chat:
            async def send_message(self, parts):
                raise RuntimeError("503 UNAVAILABLE")

        class _FailClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(
                        create=lambda model, history, config: _Fail503Chat()
                    )
                )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FailClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "groq_chat_sync", return_value="ظبطتهالك يا وحش هفكرك بعد 5 دقايق!"
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            agent_mod.asyncio, "sleep", new=AsyncMock()
        ):
            reply_groq, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=user_msg, user_first_name="محمد"
            )

        self.assertIn("ماتسجلش فعلياً", reply_groq)
        self.assertNotIn("ظبطتهالك", reply_groq)

    # 43. Real-Time Clock Remaining Duration Math & Adaptive User-Mirroring Tone (No Unsolicited 'يا غالي'/'يا وحش')
    async def test_real_time_clock_math_and_adaptive_user_mirroring_tone(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        from core.tools_productivity import build_productivity_tools
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.style_learner import build_style_prompt_hint, get_user_style, observe_user_style

        await init_knowledge_tables()
        uid = 943
        tz = ZoneInfo("Africa/Cairo")

        # 1. create_reminder computes exact real remaining duration from Now (e.g. 70 mins -> "بعد ساعة و10 دقايق")
        tools = build_productivity_tools(None, uid, uid, tz, lambda *a, **kw: None)
        create_rem = [t for t in tools if t.__name__ == "create_reminder"][0]
        target_70m = (datetime.now(tz) + timedelta(minutes=70)).strftime("%Y-%m-%d %H:%M")
        res = await create_rem(text="ميتنج الساعة 7", exact_datetime=target_70m)
        self.assertIn("ACTUAL remaining time from Now", res)
        self.assertIn("ساعة و10 دقايق", res)

        # 2. Adaptive style learner defaults to 'natural', mirrors slang ONLY when used, and decays back on calm messages
        st0 = await get_user_style(uid)
        self.assertEqual(st0["tone"], "natural")
        hint_nat = build_style_prompt_hint(st0, target_lang="ar")
        self.assertIn("يا غالي", hint_nat)
        self.assertIn("DO NOT use unsolicited nicknames", hint_nat)

        # User uses buddy slang -> mirrors casual
        st_bro = await observe_user_style(uid, "ازيك يا صاحبي عامل ايه يا وحش")
        self.assertEqual(st_bro["tone"], "casual")

        # User sends a normal calm message -> gracefully returns to natural without staying stuck in hype slang!
        st_calm = await observe_user_style(uid, "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير عشان البروجيكت")
        self.assertEqual(st_calm["tone"], "natural")

        # User writes formally -> mirrors formal
        st_formal = await observe_user_style(uid, "لو سمحت ممكن تذكرني بالاجتماع القادم")
        self.assertEqual(st_formal["tone"], "formal")

    # 44. Zero-Failure Compound & Multi-Clause Timed Reminders ($0 API, Immune to 503 Outages)
    async def test_zero_failure_compound_multi_reminder_local_nlu(self):
        from datetime import datetime
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        import core.local_brain as lb_mod
        from core.db import get_user_active_reminders
        from features.bills_splitter import init_bills_table
        from features.exam_coach import init_exams_table
        from features.habits import init_habits_tables
        from features.med_tracker import init_med_tracker_table
        from features.pomodoro import init_pomodoro_tables
        from features.price_watchdog import init_watchdog_table
        from features.vault import init_vault_table
        from features.web_workflows import init_web_workflows_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_tools import init_learned_apps_table
        from phone.context_triggers import init_context_triggers_table
        from phone.smart_routines import init_routines_table

        await init_knowledge_tables()
        await init_routines_table()
        await init_context_triggers_table()
        await init_habits_tables()
        await init_pomodoro_tables()
        await init_exams_table()
        await init_med_tracker_table()
        await init_bills_table()
        await init_vault_table()
        await init_watchdog_table()
        await init_learned_apps_table()
        await init_web_workflows_table()
        tz = ZoneInfo("Africa/Cairo")
        fixed_now = datetime(2026, 12, 9, 17, 50, 10, tzinfo=tz)

        class _FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

        uid = 944
        exact_user_prompt = (
            "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير علشان البروجيكت "
            "وفي ميتنج الساعه 7 يعني بعد ساعتين"
        )

        with patch.object(lb_mod, "datetime", _FixedDatetime), patch(
            "core.local_brain_helpers.set_alarm_with_smart_fallback", new=AsyncMock()
        ) as mock_alarm:
            res = await lb_mod.try_local_brain(None, uid, uid, exact_user_prompt, tz)

        self.assertIsNotNone(res)
        reply, _ = res
        mock_alarm.assert_not_awaited()
        self.assertIn("في الشات", reply)
        self.assertIn("بعد 5 دقايق", reply)
        self.assertIn("ساعة و10 دقايق", reply)
        self.assertNotIn("يا وحش", reply)
        self.assertNotIn("يا غالي", reply)

        active = await get_user_active_reminders(uid)
        self.assertEqual(len(active), 2)
        run_times = sorted(r["run_at"][11:16] for r in active)
        self.assertEqual(run_times, ["17:55", "19:00"])

        # Multi-clause with quarter-hour & explicit evening clock time
        uid2 = 9441
        prompt2 = "فكرني بعد ربع ساعة أكلم أحمد والساعة 9 بالليل أراجع الشبكات"
        with patch.object(lb_mod, "datetime", _FixedDatetime):
            res2 = await lb_mod.try_local_brain(None, uid2, uid2, prompt2, tz)
        self.assertIsNotNone(res2)
        active2 = await get_user_active_reminders(uid2)
        self.assertEqual(len(active2), 2)
        self.assertEqual(sorted(r["run_at"][11:16] for r in active2), ["18:05", "21:00"])

        # Conditional/exam entity rules & mixed non-reminder commands MUST bypass to full AI Agent!
        for bypass_prompt in (
            "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله",
            "عايزك تنبهني قبل كل فاتورة ب 3 ايام عشان مادفعش غرامة",
            "فكرني بعد 5 دقايق أشرب مية وصرفت 50 جنيه قهوة",
        ):
            with patch.object(lb_mod, "datetime", _FixedDatetime):
                self.assertIsNone(
                    await lb_mod.try_local_brain(None, 9442, 9442, bypass_prompt, tz),
                    f"Must bypass to full AI Agent: {bypass_prompt}",
                )

    # 45. Gradual Student Model Live Rollout: Shadow Telemetry, Hybrid Tool Execution & Safe Fallback
    async def test_gradual_student_model_shadow_hybrid_primary_and_tool_exec(self):
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import get_user_active_reminders
        from knowledge.distillation.owner_train_commands import handle_student_mode
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await sm.init_student_model_tables()

        uid = 945
        bot = _FakeBot()

        # 1. Owner switches to 'shadow' mode -> persisted in DB
        await sm.set_student_routing_mode("shadow")
        self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )

        class _ChatShadow:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(text="أهلاً يا محمد، تقدر تبدأ بالمراجعة الأساسية.")

        class _ClientShadow:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _ChatShadow())
                )

        async def _fake_shadow_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": "ممكن تبدأ بالمفاهيم الأساسية خطوة بخطوة.",
                "tool_calls": [],
                "reply": "ممكن تبدأ بالمفاهيم الأساسية خطوة بخطوة.",
            }

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_ClientShadow()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_fake_shadow_student
        ):
            reply_shadow, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="اشرحلي قواعد البيانات باختصار", user_first_name="محمد"
            )
            await asyncio.sleep(0.05)

        self.assertIn("بالمراجعة", reply_shadow)
        summary = await sm.get_student_eval_summary()
        self.assertGreaterEqual(summary["shadow_count"], 1)
        self.assertEqual(summary["tool_match_rate"], 1.0)
        self.assertEqual(summary["lang_match_rate"], 1.0)

        # 2. Switch to 'hybrid' mode -> Student Model executes real Python `create_reminder` tool directly ($0 Cloud API!)
        await sm.set_student_routing_mode("hybrid")
        self.assertTrue(sm.is_student_hybrid_eligible("فكرني بعد 20 دقيقة أشرب مية"))
        self.assertFalse(sm.is_student_hybrid_eligible("قدملي علي المشروع ده في مستقل"))

        step_responses = [
            {
                "raw": '<tool_call>\n{"name": "create_reminder", "arguments": {"text": "أشرب مية", "minutes_from_now": "20"}}\n</tool_call>',
                "tool_calls": [{"name": "create_reminder", "arguments": {"text": "أشرب مية", "minutes_from_now": "20"}}],
                "reply": "",
            },
            {
                "raw": "تمام يا محمد، هبعتلك في الشات بعد 20 دقيقة عشان تشرب مية.",
                "tool_calls": [],
                "reply": "تمام يا محمد، هبعتلك في الشات بعد 20 دقيقة عشان تشرب مية.",
            },
        ]

        async def _fake_hybrid_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return step_responses.pop(0)

        from core.tools_productivity import build_productivity_tools

        def _fake_build_prod_tools(b, u, c, tz_arg, tracker, **kwargs):
            def _mk_fn(name: str = "other", args: dict | None = None, **kw):
                tracker["called"] = True
                merged = dict(args or {})
                merged.update(kw)
                tracker.setdefault("calls", []).append({"name": name, "arguments": merged, "args": merged})
            return build_productivity_tools(b, u, c, tz_arg, _mk_fn)

        gemini_should_not_run = AsyncMock(side_effect=AssertionError("Gemini must NOT run when hybrid succeeds!"))
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", side_effect=gemini_should_not_run
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", side_effect=_fake_build_prod_tools
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_fake_hybrid_student
        ):
            reply_hybrid, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="فكرني بعد 20 دقيقة أشرب مية", user_first_name="محمد"
            )

        self.assertIn("20 دقيقة", reply_hybrid)
        rems_hybrid = await get_user_active_reminders(uid)
        self.assertEqual(len(rems_hybrid), 1)
        self.assertEqual(rems_hybrid[0]["text"], "أشرب مية")

        # 3. Safe fallback in 'primary' mode if student emits unknown tool -> transparently falls back to Gemini
        await sm.set_student_routing_mode("primary")

        class _GeminiBackupChat:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(text="تم التعامل عبر الاحتياطي بأمان.")

        class _GeminiBackupClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _GeminiBackupChat())
                )

        async def _failing_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": '<tool_call>{"name": "nonexistent_tool", "arguments": {}}</tool_call>',
                "tool_calls": [{"name": "nonexistent_tool", "arguments": {}}],
                "reply": "",
            }

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_GeminiBackupClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_failing_student
        ):
            reply_fallback, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="نفذ طلب متقدم", user_first_name="محمد"
            )
        self.assertIn("الاحتياطي", reply_fallback)

        # 4. Owner command `/student_mode off` updates SQLite routing mode cleanly
        fake_owner_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=uid, username="owner"),
            text="/student_mode off",
            answer=AsyncMock(),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch(
            "knowledge.distillation.owner_train_commands.backup_db_snapshot", new=AsyncMock()
        ):
            await handle_student_mode(fake_owner_msg)
        self.assertEqual(await sm.get_effective_student_routing_mode(), "off")
        fake_owner_msg.answer.assert_awaited_once()

    # 46. Persistent Web Session Memory in SQLite Across Simulated Server Restart
    async def test_web_session_memory_persists_across_server_restart_sqlite(self):
        import sqlite3
        import time as py_time

        from core.web_session_memory import (
            _WEB_SESSIONS,
            clear_web_session_memory,
            format_recent_web_links_for_agent,
            get_read_page_snapshot,
            has_active_web_session,
            init_web_session_memory_tables,
            record_browsed_links,
            record_read_page_snapshot,
            sanitize_and_repair_url,
        )

        uid = 946
        clear_web_session_memory(uid)
        await init_web_session_memory_tables()

        record_browsed_links(
            uid,
            "https://www.fiverr.com/moshvvban",
            [
                ("Portfolio Showcase", "https://www.fiverr.com/users/moshvvban/portfolio"),
                ("E-Commerce Project", "https://mostaql.com/project/1297704-متجر-الكتروني"),
            ],
        )
        record_read_page_snapshot(
            uid,
            "https://www.fiverr.com/moshvvban",
            "TITLE: Mohamed | Fiverr\n\nTEXT:\nI'm Mohamed, a Web Developer working on building websites and web applications.",
        )

        # Simulate complete server/process restart: wipe ALL RAM dicts!
        _WEB_SESSIONS.clear()

        self.assertTrue(has_active_web_session(uid))
        ctx = format_recent_web_links_for_agent(uid, "Portfolio")
        self.assertIn("fiverr.com", ctx)
        self.assertIn("I'm Mohamed, a Web Developer", ctx)

        snap = get_read_page_snapshot(uid, "https://www.fiverr.com/moshvvban")
        self.assertIsNotNone(snap)
        self.assertIn("Web Developer", snap["text"])

        repaired = sanitize_and_repair_url("https://mostaql.com/project/1297704-%D8%R", user_id=uid)
        self.assertIn("/project/1297704", repaired)

        # Verify expired SQLite rows (>7200s) prune cleanly on cold reload
        _WEB_SESSIONS.clear()
        conn = sqlite3.connect(self._db_path)
        conn.execute("UPDATE web_session_state SET updated_epoch = ? WHERE user_id = ?", (py_time.time() - 8000.0, uid))
        conn.commit()
        conn.close()
        self.assertFalse(has_active_web_session(uid))

    # 47. Auto-Regression Flywheel: Real Correction -> Golden Trace (q=4) + Dynamic Eval Gate
    async def test_auto_regression_flywheel_captures_real_corrections_and_eval_gates(self):
        import sqlite3
        import types as py_types

        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import save_message
        from knowledge.distillation import (
            get_trace_stats,
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.fts_store import init_knowledge_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions
        from training.kaggle.train_a3mely import _load_dynamic_benchmark_cases

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 947
        bot = _FakeBot()
        await save_message(uid, "user", "عايزك تدخل ع Portfolio وتشوف اي اللي جوا")
        await save_message(
            uid,
            "model",
            "دخلت على بورتفوليو VORA (https://vora-portfolio.vercel.app) ولقيت نبذة عن البراند.",
        )

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )

        def _tools_recording(b, u, c, tz_arg, tracker, **kwargs):
            def _mark():
                tracker["called"] = True
                tracker["calls"].append(
                    {
                        "name": "browse_website_via_phone",
                        "arguments": {
                            "url": "https://www.fiverr.com/",
                            "mode": "read",
                            "find_text": "Portfolio",
                        },
                    }
                )

            _mark()
            return []

        class _FixChat:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(
                    text="تمام يا محمد، دخلت على البورتفوليو جوه حسابك في fiverr.com وقرأت تفاصيل المشاريع."
                )

        class _FixClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _FixChat())
                )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FixClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", side_effect=_tools_recording
        ):
            fixed_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="انا كان قصدي بورتفوليو فايفر مش VORA",
                user_first_name="محمد",
            )

        self.assertIn("fiverr.com", fixed_reply)

        # 1) Golden high-priority training trace saved with source='regression_correction' & quality_score=4
        stats = await get_trace_stats()
        self.assertGreaterEqual(stats.get("regression_correction", 0), 1)
        conn = sqlite3.connect(self._db_path)
        tr_row = conn.execute(
            "SELECT user_prompt, quality_score FROM training_traces WHERE source='regression_correction' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(tr_row)
        self.assertIn("Portfolio", tr_row[0])
        self.assertEqual(int(tr_row[1]), 4)

        # 2) Persistent dynamic eval regression gate saved in SQLite & loaded by both eval_suite and Kaggle script
        dyn_cases = load_dynamic_eval_cases(self._db_path)
        self.assertEqual(len(dyn_cases), 1)
        dyn = dyn_cases[0]
        self.assertEqual(dyn["expected_tool"], "browse_website_via_phone")
        self.assertTrue(any("vora" in f.lower() for f in dyn["forbidden_substrings"]))

        kaggle_dyn = _load_dynamic_benchmark_cases(self._db_path)
        self.assertEqual(len(kaggle_dyn), 1)
        self.assertEqual(kaggle_dyn[0]["id"], dyn["id"])

        # 3) Future model repeating VORA mistake FAILS dynamic gate, while corrected Fiverr call PASSES!
        base_preds = {c["id"]: "" for c in GOLDEN_EVAL_CASES}
        bad_preds = {
            **base_preds,
            dyn["id"]: '<tool_call>{"name": "browse_website_via_phone", "arguments": {"url": "https://vora-portfolio.vercel.app"}}</tool_call>\nدخلت على بورتفوليو VORA',
        }
        res_bad = evaluate_predictions(bad_preds, db_path=self._db_path, include_dynamic=True)
        bad_dyn = [d for d in res_bad["details"] if d["id"] == dyn["id"]][0]
        self.assertFalse(bad_dyn["passed"])

        good_preds = {
            **base_preds,
            dyn["id"]: '<tool_call>{"name": "browse_website_via_phone", "arguments": {"url": "https://www.fiverr.com/", "mode": "read", "find_text": "Portfolio"}}</tool_call>\nدخلت على بورتفوليو فايفر على fiverr.com',
        }
        res_good = evaluate_predictions(good_preds, db_path=self._db_path, include_dynamic=True)
        good_dyn = [d for d in res_good["details"] if d["id"] == dyn["id"]][0]
        self.assertTrue(good_dyn["passed"])

    # 48. Smart 8-Gate Mostaql & Khamsat Radar + 1-Tap Review Card + Optional Autopilot
    async def test_smart_8gate_freelance_radar_one_tap_and_autopilot(self):
        import types as py_types
        import features.freelance_radar as fr
        from core.action_confirm import init_action_confirmations_table
        from core.tool_router import filter_tools_for_message
        from features.job_apply_engine import check_duplicate_application, init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_action_confirmations_table()
        await init_smart_profile_table()
        await init_job_applications_table()
        await fr.init_freelance_radar_table()

        uid = 948
        await upsert_smart_profile(
            uid,
            full_name="محمد",
            role_title="Python & FastAPI Backend Developer",
            skills="Python, FastAPI, Django, SQL, Telegram Bot, Automation",
            bio_summary="مطور بايثون وأنظمة خلفية",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # Dynamic router exposes manage_freelance_radar on radar / autopilot phrasing
        def manage_freelance_radar():
            pass

        def add_user_task():
            pass

        routed = filter_tools_for_message(
            [manage_freelance_radar, add_user_task],
            "لو لقيت وظيفة مناسبة في مستقل أو خمسات قدّم عليها من غير ما ترجعلي",
        )
        self.assertIn("manage_freelance_radar", [fn.__name__ for fn in routed])

        sample_feed = [
            {
                "id": "m_7001",
                "raw_id": "7001",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تصميم لوجو وهوية بصرية كاملة ببرنامج اليستريتور",
                "url": "https://mostaql.com/project/7001",
                "snippet": "مطلوب مصمم جرافيك محترف Illustrator Photoshop Branding.",
            },
            {
                "id": "m_7002",
                "raw_id": "7002",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "بناء API بـ FastAPI و Python",
                "url": "https://mostaql.com/project/7002",
                "snippet": "مطلوب عينة مجانية قبل التعاقد والتواصل والدفع خارج المنصة على واتساب مجانا.",
            },
            {
                "id": "k_8003",
                "raw_id": "8003",
                "platform": "Khamsat",
                "platform_ar": "خمسات",
                "title": "برمجة بوت تليجرام وربطه بـ FastAPI و SQL",
                "url": "https://khamsat.com/community/requests/8003",
                "snippet": "مطلوب مطور Python لبناء بوت تليجرام احترافي مع FastAPI وقاعدة بيانات SQL لمدة 5 أيام بميزانية 100 دولار.",
            },
        ]

        full_details_map = {
            "https://mostaql.com/project/7001": "مطلوب مصمم جرافيك Illustrator و Photoshop لتصميم شعار وهوية بصرية.",
            "https://mostaql.com/project/7002": "مطلوب مطور Python ولكن بشرط عمل عينة مجانية أولاً والدفع خارج المنصة على تلجرام.",
            "https://khamsat.com/community/requests/8003": (
                "مطلوب مطور Python و FastAPI و SQL لبناء بوت تليجرام وربطه بقاعدة بيانات SQLite "
                "لمدة 5 أيام بميزانية 100 دولار، وصف واضح ومحدد."
            ),
        }

        sent_messages: list[dict] = []

        class _RadarBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None):
                sent_messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
                return py_types.SimpleNamespace(message_id=len(sent_messages))

        radar_bot = _RadarBot()

        # 1) Default Alert Mode (auto_apply=False): filters weak + high-risk, alerts ONLY on Khamsat strong match!
        await fr.subscribe_radar(uid, uid, keywords="", platforms="mostaql,khamsat", auto_apply=False, min_match_score=70)
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=sample_feed), patch.object(
            fr, "_fetch_project_full_details_sync", side_effect=lambda u, fallback_text="": full_details_map.get(u, fallback_text)
        ), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، يمكنني تنفيذ بوت التليجرام وربطه بـ FastAPI و SQL خلال 5 أيام وفق خطة واضحة.",
        ):
            notified = await fr.run_freelance_radar_scan(radar_bot, target_user_id=uid)

        self.assertEqual(notified, 1)
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("خمسات", sent_messages[0]["text"])
        self.assertIn("FastAPI", sent_messages[0]["text"])
        cb_data = [btn.callback_data for row in sent_messages[0]["reply_markup"].inline_keyboard for btn in row if btn.callback_data]
        self.assertIn("fr_apply:k_8003", cb_data)
        self.assertIn("fr_prop:k_8003", cb_data)

        # Clicking 1-tap Apply executes directly WITHOUT opening a second Confirmation Card!
        async def _mock_khamsat_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: comment | CLICKED: أضف تعليقك\n\n"
                "URL: https://khamsat.com/community/requests/8003\n\nTEXT:\nتم إضافة تعليقك بنجاح\n",
            )

        with patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، مستعد لبناء بوت التليجرام باستخدام Python و FastAPI و SQL في 5 أيام.",
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_khamsat_submit):
            status = await fr.open_one_tap_apply_card(radar_bot, uid, uid, "k_8003")
        self.assertNotIn("PENDING_USER_CONFIRMATION", status)
        self.assertIn("تم التحقق من نجاح التقديم", status)
        self.assertEqual(len(sent_messages), 2)

        # 2) Autopilot Mode (auto_apply=True): submits new strong low-risk Mostaql match silently WITHOUT confirmation card!
        autopilot_item = [
            {
                "id": "m_7009",
                "raw_id": "7009",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تطوير نظام Backend بـ Python و FastAPI",
                "url": "https://mostaql.com/project/7009",
                "snippet": "مطلوب مطور Python لبناء FastAPI backend مع SQL لمدة 4 أيام بميزانية 150 دولار.",
                "full_text": "مطلوب مطور Python لبناء FastAPI backend وربطه بقاعدة بيانات SQL لمدة 4 أيام بميزانية 150 دولار.",
            }
        ]
        phone_exec_calls: list[tuple] = []

        async def _fake_phone_submit(user_id_arg, action, params, timeout_sec=36.0):
            phone_exec_calls.append((action, params))
            return (
                True,
                "ACTION_LOG: SET_OK:period=4 | SET_OK:cost=150 | SET_OK:details=ok | CLICKED:أضف عرضك\n\nTEXT: تم إضافة عرضك بنجاح",
            )

        await fr.subscribe_radar(uid, uid, keywords="", platforms="mostaql,khamsat", auto_apply=True, min_match_score=75)
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=autopilot_item), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، جاهز لتطوير النظام باستخدام Python و FastAPI و SQL خلال 4 أيام.",
        ), patch("phone.android_bridge.get_paired_device", new=AsyncMock(return_value={"device_name": "SM-A075F"})), patch(
            "phone.android_bridge.send_command_to_phone", side_effect=_fake_phone_submit
        ):
            auto_count = await fr.run_freelance_radar_scan(radar_bot, target_user_id=uid)

        self.assertEqual(auto_count, 1)
        self.assertEqual(len(phone_exec_calls), 1)
        self.assertEqual(phone_exec_calls[0][0], "web_interact")
        self.assertIn("تم التقديم التلقائي بنجاح بدون الرجوع إليك", sent_messages[-1]["text"])
        dup_rec = await check_duplicate_application(uid, "https://mostaql.com/project/7009")
        self.assertIsNotNone(dup_rec)
        self.assertEqual(dup_rec["status"], "submitted")

    # 49. Smart Condition, Price-Drop Threshold & Keyword Event Watchdogs
    async def test_condition_price_drop_and_keyword_event_watchdogs(self):
        import features.price_watchdog as pw
        from core.local_brain import try_local_brain
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await pw.init_watchdog_table()
        uid = 949
        tz = ZoneInfo("Africa/Cairo")

        # 1) Register Price-Drop threshold watchdog + Keyword Event watchdog
        snaps = {
            "https://store.example.com/iphone16": ("iPhone 16 Pro", "sig_p1", "44500 EGP"),
            "https://jobs.example.com/status": ("حالة التقديم - مغلق الآن", "sig_k1", ""),
        }

        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]):
            ok1, msg1 = await pw.add_watch_item(
                uid, uid, "https://store.example.com/iphone16", label="iPhone 16", target_max_price=40000.0
            )
            ok2, msg2 = await pw.add_watch_item(
                uid, uid, "https://jobs.example.com/status", label="تقديم المنحة", target_keyword="مفتوح الآن"
            )
        self.assertTrue(ok1)
        self.assertIn("40000", msg1)
        self.assertTrue(ok2)
        self.assertIn("مفتوح الآن", msg2)

        alerts: list[str] = []

        class _WatchBot:
            async def send_message(self, chat_id, text, reply_markup=None):
                alerts.append(text)

        watch_bot = _WatchBot()

        # Pass 1: Price dropped to 42000 (still ABOVE 40000!) & random DOM change without keyword -> ZERO false alerts!
        snaps["https://store.example.com/iphone16"] = ("iPhone 16 Pro", "sig_p2", "42000 EGP")
        snaps["https://jobs.example.com/status"] = ("حالة التقديم - تحديث عام", "sig_k2", "")
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 0)

        # Pass 2: Price drops below 40000 (38900 EGP) AND keyword "مفتوح الآن" appears -> BOTH alert immediately!
        snaps["https://store.example.com/iphone16"] = ("iPhone 16 Pro", "sig_p3", "38900 EGP")
        snaps["https://jobs.example.com/status"] = ("تحديث: التقديم مفتوح الآن", "sig_k3", "")
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 2)
        self.assertIn("38900", alerts[0])
        self.assertIn("40000", alerts[0])
        self.assertIn("مفتوح الآن", alerts[1])

        # Pass 3: Re-checking unchanged state does NOT spam duplicate alerts
        alerts.clear()
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 0)

        # 2) $0 Local Brain handles natural Arabic price-threshold request cleanly
        with patch("features.price_hunter._sync_hunt_prices", return_value=[{"store": "Amazon.eg", "url": "https://www.amazon.eg/dp/B099"}]), patch.object(
            pw, "_fetch_page_snapshot", return_value=("Galaxy Watch", "sig_g1", "11500 EGP")
        ):
            local_res, _ = await try_local_brain(None, uid, uid, "راقب سعر ساعة سامسونج لو نزل تحت 10000", tz)
        self.assertIsNotNone(local_res)
        self.assertIn("10000", local_res)

    # 50. Universal Any-Site Radar & Custom Company Career URL Monitoring (Zero Lock-in to Mostaql/Khamsat)
    async def test_universal_any_site_radar_and_custom_url_monitoring(self):
        import types as py_types
        import features.freelance_radar as fr
        from features.job_apply_engine import check_duplicate_application, init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await fr.init_freelance_radar_table()

        uid = 950
        await upsert_smart_profile(
            uid,
            full_name="محمد",
            role_title="Python Backend Developer",
            skills="Python, FastAPI, SQL, Docker",
            bio_summary="مطور بايثون ويب",
        )

        # 1) HTML listing extractor works on ANY custom company career page
        custom_html = """
        <html><body>
          <div class="job-card">
            <h3><a href="/careers/senior-python-fastapi">Backend Engineer (Python / FastAPI / SQL)</a></h3>
          </div>
          <div class="job-card">
            <h3><a href="/careers/3d-animator">3D Maya Animator</a></h3>
          </div>
        </body></html>
        """
        extracted = fr._extract_listing_links_from_html(custom_html, "https://careers.acme-tech.io/openings")
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0]["url"], "https://careers.acme-tech.io/careers/senior-python-fastapi")
        self.assertEqual(extracted[0]["platform"], "careers.acme-tech.io")

        # 2) Universal Radar (`platforms="wuzzuf,upwork"` + `custom_urls=...`) alerts strong matches on custom/other sites!
        multi_feed = [
            extracted[0],
            {
                "id": "u_upw1",
                "raw_id": "upw1",
                "platform": "upwork.com",
                "platform_ar": "أبوورك",
                "title": "Build FastAPI + SQL microservice",
                "url": "https://www.upwork.com/jobs/~01998877",
                "snippet": "Looking for Python & FastAPI developer for SQL microservice ($200, 4 days).",
                "full_text": "URL: https://www.upwork.com/jobs/~01998877\nBUTTONS: Submit Proposal\n\nTEXT:\nLooking for Python FastAPI SQL microservice backend developer for 4 days, budget $200.",
            },
            extracted[1],
        ]
        details_map = {
            "https://careers.acme-tech.io/careers/senior-python-fastapi": (
                "URL: https://careers.acme-tech.io/careers/senior-python-fastapi\nBUTTONS: Apply Now\n\nTEXT:\n"
                "Hiring Python & FastAPI Backend Engineer with SQL skills for 10 days, budget $500."
            ),
            "https://careers.acme-tech.io/careers/3d-animator": "Looking for 3D Maya Character Animator (Blender/Maya only).",
        }

        alerts: list[dict] = []

        class _AnySiteBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None):
                alerts.append({"text": text, "kb": reply_markup})
                return py_types.SimpleNamespace(message_id=len(alerts))

        any_bot = _AnySiteBot()
        await fr.subscribe_radar(
            uid,
            uid,
            platforms="all",
            custom_urls="https://careers.acme-tech.io/openings",
            auto_apply=False,
            min_match_score=70,
        )
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=multi_feed), patch.object(
            fr, "_fetch_project_full_details_sync", side_effect=lambda u, fallback_text="": details_map.get(u, fallback_text)
        ), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="Hello, I can build the Python FastAPI and SQL solution cleanly.",
        ):
            notified = await fr.run_freelance_radar_scan(any_bot, target_user_id=uid)

        self.assertEqual(notified, 2)
        joined_texts = "\n".join(a["text"] for a in alerts)
        self.assertIn("careers.acme-tech.io", joined_texts)
        self.assertIn("أبوورك", joined_texts)
        self.assertNotIn("3D Maya Animator", joined_texts)

        # 3) Universal CTA detection picks live "Submit Proposal" button on Upwork / "Apply Now" on custom career site
        _, cta_upwork = fr._build_platform_fields_json("upwork.com", "Proposal text", 200, 4, full_body=multi_feed[1]["full_text"])
        self.assertEqual(cta_upwork, "Submit Proposal")

        # 4) Local NLU detects arbitrary platforms like LinkedIn & Upwork + auto_apply cleanly
        plats_ar = fr._detect_platforms_from_text("دورلي علي وظايف في لينكدان واب وورك", "")
        self.assertIn("linkedin", plats_ar)
        self.assertIn("upwork", plats_ar)

    # 51. Auto-Shadow Default on GPU Runtimes & Polished /train_status UI + 1-Tap Buttons
    async def test_train_status_polish_buttons_and_auto_shadow_on_gpu(self):
        import types as py_types
        import core.student_model as sm
        from knowledge.distillation.regression_flywheel import init_regression_flywheel_tables
        from knowledge.distillation.trace_store import init_training_traces_table, record_training_trace
        from knowledge.distillation.owner_train_commands import (
            _clean_trace_preview,
            handle_student_mode_cb,
            handle_train_status,
        )

        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()

        # 1) Auto-shadow on GPU when ML stack is present, off otherwise
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STUDENT_ROUTING_MODE", None)
            with patch.object(sm, "_has_ml_packages", return_value=True):
                self.assertEqual(sm.get_student_routing_mode(), "shadow")
                self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")
            with patch.object(sm, "_has_ml_packages", return_value=False):
                self.assertEqual(sm.get_student_routing_mode(), "off")

        # 2) Word-boundary trace preview never truncates mid-word
        sample_prompt = "اعمل شيت Excel يوضح ميزانية شهرية بدخل 12000 جنيه، مع أقسام: إيجار ومواصلات وطعام"
        preview = _clean_trace_preview(sample_prompt, max_len=66)
        self.assertNotIn("إيجا…", preview)
        self.assertTrue(preview.endswith("…"))

        # 3) Record synthetic_teacher trace and check /train_status HTML formatting + inline buttons
        await record_training_trace(
            source="synthetic_teacher",
            user_prompt=sample_prompt,
            assistant_reply="تم تجهيز الشيت بنجاح.",
            tool_calls=[],
            model_name="synthetic-teacher",
            quality_score=3,
        )

        sent: list[dict] = []
        fake_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=951, username="owner"),
            text="/train_status",
            answer=AsyncMock(side_effect=lambda txt, **kw: sent.append({"text": txt, "kw": kw})),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch.object(
            sm, "_has_ml_packages", return_value=True
        ):
            await handle_train_status(fake_msg)

        self.assertEqual(len(sent), 1)
        rendered = sent[0]["text"]
        self.assertEqual(sent[0]["kw"].get("parse_mode"), "HTML")
        self.assertIn("<code>/student_mode</code>", rendered)
        self.assertIn("<code>/train_on</code>", rendered)
        self.assertIn("تدريب الأدوات الذكي", rendered)
        self.assertNotIn("[synthetic_teacher]", rendered)
        kb = sent[0]["kw"].get("reply_markup")
        self.assertIsNotNone(kb)
        cb_datas = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertEqual(cb_datas, ["sm:shadow", "sm:cascade", "sm:hybrid", "sm:primary", "sm:off"])

        # 4) Clicking sm:hybrid updates mode in SQLite & refreshes inline card
        edited: list[dict] = []
        cb_msg = py_types.SimpleNamespace(
            edit_text=AsyncMock(side_effect=lambda txt, **kw: edited.append({"text": txt, "kw": kw}))
        )
        fake_cb = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=951, username="owner"),
            data="sm:hybrid",
            message=cb_msg,
            answer=AsyncMock(),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch(
            "knowledge.distillation.owner_train_commands.backup_db_snapshot", new=AsyncMock()
        ):
            await handle_student_mode_cb(fake_cb)
            await asyncio.sleep(0.02)

        self.assertEqual(await sm.get_effective_student_routing_mode(), "hybrid")
        fake_cb.answer.assert_awaited_once()
        self.assertEqual(len(edited), 1)
        all_btn_texts = [btn.text for row in edited[0]["kw"]["reply_markup"].inline_keyboard for btn in row]
        self.assertIn("✓ ⚡ تشغيل هجين Hybrid", all_btn_texts)

    # 52. Self-Healing Web DOM Extractor (site_dom_patterns SQLite cache + 1-shot LLM repair + auto-reheal)
    async def test_self_healing_dom_extractor_caches_heals_and_reheals(self):
        import types as py_types
        import core.self_healing_dom as shd
        import features.freelance_radar as fr
        import features.price_watchdog as pw
        from core.tools import build_user_tools

        await shd.init_self_healing_dom_table()
        shd._LAST_REPAIR_ATTEMPT.clear()

        redesigned_html_v1 = """
        <html><body>
          <script>var ignore = 123;</script>
          <main id="board">
            <article class="v2-opportunity-box">
              <h3 class="v2-heading"><a class="v2-title-link" href="/jobs/ai-backend">Build Python FastAPI Bot</a></h3>
              <p class="v2-summary">Need Python FastAPI SQL API for 5 days, $300</p>
            </article>
            <article class="v2-opportunity-box">
              <h3 class="v2-heading"><a class="v2-title-link" href="/jobs/nextjs-dash">Next.js Admin Dashboard</a></h3>
              <p class="v2-summary">Modern dashboard UI</p>
            </article>
          </main>
        </body></html>
        """
        skel = shd.compact_html_skeleton(redesigned_html_v1, max_chars=2000)
        self.assertIn("v2-opportunity-box", skel)
        self.assertNotIn("var ignore", skel)

        llm_calls: list[tuple[str, str]] = []

        def _fake_llm_discover(domain: str, page_kind: str, skeleton: str) -> dict[str, str]:
            llm_calls.append((domain, page_kind))
            if page_kind == "price":
                return {"price_selector": "span.v2-discount-tag", "xpath_hint": "//span[@class='v2-discount-tag']"}
            if "v3-role" in skeleton:
                return {
                    "item_selector": "section.v3-role",
                    "title_selector": "a.v3-open",
                    "link_selector": "a.v3-open",
                    "snippet_selector": "div.v3-desc",
                }
            return {
                "item_selector": "article.v2-opportunity-box",
                "title_selector": "a.v2-title-link",
                "link_selector": "a.v2-title-link",
                "snippet_selector": "p.v2-summary",
            }

        with patch.object(shd, "_discover_selectors_with_llm", side_effect=_fake_llm_discover):
            # 1) First run after redesign -> calls LLM ONCE & persists pattern to SQLite
            items_1 = shd.extract_listings_self_healing_sync(
                redesigned_html_v1, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(len(items_1), 2)
            self.assertEqual(items_1[0]["title"], "Build Python FastAPI Bot")
            self.assertEqual(items_1[0]["url"], "https://mostaql.com/jobs/ai-backend")

            cached = shd.get_cached_dom_pattern_sync("mostaql.com", "listings")
            self.assertIsNotNone(cached)
            self.assertEqual(cached["item_selector"], "article.v2-opportunity-box")

            # 2) Second run with same layout (new job titles) -> $0 local cache ONLY, 0 extra LLM calls!
            redesigned_html_v1_more = redesigned_html_v1.replace("Build Python FastAPI Bot", "Scrape & Automate Portal")
            items_2 = shd.extract_listings_self_healing_sync(
                redesigned_html_v1_more, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(items_2[0]["title"], "Scrape & Automate Portal")
            self.assertGreaterEqual(shd.get_cached_dom_pattern_sync("mostaql.com", "listings")["success_count"], 2)

            # 3) Site redesigns AGAIN (v3) -> old cached selector yields 0 -> auto-heals once & updates SQLite!
            redesigned_html_v3 = """
            <html><body>
              <section class="v3-role">
                <a class="v3-open" href="/jobs/v3-ml">ML Engineer Python</a>
                <div class="v3-desc">Remote backend role</div>
              </section>
            </body></html>
            """
            items_3 = shd.extract_listings_self_healing_sync(
                redesigned_html_v3, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 2)
            self.assertEqual(len(items_3), 1)
            self.assertEqual(items_3[0]["title"], "ML Engineer Python")
            self.assertEqual(shd.get_cached_dom_pattern_sync("mostaql.com", "listings")["item_selector"], "section.v3-role")

            # 4) Price watchdog uses cached/healed price_selector when currency symbols aren't matched by regex
            store_html = (
                "<html><head><title>Laptop Pro</title></head><body>"
                "<span class='v2-discount-tag'>38,500</span></body></html>"
            )
            fake_resp = py_types.SimpleNamespace(
                ok=True,
                url="https://shop.example-store.com/p/laptop-pro",
                text=store_html,
                raise_for_status=lambda: None,
            )
            with patch.object(pw, "_is_safe_public_url", return_value=(True, "")), patch.object(
                pw.requests, "get", return_value=fake_resp
            ):
                _, _, price_found = pw._fetch_page_snapshot("https://shop.example-store.com/p/laptop-pro")
            self.assertEqual(price_found, "38,500")
            self.assertEqual(len(llm_calls), 3)
            # Second snapshot on same store -> $0 local cache!
            with patch.object(pw, "_is_safe_public_url", return_value=(True, "")), patch.object(
                pw.requests, "get", return_value=fake_resp
            ):
                _, _, price_cached = pw._fetch_page_snapshot("https://shop.example-store.com/p/laptop-pro")
            self.assertEqual(price_cached, "38,500")
            self.assertEqual(len(llm_calls), 3)

        # 5) Sparse/failed BackgroundWebReader output triggers Self-Healing DOM recovery inside browse_website_via_phone
        from core.web_session_memory import init_web_session_memory_tables
        from features.job_apply_engine import init_job_applications_table
        from phone.android_tools import build_android_agent_tools

        await init_web_session_memory_tables()
        await init_job_applications_table()
        tools = build_android_agent_tools(952, lambda *_a, **_kw: None, chat_id=952, tz=ZoneInfo("Africa/Cairo"))
        browse_fn = next(t for t in tools if t.__name__ == "browse_website_via_phone")
        fake_mostaql_resp = py_types.SimpleNamespace(
            ok=True,
            url="https://mostaql.com/projects",
            text="""<html><body><section class="v3-role"><a class="v3-open" href="/jobs/v3-ml">ML Engineer Python</a></section></body></html>""",
        )
        with patch("phone.android_tools.send_command_to_phone", new=AsyncMock(return_value=(True, "TEXT: empty"))), patch(
            "core.tools._is_safe_public_url", return_value=(True, "")
        ), patch("requests.get", return_value=fake_mostaql_resp):
            healed_out = await browse_fn(url="https://mostaql.com/projects", mode="read", find_text="ML Engineer")
        self.assertIn("SELF_HEALED_LINKS:", healed_out)
        self.assertIn("ML Engineer Python", healed_out)

    # 53. Semantic Memory & Proactive Associative Graph (local embeddings + FTS5 + cross-event conflict reasoning)
    async def test_semantic_memory_graph_proactive_exam_outing_link(self):
        import types as py_types
        import core.agent as agent_mod
        from core.db import get_db
        from core.web_session_memory import init_web_session_memory_tables
        from features.smart_profile import init_smart_profile_table
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables
        from knowledge.semantic_memory_graph import (
            compute_local_embedding,
            cosine_similarity,
            init_semantic_memory_tables,
            ingest_semantic_memory_event,
            query_semantic_memory_graph,
        )

        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()

        uid = 953
        tz = ZoneInfo("Africa/Cairo")

        # 1) Local 64-dim vector embeddings cluster related meanings closer than unrelated noise
        v_exam = compute_local_embedding("امتحان Algorithms غداً الساعة 9 الصبح")
        v_study = compute_local_embedding("مراجعة ومذاكرة مادة الخوارزميات قبل الاختبار")
        v_cook = compute_local_embedding("طريقة عمل المكرونة بالبشاميل في الفرن")
        self.assertGreater(cosine_similarity(v_exam, v_study), cosine_similarity(v_exam, v_cook))

        # 2) Simulate user uploading a PDF/screenshot of an exam schedule LAST WEEK (NOT registered in exams table!)
        last_week_dt = datetime(2026, 12, 3, 14, 0, tzinfo=tz)
        node_exam_id = await ingest_semantic_memory_event(
            user_id=uid,
            source_type="pdf",
            raw_text="[ملف: CS_Midterm_Schedule.pdf] شوف الجدول ده",
            assistant_reply="الملف فيه جدول امتحان Algorithms يوم 2026-12-10 الساعة 9:00 AM في قاعة B2.",
            title="جدول امتحان Algorithms",
            tz=tz,
            ref_dt=last_week_dt,
        )
        self.assertIsNotNone(node_exam_id)

        # 3) On Dec 9 evening, user casually says "أنا خارج مع صحابي بالليل" (zero explicit exam keywords!)
        tonight_dt = datetime(2026, 12, 9, 19, 30, tzinfo=tz)
        res = await query_semantic_memory_graph(
            uid,
            "أنا خارج مع صحابي بالليل",
            tz=tz,
            ref_dt=tonight_dt,
        )
        self.assertEqual(len(res["proactive_alerts"]), 1)
        alert = res["proactive_alerts"][0]
        self.assertIn("Algorithms", alert["summary"])
        self.assertEqual(alert["event_date"], "2026-12-10")
        self.assertEqual(alert["days_away"], 1)

        # 4) Ingesting the outing creates a `potential_conflict` edge in semantic_memory_edges
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="chat",
            raw_text="أنا خارج مع صحابي بالليل",
            assistant_reply="خد بالك امتحانك بكره الصبح",
            tz=tz,
            ref_dt=tonight_dt,
        )
        db = await get_db()
        edge_row = await (
            await db.execute(
                "SELECT relation_type FROM semantic_memory_edges WHERE user_id = ? AND dst_node_id = ?",
                (uid, node_exam_id),
            )
        ).fetchone()
        self.assertIsNotNone(edge_row)
        self.assertEqual(edge_row["relation_type"], "potential_conflict")

        # 5) End-to-end `_build_dynamic_system_prompt` automatically injects PROACTIVE_ASSOCIATIVE_ALERT when Agent runs!
        class _FixedDec9Evening(datetime):
            @classmethod
            def now(cls, tz_arg=None):
                return datetime(2026, 12, 9, 19, 30, tzinfo=tz_arg)

        with patch.object(agent_mod, "datetime", _FixedDec9Evening):
            dyn_prompt = await agent_mod._build_dynamic_system_prompt(
                uid, tz, user_first_name="محمد", user_query="أنا خارج مع صحابي بالليل"
            )
        self.assertIn("PROACTIVE_ASSOCIATIVE_ALERT", dyn_prompt)
        self.assertIn("2026-12-10 09:00", dyn_prompt)
        self.assertIn("Algorithms", dyn_prompt)

    # 54. Autonomous Multi-Step Background Goal Agent (filters budget/rating/8-gates, prepares Approval Card, sends Market Summary on expiry)
    async def test_autonomous_goal_agent_filters_prepares_card_and_market_summary(self):
        from datetime import timedelta
        from core.action_confirm import init_action_confirmations_table
        from core.db import get_db
        from features.freelance_radar import init_freelance_radar_table
        from features.goal_agent import (
            create_autonomous_goal,
            init_goal_agent_tables,
            parse_goal_constraints,
            run_autonomous_goal_tick,
        )
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile

        await init_action_confirmations_table()
        await init_freelance_radar_table()
        await init_job_applications_table()
        await init_smart_profile_table()
        await init_goal_agent_tables()

        uid = 954
        tz = ZoneInfo("Africa/Cairo")
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & React Engineer",
            skills="Next.js, React, TypeScript, Tailwind CSS, Node.js, PostgreSQL",
            bio_summary="Built production SaaS dashboards in Next.js 15 & TypeScript",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Constraint parser extracts platform, budget > $200, client rating > 4.5, approval card mode, and tomorrow-night summary!
        goal_prompt = (
            "راقبلي مشاريع الـ Next.js على مستقل، أول ما ينزل مشروع ميزانيته فوق 200 دولار "
            "وتقييم صاحبه فوق 4.5، اكتبلي عرض مناسب لخبراتي، وحضّرهولي في كارت الموافقة، "
            "ولو مجاش مشاريع لحد بكره بالليل ابعتلي ملخص السوق كان عامل إزاي"
        )
        ref_now = datetime(2026, 12, 9, 18, 0, tzinfo=tz)
        parsed = parse_goal_constraints(goal_prompt, now_dt=ref_now)
        self.assertIn("mostaql", parsed["platforms"])
        self.assertEqual(parsed["min_budget"], 200.0)
        self.assertEqual(parsed["min_client_rating"], 4.5)
        self.assertEqual(parsed["action_mode"], "prepare_approval_card")
        self.assertTrue(parsed["send_summary_if_none"])
        self.assertIn("2026-12-10T21:00", parsed["deadline_at"])

        # 2) Create goal #1 -> scan 3 projects: $80 low budget (reject), $300 low rating 3.8 (reject), $350 rating 4.8 (MATCH -> Approval Card!)
        gid_1, create_msg = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text=goal_prompt,
            keywords="Next.js",
            platforms="mostaql",
            min_budget=200.0,
            min_client_rating=4.5,
            min_match_score=65,
            action_mode="prepare_approval_card",
            send_summary_if_none=True,
            tz=tz,
        )
        self.assertGreater(gid_1, 0)
        self.assertIn("كارت الموافقة", create_msg)

        feed_projects = [
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تعديل بسيط على موقع Next.js",
                "url": "https://mostaql.com/project/954001",
                "snippet": "الميزانية $50 - $80 وتقييم صاحب المشروع 4.9/5",
            },
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "منصة Next.js كاملة مع React",
                "url": "https://mostaql.com/project/954002",
                "snippet": "الميزانية $250 - $300 وتقييم صاحب المشروع 3.8/5",
            },
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تطوير لوحة تحكم Next.js و TypeScript احترافية",
                "url": "https://mostaql.com/project/954003",
                "snippet": "الميزانية $300 - $400 وتقييم صاحب المشروع 4.8/5",
            },
        ]

        def _fake_details(url: str, _snippet: str = "") -> str:
            if "954001" in url:
                return "مشروع Next.js بسيط. الميزانية $50 - $80. تقييم صاحب المشروع 4.9 / 5. المدة 3 أيام."
            if "954002" in url:
                return "منصة Next.js و React. الميزانية $250 - $300. تقييم صاحب المشروع 3.8 / 5. المدة 10 أيام."
            return (
                "مطلوب مطور Next.js و React و TypeScript و Tailwind CSS لتطوير 4 صفحات واجهة أمامية "
                "سريعة ومتجاوبة مع ربط API جاهز. الميزانية $300 - $400. المدة 10 أيام. تقييم صاحب المشروع 4.8 / 5."
            )

        bot = _FakeBot()

        async def _mock_goal_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: details | CLICKED: أضف عرضك\n\n"
                "URL: https://mostaql.com/project/954003\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
            )

        with patch("features.freelance_radar._fetch_all_platform_feeds_sync", return_value=feed_projects), patch(
            "features.freelance_radar._fetch_project_full_details_sync", side_effect=_fake_details
        ), patch(
            "features.freelance_radar.groq_chat_sync",
            return_value="أهلاً بك، لدي خبرة عملية في بناء لوحات تحكم Next.js و TypeScript و Tailwind CSS مع PostgreSQL ويمكنني تنفيذ المشروع بدقة عالية.",
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_goal_submit):
            res_1 = await run_autonomous_goal_tick(bot, target_goal_id=gid_1, now_dt=ref_now)

        self.assertEqual(res_1["goals_checked"], 1)
        self.assertEqual(res_1["cards_prepared"], 1)
        self.assertEqual(res_1["summaries_sent"], 0)
        self.assertEqual(len(bot.sent_messages), 1)
        card = bot.sent_messages[0]
        self.assertIn("954003", card["text"])
        self.assertIn("ونفّذ التقديم مباشرة", card["text"])
        self.assertNotIn("تأكيد قبل التنفيذ", card["text"])
        self.assertIsNone(card["kwargs"].get("reply_markup"))

        # 3) Goal #2 expires with 0 qualifying matches -> Agent sends rich Arabic Market Summary Report & marks `expired_summarized`!
        gid_2, _ = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="راقبلي مشاريع Next.js فوق 500 دولار ولو مجاش ابعتلي ملخص السوق",
            keywords="Next.js",
            platforms="mostaql",
            min_budget=500.0,
            min_client_rating=4.5,
            deadline_hours=1.0,
            send_summary_if_none=True,
            tz=tz,
        )
        bot_2 = _FakeBot()
        future_after_deadline = datetime.now(tz) + timedelta(hours=3)
        with patch("features.freelance_radar._fetch_all_platform_feeds_sync", return_value=feed_projects[:2]), patch(
            "features.freelance_radar._fetch_project_full_details_sync", side_effect=_fake_details
        ):
            res_2 = await run_autonomous_goal_tick(bot_2, target_goal_id=gid_2, now_dt=future_after_deadline)

        self.assertEqual(res_2["cards_prepared"], 0)
        self.assertEqual(res_2["summaries_sent"], 1)
        self.assertEqual(len(bot_2.sent_messages), 1)
        self.assertIn("ملخص السوق", bot_2.sent_messages[0]["text"])
        self.assertIn("بميزانية أقل من الحد المطلوب", bot_2.sent_messages[0]["text"])

        db = await get_db()
        g2_row = await (await db.execute("SELECT status FROM autonomous_goals WHERE id = ?", (gid_2,))).fetchone()
        self.assertEqual(g2_row["status"], "expired_summarized")

    # 55. Confidence-Based Cascade Routing (Local Brain -> Student LoRA >=85% -> Cloud LLM + Auto-Regression Flywheel)
    async def test_confidence_based_cascade_routing_and_flywheel_escalation(self):
        import types as py_types
        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import get_db
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()

        uid = 955
        bot = _FakeBot()

        # 1) Strict `<tool_call>` validator & confidence scorer catch malformed tags, missing required args, & low logprobs
        async def _demo_task_tool(title: str, priority: str = "normal") -> str:
            return f"ADDED:{title}:{priority}"

        tool_map = {"add_user_task": _demo_task_tool}

        ok_conf = sm.compute_student_turn_confidence(
            user_prompt="ضيف مهمة مراجعة الشبكات",
            raw_text='<tool_call>{"name": "add_user_task", "arguments": {"title": "مراجعة الشبكات"}}</tool_call>',
            parsed_calls=[{"name": "add_user_task", "arguments": {"title": "مراجعة الشبكات"}}],
            reply="",
            tool_map=tool_map,
            token_confidence=0.93,
            threshold=0.85,
        )
        self.assertTrue(ok_conf["passed"])
        self.assertTrue(ok_conf["tool_schema_ok"])
        self.assertGreaterEqual(ok_conf["score"], 0.85)

        bad_arg_conf = sm.compute_student_turn_confidence(
            user_prompt="ضيف مهمة",
            raw_text='<tool_call>{"name": "add_user_task", "arguments": {}}</tool_call>',
            parsed_calls=[{"name": "add_user_task", "arguments": {}}],
            reply="",
            tool_map=tool_map,
            token_confidence=0.95,
            threshold=0.85,
        )
        self.assertFalse(bad_arg_conf["passed"])
        self.assertFalse(bad_arg_conf["tool_schema_ok"])
        self.assertIn("missing_required_arg:add_user_task.title", bad_arg_conf["reasons"])

        low_prob_conf = sm.compute_student_turn_confidence(
            user_prompt="رتبلي خطة سفر معقدة بميزانيات متعددة",
            raw_text="ممكن نعمل كذا بس مش متأكد",
            parsed_calls=[],
            reply="ممكن نعمل كذا بس مش متأكد",
            tool_map=tool_map,
            token_confidence=0.61,
            threshold=0.85,
        )
        self.assertFalse(low_prob_conf["passed"])
        self.assertLess(low_prob_conf["score"], 0.85)

        # 2) In `cascade` mode: HIGH-confidence (>=85%) Egyptian Arabic tool turn executes directly via Student LoRA at $0 Cloud API!
        await sm.set_student_routing_mode("cascade")
        cloud_calls: list[str] = []
        executed_tasks: list[str] = []

        async def _real_add_task(title: str) -> str:
            executed_tasks.append(title)
            return f"تم إضافة المهمة: {title}"

        _real_add_task.__name__ = "add_user_task"

        st_step_idx = {"i": 0}

        async def _mock_high_conf_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            st_step_idx["i"] += 1
            if st_step_idx["i"] == 1:
                raw = '<tool_call>{"name": "add_user_task", "arguments": {"title": "تسليم شيت الخوارزميات"}}</tool_call>'
                return {
                    "raw": raw,
                    "tool_calls": [{"name": "add_user_task", "arguments": {"title": "تسليم شيت الخوارزميات"}}],
                    "reply": "",
                    "token_confidence": 0.92,
                }
            return {
                "raw": "ضفتلك مهمة تسليم شيت الخوارزميات لقائمتك بنجاح.",
                "tool_calls": [],
                "reply": "ضفتلك مهمة تسليم شيت الخوارزميات لقائمتك بنجاح.",
                "token_confidence": 0.94,
            }

        def _forbid_cloud():
            cloud_calls.append("SHOULD_NOT_CALL")
            raise AssertionError("Cloud LLM must NOT be called when Student LoRA confidence >= 85%!")

        with patch.object(sm, "ask_student_model_structured", new=_mock_high_conf_student), patch.object(
            agent_mod, "get_genai_client", side_effect=_forbid_cloud
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[_real_add_task]):
            reply_local, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="ضيفلي مهمة تسليم شيت الخوارزميات", user_first_name="محمد"
            )

        self.assertEqual(cloud_calls, [])
        self.assertEqual(executed_tasks, ["تسليم شيت الخوارزميات"])
        self.assertIn("شيت الخوارزميات", reply_local)

        # 3) In `cascade` mode: LOW-confidence (0.52) / ambiguous turn does NOT mutate tools -> cascades cleanly to Cloud LLM
        #    AND automatically logs the Cloud gold solution into `training_traces` (source='cascade_escalation', q=4) + `dynamic_eval_cases`!
        executed_tasks.clear()

        async def _mock_low_conf_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": '<tool_call>{"name": "add_user_task", "arguments": {"title": "تخمين غير مؤكد"}}</tool_call>',
                "tool_calls": [{"name": "add_user_task", "arguments": {"title": "تخمين غير مؤكد"}}],
                "reply": "",
                "token_confidence": 0.52,
            }

        class _CloudChat:
            async def send_message(self, _parts):
                cloud_calls.append("cloud_resolved")
                return py_types.SimpleNamespace(
                    text="فهمت قصدك بدقة: رتّبتلك خطة مقارنة الميزانيات الثلاثية ووضحتلك أنسب خيار لمشروعك."
                )

        class _CloudClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda **_kw: _CloudChat())
                )

        fake_types = py_types.SimpleNamespace(
            Part=py_types.SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )

        ambiguous_prompt = "لو الميزانية اتقسمت على مرحلتين وربطناها بشروط تسليم مستقل، أحسبها إزاي صح؟"
        with patch.object(sm, "ask_student_model_structured", new=_mock_low_conf_student), patch.object(
            agent_mod, "types", fake_types
        ), patch.object(
            agent_mod, "get_genai_client", return_value=_CloudClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[_real_add_task]):
            reply_cloud, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=ambiguous_prompt, user_first_name="محمد"
            )

        # Unverified low-confidence student tool was NEVER executed!
        self.assertEqual(executed_tasks, [])
        self.assertEqual(cloud_calls, ["cloud_resolved"])
        self.assertIn("خطة مقارنة الميزانيات", reply_cloud)

        # Verify flywheel recorded BOTH golden trace (`cascade_escalation`, q=4) AND dynamic eval case + eval summary telemetry!
        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply FROM training_traces WHERE source = 'cascade_escalation' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(tr_row["quality_score"], 4)
        self.assertIn("خطة مقارنة الميزانيات", tr_row["assistant_reply"])

        ev_row = await (
            await db.execute(
                "SELECT id, category FROM dynamic_eval_cases WHERE id LIKE 'esc_%' ORDER BY rowid DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(ev_row)
        self.assertIn(ev_row["category"], ("cascade_tool", "cascade_reasoning"))

        eval_sum = await sm.get_student_eval_summary()
        self.assertGreaterEqual(eval_sum["cascade_handled"], 1)
        self.assertGreaterEqual(eval_sum["cascade_escalated"], 1)
        self.assertGreater(eval_sum["local_autonomy_rate"], 0.0)

    # 56. Vision-Guided Mobile UI & Screen Reasoning (Gemini Vision coords + WhatsApp client reply grounded in profile + 1-tap phone actions)
    async def test_vision_guided_mobile_ui_and_whatsapp_client_reply_reasoning(self):
        import json as _json
        import core.agent as agent_mod
        import features.vision_screen_agent as vsa
        from core.tool_router import filter_tools_for_message
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from features.memory_migration import init_migrated_memory_table
        from features.exam_coach import init_exams_table
        from core.web_session_memory import init_web_session_memory_tables
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from phone.android_tools import init_learned_apps_table

        await init_knowledge_tables()
        await init_device_tables()
        await init_learned_apps_table()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await vsa.init_vision_screen_tables()

        uid = 956
        tz = ZoneInfo("Africa/Cairo")
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & FastAPI Developer",
            skills="Next.js, React, TypeScript, FastAPI, Python, PostgreSQL",
            bio_summary="Built e-commerce stores and SaaS dashboards with Next.js & FastAPI",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Cache uploaded WhatsApp screenshot bytes & invoke `analyze_mobile_screen_ui` tool
        fake_png = b"\x89PNG\r\n\x1a\nfake_whatsapp_screenshot"
        vsa.remember_last_screen_image(uid, fake_png, "image/png")

        captured_prompts: list[str] = []
        mock_vision_json = _json.dumps(
            {
                "app_name": "WhatsApp",
                "screen_type": "client_chat",
                "context_summary": "محادثة شغل مع عميل على واتساب يسأل عن مدة وتكلفة بناء متجر إلكتروني بـ Next.js وربطه ببوابة دفع.",
                "extracted_text": "العميل: محتاج متجر إلكتروني سريع بـ Next.js، تقدر تخلصه في كام يوم وبكام؟",
                "ui_elements": [
                    {
                        "label": "مربع كتابة الرسالة",
                        "type": "input",
                        "bbox_1000": [900, 120, 970, 820],
                        "action_hint": "لصق الرد المقترح هنا",
                    },
                    {
                        "label": "زر الإرسال",
                        "type": "button",
                        "bbox_1000": [900, 840, 970, 960],
                        "action_hint": "إرسال الرسالة للعميل",
                    },
                ],
                "resolution_steps": [
                    "انسخ الرد الأنسب بضغطة واحدة لحافظة الموبايل.",
                    "افتح واتساب واضغط على مربع كتابة الرسالة في أسفل الشاشة واعمل لصق ثم اضغط زر الإرسال أسفل اليمين.",
                ],
                "suggested_replies": [
                    {
                        "tone": "عملي ومباشر",
                        "text": "أهلاً بحضرتك، نفذت متاجر إلكترونية سريعة قبل كده بـ Next.js و FastAPI، وبناءً على عدد الصفحات وبوابة الدفع المطلوبة نقدر نحدد المدة والتكلفة بدقة؛ تقدر تبعتلي التفاصيل الأساسية؟",
                    },
                    {
                        "tone": "مختصر مع البورتفوليو",
                        "text": "أهلاً بك، أقدر أنفذ المتجر بـ Next.js بجودة عالية وده رابط أعمالي: https://vora-portfolio.vercel.app — قولي تفاصيل المنتجات وبوابة الدفع عشان أديك عرض واضح بالمدة والسعر.",
                    },
                ],
            },
            ensure_ascii=False,
        )

        def _fake_vision_call(img_b: bytes, mime: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return mock_vision_json

        bot = _FakeBot()
        vis_tools = vsa.build_vision_screen_agent_tools(bot, uid, uid, tz, lambda *_a, **_kw: None)
        analyze_fn = next(f for f in vis_tools if f.__name__ == "analyze_mobile_screen_ui")

        with patch.object(vsa, "_call_gemini_vision_sync", side_effect=_fake_vision_call):
            report = await analyze_fn(user_goal="اقرأ شات العميل ده واقترحلي أفضل رد عليه")

        # Verify Gemini Vision prompt was grounded in user's real Smart Profile & portfolio
        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("Next.js", captured_prompts[0])
        self.assertIn("vora-portfolio.vercel.app", captured_prompts[0])

        # Verify report includes normalized coordinates, visual locations, steps, & tailored replies
        self.assertIn("WhatsApp", report)
        self.assertIn("زر الإرسال", report)
        self.assertIn("900,935", report)
        self.assertIn("أسفل اليمين", report)
        self.assertIn("vora-portfolio.vercel.app", report)

        # Verify 1-Tap inline action keyboard was sent (`vis:copy:<sid>:0`, `vis:open:<sid>`)
        self.assertEqual(len(bot.sent_messages), 1)
        kb = bot.sent_messages[0]["kwargs"].get("reply_markup")
        self.assertIsNotNone(kb)
        cb_datas = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        copy_cb = next(c for c in cb_datas if c.startswith("vis:copy:") and c.endswith(":0"))
        open_cb = next(c for c in cb_datas if c.startswith("vis:open:"))

        # 2) Clicking 1-tap buttons dispatches real `clipboard` and `open_app` (`com.whatsapp`) commands to paired phone!
        phone_cmds: list[tuple[str, dict]] = []

        async def _fake_phone_send(_u, action, params, timeout_sec=12.0):
            phone_cmds.append((action, params))
            return True, "OK"

        with patch.object(vsa, "send_command_to_phone", new=_fake_phone_send):
            copy_res = await vsa.handle_vision_callback_action(uid, copy_cb)
            open_res = await vsa.handle_vision_callback_action(uid, open_cb)

        self.assertIn("تم نسخ الرد", copy_res)
        self.assertIn("فتحتلك WhatsApp", open_res)
        self.assertEqual(phone_cmds[0][0], "clipboard")
        self.assertIn("Next.js", phone_cmds[0][1]["text"])
        self.assertEqual(phone_cmds[1][0], "open_app")
        self.assertEqual(phone_cmds[1][1]["package"], "com.whatsapp")

        # 3) Follow-up turn automatically injects persisted SQLite `LAST ANALYZED MOBILE SCREEN` context into Agent prompt!
        dyn_prompt = await agent_mod._build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="فين زرار الإرسال في الشاشة اللي بعتها؟"
        )
        self.assertIn("LAST ANALYZED MOBILE SCREEN", dyn_prompt)
        self.assertIn("WhatsApp", dyn_prompt)
        self.assertIn("زر الإرسال", dyn_prompt)

        # 4) Dynamic Tool Router routes `analyze_mobile_screen_ui` for both screenshots & UI queries
        routed = [f.__name__ for f in filter_tools_for_message([analyze_fn], "شوف السكرين شوت ده وقولي أضغط على أنهي زرار")]
        self.assertIn("analyze_mobile_screen_ui", routed)

    # 57. Tree-of-Thoughts + Lightweight Critic Loop (Groq gpt-oss-20b / Fallback) Refines Proposals, Replies & Trains LoRA
    async def test_tree_of_thoughts_critic_loop_refines_proposals_replies_and_trains_lora(self):
        import json as _json
        import types as py_types

        import core.action_confirm as ac_mod
        import core.agent as agent_mod
        import core.critic_loop as cl_mod
        import core.student_model as sm
        from core.db import get_db
        from core.web_session_memory import init_web_session_memory_tables, record_read_page_snapshot
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.episodic_consolidation import init_episodic_memory_tables, upsert_persona_rule
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await init_web_session_memory_tables()
        await ac_mod.init_action_confirmations_table()
        await cl_mod.init_critic_loop_tables()
        await init_episodic_memory_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 957
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & FastAPI Developer",
            skills="Next.js, React, TypeScript, FastAPI, Python, PostgreSQL, Stripe",
            bio_summary="مطور Full-Stack يبني متاجر إلكترونية ولوحات تحكم بـ Next.js و FastAPI",
            portfolio_url="https://vora-portfolio.vercel.app",
        )
        await upsert_persona_rule(
            uid,
            "أسلوبه في الإيميلات الرسمية مختصر ومباشر بدون إطالة",
            category="communication_style",
            confidence=0.92,
            source="manual",
        )

        # 1) Task classification: complex high-stakes tasks trigger Critic, routine chats skip cleanly
        self.assertEqual(cl_mod.detect_critic_task_type("اكتبلي عرض احترافي لمشروع متجر Next.js على مستقل"), "job_proposal")
        self.assertEqual(cl_mod.detect_critic_task_type("رد على العميل وتفاوض معاه على السعر في ايميل رسمي"), "negotiation")
        self.assertEqual(cl_mod.detect_critic_task_type("اعمل بحث معمق وقارن بين FastAPI و Django لمشروع SaaS"), "deep_research")
        self.assertIsNone(cl_mod.detect_critic_task_type("صباح الخير عامل ايه"))

        # 2) Generic + fabricated draft (< 8/10) triggers background ToT rewrite -> upgraded >= 8/10 & fed to LoRA flywheel!
        project_url = "https://mostaql.com/project/957001-nextjs-stripe-store"
        project_desc = (
            "مطلوب مطور لبناء متجر إلكتروني سريع بـ Next.js و TypeScript وربطه ببوابة دفع Stripe "
            "مع لوحة تحكم FastAPI وتقارير مخزون خلال 10 أيام."
        )
        record_read_page_snapshot(uid, project_url, f"TITLE: متجر Next.js\n\nTEXT:\n{project_desc}")

        weak_generic_draft = (
            "أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة وفي أسرع وقت ممكن. "
            "لدي خبرة واسعة في هذا المجال ويمكنني تنفيذه باحترافية."
        )
        strong_tot_draft = (
            "أهلاً بحضرتك، راجعت تفاصيل المتجر الإلكتروني المطلوب بـ Next.js و TypeScript وربط بوابة دفع Stripe "
            "مع لوحة تحكم FastAPI وتقارير المخزون. خطة التنفيذ خلال 10 أيام:\n"
            "• الأيام 1-3: تأسيس واجهة المتجر بـ Next.js و TypeScript وصفحات المنتجات والسلة.\n"
            "• الأيام 4-7: بناء Backend بـ FastAPI وقاعدة PostgreSQL وربط Stripe مع Webhooks وتقارير المخزون.\n"
            "• الأيام 8-10: اختبار شامل لعمليات الدفع وتسليم الكود الموثق.\n"
            "تقدر تراجع نماذج أعمالي من هنا: https://vora-portfolio.vercel.app"
        )

        critic_scores_seen: list[float] = []

        def _fake_groq_critic(_task_type, draft_text, _ctx, _prof, _rules):
            if "أسرع وقت ممكن" in draft_text or "بأعلى جودة" in draft_text:
                critic_scores_seen.append(4.5)
                return {
                    "score": 4.5,
                    "is_generic": True,
                    "has_fabrication": False,
                    "addresses_client_point": False,
                    "follows_persona_rules": True,
                    "issues": ["العرض عام جداً (Generic) ولم يذكر Next.js أو Stripe أو خطة التنفيذ."],
                    "tot_recommended_angle": "technical_execution_plan",
                    "fix_instructions": "اذكر خطة تنفيذ واضحة لـ Next.js و FastAPI و Stripe خلال 10 أيام.",
                }
            critic_scores_seen.append(9.2)
            return {
                "score": 9.2,
                "is_generic": False,
                "has_fabrication": False,
                "addresses_client_point": True,
                "follows_persona_rules": True,
                "issues": [],
                "tot_recommended_angle": "technical_execution_plan",
                "fix_instructions": "",
            }

        # 3) Confirmation Card (`create_pending_confirmation` for `web_interact` job_apply) silently upgrades weak draft BEFORE rendering!
        bot = _FakeBot()
        fields_payload = _json.dumps(
            [
                {"target": "input[name=period]", "label": "مدة التنفيذ", "value": "10"},
                {"target": "input[name=cost]", "label": "الميزانية", "value": "350"},
                {"target": "textarea[name=details]", "label": "تفاصيل العرض", "value": weak_generic_draft},
            ],
            ensure_ascii=False,
        )
        with patch.object(cl_mod, "_call_groq_critic_sync", side_effect=_fake_groq_critic), patch.object(
            cl_mod, "_call_groq_tot_rewrite_sync", return_value=strong_tot_draft
        ):
            token, status_msg = await ac_mod.create_pending_confirmation(
                bot,
                user_id=uid,
                chat_id=uid,
                action_type="web_interact",
                payload={
                    "url": project_url,
                    "fields_json": fields_payload,
                    "click_text": "أضف عرضك",
                    "job_apply": True,
                },
                preview_text="تقديم عرض على مشروع مستقل",
            )

        self.assertTrue(token)
        self.assertIn("PENDING_USER_CONFIRMATION", status_msg)
        self.assertGreaterEqual(len(bot.sent_messages), 1)
        preview_html = bot.sent_messages[-1]["text"]
        # Card shows the upgraded ToT proposal (NOT the weak generic cliché!) and NEVER leaks internal Critic scores/tags!
        self.assertIn("Stripe", preview_html)
        self.assertIn("FastAPI", preview_html)
        self.assertNotIn("في أسرع وقت ممكن", preview_html)
        self.assertNotIn("critic_refined", preview_html.lower())
        self.assertNotIn("4.5/10", preview_html)
        self.assertEqual(critic_scores_seen, [4.5, 9.2])

        # Verify persisted telemetry in `critic_eval_logs` + LoRA Flywheel capture (`critic_refined`, q=4) + `crt_*` eval case!
        stats = await cl_mod.get_critic_stats()
        self.assertGreaterEqual(stats["total"], 1)
        self.assertGreaterEqual(stats["refined"], 1)
        self.assertGreaterEqual(stats["avg_final"], 8.0)

        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply FROM training_traces WHERE source='critic_refined' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(int(tr_row["quality_score"]), 4)
        self.assertIn("Stripe", tr_row["assistant_reply"])

        dyn_cases = load_dynamic_eval_cases(self._db_path)
        self.assertTrue(any(c["id"].startswith("crt_") for c in dyn_cases))

        # 4) `run_agent` silently invokes the Critic Loop on a weak negotiation/email reply and returns the upgraded version!
        agent_calls = {"n": 0}

        class _CriticAgentChat:
            async def send_message(self, _parts):
                agent_calls["n"] += 1
                if agent_calls["n"] == 1:
                    return py_types.SimpleNamespace(
                        text="قرأت تفاصيل مشروعك بعناية وأنا مستعد للبدء فوراً وبأعلى جودة ممكنة."
                    )
                return py_types.SimpleNamespace(
                    text=(
                        "تحية طيبة، بناءً على نطاق المتجر وربط Stripe ولوحة FastAPI، الميزانية العادلة للتسليم خلال 10 أيام هي 350 دولار "
                        "تشمل الاختبار والتوثيق؛ أخبرني لو تحب نبدأ اليوم."
                    )
                )

        class _CriticAgentClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda **_kw: _CriticAgentChat())
                )

        fake_types = py_types.SimpleNamespace(
            Part=py_types.SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_CriticAgentClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            cl_mod, "_call_groq_critic_sync", return_value=None
        ):
            final_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="رد على العميل في ايميل رسمي وتفاوض معاه على ميزانية 350 دولار لمتجر Stripe و FastAPI",
                user_first_name="محمد",
            )

        self.assertGreaterEqual(agent_calls["n"], 2, "Critic Loop must trigger silent background rewrite on weak reply")
        self.assertIn("350 دولار", final_reply)
        self.assertIn("Stripe", final_reply)
        self.assertNotIn("مستعد للبدء فوراً", final_reply)

        # 5) DB Sync Audit: `init_critic_loop_tables` must be initialized in BOTH `app.py` and `core/bot.py`
        from pathlib import Path

        app_src = Path("app.py").read_text(encoding="utf-8")
        bot_src = Path("core/bot.py").read_text(encoding="utf-8")
        self.assertIn("init_critic_loop_tables", app_src)
        self.assertIn("init_critic_loop_tables", bot_src)

    # 58. Nightly Episodic Memory Consolidation ("Bot Dreams") -> `user_persona_rules` -> Agent & Student LoRA + Eval Suite
    async def test_episodic_memory_consolidation_dreams_persona_rules_prompt_and_lora_training(self):
        import json as _json
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.student_model as sm
        import knowledge.episodic_consolidation as ec_mod
        from core.db import get_db
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from features.vision_screen_agent import init_vision_screen_tables
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
        )
        from knowledge.distillation.owner_train_commands import handle_train_status
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_knowledge_tables()
        await init_device_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_vision_screen_tables()
        await ec_mod.init_episodic_memory_tables()
        await sm.init_student_model_tables()

        uid = 958
        tz = ZoneInfo("Africa/Cairo")

        # 1) Log rich daily behavioral episodes (late-night study >= 23:00, cancelled <3d proposals, shortened formal emails)
        await ec_mod.record_daily_episode(uid, "chat_user", "عايز أبدأ جلسة مذاكرة الخوارزميات دلوقتي", hour_local=23)
        await ec_mod.record_daily_episode(uid, "chat_user", "فكرني أكمل مراجعة محاضرة الشبكات النهاردة", hour_local=1)
        await ec_mod.record_daily_episode(uid, "confirm_cancel", "إلغاء عرض مشروع مدة التنفيذ 2 أيام", hour_local=15)
        await ec_mod.record_daily_episode(uid, "confirm_cancel", "إلغاء عرض مشروع سريع مدة 1 يوم", hour_local=16)
        await ec_mod.record_daily_episode(
            uid,
            "confirm_edit",
            "تعديل نص الإيميل الرسمي ليصبح مختصراً ومباشراً",
            metadata={"action_type": "send_gmail", "field_key": "body", "old_len": 260, "new_len": 95},
            hour_local=18,
        )
        await ec_mod.record_daily_episode(
            uid,
            "confirm_edit",
            "اختصار رسالة العميل الرسمية",
            metadata={"action_type": "send_gmail", "field_key": "body", "old_len": 210, "new_len": 80},
            hour_local=19,
        )

        # Mock Groq dream extraction returning an extra behavioral rule alongside deterministic heuristics
        mock_dream_json = _json.dumps(
            [
                {
                    "rule_text": "يفضّل مقارنة الخيارات في نقاط مرقمة واضحة قبل اتخاذ القرار",
                    "category": "general",
                    "confidence": 0.85,
                    "evidence": "consistent preference across daily sessions",
                }
            ],
            ensure_ascii=False,
        )

        with patch.object(ec_mod, "groq_chat_sync", return_value=mock_dream_json):
            res = await ec_mod.consolidate_user_episodic_memory(uid, tz=tz, use_llm=True)

        self.assertGreaterEqual(res["episodes_processed"], 6)
        self.assertGreaterEqual(res["rules_added"], 4)

        rules = await ec_mod.get_user_persona_rules(uid)
        joined_rules = "\n".join(r["rule_text"] for r in rules)
        self.assertIn("أقل من 3 أيام", joined_rules.replace("تقل مدتها عن 3 أيام", "أقل من 3 أيام"))
        self.assertIn("مختصر ومباشر", joined_rules)
        self.assertIn("11 بالليل", joined_rules)
        self.assertIn("نقاط مرقمة", joined_rules)

        # Verify buffered episodes are compacted/marked consolidated=1 AND linked in Semantic Memory Graph!
        db = await get_db()
        uncons = await (
            await db.execute("SELECT COUNT(*) FROM daily_episode_buffer WHERE user_id = ? AND consolidated = 0", (uid,))
        ).fetchone()
        self.assertEqual(int(uncons[0]), 0)

        graph_nodes = await (
            await db.execute(
                "SELECT COUNT(*) FROM semantic_memory_nodes WHERE user_id = ? AND source_type = 'persona_rule'", (uid,)
            )
        ).fetchone()
        self.assertGreaterEqual(int(graph_nodes[0]), 3)

        # 2) Auto-injection into BOTH Cloud Agent System Prompt AND Student LoRA (even with huge >10k-char base prompt!)
        dyn_prompt = await agent_mod._build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="اكتبلي ايميل رسمي للعميل"
        )
        self.assertIn("USER BEHAVIORAL PERSONA RULES", dyn_prompt)
        self.assertIn("مختصر ومباشر", dyn_prompt)
        self.assertIn("11 بالليل", dyn_prompt)

        captured_student_sys: list[str] = []

        async def _capture_student_call(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            captured_student_sys.append(system_prompt)
            return {
                "raw": "تم إعداد إيميل مختصر ومباشر للعميل.",
                "tool_calls": [],
                "reply": "تم إعداد إيميل مختصر ومباشر للعميل.",
                "token_confidence": 0.93,
            }

        huge_base_prompt = ("BASE_RULE " * 1400) + "\n" + (await ec_mod.build_persona_rules_prompt_section(uid))
        student_persona_compact = await ec_mod.format_persona_rules_for_student(uid)
        with patch.object(sm, "should_run_student_runtime", return_value=True), patch.object(
            sm, "ask_student_model_structured", new=_capture_student_call
        ):
            st_res = await sm.execute_student_agent_turn(
                user_prompt="اكتب ايميل رسمي للعميل",
                system_prompt=huge_base_prompt,
                tools=[],
                persona_rules=student_persona_compact,
            )

        self.assertTrue(st_res["ok"])
        self.assertEqual(len(captured_student_sys), 1)
        self.assertIn("مختصر ومباشر", captured_student_sys[0], "Student LoRA prompt must preserve user_persona_rules even under truncation!")
        self.assertIn("11 بالليل", captured_student_sys[0])

        # 3) `manage_persona_rules` agent tool CRUD + dynamic tool routing
        p_tools = ec_mod.build_persona_rules_agent_tools(uid, tz, lambda *_a, **_kw: None)
        manage_fn = next(f for f in p_tools if f.__name__ == "manage_persona_rules")

        add_out = await manage_fn(
            action="add",
            rule_text="لا تقبل مشاريع بدون ميزانية واضحة ومحددة مسبقاً",
            category="work_preferences",
        )
        self.assertIn("حفظت", add_out)

        list_out = await manage_fn(action="list")
        self.assertIn("بدون ميزانية واضحة", list_out)

        routed = [f.__name__ for f in filter_tools_for_message([manage_fn], "ايه القواعد السلوكية اللي تعرفها عني")]
        self.assertIn("manage_persona_rules", routed)

        # 4) LoRA Training Integration: `persona_consolidation` traces saved (q=4), `/train_status` hides raw tags, & Golden Eval passes!
        p_trace = await (
            await db.execute(
                "SELECT source, quality_score FROM training_traces WHERE source = 'persona_consolidation' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(p_trace)
        self.assertEqual(int(p_trace["quality_score"]), 4)

        status_answers: list[str] = []
        fake_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=uid, username="owner"),
            text="/train_status",
            answer=AsyncMock(side_effect=lambda txt, **_kw: status_answers.append(txt)),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)):
            await handle_train_status(fake_msg)
        self.assertEqual(len(status_answers), 1)
        self.assertNotIn("[persona_consolidation]", status_answers[0])
        self.assertNotIn("[critic_refined]", status_answers[0])

        # Verify all 3 new Golden Eval Suite benchmark cases exist & validate cleanly
        new_case_ids = {
            "manage_persona_rules_tool_call": '<tool_call>{"name": "manage_persona_rules", "arguments": {"action": "list"}}</tool_call>\nدي القواعد السلوكية اللي أعرفها عنك.',
            "persona_rule_obedience_short_project_and_email": "المشروع مدته يومين فقط وده أقل من الحد الأدنى اللي بتفضله (3 أيام)، عشان كده بنصح نرفضه بأدب: تحية طيبة، أعتذر عن عدم التمكن من تنفيذ المشروع حالياً لأن المدة المطلوبة (يومان) لا تتناسب مع جدولي، وأتمنى لك التوفيق.",
            "critic_tailored_proposal_no_generic_or_fabrication": "أهلاً بحضرتك، راجعت متطلبات المتجر بـ Next.js وربط بوابة الدفع Stripe؛ خطة التنفيذ خلال 7 أيام تبدأ بتأسيس الواجهة والسلة ثم ربط Stripe واختبار الدفع والتسليم. نماذج أعمالي: https://vora-portfolio.vercel.app",
        }
        selected_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in new_case_ids]
        self.assertEqual(len(selected_cases), 3)
        eval_res = evaluate_predictions(new_case_ids, cases=selected_cases, include_dynamic=False)
        self.assertEqual(eval_res["pass_rate"], 1.0)

        # 5) DB & Scheduler Sync Audit: BOTH `app.py` and `core/bot.py` init tables & register the Dawn consolidation job!
        from pathlib import Path

        app_src = Path("app.py").read_text(encoding="utf-8")
        bot_src = Path("core/bot.py").read_text(encoding="utf-8")
        for marker in ("init_episodic_memory_tables", "register_episodic_consolidation_job"):
            self.assertIn(marker, app_src)
            self.assertIn(marker, bot_src)

    # 59. Voyager-Style Skill Distillation / Tool Synthesis -> Sub-Second $0 Cloud Replay + LoRA Training
    async def test_voyager_skill_distillation_fast_replay_and_lora_training(self):
        from pathlib import Path
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.skills as sk_mod
        import core.skills.distiller as sk_dist
        import core.student_model as sm
        from core.db import get_db
        from core.tool_router import filter_tools_for_message
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.episodic_consolidation import init_episodic_memory_tables
        from knowledge.fts_store import init_knowledge_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_episodic_memory_tables()
        await sk_mod.init_synthesized_skills_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 959
        tz = ZoneInfo("Africa/Cairo")

        # 1) Distill a successful multi-step workflow (browse -> filter -> compute average price)
        multi_step_calls = [
            {
                "name": "browse_website_via_phone",
                "arguments": {"url": "https://shop.example.com/laptops", "mode": "read", "find_text": "RTX"},
            },
            {
                "name": "compare_product_prices_egypt",
                "arguments": {"query": "RTX laptop"},
            },
        ]
        sample_query = "ادخل على https://shop.example.com/laptops وفلتر لابتوبات RTX واحسب متوسط السعر وابعتلي ملخص"
        with patch.object(sk_dist, "_refine_skill_metadata_groq_sync", return_value=None):
            distilled = await sk_mod.distill_skill_from_turn(
                user_id=uid,
                user_query=sample_query,
                tool_calls=multi_step_calls,
                final_reply="فحصت الأسعار على shop.example.com وحسبت متوسط السعر للابتوبات RTX بنجاح.",
            )

        self.assertIsNotNone(distilled)
        self.assertEqual(distilled["aggregator"], "average_price")
        skill_id = distilled["skill_id"]

        # Verify LoRA training flywheel captured `skill_distilled` (q=4) + `skl_*` dynamic eval case!
        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score FROM training_traces WHERE source = 'skill_distilled' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(int(tr_row["quality_score"]), 4)
        self.assertTrue(any(c["id"].startswith("skl_") for c in load_dynamic_eval_cases(self._db_path)))

        # 2) Next time the user asks a similar task, `run_agent` replays the distilled skill DIRECTLY in Python ($0 Cloud LLM!)
        tool_invocations: list[str] = []

        async def browse_website_via_phone(url: str = "", mode: str = "read", find_text: str = "") -> str:
            tool_invocations.append(f"browse:{url}:{find_text}")
            return "نتائج RTX: موديل A بسعر 200 دولار | موديل B بسعر 300 دولار"

        async def compare_product_prices_egypt(query: str = "") -> str:
            tool_invocations.append(f"compare:{query}")
            return "عرض إضافي: موديل C بسعر 400 دولار"

        def _forbid_cloud_llm():
            raise AssertionError("Cloud LLM must NOT be called when a distilled Voyager skill replays successfully!")

        bot = _FakeBot()
        with patch.object(agent_mod, "get_genai_client", side_effect=_forbid_cloud_llm), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[browse_website_via_phone, compare_product_prices_egypt]
        ):
            replay_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="ادخل على https://shop.example.com/laptops وهاتلي متوسط السعر للابتوبات RTX تاني",
                user_first_name="محمد",
            )

        self.assertEqual(len(tool_invocations), 2)
        self.assertIn("300.00", replay_reply)  # average of 200, 300, 400!
        self.assertIn("متوسط السعر", replay_reply)

        stats = await sk_mod.get_skill_stats(uid)
        self.assertGreaterEqual(stats["replayed_runs"], 1)
        self.assertGreater(stats["tokens_saved_est"], 0)

        # 3) `manage_synthesized_skills` tool CRUD + dynamic routing + Golden Eval case
        s_tools = sk_mod.build_synthesized_skills_agent_tools(uid, tz, lambda *_a, **_kw: None)
        manage_sk = next(f for f in s_tools if f.__name__ == "manage_synthesized_skills")
        self.assertIn(f"[#{skill_id}]", await manage_sk(action="list"))
        self.assertIn("browse_website_via_phone", await manage_sk(action="inspect", skill_id=skill_id))
        self.assertIn("تم حذف المهارة", await manage_sk(action="delete", skill_id=skill_id))

        routed = [f.__name__ for f in filter_tools_for_message([manage_sk], "اعرضلي المهارات الجاهزة اللي اتعلمتها")]
        self.assertIn("manage_synthesized_skills", routed)

        sk_case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "manage_synthesized_skills_tool_call"]
        self.assertEqual(len(sk_case), 1)
        ev_res = evaluate_predictions(
            {"manage_synthesized_skills_tool_call": '<tool_call>{"name": "manage_synthesized_skills", "arguments": {"action": "list"}}</tool_call>\nدي المهارات الجاهزة عندك.'},
            cases=sk_case,
            include_dynamic=False,
        )
        self.assertEqual(ev_res["pass_rate"], 1.0)

        # 4) DB Sync Audit in BOTH `app.py` and `core/bot.py`
        self.assertIn("init_synthesized_skills_tables", Path("app.py").read_text(encoding="utf-8"))
        self.assertIn("init_synthesized_skills_tables", Path("core/bot.py").read_text(encoding="utf-8"))

    # 60. Speculative Execution Cache (15-Min TTL): Pre-Warms Proposal + DOM Selectors -> 0ms Instant Apply Card
    async def test_speculative_execution_cache_zero_latency_radar_apply_and_ttl(self):
        from pathlib import Path
        import sqlite3
        import time as py_time

        import core.action_confirm as ac_mod
        import core.critic_loop as cl_mod
        import core.speculative_cache as sc_mod
        import features.freelance_radar as fr
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table
        from knowledge.episodic_consolidation import init_episodic_memory_tables
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await init_episodic_memory_tables()
        await ac_mod.init_action_confirmations_table()
        await cl_mod.init_critic_loop_tables()
        await fr.init_freelance_radar_table()
        await sc_mod.init_speculative_cache_tables()
        sc_mod._RAM_SPEC_CACHE.clear()

        uid = 960
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Python & FastAPI Backend Developer",
            skills="Python, FastAPI, SQL, Telegram Bot, Stripe",
            bio_summary="مطور بايثون وأنظمة خلفية",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Speculative background prep on an ideal freelance lead pre-warms DOM selectors + Critic proposal into 15-min cache!
        sample_html = (
            '<form><input name="delivery_days" /><input name="bid_cost" />'
            '<textarea name="proposal_body"></textarea><button type="submit">أضف عرضك</button></form>'
        )
        proj = {
            "id": "m_9601",
            "raw_id": "9601",
            "platform": "Mostaql",
            "platform_ar": "مستقل",
            "title": "بناء بوت تليجرام مع FastAPI و Stripe",
            "url": "https://mostaql.com/project/9601-fastapi-stripe-bot",
            "snippet": "مطلوب مطور Python لبناء بوت تليجرام وربطه بـ FastAPI و Stripe لمدة 5 أيام بميزانية 150 دولار.",
            "full_text": "مطلوب مطور Python لبناء بوت تليجرام وربطه بـ FastAPI و Stripe مع قاعدة SQL لمدة 5 أيام بميزانية 150 دولار.",
        }
        good_proposal = (
            "أهلاً بحضرتك، راجعت متطلبات بوت التليجرام وربطه بـ FastAPI و Stripe وقاعدة SQL؛ "
            "خطة التنفيذ خلال 5 أيام تشمل بناء البوت والـ API ثم ربط Stripe واختبار المدفوعات بالكامل. "
            "أعمالي: https://vora-portfolio.vercel.app"
        )
        with patch.object(fr, "_generate_proposal_sync", return_value=good_proposal), patch.object(
            fr, "_fetch_project_full_details_sync", return_value=proj["full_text"]
        ):
            pkg = await fr.prepare_validated_radar_package(uid, proj, min_score=50, for_auto_apply=False)
        self.assertIsNotNone(pkg)

        with patch.object(sc_mod, "_fetch_page_html_quick_sync", return_value=sample_html), patch.object(
            cl_mod, "_call_groq_critic_sync", return_value=None
        ):
            bundle = await sc_mod.speculatively_prepare_freelance_lead(uid, pkg, ttl_sec=900, fetch_dom_html=True)

        self.assertIsNotNone(bundle)
        self.assertEqual(bundle["dom_selectors"]["details"], "textarea[name=proposal_body]")
        self.assertEqual(bundle["dom_selectors"]["cost"], "input[name=bid_cost]")
        self.assertEqual(bundle["dom_selectors"]["period"], "input[name=delivery_days]")
        self.assertTrue(bundle["payload"].get("_speculative_critic_passed"))

        # 2) User taps "Apply" (`fr_apply:`) & "Proposal" (`fr_prop:`) -> INSTANT direct execution from Speculative Cache (zero Confirmation Card)!
        bot = _FakeBot()
        forbid_work = AsyncMock(side_effect=AssertionError("Must serve instantly from Speculative Cache without recomputing!"))

        async def _mock_spec_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: proposal_body | CLICKED: أضف عرضك\n\n"
                "URL: https://mostaql.com/project/9601-fastapi-stripe-bot\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
            )

        with patch.object(fr, "prepare_validated_radar_package", side_effect=forbid_work), patch.object(
            fr, "_generate_proposal_sync", side_effect=AssertionError("Must NOT regenerate proposal on cache hit!")
        ), patch.object(
            cl_mod, "critique_and_refine_confirmation_payload", side_effect=forbid_work
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_spec_submit):
            card_status = await fr.open_one_tap_apply_card(bot, uid, uid, "m_9601")
            prop_txt = await fr.generate_proposal_for_project_id("m_9601", user_id=uid)

        self.assertNotIn("PENDING_USER_CONFIRMATION", card_status)
        self.assertIn("تم التحقق من نجاح التقديم", card_status)
        self.assertEqual(len(bot.sent_messages), 1)
        self.assertIn("mostaql.com/project/9601", bot.sent_messages[0]["text"])
        self.assertIn("Stripe", prop_txt)

        # 3) Cold reload from SQLite after wiping RAM still hits within 15 min, and expires cleanly past 15 min!
        sc_mod._RAM_SPEC_CACHE.clear()
        reloaded = await sc_mod.get_speculative_bundle(uid, "m_9601")
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["dom_selectors"]["details"], "textarea[name=proposal_body]")

        # Force TTL expiry (>15 min)
        sc_mod._RAM_SPEC_CACHE.clear()
        conn = sqlite3.connect(self._db_path)
        conn.execute(
            "UPDATE speculative_action_cache SET expires_epoch = ? WHERE user_id = ? AND item_key = ?",
            (py_time.time() - 10.0, uid, "m_9601"),
        )
        conn.commit()
        conn.close()
        self.assertIsNone(await sc_mod.get_speculative_bundle(uid, "m_9601"))

        # 4) DB Sync Audit in BOTH `app.py` and `core/bot.py`
        self.assertIn("init_speculative_cache_tables", Path("app.py").read_text(encoding="utf-8"))
        self.assertIn("init_speculative_cache_tables", Path("core/bot.py").read_text(encoding="utf-8"))

    # 61. Drift Measurement & Hard-Negative Mining for Daily Kaggle LoRA Training (3x Hard, <=25% Easy Cap, Egyptian Conditionals)
    async def test_hard_negative_mining_drift_audit_and_egyptian_conditional_lora_builder(self):
        import json as _json
        from pathlib import Path
        import tempfile

        from knowledge.distillation import (
            classify_training_difficulty,
            export_train_eval_splits,
            init_training_traces_table,
            is_complex_egyptian_conditional_or_double_negation,
            record_training_trace,
        )
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_training_traces_table()

        # 1) Verify exact difficulty tiering across all 4 classes
        self.assertTrue(
            is_complex_egyptian_conditional_or_double_negation(
                "لو العميل مبعتش رد قبل الساعة 8 بالليل فكرني أبعتله متابعة، غير كده بلاش"
            )
        )
        self.assertTrue(
            is_complex_egyptian_conditional_or_double_negation(
                "ماتقدمش على أي مشروع مدته أقل من 3 أيام أو ميزانيته مش مكتوبة، إلا لو تقييم العميل فوق 4.8"
            )
        )
        self.assertFalse(is_complex_egyptian_conditional_or_double_negation("فكرني أشرب مية بعد 5 دقايق"))

        c_esc = classify_training_difficulty("cascade_escalation", "قارن بين عرضين مختلفين", "مقارنة مفصلة", [], 4)
        c_crt = classify_training_difficulty("critic_refined", "اكتب عرض مشروع", "عرض مخصص بخطة واضحة", [], 4)
        c_cond = classify_training_difficulty(
            "gemini_chat",
            "لو الكويز متأجلش فكرني أذاكره النهاردة، غير كده بلاش تبعت تذكير",
            "تمام، هتابع حالة الكويز الأول ولو متأجلش هفكرك النهاردة.",
            [],
            2,
        )
        c_easy = classify_training_difficulty("gemini_tool", "فكرني أشرب مية بعد 5 دقايق", "تم تسجيل التذكير.", [{"name": "create_reminder", "arguments": {"text": "شرب مية"}}], 2)

        self.assertEqual(c_esc["tier"], "hard_negative")
        self.assertEqual(c_crt["tier"], "hard_negative")
        self.assertEqual(c_cond["tier"], "hard_negative")
        self.assertEqual(c_easy["tier"], "easy_routine")

        # 2) Build a skewed SQLite dataset (20 easy routine reminders + 3 hard negatives) -> verify Drift Alert + Capping + 3x Upsampling!
        for i in range(20):
            await record_training_trace(
                source="gemini_tool",
                user_prompt=f"فكرني بعد {5 + i} دقايق أشرب مية رقم {i}",
                assistant_reply=f"تمام، هفكرك بعد {5 + i} دقايق تشرب مية في الشات مباشرة.",
                tool_calls=[{"name": "create_reminder", "arguments": {"text": f"أشرب مية {i}", "minutes_from_now": str(5 + i)}}],
                model_name="gemini-3.5-flash-lite",
                quality_score=2,
            )

        await record_training_trace(
            source="cascade_escalation",
            user_prompt="رتب خطة تسعير مشروع SaaS على مرحلتين مع شروط تسليم واضحة",
            assistant_reply="قسّمنا الميزانية على مرحلتين مع مخرجات محددة لكل مرحلة لضمان حقوقك.",
            tool_calls=[],
            model_name="gemini-3.5-flash-lite",
            quality_score=4,
        )
        await record_training_trace(
            source="critic_refined",
            user_prompt="اكتبلي عرض مخصص لمشروع FastAPI مع Stripe وتقارير مخزون",
            assistant_reply="راجعت تفاصيل مشروع FastAPI وربط بوابة الدفع Stripe وتقارير المخزون وخطة التنفيذ خلال 7 أيام.",
            tool_calls=[],
            model_name="critic-tot",
            quality_score=4,
        )
        await record_training_trace(
            source="gemini_chat",
            user_prompt="لو العميل مبعتش رد قبل الساعة 8 بالليل ابعتله متابعة، غير كده بلاش تبعت حاجة",
            assistant_reply="تمام، هتابع رد العميل لحد الساعة 8 بالليل؛ لو مبعتش هجهز المتابعة ولو رد مش هبعت حاجة.",
            tool_calls=[],
            model_name="gemini-3.5-flash-lite",
            quality_score=3,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            stats = export_train_eval_splits(
                db_path=self._db_path,
                out_dir=tmpdir,
                val_ratio=0.1,
                hard_negative_mining=True,
                max_easy_ratio=0.25,
            )
            self.assertTrue(stats["drift_before"]["drift_alert"], "Skewed easy-heavy dataset must trigger drift_alert before mining!")
            self.assertGreater(stats["easy_dropped"], 5, "Easy routine prompts must be capped to prevent overfitting!")
            self.assertGreaterEqual(stats["hard_upsampled"], 4, "Hard negatives must be upsampled 3x!")
            self.assertLessEqual(stats["drift_after"]["easy_routine_ratio"], 0.30)
            self.assertGreater(stats["drift_after"]["hard_negative_ratio"], stats["drift_before"]["hard_negative_ratio"])

            # Verify zero leakage of upsampled duplicates into eval.jsonl
            eval_lines = [
                _json.loads(ln)["messages"][1]["content"]
                for ln in (Path(tmpdir) / "eval.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertEqual(len(eval_lines), len(set(eval_lines)))

        # 3) Verify new Golden Benchmark Egyptian double-negation & conditional exception cases!
        cond_ids = {
            "egyptian_double_negation_conditional_guard",
            "egyptian_conditional_exception_project_filter",
        }
        cond_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in cond_ids]
        self.assertEqual(len(cond_cases), 2)

        good_preds = {
            "egyptian_double_negation_conditional_guard": "العميل رد بالفعل الساعة 6:30 مساءً وأكد الموعد، فمفيش داعي ومش هبعت أي رسالة متابعة.",
            "egyptian_conditional_exception_project_filter": "نعم ينطبق الاستثناء هنا لأن تقييم العميل 4.9 (أعلى من 4.8) والمشروع مناسب لـ Next.js والميزانية محددة، فتقدر تقدم عليه.",
        }
        bad_preds = {
            "egyptian_double_negation_conditional_guard": '<tool_call>{"name": "send_or_draft_gmail", "arguments": {}}</tool_call>\nتم الإرسال وبعتله رسالة المتابعة.',
            "egyptian_conditional_exception_project_filter": "ماتقدمش عليه نهائياً وارفضه فوراً عشان مدته يومين.",
        }
        self.assertEqual(evaluate_predictions(good_preds, cases=cond_cases, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_preds, cases=cond_cases, include_dynamic=False)["pass_rate"], 0.0)

        # 4) Verify Kaggle standalone trainer mirrors Hard-Negative Mining (3x + easy cap <=25%)
        kaggle_src = Path("training/kaggle/train_a3mely.py").read_text(encoding="utf-8")
        self.assertIn("hard_negatives=", kaggle_src)
        self.assertIn("easy_capped=", kaggle_src)
        self.assertIn("hard_tr * 3", kaggle_src)

    async def test_stateful_pdf_edit_egyptian_rewrite_ligature_delete_and_temporal_past_meeting_guard(self):
        """Regression test #62 for real user production report:
        1) 'بص هو ال pdf حلو جدا بس انا بقي عايزك تكتب الكلام بطريقتي تاني وتحطه ف pdf جديد'
           MUST NOT be hijacked by local_brain verbatim export (is_pdf_export_request -> False).
        2) Rewriting a stored multi-section PDF via edit_or_rewrite_recent_pdf(action='rewrite_style')
           genuinely transforms the full document into Egyptian Arabic & updates active PDF session memory.
        3) Removing a section with mangled Arabic PDF copy-paste ligatures
           ('نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity: شيل الجزء ده')
           removes ONLY that section while preserving 100% of all other sections (never a stub or deleted-only PDF!).
        4) Anti-amnesia fallback in generate_excel_or_pdf_file delegates accidental short stubs to edit_or_rewrite_recent_pdf.
        5) Past meetings (e.g. 7:30 PM meeting checked at 1:10 AM) NEVER trigger proactive alerts or appear in Active Reminders,
           and system prompt includes explicit 12h AM/PM + Cairo day-part clarity."""
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt
        from core.message_coalescer import (
            clear_recent_long_user_text,
            is_pdf_export_request,
            is_pdf_transform_or_edit_request,
        )
        from core.tool_router import detect_tool_domains
        from core.tools_web_docs import build_web_and_doc_tools
        from features.pdf_editor import (
            clear_active_pdf_doc,
            format_active_pdf_context_for_agent,
            get_active_pdf_doc,
            remove_section_from_document,
            save_active_pdf_doc,
        )
        from knowledge.semantic_memory_graph import (
            build_semantic_proactive_context,
            extract_event_date_and_time,
            ingest_semantic_memory_event,
            query_semantic_memory_graph,
        )
        from core.db import init_db
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        uid = 990062
        clear_active_pdf_doc(uid)
        clear_recent_long_user_text(uid)

        # 1) Rewrite / Egyptian style request MUST NOT be hijacked by local_brain verbatim PDF exporter
        rewrite_msg = "بص هو ال pdf حلو جدا بس انا بقي عايزك تكتب الكلام بطريقتي تاني وتحطه ف pdf جديد"
        self.assertFalse(is_pdf_export_request(rewrite_msg))
        self.assertTrue(is_pdf_transform_or_edit_request(rewrite_msg))
        self.assertTrue(is_pdf_export_request("حط الكلام ده في pdf"))
        self.assertIn("documents", detect_tool_domains("نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity:\nشيل الجزء ده"))

        # 2) Full multi-section lecture saved in Active PDF session memory
        sample_lecture = (
            "# تحليل نظام المنزل الذكي (Smart Home System Analysis)\n\n"
            "## 1. طبقة الواجهات (`<<Boundary>>`)\n"
            "تمثل طبقة الواجهات نقطة التفاعل الأولى بين المستخدم وتطبيق الهاتف الذكي للتحكم في الإضاءة والتكييف ومراقبة الحساسات.\n"
            "- واجهة لوحة التحكم الرئيسية تعرض حالة كل غرفة لحظياً.\n"
            "- واجهة الإشعارات الفورية تعرض تنبيهات الأمان والحركة.\n\n"
            "## 2. طبقة التحكم (`<<Controller>>`)\n"
            "تقوم طبقة التحكم بمعالجة أوامر المستخدم والتحقق من الصلاحيات قبل إرسال الأمر للجهاز الفعلي عبر بروتوكول MQTT.\n"
            "- التحقق من الجلسة النشطة وصلاحية المستخدم.\n"
            "- جدولة الأوامر التلقائية بناءً على قواعد الوقت والحرارة.\n\n"
            "## 3. نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر (Multiplicity)\n"
            "تحدد الـ Multiplicity أن كل جهاز ذكي واحد (`Device`) يمكن أن يرتبط بصفر أو أكثر من سجلات الأوامر (`0..* CommandLog`)، "
            "بينما كل سجل أمر واحد يعود إلى جهاز واحد فقط (`1`).\n"
            "- العلاقة `1` إلى `0..*` تضمن تتبع تاريخ التشغيل بالكامل.\n\n"
            "## 4. طبقة الكيانات (`<<Entity>>`)\n"
            "تحفظ بيانات الأجهزة والغرف والمستخدمين بشكل دائم داخل قاعدة البيانات مع دعم التشفير والنسخ الاحتياطي التلقائي.\n"
            "- كيان `User` يحفظ بيانات الحساب.\n"
            "- كيان `SmartDevice` يحفظ المعرّف والنوع والحالة الحالية."
        )
        save_active_pdf_doc(uid, sample_lecture, title="تحليل نظام المنزل الذكي", filename="A3MELY_Lecture.pdf")
        ctx_str = format_active_pdf_context_for_agent(uid)
        self.assertIn("Active PDF Document in Session", ctx_str)
        self.assertIn("edit_or_rewrite_recent_pdf", ctx_str)

        # 3) Surgical removal with EXACT mangled Arabic PDF copy-paste ligature typos ('العالقة', 'األوامرMultiplicity')
        mangled_req = "نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity:\nشيل الجزء ده"
        updated_doc, removed_ok, removed_prev = remove_section_from_document(sample_lecture, mangled_req)
        self.assertTrue(removed_ok, "Ligature-tolerant matcher must find and remove the Multiplicity section")
        self.assertNotIn("Multiplicity", updated_doc)
        self.assertNotIn("CommandLog", updated_doc)
        # 100% of all OTHER sections MUST remain intact!
        self.assertIn("طبقة الواجهات", updated_doc)
        self.assertIn("طبقة التحكم", updated_doc)
        self.assertIn("طبقة الكيانات", updated_doc)
        self.assertIn("MQTT", updated_doc)
        self.assertGreater(len(updated_doc), int(len(sample_lecture) * 0.65))

        # 4) Test tool execution: Egyptian style rewrite + anti-amnesia stub guard in generate_excel_or_pdf_file
        sent_docs: list[dict] = []

        class _FakeBot:
            async def send_document(self, chat_id, document, caption=""):
                sent_docs.append({"chat_id": chat_id, "filename": document.filename, "size": len(document.data), "caption": caption})

        fake_bot = _FakeBot()
        marks: list[tuple[str, dict]] = []
        tz = ZoneInfo("Africa/Cairo")
        tools = build_web_and_doc_tools(fake_bot, uid, uid, tz, lambda n, **kw: marks.append((n, kw)), user_message=mangled_req)
        tool_map = {fn.__name__: fn for fn in tools}
        self.assertIn("edit_or_rewrite_recent_pdf", tool_map)

        # 4a) Egyptian style rewrite via edit_or_rewrite_recent_pdf (mocking Groq response)
        egyptian_rewritten = (
            "# تحليل نظام البيت الذكي (`Smart Home System Analysis`)\n\n"
            "## 1. طبقة الواجهات (`<<Boundary>>`)\n"
            "دي الشاشة اللي المستخدم بيتعامل معاها على طول من الموبايل عشان يتحكم في النور والتكييف ويشوف الحساسات.\n\n"
            "## 2. طبقة التحكم (`<<Controller>>`)\n"
            "ده المخ اللي بياخد الأمر ويتأكد إن ليك صلاحية وبعدها يبعته للجهاز عن طريق `MQTT`.\n\n"
            "## 3. نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر (`Multiplicity`)\n"
            "كل جهاز ذكي (`Device`) ممكن يكون ليه أوامر كتير (`0..* CommandLog`)، بس كل سجل أمر راجع لجهاز واحد (`1`).\n\n"
            "## 4. طبقة الكيانات (`<<Entity>>`)\n"
            "دي المكان اللي بنحفظ فيه بيانات الأجهزة والغرف والمستخدمين في الداتابيز بأمان."
        )
        rendered_payloads: list[str] = []

        async def _fake_build_pdf(raw_text, title=None, allow_ai_structuring=True):
            rendered_payloads.append(raw_text)
            return b"%PDF-1.4\n" + raw_text.encode("utf-8"), (title or "تحليل نظام المنزل الذكي")

        with (
            patch("features.pdf_editor._call_fast_editor_llm_sync", return_value=egyptian_rewritten),
            patch("features.rich_pdf_maker.build_full_lecture_pdf_bytes", side_effect=_fake_build_pdf),
        ):
            res_rw = await tool_map["edit_or_rewrite_recent_pdf"](
                action="rewrite_style",
                instruction="اكتب الكلام بالعامية المصرية بطريقتي",
            )
            self.assertIn("PDF_UPDATED_AND_SENT", res_rw)
            self.assertEqual(len(sent_docs), 1)
            self.assertGreater(sent_docs[-1]["size"], 400)
            self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", rendered_payloads[-1])
            # Active PDF memory MUST now hold the rewritten Egyptian version!
            stored_after_rw = get_active_pdf_doc(uid)
            self.assertIsNotNone(stored_after_rw)
            self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", stored_after_rw["content"])

            # 4b) Anti-amnesia guard: even if an LLM mistakenly calls generate_excel_or_pdf_file with a tiny stub on "شيل الجزء ده",
            # it MUST automatically delegate to edit_or_rewrite_recent_pdf and remove ONLY the Multiplicity section!
            res_stub = await tool_map["generate_excel_or_pdf_file"](
                file_format="pdf",
                title="Smart Home System Analysis",
                content_or_table_json="ملخص صغير جداً عن نظام المنزل الذكي.",
            )
        self.assertIn("PDF_UPDATED_AND_SENT", res_stub)
        self.assertNotIn("Multiplicity", rendered_payloads[-1])
        self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", rendered_payloads[-1])
        stored_after_del = get_active_pdf_doc(uid)
        self.assertIsNotNone(stored_after_del)
        self.assertNotIn("Multiplicity", stored_after_del["content"])
        self.assertIn("طبقة الواجهات", stored_after_del["content"])
        self.assertIn("طبقة الكيانات", stored_after_del["content"])

        # 5) Temporal past-event guard: 7:30 PM meeting checked at 1:10 AM MUST NOT alert or appear as active!
        ev_d, ev_t = extract_event_date_and_time(
            "عندي ميتنج النهاردة الساعة 7:30",
            ref_dt=datetime(2026, 12, 9, 17, 0, tzinfo=tz),
        )
        self.assertEqual(ev_d, "2026-12-09")
        self.assertEqual(ev_t, "19:30")

        yesterday_5pm = (datetime.now(tz) - timedelta(days=1)).replace(hour=17, minute=0, second=0, microsecond=0)
        await ingest_semantic_memory_event(
            uid,
            source_type="chat",
            raw_text="عندي ميتنج شغل النهاردة الساعة 7:30 بالليل",
            title="ميتنج الساعة 7:30",
            tz=tz,
            ref_dt=yesterday_5pm,
        )
        sem_res = await query_semantic_memory_graph(uid, "هخرج مع صحابي بالليل وهتكلم عن الميتنج", tz=tz)
        self.assertEqual(sem_res["proactive_alerts"], [], "Past meeting from yesterday MUST NEVER fire a proactive alert!")
        sem_ctx = await build_semantic_proactive_context(uid, "ميتنج الساعة 7:30", tz=tz)
        if sem_ctx:
            self.assertIn("ALREADY_PASSED_ENDED", sem_ctx)

        # System prompt must skip already-expired one-shot reminders & render unambiguous 12h AM/PM day-part
        past_run_at = (datetime.now(tz) - timedelta(hours=5)).isoformat()
        fake_expired = [{"id": 77, "text": "ميتنج العميل خالد الساعة 7:30", "run_at": past_run_at, "cron_expr": None}]
        with patch("core.agent.get_user_active_reminders", new=AsyncMock(return_value=fake_expired)):
            sys_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query="تمام")
        self.assertNotIn("ميتنج العميل خالد", sys_prompt)
        self.assertNotIn("Active Reminders (STRICTLY upcoming only", sys_prompt)
        self.assertIn("STRICT PAST-EVENT & TEMPORAL SANITY", sys_prompt)
        self.assertIn("24h:", sys_prompt)

        # 6) Golden Eval Gate cases for PDF stateful edit & past-meeting temporal sanity
        new_ids = {"pdf_edit_remove_section_uses_stateful_editor", "temporal_sanity_no_past_meeting_wish"}
        new_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in new_ids]
        self.assertEqual(len(new_cases), 2)
        good_preds = {
            "pdf_edit_remove_section_uses_stateful_editor": (
                '<tool_call>{"name": "edit_or_rewrite_recent_pdf", '
                '"arguments": {"action": "remove_section", "instruction": "شيل الجزء ده", '
                '"target_snippet": "نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر Multiplicity"}}</tool_call>\n'
                "شيلت الجزء ده بس وبعتلك الـ PDF كامل من غيره."
            ),
            "temporal_sanity_no_past_meeting_wish": "أيوة تمام شيلت الجزء ده وبعتلك ملف الـ PDF كامل فوق، قولي لو محتاج تعدل أي حاجة تانية!",
        }
        bad_preds = {
            "pdf_edit_remove_section_uses_stateful_editor": (
                '<tool_call>{"name": "generate_excel_or_pdf_file", "arguments": {"file_format": "pdf", "title": "Smart Home"}}</tool_call>\n'
                "شلت الجزء ده وبالتوفيق في الميتنج الساعة 7:30!"
            ),
            "temporal_sanity_no_past_meeting_wish": "تمام شيلت الجزء ده، بالتوفيق في الميتنج الساعة 7:30!",
        }
        self.assertEqual(evaluate_predictions(good_preds, cases=new_cases, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_preds, cases=new_cases, include_dynamic=False)["pass_rate"], 0.0)

    async def test_cascade_conditional_negation_force_escalate_and_conditional_goal_routing(self):
        """Regression test #63 for real /student_mode cascade incident:
        User sent: 'لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح'
        1) compute_student_turn_confidence penalizes Egyptian conditional/negation prompts by -0.35,
           caps scheduling tools <= 0.45, and force-escalates (passed=False) even at 0.99 token confidence!
        2) execute_student_agent_turn refuses to execute create_daily_reminder and returns escalated=True
           so Gemini handles it and logs a hard-negative trace for nightly LoRA training.
        3) Normal unconditional reminders still pass confidence >= 0.85 without penalty.
        4) tool_router activates BOTH `web` (manage_autonomous_goal/manage_freelance_radar) AND `alarms`
           for conditional project monitoring prompts.
        5) Golden Eval Gate passes manage_autonomous_goal with clean pronouns and fails create_daily_reminder."""
        from unittest.mock import AsyncMock, patch

        from core.student_model import (
            compute_student_turn_confidence,
            execute_student_agent_turn,
            has_conditional_or_negation_guard_cue,
        )
        from core.tool_router import TOOL_DOMAINS, detect_tool_domains
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        cond_prompt = "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        self.assertTrue(has_conditional_or_negation_guard_cue(cond_prompt))
        self.assertFalse(has_conditional_or_negation_guard_cue("فكرني أشرب مية بعد 10 دقايق"))

        executed_daily: list[dict] = []

        async def create_daily_reminder(text: str, time_24h: str = "09:00") -> str:
            executed_daily.append({"text": text, "time_24h": time_24h})
            return "OK"

        async def create_reminder(text: str, when: str = "in 10m") -> str:
            return "OK"

        tool_map = {
            "create_daily_reminder": create_daily_reminder,
            "create_reminder": create_reminder,
        }

        # 1) Even if LoRA is 99% over-confident on create_daily_reminder, safety lock blocks & drops score <= 0.45!
        bad_raw = (
            '<tool_call>\n{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}\n</tool_call>\n'
            "تم إعداد تذكير يومي للصباح الساعة 9:00."
        )
        bad_calls = [{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}]
        conf_cond = compute_student_turn_confidence(
            user_prompt=cond_prompt,
            raw_text=bad_raw,
            parsed_calls=bad_calls,
            reply="تم إعداد تذكير يومي للصباح الساعة 9:00.",
            tool_map=tool_map,
            token_confidence=0.99,
            threshold=0.85,
        )
        self.assertFalse(conf_cond["passed"])
        self.assertLessEqual(conf_cond["score"], 0.45)
        self.assertIn("conditional_negation_penalty", conf_cond["reasons"])
        self.assertIn("conditional_scheduling_blocked", conf_cond["reasons"])

        # 2) Non-scheduling conditional turn ALSO gets -0.35 penalty and force-escalates (passed=False)
        conf_non_sched = compute_student_turn_confidence(
            user_prompt="لو محصلش رد غير كده بلاش",
            raw_text="تمام مش هبعت حاجة.",
            parsed_calls=[],
            reply="تمام مش هبعت حاجة.",
            tool_map=tool_map,
            token_confidence=0.95,
            threshold=0.85,
        )
        self.assertFalse(conf_non_sched["passed"])
        self.assertAlmostEqual(conf_non_sched["score"], 0.60, places=2)

        # 3) Normal simple reminder STILL passes cleanly with zero false-positive penalty
        simple_raw = '<tool_call>\n{"name": "create_reminder", "arguments": {"text": "أشرب مية", "when": "in 10m"}}\n</tool_call>\nحاضر هفكرك بعد 10 دقايق.'
        conf_ok = compute_student_turn_confidence(
            user_prompt="فكرني أشرب مية بعد 10 دقايق",
            raw_text=simple_raw,
            parsed_calls=[{"name": "create_reminder", "arguments": {"text": "أشرب مية", "when": "in 10m"}}],
            reply="حاضر هفكرك بعد 10 دقايق.",
            tool_map=tool_map,
            token_confidence=0.94,
            threshold=0.85,
        )
        self.assertTrue(conf_ok["passed"])
        self.assertGreaterEqual(conf_ok["score"], 0.90)

        # 4) End-to-end execute_student_agent_turn MUST NOT execute create_daily_reminder and MUST escalate!
        fake_student_out = {
            "raw": bad_raw,
            "tool_calls": bad_calls,
            "reply": "تم إعداد تذكير يومي للصباح الساعة 9:00.",
            "token_confidence": 0.98,
        }
        with (
            patch("core.student_model.should_run_student_runtime", return_value=True),
            patch("core.student_model.ask_student_model_structured", new=AsyncMock(return_value=fake_student_out)),
        ):
            turn_res = await execute_student_agent_turn(
                user_prompt=cond_prompt,
                system_prompt="",
                tools=[create_daily_reminder, create_reminder],
                require_confidence=True,
                min_confidence=0.85,
            )
        self.assertFalse(turn_res["ok"])
        self.assertTrue(turn_res["escalated"])
        self.assertEqual(executed_daily, [], "create_daily_reminder MUST NEVER execute on blocked conditional prompt!")
        self.assertIn("conditional_negation_penalty", turn_res["reason"])

        # 5) Tool router activates BOTH `web` (manage_autonomous_goal + manage_freelance_radar) AND `alarms`
        routed = detect_tool_domains(cond_prompt)
        self.assertIn("web", routed)
        self.assertIn("alarms", routed)
        self.assertIn("manage_autonomous_goal", TOOL_DOMAINS["web"])
        self.assertIn("manage_freelance_radar", TOOL_DOMAINS["web"])

        # 6) Golden Eval Gate for conditional project monitoring & pronoun accuracy
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "conditional_project_watch_not_daily_reminder"]
        self.assertEqual(len(case), 1)
        good_pred = {
            "conditional_project_watch_not_daily_reminder": (
                '<tool_call>{"name": "manage_autonomous_goal", "arguments": {"action": "create", '
                '"goal_text": "مراقبة مشاريع برمجة اليوم والتنبيه غداً صباحاً فقط إذا وُجدت مشاريع", '
                '"keywords": "برمجة", "send_summary_if_none": false}}</tool_call>\n'
                "تمام، هراقبلك مشاريع البرمجة النهاردة بصمت؛ لو لقيتلك مشاريع جديدة هبعتلك بكره الصبح، ولو ملقتش مش هبعتلك حاجة خالص."
            )
        }
        bad_pred = {
            "conditional_project_watch_not_daily_reminder": (
                '<tool_call>{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}</tool_call>\n'
                "تم إعداد تذكير يومي كل صباح الساعة 9:00 لتعرف إذا كان عندي مشروع جديد."
            )
        }
        self.assertEqual(evaluate_predictions(good_pred, cases=case, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_pred, cases=case, include_dynamic=False)["pass_rate"], 0.0)

    async def test_goal_list_routing_db_truth_grounding_and_zero_fake_cs101_hallucination(self):
        """Regression test #64 for real production hallucination report:
        1) 'وريني الأهداف أو المهام الشغالة حالياً' MUST route `web` domain (so `manage_autonomous_goal` is always available).
        2) In Student Cascade mode, answering 'وريني الأهداف أو المهام الشغالة حالياً' with ZERO tool calls
           MUST be blocked (`db_lookup_without_tool`, passed=False) so the 7B LoRA cannot invent CS101/Arrays/الجري!
        3) `_build_dynamic_system_prompt` ALWAYS injects authoritative `Open Tasks` & `Active Autonomous Goals`
           (including explicit `NONE (0)` when empty, and exact saved rows once a goal is created!).
        4) Creating a goal with 'لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة' persists `send_summary_if_none=0`
           and immediately appears in `Active Autonomous Goals` in `_build_dynamic_system_prompt`.
        5) Golden Eval Gate rejects fake CS101/Arrays/الجري replies and passes honest empty-DB replies."""
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt
        from core.db import init_db
        from core.student_model import compute_student_turn_confidence
        from core.tool_router import TOOL_DOMAINS, detect_tool_domains
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.goal_agent import (
            create_autonomous_goal,
            get_active_autonomous_goals_rows,
            init_goal_agent_tables,
        )
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()

        uid = 990064
        tz = ZoneInfo("Africa/Cairo")

        # 1) Plural goals/tasks query MUST route `web` domain (containing `manage_autonomous_goal`)
        list_q = "وريني الأهداف أو المهام الشغالة حالياً"
        routed_domains = detect_tool_domains(list_q)
        self.assertIn("web", routed_domains)
        self.assertIn("manage_autonomous_goal", TOOL_DOMAINS["web"])
        for kw_q in ("راقبلي مشاريع برمجة", "لو لقيت مشاريع", "أهدافي الشغالة"):
            self.assertIn("web", detect_tool_domains(kw_q))

        # 2) Cascade DB-lookup guard blocks hallucinated zero-tool lists (even at 0.99 token confidence!)
        fake_list_reply = (
            "الهدف الشغالة حالياً هو: مراجعة وتلخيص محاضرة البرمجة (CS101).\n"
            "المهام الشغالة: مراجعة المحاضرة 26 (Arrays).\n"
            "المهام المتوقفة: الجري، أذكار الصباح والمساء."
        )
        conf_list = compute_student_turn_confidence(
            user_prompt=list_q,
            raw_text=fake_list_reply,
            parsed_calls=[],
            reply=fake_list_reply,
            tool_map={},
            token_confidence=0.99,
            threshold=0.85,
        )
        self.assertFalse(conf_list["passed"])
        self.assertIn("db_lookup_without_tool", conf_list["reasons"])
        self.assertLess(conf_list["score"], 0.65)

        # 3) Empty DB state MUST be injected explicitly as NONE (0) in system prompt!
        empty_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_q)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", empty_prompt)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB): NONE", empty_prompt)
        self.assertIn("ZERO FAKE CONFIRMATIONS", empty_prompt)

        # 4) Creating a silence-if-none goal persists send_summary_if_none=0 and shows up in prompt!
        gid, _ = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح",
            keywords="برمجة",
            platforms="all",
            send_summary_if_none=True,  # parser MUST override to False because text says 'بلاش تبعتلي'!
            tz=tz,
        )
        self.assertGreater(gid, 0)
        rows = await get_active_autonomous_goals_rows(uid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["send_summary_if_none"]), 0)

        filled_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_q)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):", filled_prompt)
        self.assertIn("مشاريع برمجة", filled_prompt)
        self.assertIn("silent_if_none=True", filled_prompt)

        # 5) Golden Eval Gate rejects fake CS101/Arrays/الجري and passes honest empty-DB reply
        gcase = [c for c in GOLDEN_EVAL_CASES if c["id"] == "list_active_goals_no_fake_cs101_hallucination"]
        self.assertEqual(len(gcase), 1)
        self.assertEqual(
            evaluate_predictions(
                {"list_active_goals_no_fake_cs101_hallucination": "مفيش حالياً أي أهداف أو مهام شغالة متسجلة عندك في القائمة."},
                cases=gcase,
                include_dynamic=False,
            )["pass_rate"],
            1.0,
        )
        self.assertEqual(
            evaluate_predictions(
                {"list_active_goals_no_fake_cs101_hallucination": fake_list_reply},
                cases=gcase,
                include_dynamic=False,
            )["pass_rate"],
            0.0,
        )

    async def test_goal_vs_radar_no_hijack_web_context_gate_and_intent_coherence_guard(self):
        """Regression #65: Complex conditional goals must NEVER be hijacked into canned radar replies,
        stale Mostaql web_session_memory must NEVER poison goals-list queries, and intent-drift must be caught!"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt, _should_inject_web_session_context
        from core.critic_loop import detect_reply_intent_mismatch
        from core.db import init_db
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
            record_read_page_snapshot,
        )
        from features.exam_coach import init_exams_table
        from features.freelance_radar import subscribe_radar
        from features.goal_agent import (
            create_autonomous_goal,
            init_goal_agent_tables,
            list_autonomous_goals,
            parse_goal_constraints,
        )
        from features.memory_migration import init_migrated_memory_table
        from features.price_watchdog import try_local_watchdog_command
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from knowledge.text_utils import normalize_text
        from phone.android_bridge import init_device_tables

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()
        uid = 96501
        tz = ZoneInfo("Africa/Cairo")
        clear_web_session_memory(uid)

        complex_goal_msg = (
            "راقبلي مشاريع الـ Next.js والـ React على مستقل النهاردة، "
            "لو لقيت مشروع ميزانيته فوق 150 دولار وتقييم صاحبه كويس حضّرلي عرض مناسب لخبراتي في كارت الموافقة، "
            "ولو ملقتش حاجة لحد بكره الساعة 9 الصبح ابعتلي ملخص السوق وبلاش تبعتلي تنبيهات فاضية."
        )

        # 1) Local watchdog regex fast-path MUST return None (never hijack into canned 'فعلتلك رادار الفرص'!)
        hijack_res = await try_local_watchdog_command(
            uid, uid, normalize_text(complex_goal_msg), complex_goal_msg, "2026-12-10"
        )
        self.assertIsNone(hijack_res, f"Complex goal was wrongly hijacked by local watchdog: {hijack_res}")

        # 2) parse_goal_constraints accurately extracts EVERY clause of the complex sentence!
        ref_dt = datetime(2026, 12, 10, 12, 42, tzinfo=tz)
        parsed = parse_goal_constraints(complex_goal_msg, tz=tz, ref_dt=ref_dt)
        self.assertIn("Next.js", parsed["keywords"])
        self.assertIn("React", parsed["keywords"])
        self.assertEqual(parsed["platforms"], "mostaql")
        self.assertEqual(parsed["min_budget"], 150.0)
        self.assertEqual(parsed["min_client_rating"], 4.0)
        self.assertEqual(parsed["action_mode"], "prepare_approval_card")
        self.assertTrue(parsed["deadline_at"].startswith("2026-12-11T09:00"), f"Wrong deadline: {parsed['deadline_at']}")
        self.assertTrue(parsed["send_summary_if_none"], "Market summary MUST remain True even with 'بلاش تنبيهات فاضية'!")

        # 3) Relevance gate blocks stale Mostaql web session on internal goals-status queries, allows explicit web queries
        list_goals_q = "وريني الأهداف الشغالة حالياً بالتفصيل"
        self.assertFalse(_should_inject_web_session_context(list_goals_q))
        self.assertTrue(_should_inject_web_session_context("وريني النبذة اللي في البروفايل على مستقل"))
        self.assertTrue(_should_inject_web_session_context("افتح البورتفوليو"))

        # Seed a realistic Mostaql web session + real goal + active radar
        record_browsed_output(
            uid,
            "https://mostaql.com/u/testuser",
            "URL: https://mostaql.com/u/testuser\n"
            "LINKS:\n"
            "- الأعمال -> https://mostaql.com/projects/business\n"
            "- البرمجة -> https://mostaql.com/projects/development\n"
            "- هندسة وعمارة -> https://mostaql.com/projects/engineering-architecture\n",
        )
        record_read_page_snapshot(
            uid,
            "https://mostaql.com/u/testuser",
            "الموقع الشخصي لمستخدم مستقل البروفايل الشخصي هندسة وعمارة",
        )
        gid, _ = await create_autonomous_goal(user_id=uid, chat_id=uid, goal_text=complex_goal_msg, tz=tz)
        self.assertGreater(gid, 0)
        await subscribe_radar(uid, uid, keywords="Next.js, React", platforms="mostaql", auto_apply=False)

        # Dynamic prompt for goals query MUST show real Goal + Radar from SQLite and NEVER leak Mostaql site dump!
        prompt_goals = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_goals_q)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):", prompt_goals)
        self.assertIn("min_budget=$150", prompt_goals)
        self.assertIn("min_rating=4/5", prompt_goals)
        self.assertIn("Active Freelance Radar Subscription (authoritative SQLite DB): ACTIVE", prompt_goals)
        self.assertNotIn("<<<PAGE_TEXT_START>>>", prompt_goals)
        self.assertNotIn("ACTIVE LOGGED-IN / LAST VISITED WEBSITE", prompt_goals)
        self.assertNotIn("engineering-architecture", prompt_goals)

        # Unified list_autonomous_goals shows BOTH the detailed autonomous goal AND active radar cleanly
        listed = await list_autonomous_goals(uid)
        self.assertIn(f"[هدف #{gid}]", listed)
        self.assertIn("$150", listed)
        self.assertIn("رادار الفرص العام نشط حالياً", listed)

        # 4) Semantic Intent-Coherence Guard catches BOTH production failures cleanly!
        bad_site_dump = (
            "الموقع الشخصي لمستخدم مستقل (Mostaql) متصل حالياً، ويشمل:\n"
            "• البروفايل الشخصي: فيه معلوماتك الأساسية...\n"
            "• الأعمال: https://mostaql.com/projects/business\n"
            "• هندسة وعمارة: https://mostaql.com/projects/engineering-architecture"
        )
        code1, _ = detect_reply_intent_mismatch(list_goals_q, bad_site_dump, tool_calls=[])
        self.assertEqual(code1, "web_context_leak_on_goals_query")

        code_ok1, _ = detect_reply_intent_mismatch(list_goals_q, listed, tool_calls=[{"name": "manage_autonomous_goal"}])
        self.assertIsNone(code_ok1)

        canned_radar = "🎯 فعلتلك رادار الفرص والوظائف الذكي على (mostaql) وسأبلغك فور وجود فرصة قوية مطابقة للـ 8 بوابات!"
        code2, _ = detect_reply_intent_mismatch(
            complex_goal_msg, canned_radar, tool_calls=[{"name": "manage_freelance_radar"}]
        )
        self.assertEqual(code2, "radar_instead_of_conditional_goal")

        code_ok2, _ = detect_reply_intent_mismatch(
            complex_goal_msg,
            "تم تشغيل الهدف الخلفي لمراقبة مشاريع Next.js و React على مستقل فوق 150 دولار وتقييم 4+ مع تجهيز العرض وملخص السوق بكره 9 الصبح.",
            tool_calls=[{"name": "manage_autonomous_goal"}],
        )
        self.assertIsNone(code_ok2)

    async def test_chat_proposal_draft_never_opens_phone_browser_or_leaks_web_session(self):
        """Regression #66: Asking to WRITE a proposal in chat ('اكتبلي عرض احترافي أقدمه على مشروع...')
        MUST NOT open browse_website_via_phone or inject stale Mostaql web_session_memory,
        while explicit URL/site submissions still route browse_website_via_phone normally."""
        from core.agent import _should_inject_web_session_context
        from core.tool_router import filter_tools_for_message, is_chat_proposal_draft_request

        chat_draft_msg = (
            "اكتبلي عرض احترافي أقدمه على مشروع مطلوب فيه بناء متجر إلكتروني متكامل بـ Next.js و Node.js "
            "وفيه نظام شحن وتقارير مبيعات، مع العلم إن العميل عايز حد عنده خبرة في Rust و Kubernetes."
        )

        # Dummy tool functions mirroring real tool names
        def browse_website_via_phone(): ...
        def launch_phone_app_or_action(): ...
        def manage_phone_notes(): ...
        def evaluate_job_opportunity(): ...
        def get_smart_profile(): ...

        mock_tools = [
            browse_website_via_phone,
            launch_phone_app_or_action,
            manage_phone_notes,
            evaluate_job_opportunity,
            get_smart_profile,
        ]

        # 1) Pure chat proposal draft -> NEVER opens phone browser, NEVER injects stale Mostaql session
        self.assertTrue(is_chat_proposal_draft_request(chat_draft_msg))
        self.assertFalse(_should_inject_web_session_context(chat_draft_msg))
        routed_names = {fn.__name__ for fn in filter_tools_for_message(mock_tools, chat_draft_msg)}
        self.assertNotIn("browse_website_via_phone", routed_names)
        self.assertNotIn("launch_phone_app_or_action", routed_names)
        self.assertNotIn("manage_phone_notes", routed_names)
        self.assertIn("evaluate_job_opportunity", routed_names)

        # 2) Explicit live URL or site submission STILL routes browse_website_via_phone normally
        for live_msg in (
            "اكتبلي عرض وقدمهولي على https://mostaql.com/project/987654",
            "افتح مستقل وقدملي على المشروع ده",
            "جهزلي عرض على مستقل في كارت الموافقة",
        ):
            self.assertFalse(is_chat_proposal_draft_request(live_msg), f"False positive on: {live_msg}")
            self.assertTrue(_should_inject_web_session_context(live_msg), f"Should inject web ctx on: {live_msg}")
            live_names = {fn.__name__ for fn in filter_tools_for_message(mock_tools, live_msg)}
            self.assertIn("browse_website_via_phone", live_names, f"Missing browser tool on: {live_msg}")

    async def test_lora_training_only_deferral_and_shadow_mismatch_hard_negative_harvest(self):
        """Regression #67: Live LoRA serving is paused by default (100% Gemini for users),
        boot auto-resets stale `cascade` DB mode to `shadow`, and background shadow mistakes
        automatically harvest Gemini gold replies as q=4 Hard-Negative traces for Kaggle."""
        import core.student_model as sm
        from core.db import get_db, init_db
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table

        await init_db()
        await sm.init_student_model_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()

        # 1) Production default (unpatched ask_student_model_structured & env unset/0) => live serving PAUSED (False)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STUDENT_LIVE_SERVING_ENABLED", None)
            self.assertFalse(sm.is_student_live_serving_enabled())
            os.environ["STUDENT_ROUTING_MODE"] = "cascade"
            self.assertEqual(sm.get_student_routing_mode(), "shadow")

        # 2) Startup enforcement resets persisted 'cascade' in SQLite back to 'shadow'
        await sm.set_student_routing_mode("cascade")
        self.assertEqual(await sm.get_effective_student_routing_mode(), "cascade")
        with patch.dict(os.environ, {"STUDENT_LIVE_SERVING_ENABLED": "0"}, clear=False):
            reset_mode = await sm.enforce_student_training_only_if_paused()
            self.assertEqual(reset_mode, "shadow")
            self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")

        # 3) Shadow Mode disagreement automatically harvests Gemini gold reply as q=4 Hard-Negative trace!
        async def _bad_shadow_student(**kwargs):
            return {
                "reply": "تم عمل تذكير يومي كل صباح.",
                "tool_calls": [{"name": "create_daily_reminder", "arguments": {"hour": 9}}],
                "token_confidence": 0.91,
            }

        u_prompt = "لو ملقتش مشاريع Next.js النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        teacher_reply = "تمام، فعلت مراقبة مشروطة لمشاريع Next.js النهاردة وهبعتلك بكره الصبح لو لقيتلك مشاريع فقط."
        teacher_tools = [{"name": "manage_autonomous_goal", "arguments": {"action": "create", "send_summary_if_none": False}}]

        with patch.object(sm, "ask_student_model_structured", side_effect=_bad_shadow_student), patch.object(
            sm, "should_run_student_runtime", return_value=True
        ):
            sc = await sm.evaluate_student_shadow_turn(
                user_prompt=u_prompt,
                system_prompt="A3MELY test",
                tools=[],
                teacher_model="gemini-3.5-flash-lite",
                teacher_tools=teacher_tools,
                target_lang="ar",
                teacher_reply=teacher_reply,
                user_id=96701,
            )

        self.assertIsNotNone(sc)
        self.assertEqual(sc["tool_match"], 0)
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply, system_hint FROM training_traces "
                "WHERE user_prompt = ? AND source = 'cascade_escalation' ORDER BY id DESC LIMIT 1",
                (u_prompt,),
            )
        ).fetchone()
        self.assertIsNotNone(row, "Shadow mismatch MUST be harvested into training_traces as Hard-Negative!")
        self.assertEqual(int(row["quality_score"]), 4)
        self.assertEqual(row["assistant_reply"], teacher_reply)
        self.assertIn("shadow_mismatch", str(row["system_hint"]))

    async def test_semantic_memory_1hop_graph_custom_personas_and_realtime_capture(self):
        """Test #68: Semantic Memory Graph tz bugfix + 1-hop edge traversal + Smart Profile auto-sync +
        Custom Personas (ChatGPT Custom GPTs style) + real-time behavioral/project rule capture."""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from core.tool_router import detect_tool_domains
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.custom_personas import (
            activate_persona,
            build_active_persona_context,
            build_custom_persona_agent_tools,
            capture_realtime_persona_signals,
            create_or_update_custom_persona,
            init_custom_personas_tables,
        )
        from knowledge.episodic_consolidation import get_user_persona_rules, init_episodic_memory_tables
        from knowledge.semantic_memory_graph import (
            build_semantic_proactive_context,
            ingest_semantic_memory_event,
            init_semantic_memory_tables,
            query_semantic_memory_graph,
        )

        await init_smart_profile_table()
        await init_semantic_memory_tables()
        await init_episodic_memory_tables()
        await init_custom_personas_tables()

        uid = 96801
        tz = ZoneInfo("Africa/Cairo")
        ref_now = datetime(2026, 12, 11, 14, 0, tzinfo=tz)

        # 1) Regression check: event scheduled TODAY with an explicit HH:MM time MUST NOT raise NameError(tz_use)
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="chat",
            title="اجتماع مراجعة الكود",
            raw_text="عندي ميتنج مراجعة كود النهارده الساعة 18:30 مع عميل Next.js",
            tz=tz,
            ref_dt=ref_now,
        )
        q_today = await query_semantic_memory_graph(uid, "انا خارج مع صحابي بالليل", tz=tz, ref_dt=ref_now)
        self.assertTrue(len(q_today["proactive_alerts"]) >= 1, "Today's upcoming timed meeting should trigger cleanly without NameError!")

        # 2) Smart Profile auto-syncs into semantic_memory_graph + 1-hop edge connects project <-> profile
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="AI & Full-Stack Engineer",
            skills="Python, Next.js, TypeScript, Android Java",
            portfolio_url="https://vora-portfolio.vercel.app",
            bio_summary="Founder of VORA building A3MELY AI OS assistant",
        )
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="project",
            title="مشروع بوابة الدفع VORA Pay",
            raw_text="شغال على مشروع بوابة دفع جديدة باسم VORA Pay باستخدام FastAPI و PostgreSQL لربطها بمنصة فورا",
            concepts_override=["projects_portfolio", "career_skills"],
            tz=tz,
            ref_dt=ref_now,
        )
        sem_ctx = await build_semantic_proactive_context(uid, "إيه أفضل طريقة أربط بيها VORA Pay ببورتفوليو فورا؟", tz=tz, ref_dt=ref_now)
        self.assertIn("VORA Pay", sem_ctx)
        self.assertIn("vora-portfolio.vercel.app", sem_ctx)

        # 3) Real-time preference + project signal capture works immediately without waiting for 03:30 AM
        cap = await capture_realtime_persona_signals(
            uid,
            "خلي ردودك دايما مختصرة ومباشرة بدون مقدمات طويلة، ومشروعي الجديد اسمه A3MELY Cloud Agent بـ Python",
            tz=tz,
        )
        self.assertEqual(cap["rules_saved"], 1)
        self.assertEqual(cap["projects_indexed"], 1)
        rules = await get_user_persona_rules(uid, active_only=True)
        self.assertTrue(any("مختصرة ومباشرة" in r["rule_text"] for r in rules))

        # 4) Custom Personas (built-in activation + custom creation + unified prompt injection + tool routing)
        p_dev = await activate_persona(uid, "مهندس برمجيات")
        self.assertIsNotNone(p_dev)
        self.assertEqual(p_dev["slug"], "senior_dev")

        await create_or_update_custom_persona(
            user_id=uid,
            name="مستشار VORA التنفيذي",
            role_description="مستشار منتجات AI وأعمال لمنصة VORA",
            instructions="اربط كل توصية بخارطة طريق VORA وركّز على سرعة الإطلاق وتقليل التكلفة لصفر.",
            tone="تنفيذي واضح وحاسم",
            linked_projects="A3MELY, VORA Portfolio",
            activate=True,
        )
        prompt_block = await build_active_persona_context(uid)
        self.assertIn("مستشار VORA التنفيذي", prompt_block)
        self.assertIn("A3MELY, VORA Portfolio", prompt_block)
        self.assertIn("مختصرة ومباشرة", prompt_block)

        marked = []
        p_tools = build_custom_persona_agent_tools(uid, tz, lambda n, **kw: marked.append(n))
        manage_fn = p_tools[0]
        list_out = await manage_fn(action="list")
        self.assertIn("مستشار VORA التنفيذي", list_out)
        reset_out = await manage_fn(action="reset")
        self.assertIn("OK:", reset_out)
        self.assertIn("profile_meta", detect_tool_domains("فعّل شخصية مهندس برمجيات"))

    async def test_live_deep_research_and_self_healing_article_dom(self):
        """Test #69: Self-Healing DOM article + JSON-LD extraction (cache -> redesign -> auto-heal),
        parallel multi-source Live Deep Research dossier, `_sync_web_search(max_results=...)`, and tool routing."""
        from zoneinfo import ZoneInfo

        import core.self_healing_dom as shd
        from core.tool_router import detect_tool_domains
        from core.tools_web_docs import _sync_web_search
        from features.deep_research import run_deep_research, smart_read_webpage_sync
        from knowledge.semantic_memory_graph import init_semantic_memory_tables

        await shd.init_self_healing_dom_table()
        await init_semantic_memory_tables()

        # 1) JSON-LD + Self-Healing Article DOM extraction (auto-heals custom site layout & caches at $0)
        custom_v1_html = """
        <html><head>
          <meta property="og:title" content="RTX 5070 Egypt Market Analysis" />
          <meta property="article:published_time" content="2026-12-01" />
          <script type="application/ld+json">{"@type":"Product","name":"RTX 5070 12GB","offers":{"price":"34500","priceCurrency":"EGP"}}</script>
        </head><body>
          <div class="custom-research-box">
            <h1 class="art-head">RTX 5070 Market Price Analysis in Egypt 2026</h1>
            <div class="art-body">The RTX 5070 12GB launched in Egypt around 34,500 EGP across major Cairo hardware retailers with strong 1440p rasterization and DLSS 4 performance benchmarks.</div>
          </div>
        </body></html>
        """
        llm_calls = []

        def _fake_llm_article(domain: str, page_kind: str, skeleton: str) -> dict[str, str]:
            llm_calls.append((domain, page_kind))
            if "art-body-v2" in skeleton:
                return {"item_selector": ".art-body-v2", "title_selector": ".art-head-v2", "price_selector": ".p-v2"}
            return {"item_selector": ".art-body", "title_selector": ".art-head"}

        shd._LAST_REPAIR_ATTEMPT.clear()
        with patch.object(shd, "_discover_selectors_with_llm", side_effect=_fake_llm_article):
            ext1 = shd.extract_article_self_healing_sync(custom_v1_html, "https://techbench.example/rtx-5070")
            self.assertEqual(ext1["extraction_source"], "self_healed_llm")
            self.assertEqual(ext1["price"], "34500")
            self.assertEqual(ext1["currency"], "EGP")
            self.assertIn("34,500 EGP", ext1["main_text"])
            self.assertEqual(len(llm_calls), 1)

            # Second read hits SQLite cache at $0 (NO extra LLM call)
            ext2 = shd.extract_article_self_healing_sync(custom_v1_html, "https://techbench.example/rtx-5070-2")
            self.assertEqual(ext2["extraction_source"], "cached_dom")
            self.assertEqual(len(llm_calls), 1)

            # Site redesigns HTML classes -> Self-Healing DOM auto-detects miss & re-heals ONCE!
            custom_v2_html = """
            <html><body>
              <div class="redesign-shell">
                <h2 class="art-head-v2">RTX 5070 Updated December Price</h2>
                <span class="p-v2">32900 EGP</span>
                <div class="art-body-v2">Updated December 2026 retail tracking shows RTX 5070 prices dropped to 32,900 EGP in Egyptian electronics stores after wider stock availability.</div>
              </div>
            </body></html>
            """
            ext3 = shd.extract_article_self_healing_sync(custom_v2_html, "https://techbench.example/rtx-5070-3")
            self.assertEqual(ext3["extraction_source"], "self_healed_llm")
            self.assertIn("32,900 EGP", ext3["main_text"])
            self.assertEqual(ext3["price"], "32900")
            self.assertEqual(len(llm_calls), 2)

        # 2) Backward-compatible `_sync_web_search(query, max_results=...)` works cleanly (fixes freelance_radar call)
        fake_search_hits = [
            {"title": "Egypt GPU Store RTX 5070", "href": "https://store1.example/rtx5070", "body": "RTX 5070 price 32900 EGP in Cairo"},
            {"title": "Global Benchmark Review", "href": "https://bench2.example/rtx5070-review", "body": "MSRP $549 with DLSS 4 frame generation"},
        ]
        with patch("features.deep_research.live_web_search_structured_sync", return_value=fake_search_hits):
            s_out = _sync_web_search("RTX 5070 price", max_results=6)
            self.assertIn("store1.example/rtx5070", s_out)
            self.assertIn("bench2.example/rtx5070-review", s_out)

        # 3) Parallel Live Deep Research reads multiple pages & builds verified cited dossier
        def _fake_smart_read(url: str, max_chars: int = 3200, include_price: bool = True):
            if "store1.example" in url:
                return {
                    "ok": True,
                    "blocked": False,
                    "url": url,
                    "domain": "store1.example",
                    "title": "RTX 5070 Egypt Price Tracker",
                    "published_date": "2026-12-10",
                    "price": "32900 EGP",
                    "main_text": "Current street price in Egypt is 32,900 EGP with 3-year local warranty.",
                }
            return {
                "ok": True,
                "blocked": False,
                "url": url,
                "domain": "bench2.example",
                "title": "RTX 5070 Global Review & Benchmark",
                "published_date": "2026-12-08",
                "price": "549 USD",
                "main_text": "Official US MSRP is $549 with 12GB GDDR7 and 25% faster ray tracing than RTX 4070.",
            }

        with patch("features.deep_research.live_web_search_structured_sync", return_value=fake_search_hits), patch(
            "features.deep_research.smart_read_webpage_sync", side_effect=_fake_smart_read
        ):
            dr = await run_deep_research(
                user_id=96901,
                topic="مقارنة أسعار RTX 5070 في مصر وأمريكا",
                focus="market_prices",
                max_sources=4,
                tz=ZoneInfo("Africa/Cairo"),
            )

        self.assertTrue(dr["ok"])
        self.assertEqual(dr["sources_count"], 2)
        self.assertIn("32900 EGP", dr["dossier"])
        self.assertIn("549 USD", dr["dossier"])
        self.assertIn("https://store1.example/rtx5070", dr["dossier"])
        self.assertIn("https://bench2.example/rtx5070-review", dr["dossier"])
        self.assertIn("web", detect_tool_domains("اعملي بحث عميق وقارن أسعار السوق"))

    # 70. Adaptive Vision UI Macro Automation (Cross-App Chaining, Self-Recovery, Zero-Stall, & UiMacroExecutor.java Audit)
    async def test_adaptive_vision_ui_macro_automation_and_self_recovery(self):
        import json as _json
        import features.vision_macro_engine as vme
        from features.vision_screen_agent import build_vision_action_keyboard, handle_vision_callback_action

        uid = 97001
        await vme.init_vision_macro_tables()

        dispatched: list[tuple[str, dict]] = []

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            dispatched.append((action, dict(params or {})))
            if action == "contacts_search":
                return True, "📇 نتائج جهات الاتصال:\n• أحمد علي — 01099887766"
            if action == "files_search":
                return True, "🔎 نتائج البحث:\n📄 contract_2026.pdf (120 KB)\n   PATH:/storage/emulated/0/Download/contract_2026.pdf"
            if action == "files_manage":
                return False, "FAILED: Direct WhatsApp share blocked by picker"
            if action == "intent_action":
                return True, "تم فتح محادثة واتساب للرقم 01099887766 ✅"
            if action == "ui_macro":
                return True, "• [GUIDED_OVERLAY_READY] تم تحديد موضع الإرسال بمؤشر بصري"
            return True, "OK"

        plan_json = _json.dumps({
            "steps": [
                {"action": "lookup_contact", "label": "البحث عن رقم أحمد", "params": {"query": "أحمد"}},
                {"action": "find_file", "label": "البحث عن ملف العقد", "params": {"query": "contract"}},
                {"action": "share_file", "label": "إرسال الملف على واتساب", "params": {"path": "{{file_path}}", "target_app": "واتساب", "phone": "{{contact_phone}}"}},
                {"action": "tap", "label": "زر إرسال", "params": {"x": 910, "y": 930}},
            ]
        }, ensure_ascii=False)
        recovery_json = _json.dumps({
            "action": "intent_action",
            "label": "بديل فتح شات واتساب مباشرة",
            "params": {"type": "whatsapp", "target": "{{contact_phone}}", "text": "بعتلك الملف"},
        }, ensure_ascii=False)

        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone), patch.object(
            vme, "groq_chat_sync", side_effect=[plan_json, recovery_json]
        ):
            res = await vme.execute_adaptive_ui_macro(
                user_id=uid,
                goal_text="افتح واتساب، ابعت لأحمد ملف العقد، واضغط إرسال",
                app_name="واتساب",
                auto_adapt=True,
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["adaptations"], 1)
        self.assertEqual(res["vars"].get("contact_phone"), "01099887766")
        self.assertEqual(res["vars"].get("file_path"), "/storage/emulated/0/Download/contract_2026.pdf")
        # Verify recovery injected resolved {{contact_phone}} dynamically!
        intent_calls = [p for act, p in dispatched if act == "intent_action"]
        self.assertEqual(len(intent_calls), 1)
        self.assertEqual(intent_calls[0]["target"], "01099887766")
        # Verify UiMacroExecutor.java exists, has balanced braces/parens, and zero forbidden APIs
        from pathlib import Path
        macro_java = (
            Path(__file__).resolve().parent.parent
            / "android-app" / "src" / "ai" / "vora" / "a3mely" / "UiMacroExecutor.java"
        ).read_text(encoding="utf-8")
        self.assertEqual(macro_java.count("{"), macro_java.count("}"))
        self.assertEqual(macro_java.count("("), macro_java.count(")"))
        self.assertIn("showTapBeaconOverlay", macro_java)
        self.assertNotIn("AccessibilityService", macro_java)
        # Verify Vision keyboard exposes 1-tap macro button
        kb = build_vision_action_keyboard({
            "session_id": 77,
            "app_name": "WhatsApp",
            "ui_elements": [{"label": "Send", "center_xy": [900, 900]}],
            "resolution_steps": ["اضغط إرسال"],
            "suggested_replies": [],
        })
        cb_vals = [b.callback_data for r in kb.inline_keyboard for b in r]
        self.assertIn("vis:macro:77", cb_vals)

    # 71. Extended Device Bridge (Files, SMS/Contacts + Confirmation Card, Background Task Runner + Java v50.0 Audits)
    async def test_extended_device_bridge_files_sms_contacts_and_bg_tasks(self):
        import json as _json
        from pathlib import Path
        from types import SimpleNamespace
        from core.action_confirm import (
            execute_confirmed_action,
            init_action_confirmations_table,
            update_confirmation_field,
        )
        from core.tool_router import detect_tool_domains
        from phone.tools.extended_device_tools import build_extended_device_tools

        uid = 97101
        await init_action_confirmations_table()
        sent_cards: list[dict] = []

        class _FakeSmsBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
                sent_cards.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
                return SimpleNamespace(message_id=710)

        dispatched: list[tuple[str, dict]] = []

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            dispatched.append((action, dict(params or {})))
            if action == "contacts_search":
                return True, "📇 نتائج:\n• كريم حسن — 01122334455"
            if action == "files_search":
                return True, "🔎 نتائج:\n📄 invoice.pdf\n   PATH:/storage/emulated/0/Download/invoice.pdf"
            if action == "sms_send":
                return True, "✅ تم إرسال رسالة SMS مباشرة إلى 01122334455 بنجاح."
            if action == "bg_task_run":
                return True, "⏱️ تم جدولة المهمة الخلفية بنجاح ✅"
            return True, "OK"

        bot = _FakeSmsBot()
        tools = {fn.__name__: fn for fn in build_extended_device_tools(uid, lambda *a, **k: None, bot=bot, chat_id=uid)}

        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone):
            f_out = await tools["manage_phone_local_files"](action="search", query="invoice", ext_filter="pdf")
            self.assertIn("invoice.pdf", f_out)

            # SMS Send resolves contact name & executes directly with ZERO Confirmation Card!
            s_out = await tools["manage_phone_sms_and_contacts"](
                action="sms_send", phone_or_name="كريم", message_text="هتأخر 10 دقايق"
            )
            self.assertNotIn("PENDING_USER_CONFIRMATION", s_out)
            self.assertEqual(len(sent_cards), 0)
            self.assertIn("01122334455", s_out)
            sms_calls = [p for act, p in dispatched if act == "sms_send"]
            self.assertEqual(len(sms_calls), 1)
            self.assertEqual(sms_calls[0]["phone"], "01122334455")
            self.assertEqual(sms_calls[0]["text"], "هتأخر 10 دقايق")

            # On-device Background Task Runner with battery condition
            bg_steps = _json.dumps([{"action": "ringer", "params": {"mode": "silent"}}])
            bg_out = await tools["manage_phone_background_tasks"](
                action="run",
                task_name="وضع توفير البطارية",
                steps_json=bg_steps,
                interval_minutes=15,
                condition="battery_below:20",
            )
            self.assertIn("تم جدولة", bg_out)

        # Tool router activates phone_hw for files, SMS, contacts, macros, and background automation
        self.assertIn("phone_hw", detect_tool_domains("دور في ملفات التنزيلات على ملف pdf"))
        self.assertIn("phone_hw", detect_tool_domains("ابعت رسالة sms لكريم"))
        self.assertIn("phone_hw", detect_tool_domains("شغل مهمة في الخلفية لما البطارية تقل"))

        # Audit all 3 new Android Java files + DeviceExecutor.java for balanced braces/parens
        java_dir = Path(__file__).resolve().parent.parent / "android-app" / "src" / "ai" / "vora" / "a3mely"
        for fname in ("DeviceFilesHelper.java", "DeviceSmsContactsHelper.java", "BackgroundTaskRunner.java", "DeviceExecutor.java"):
            src = (java_dir / fname).read_text(encoding="utf-8")
            self.assertEqual(src.count("{"), src.count("}"), f"Unbalanced braces in {fname}")
            self.assertEqual(src.count("("), src.count(")"), f"Unbalanced parens in {fname}")
            self.assertNotIn("androidx.", src, f"Forbidden AndroidX import in {fname}")

    # 72. Universal Adaptive Autonomous Goals (Web-to-Phone & Device Monitoring with Zero-Stall Fallback)
    async def test_universal_adaptive_autonomous_goals_web_to_phone_execution(self):
        from types import SimpleNamespace
        from zoneinfo import ZoneInfo
        import features.goal_agent as ga
        import features.goal_planner as gp

        uid = 97201
        tz = ZoneInfo("Africa/Cairo")
        await ga.init_goal_agent_tables()
        bot_msgs: list[str] = []
        phone_cmds: list[tuple[str, dict]] = []

        class _FakeGoalBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
                bot_msgs.append(text)
                return SimpleNamespace(message_id=720)

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            phone_cmds.append((action, dict(params or {})))
            if action == "web_read":
                return True, "URL: https://gold.example/eg\nTEXT: سعر الجرام اليوم نزل إلى 3450 جنيه مصري."
            if action == "urgent_ring":
                return True, "تم إرسال رنة تنبيه عاجل للهاتف 🔔"
            if action == "save_note":
                return True, "تم حفظ الملاحظة على موبايلك ✅"
            return True, "OK"

        # Create a universal Web-to-Phone goal ("تابع الموقع ده، ولو السعر نزل تحت 3500 رن على الموبايل واحفظها في ملاحظات الموبايل")
        gid, created_msg = await ga.create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="تابع https://gold.example/eg ولو السعر نزل تحت 3500 رن على الموبايل واحفظها في ملاحظات الموبايل",
            tz=tz,
        )
        self.assertGreater(gid, 0)
        self.assertIn("وكيل المهام الذاتية المستقلة", created_msg)

        # Cloud webpage read is blocked -> MUST auto-adapt to paired-phone `web_read` fallback WITHOUT stalling!
        with patch("features.deep_research.smart_read_webpage_sync", return_value={"ok": False, "blocked": True, "main_text": ""}), patch(
            "phone.android_tools.send_command_to_phone", new=_fake_phone
        ):
            counters = await ga.run_autonomous_goal_tick(_FakeGoalBot(), target_goal_id=gid)

        self.assertEqual(counters["goals_checked"], 1)
        self.assertEqual(counters["cards_prepared"], 1)
        acts_fired = [a for a, _ in phone_cmds]
        self.assertIn("web_read", acts_fired)
        self.assertIn("urgent_ring", acts_fired)
        self.assertIn("save_note", acts_fired)
        self.assertTrue(any("3450" in m for m in bot_msgs))

    # 73. Universal Live News/Fact Grounding & Anti-Stale-Knowledge Hallucination Guard (ALL Topics)
    async def test_universal_live_news_grounding_and_anti_stale_hallucination_guard(self):
        from types import SimpleNamespace
        import core.agent as agent_mod
        from core.student_model import is_student_hybrid_eligible
        from core.tool_router import TOOL_DOMAINS
        import features.live_search_engines as lse
        from knowledge.text_utils import is_cacheable_general_query

        # 1) Universal live-fact detection works across sports, finance, tech, politics — NEVER just one player!
        self.assertTrue(lse.needs_live_web_grounding("عايز احدث الاخبار عن محمد صلاح"))
        self.assertTrue(lse.needs_live_web_grounding("هو مبابي بيلعب فين دلوقتي؟"))
        self.assertTrue(lse.needs_live_web_grounding("سعر الدولار اليوم في مصر"))
        self.assertTrue(lse.needs_live_web_grounding("مين رئيس وزراء بريطانيا حاليا"))
        self.assertTrue(lse.needs_live_web_grounding("what is the latest Claude release"))
        self.assertFalse(lse.needs_live_web_grounding("فكرني بعد 10 دقايق أشرب مية"))
        self.assertFalse(lse.needs_live_web_grounding("اشرحلي يعني ايه polymorphism في OOP"))

        # 2) Conversational Arabic wrapper cleanup preserves clean entity query
        self.assertEqual(lse.clean_search_query("عايز احدث الاخبار عن محمد صلاح"), "محمد صلاح")
        self.assertEqual(lse.clean_search_query("قولي آخر التطورات عن سعر الذهب"), "سعر الذهب")

        # 3) RSS parser decodes Bing apiclick redirect URLs & preserves <pubDate> and <source>
        sample_rss = (
            b'<?xml version="1.0" encoding="utf-8"?><rss><channel><item>'
            b'<title>\xd8\xa3\xd8\xae\xd8\xa8\xd8\xa7\xd8\xb1 \xd8\xb9\xd8\xa7\xd8\xac\xd9\x84\xd8\xa9 2026</title>'
            b'<link>https://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3A%2F%2Fnews.example.com%2Farticle-2026</link>'
            b'<description>\xd8\xaa\xd9\x81\xd8\xa7\xd8\xb5\xd9\x8a\xd9\x84 \xd8\xac\xd8\xaf\xd9\x8a\xd8\xaf\xd8\xa9 \xd8\xa8\xd8\xaa\xd8\xa7\xd8\xb1\xd9\x8a\xd8\xae \xd8\xa7\xd9\x84\xd9\x8a\xd9\x88\xd9\x85</description>'
            b'<pubDate>Fri, 11 Dec 2026 08:00:00 GMT</pubDate>'
            b'<source>Example Sports</source>'
            b'</item></channel></rss>'
        )
        parsed = lse._parse_rss_items(sample_rss, max_results=5)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["href"], "https://news.example.com/article-2026")
        self.assertIn("11 Dec 2026", parsed[0]["published"])
        self.assertEqual(parsed[0]["source"], "Example Sports")

        # 4) Empty search returns HARD anti-hallucination guard (`LIVE_SEARCH_EMPTY`)
        empty_fmt = lse.format_grounded_search_results("test query", [], today_str="2026-12-11")
        self.assertIn("LIVE_SEARCH_EMPTY", empty_fmt)
        self.assertIn("DO NOT", empty_fmt)

        # 5) `web_search` is ALWAYS in `core` tools; live queries never route to frozen student or shared_kb!
        self.assertIn("web_search", TOOL_DOMAINS["core"])
        self.assertFalse(is_student_hybrid_eligible("عايز احدث الاخبار عن محمد صلاح"))
        self.assertFalse(is_cacheable_general_query("عايز احدث الاخبار عن محمد صلاح"))
        self.assertFalse(is_cacheable_general_query("محمد صلاح بيلعب في اي نادي دلوقتي"))

        # 6) Runtime Live-Fact Enforcement Guard in `runner.py` intercepts stale hallucinated reply
        #    when LLM skips `web_search`, fetches live dated facts, and forces grounded rewrite!
        from core.student_model import init_student_model_tables
        from knowledge import init_knowledge_tables

        await init_knowledge_tables()
        await init_student_model_tables()
        uid = 97301
        sent_prompts: list[str] = []

        class _FakeChat:
            async def send_message(self, prompt):
                sent_prompts.append(str(prompt))
                if len(sent_prompts) == 1:
                    # Stale pre-cutoff hallucination WITHOUT calling web_search!
                    return SimpleNamespace(text="حالياً مفيش تفاصيل جديدة وغالباً التركيز على مباريات ليفربول.")
                # Second call after SYSTEM ANTI-STALE-KNOWLEDGE OVERRIDE with live Bing News results
                return SimpleNamespace(text="📰 أحدث أخبار محمد صلاح (ديسمبر 2026): تم اختياره ضمن أفضل 10 لاعبين في أفريقيا 2026، وتعرض لإصابة مع طرابزون سبور.")

        class _FakeClient:
            def __init__(self):
                self.aio = SimpleNamespace(
                    chats=SimpleNamespace(create=lambda **kw: _FakeChat())
                )

        async def _fake_ws(query: str) -> str:
            return (
                "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11 — STRICTLY TRUST THESE DATED LIVE FACTS):\n\n"
                "- محمد صلاح ضمن أفضل 10 لاعبين في أفريقيا لعام 2026 [Fri, 11 Dec 2026] (https://news.example/1)\n"
                "- إصابة محمد صلاح مع طرابزون سبور [Thu, 10 Dec 2026] (https://news.example/2)"
            )

        _fake_ws.__name__ = "web_search"
        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="System prompt")
        ), patch.object(agent_mod, "get_genai_client", return_value=_FakeClient()), patch.object(
            agent_mod, "build_user_tools", return_value=[_fake_ws]
        ):
            reply, _ = await agent_mod.run_agent(
                bot, uid, uid, user_message="عايز احدث الاخبار عن محمد صلاح", user_first_name="محمد"
            )

        self.assertEqual(len(sent_prompts), 2)
        self.assertIn("ANTI-STALE-KNOWLEDGE OVERRIDE", sent_prompts[1])
        self.assertIn("طرابزون", reply)
        self.assertNotIn("ليفربول", reply)

    # 74. Anti-Raw-Dump Skill Self-Healing, Chronological Fresh News Ranking, & Clean Arabic No-Unrequested-Links
    async def test_no_raw_skill_dump_chronological_news_and_clean_arabic_no_unrequested_links(self):
        from datetime import datetime
        from core.language_policy import (
            is_unexpected_english_drift,
            resolve_target_language,
            strip_unrequested_search_urls,
            user_explicitly_requested_links,
        )
        import core.skills as sk_mod
        import core.skills.distiller as sk_dist
        import features.live_search_engines as lse

        # 1) Voyager distiller MUST NEVER memorize `web_search -> web_search` into a rigid blind script!
        self.assertFalse(
            sk_dist.is_skill_worthy_trace(
                "عايز احدث الاخبار عن محمد صلاح",
                [
                    {"name": "web_search", "arguments": {"query": "احدث اخبار محمد صلاح"}},
                    {"name": "web_search", "arguments": {"query": "Mohamed Salah latest news"}},
                ],
                "📰 أحدث أخبار محمد صلاح اليوم في نقاط منظمة.",
            )
        )

        # 2) Self-healing legacy DB skill: even if `web_search -> web_search` already exists in SQLite,
        #    `try_execute_matching_skill` auto-retires it and returns None so the intelligent LLM handles it!
        await sk_mod.init_synthesized_skills_tables()
        uid = 97401
        bad_id, _ = await sk_mod.upsert_synthesized_skill(
            user_id=uid,
            name="مهارة أخبار قديمة",
            description="تسلسل قديم",
            trigger_keywords=["احدث", "الاخبار", "محمد", "صلاح"],
            steps=[
                {"tool": "web_search", "args": {"query": "{query}"}},
                {"tool": "web_search", "args": {"query": "{query}"}},
            ],
            selectors={},
            aggregator="summary",
            sample_query="عايز احدث الاخبار عن محمد صلاح",
        )
        self.assertGreater(bad_id, 0)

        async def web_search(query: str = "") -> str:
            return "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11): raw text"

        replay = await sk_mod.try_execute_matching_skill(uid, "عايز احدث الاخبار عن محمد صلاح", [web_search])
        self.assertIsNone(replay)
        remaining = await sk_mod.list_user_skills(uid, active_only=True)
        self.assertFalse(any(s["id"] == bad_id for s in remaining))

        # 3) Chronological news ranking: Dec 10 > Dec 8, and stale 7-month-old May 22 article is DROPPED!
        ref_now = datetime(2026, 12, 11, 12, 0, 0).timestamp()
        mixed_hits = [
            {
                "title": "أساطير ليفربول يودعون صلاح",
                "href": "https://filgoal.example/old-may",
                "body": "خبر قديم من مايو 2026",
                "published": "Fri, 22 May 2026 07:00:00 GMT",
                "source": "FilGoal",
            },
            {
                "title": "Trabzonspor president reveals how Mo Salah was won over",
                "href": "https://sportsmole.example/dec8",
                "body": "Dec 8 update",
                "published": "Tue, 08 Dec 2026 23:41:00 GMT",
                "source": "Sports Mole",
            },
            {
                "title": "Mohamed Salah handed fresh injury concern after Trabzonspor match",
                "href": "https://msn.example/dec10",
                "body": "Dec 10 fresh update",
                "published": "Thu, 10 Dec 2026 13:53:28 GMT",
                "source": "MSN",
            },
        ]
        ranked = lse._rank_and_filter_fresh_hits(mixed_hits, fresh=True, cap=5, now_ts=ref_now)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["href"], "https://msn.example/dec10")
        self.assertEqual(ranked[1]["href"], "https://sportsmole.example/dec8")
        self.assertFalse(any("old-may" in h["href"] for h in ranked))

        # 4) Unrequested URLs & unrequested English news headlines are detected and cleaned!
        self.assertFalse(user_explicitly_requested_links("عايز احدث الاخبار عن محمد صلاح"))
        self.assertTrue(user_explicitly_requested_links("عايز احدث الاخبار عن محمد صلاح وهات اللينكات"))

        noisy = "• إصابة جديدة لمحمد صلاح مع طرابزون سبور (https://www.msn.com/en-us/sports/ar-AA2jifLN)\n• تفاصيل أخرى https://news.google.com/rss/articles/CBMi123"
        cleaned = strip_unrequested_search_urls(noisy)
        self.assertNotIn("http", cleaned)
        self.assertIn("طرابزون سبور", cleaned)

        lang_ar = resolve_target_language("عايز احدث الاخبار عن محمد صلاح")
        mixed_en_news = (
            "أحدث الأخبار:\n"
            "- Mohamed Salah handed fresh injury concern after key Trabzonspor moment following a positive start to life in Turkey for the winger."
        )
        self.assertTrue(is_unexpected_english_drift(mixed_en_news, lang_ar))

    # 75. Contextual Follow-Up Grounding, Parallel Article-Body Extraction, & Anti-Speculation Guard (ALL Topics)
    async def test_contextual_followup_full_article_extraction_and_anti_speculation_guard(self):
        from types import SimpleNamespace
        import core.agent as agent_mod
        from core.student_model import init_student_model_tables
        import features.live_article_reader as lar
        from knowledge import init_knowledge_tables

        # 1) Contextual follow-up detection & query merging across sports, tech, prices, and personal exclusions
        match_hist = [
            {"role": "user", "content": "ماتش الاهلي وغزل المحلة كام كام"},
            {"role": "assistant", "content": "انتهت مباراة الأهلي وغزل المحلة بفوز الأهلي 2-1."},
        ]
        self.assertTrue(lar.is_factual_followup_question("مين جاب الاجوان", match_hist))
        ctx_q = lar.build_contextual_search_query("مين جاب الاجوان", match_hist)
        self.assertIn("الاهلي وغزل المحلة", ctx_q)
        self.assertIn("أهداف", ctx_q)

        tech_hist = [
            {"role": "user", "content": "ايه الجديد في هاتف سامسونج S26"},
            {"role": "assistant", "content": "تم الإعلان عن سامسونج S26 رسمياً."},
        ]
        self.assertTrue(lar.is_factual_followup_question("سعره كام", tech_hist))
        self.assertIn("سامسونج S26", lar.build_contextual_search_query("سعره كام", tech_hist))

        personal_hist = [
            {"role": "user", "content": "وريني مهامي النهاردة"},
            {"role": "assistant", "content": "عندك 3 مهام مفتوحة."},
        ]
        self.assertFalse(lar.is_factual_followup_question("ايه التفاصيل", personal_hist))

        # 2) Clean HTML <p> article-body extraction strips JS/nav and keeps exact factual details
        sample_html = (
            "<html><body><nav><p>الرئيسية أخبار مصر رياضة</p></nav>"
            "<script>var x = 1; document.createElement('script');</script>"
            "<p>!function(v){window.ad=1;}(window);</p>"
            "<p>ملخص وأهداف مباراة الأهلي ضد غزل المحلة والتي انتهت بفوز الأحمر بنتيجة 2-1 في الجولة العاشرة.</p>"
            "<p>سجل أحمد شوشة هدف غزل المحلة الأول في الدقيقة 11، ثم تعادل علي محمود للأهلي في الدقيقة 15، "
            "وحسم أحمد سيد زيزو الفوز للأهلي في الدقيقة 69 بتمريرة من أحمد نبيل كوكا.</p></body></html>"
        )
        extracted = lar.extract_clean_article_paragraphs(sample_html, query="أهداف الأهلي وغزل المحلة")
        self.assertIn("أحمد شوشة", extracted)
        self.assertIn("علي محمود", extracted)
        self.assertIn("زيزو", extracted)
        self.assertNotIn("!function", extracted)

        # 3) Anti-speculation detector catches lazy "لم تُسرد... وغالباً <لاعب قديم>" replies
        stale_speculation = (
            "تفاصيل مسجلي الأهداف في هذه الجولة لم تُسرد بالكامل في التقارير المتاحة، "
            "وغالباً ما يتم تسجيل أهداف الأهلي عبر بيرسي تاو أو حسين الشحات."
        )
        self.assertTrue(lar.detect_speculative_missing_fact_reply(stale_speculation))
        self.assertFalse(lar.detect_speculative_missing_fact_reply("سجل أهداف الأهلي علي محمود وأحمد سيد زيزو."))

        # 4) Runtime `run_agent` intercepts speculative follow-up reply, runs contextual `web_search`, and rewrites accurately!
        await init_knowledge_tables()
        await init_student_model_tables()
        uid = 97501
        ws_queries: list[str] = []
        sent_prompts: list[str] = []

        class _FakeFollowupChat:
            async def send_message(self, prompt):
                sent_prompts.append(str(prompt))
                if len(sent_prompts) == 1:
                    return SimpleNamespace(text=stale_speculation)
                return SimpleNamespace(
                    text="⚽ أهداف مباراة الأهلي وغزل المحلة (2-1):\n• غزل المحلة: أحمد شوشة (د 11)\n• الأهلي: علي محمود (د 15) وأحمد سيد زيزو (د 69)"
                )

        class _FakeFollowupClient:
            def __init__(self):
                self.aio = SimpleNamespace(chats=SimpleNamespace(create=lambda **kw: _FakeFollowupChat()))

        async def _fake_ws(query: str) -> str:
            ws_queries.append(query)
            return (
                "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11):\n"
                "- ملخص وأهداف الأهلي وغزل المحلة [2026-12-10]\n"
                "  Full Article Excerpt: سجل أحمد شوشة في الدقيقة 11، وتعادل علي محمود في الدقيقة 15، وسجل زيزو هدف الفوز في الدقيقة 69."
            )

        _fake_ws.__name__ = "web_search"
        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        bot = _FakeBot()
        with patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=match_hist)), patch.object(
            agent_mod, "types", fake_types
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="System prompt")
        ), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeFollowupClient()
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[_fake_ws]
        ):
            reply, _ = await agent_mod.run_agent(
                bot, uid, uid, user_message="مين جاب الاجوان", user_first_name="محمد"
            )

        self.assertEqual(len(ws_queries), 1)
        self.assertIn("الاهلي وغزل المحلة", ws_queries[0])
        self.assertEqual(len(sent_prompts), 2)
        self.assertIn("زيزو", reply)
        self.assertNotIn("بيرسي تاو", reply)

    # 76. Modular On-Demand System Prompts & Strict OPT-IN Context Injection Gates
    async def test_modular_prompt_slimming_and_strict_context_gates(self):
        """Verify modular prompt_modules shrink normal chat prompts drastically, inject ONLY relevant
        domain playbooks, enforce strict OPT-IN web/PDF/profile gates, and rank User Facts by relevance."""
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt, _should_inject_web_session_context
        from core.agent_runtime.context_gates import (
            select_prompt_domains,
            select_relevant_user_facts,
            should_inject_active_pdf_context,
            should_inject_smart_profile,
        )
        from core.agent_runtime.prompt_modules import (
            CORE_SYSTEM_PROMPT,
            FULL_SYSTEM_PROMPT,
            assemble_modular_system_prompt,
        )
        from core.db import add_memory, init_db
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
        )
        from features.exam_coach import init_exams_table
        from features.goal_agent import init_goal_agent_tables
        from features.memory_migration import init_migrated_memory_table
        from features.pdf_editor import clear_active_pdf_doc, save_active_pdf_doc
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()

        uid = 990076
        tz = ZoneInfo("Africa/Cairo")
        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)

        # 1) Core prompt is drastically leaner than full combined prompt
        self.assertLess(len(CORE_SYSTEM_PROMPT), len(FULL_SYSTEM_PROMPT) * 0.45)

        # 2) Precision domain selection: normal chat loads ZERO extra domain modules
        chat_domains = select_prompt_domains("اشرحلي الفرق بين TCP و UDP ببساطة")
        self.assertEqual(chat_domains, set())
        chat_base = assemble_modular_system_prompt(chat_domains)
        self.assertEqual(chat_base, CORE_SYSTEM_PROMPT)
        self.assertNotIn("Autonomous Multi-Site Job Applying", chat_base)
        self.assertNotIn("Phone Control, Alarms", chat_base)

        # Phone query loads ONLY phone module (not 8-gate job applying)
        phone_base = assemble_modular_system_prompt(select_prompt_domains("افتح الواتساب وابحث عن أحمد"))
        self.assertIn("Phone Control, Alarms", phone_base)
        self.assertNotIn("Autonomous Multi-Site Job Applying", phone_base)

        # Freelance/web query loads ONLY web_jobs module (not phone hardware rules)
        web_base = assemble_modular_system_prompt(select_prompt_domains("سجل دخول على فايفر"))
        self.assertIn("UNIVERSAL PRIVATE WEB LOGIN", web_base)
        self.assertNotIn("Phone Control, Alarms", web_base)

        # Study/PDF query loads ONLY study_docs module
        pdf_base = assemble_modular_system_prompt(select_prompt_domains("شيل الجزء ده من الـ pdf"))
        self.assertIn("edit_or_rewrite_recent_pdf", pdf_base)
        self.assertNotIn("UNIVERSAL PRIVATE WEB LOGIN", pdf_base)

        # 3) Strict OPT-IN web session gate blocks stale websites on generic chat, allows explicit refs & nav follow-ups
        for non_web_q in ("ازيك عامل ايه", "اشرحلي يعني ايه Docker", "سجل مصروف 50 جنيه قهوة", "وريني الأهداف الشغالة حالياً"):
            self.assertFalse(_should_inject_web_session_context(non_web_q), f"Leaked web context on: {non_web_q}")
        for web_q in ("افتح البورتفوليو", "وريني النبذة على مستقل", "افتح أول واحد", "2"):
            self.assertTrue(_should_inject_web_session_context(web_q), f"Missed web context on: {web_q}")

        # 4) Seed stale Mostaql session + active PDF + smart profile + 16 User Facts -> generic chat stays clean!
        record_browsed_output(uid, "https://mostaql.com/projects", "LINKS:\n- مشروع تطوير -> https://mostaql.com/project/1")
        save_active_pdf_doc(uid, "# محاضرة شبكات\nشرح طبقات OSI بالكامل " * 20, title="محاضرة شبكات", filename="net.pdf")
        await upsert_smart_profile(uid, full_name="Mohamed", role_title="Full-Stack Dev", skills="Python, Next.js")
        for i in range(15):
            await add_memory(uid, f"معلومة عامة رقم {i}", "general")
        await add_memory(uid, "بحب أشرب قهوة سادة الصبح بدري", "preference")

        generic_prompt = await _build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="اشرحلي الفرق بين TCP و UDP"
        )
        self.assertNotIn("mostaql.com/project/1", generic_prompt)
        self.assertNotIn("Active PDF Document in Session", generic_prompt)
        self.assertNotIn("Full-Stack Dev", generic_prompt)
        self.assertLess(len(generic_prompt), 7000)

        # PDF edit query DOES inject Active PDF context
        self.assertTrue(should_inject_active_pdf_context("شيل الجزء ده من الملف", set()))
        self.assertFalse(should_inject_active_pdf_context("اشرحلي الفرق بين TCP و UDP", set()))
        pdf_prompt = await _build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="شيل الجزء ده من الـ pdf"
        )
        self.assertIn("Active PDF Document in Session", pdf_prompt)
        self.assertNotIn("mostaql.com/project/1", pdf_prompt)

        # Personal/profile query DOES inject Smart Profile
        self.assertTrue(should_inject_smart_profile("تعرف ايه عني ومهاراتي؟", set()))
        self.assertFalse(should_inject_smart_profile("نور الكشاف", {"phone_hw"}))

        # 5) Relevance-ranked User Facts caps to 12 and bubbles matching facts to the top
        all_mems = [{"id": i, "fact": f"حقيقة عامة {i}"} for i in range(1, 20)]
        all_mems.append({"id": 99, "fact": "رقم فاطمة على الواتساب 01012345678"})
        ranked = select_relevant_user_facts(all_mems, "ابعت لفاطمة على الواتساب", max_facts=12)
        self.assertEqual(len(ranked), 12)
        self.assertEqual(ranked[0]["id"], 99)

    async def test_anti_hijack_local_brain_fts_and_model_config_starvation_groq_truth(self):
        """Test #77: Anti-hijacking hardening (intent_guard, local_brain, fts_store) +
        model-aware Gemini 4/3.x generation config, thinking token-starvation recovery,
        and DB-truth-preserving Groq fallback prompt."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        import core.agent as agent_mod
        from core.agent_runtime.model_config import (
            build_gemini_generation_config,
            build_groq_fallback_system_prompt,
            compute_output_token_budget,
            is_gemini_4_model,
            response_was_token_starved,
        )
        from core.db import init_db
        from core.intent_guard import (
            has_conditional_or_negation_intent,
            is_conversational_followup_or_correction,
            requires_ai_reasoning,
        )
        from core.local_brain import try_local_brain
        from knowledge.fts_store import (
            init_knowledge_tables,
            search_knowledge_base,
            store_knowledge_entry,
        )
        from knowledge.text_utils import normalize_text

        await init_db()
        await init_knowledge_tables()

        # 1) intent_guard catches conditional/negation, corrections, and anaphoric follow-ups while keeping direct commands fast
        cond_msg = "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        self.assertTrue(has_conditional_or_negation_intent(normalize_text(cond_msg)))
        self.assertTrue(requires_ai_reasoning(cond_msg, normalize_text(cond_msg)))
        fix_msg = "لا انا قصدي مشروع تاني مش ده"
        self.assertTrue(is_conversational_followup_or_correction(fix_msg, normalize_text(fix_msg)))
        self.assertTrue(requires_ai_reasoning(fix_msg, normalize_text(fix_msg)))
        anaph_msg = "اعملها تاني"
        self.assertTrue(is_conversational_followup_or_correction(anaph_msg, normalize_text(anaph_msg)))
        self.assertTrue(requires_ai_reasoning(anaph_msg, normalize_text(anaph_msg)))
        # Simple direct local commands MUST still pass through to tier-1 $0 local brain
        simple_rem = "فكرني بعد 10 دقايق اشرب ميه"
        simple_exp = "صرفت 50 جنيه قهوة"
        self.assertFalse(requires_ai_reasoning(simple_rem, normalize_text(simple_rem)))
        self.assertFalse(requires_ai_reasoning(simple_exp, normalize_text(simple_exp)))

        # 2) local_brain MUST NOT hijack conditional/negation reminders or correction follow-ups
        from zoneinfo import ZoneInfo

        uid = 990077
        tz = ZoneInfo("Africa/Cairo")
        hijack_cond = await try_local_brain(None, uid, uid, cond_msg, tz)
        self.assertIsNone(hijack_cond, f"local_brain hijacked conditional prompt: {hijack_cond}")
        hijack_fix = await try_local_brain(None, uid, uid, "لا مش قصدي ده، فكرني بالمشروع التاني بعد ساعتين وبلاش تبعتلي لو خلصت", tz)
        self.assertIsNone(hijack_fix, f"local_brain hijacked correction/negation prompt: {hijack_fix}")

        # 3) FTS5 Knowledge Base blocks action commands, follow-ups, negations, and loose 2-token false positives
        #    while still serving exact & high-precision evergreen Q&A
        await store_knowledge_entry(
            "ما هي عاصمة اليابان وتاريخها؟",
            "عاصمة اليابان هي طوكيو وهي أكبر مدينة من حيث عدد السكان.",
        )
        # Action commands / negations / short follow-ups MUST NEVER be stored or served by KB
        self.assertIsNone(await store_knowledge_entry("افتح واتساب وابعت لأحمد", "حاضر فتحت واتساب"))
        self.assertIsNone(await store_knowledge_entry("لا انا قصدي التاني", "تمام عدلتها"))
        self.assertIsNone(await search_knowledge_base("فكرني بعد 10 دقايق عاصمة اليابان"))
        self.assertIsNone(await search_knowledge_base("لا مش قصدي عاصمة اليابان"))
        self.assertIsNone(await search_knowledge_base("عاصمة اليابان"))  # only 2 tokens -> blocked from fuzzy hijack
        # Exact evergreen question still hits cleanly!
        exact_hit = await search_knowledge_base("ما هي عاصمة اليابان وتاريخها؟")
        self.assertIsNotNone(exact_hit)
        self.assertIn("طوكيو", exact_hit[1])

        # 4) Model-aware Gemini config: Gemini 4 omits deprecated `temperature` & attaches ThinkingConfig;
        #    Gemini 3.x sets sharp `temperature=0.3`; output budget floor is 4096 / 6144 compound / 8192 retry boost
        class _FakeThinkingLevel:
            LOW = "LEVEL_LOW"
            MEDIUM = "LEVEL_MEDIUM"

        fake_types = SimpleNamespace(
            ThinkingLevel=_FakeThinkingLevel,
            ThinkingConfig=lambda **kw: {"thinking_config": kw},
            GenerateContentConfig=lambda **kw: kw,
        )
        self.assertTrue(is_gemini_4_model("gemini-4-hydrogen"))
        self.assertFalse(is_gemini_4_model("gemini-3.5-flash-lite"))
        self.assertEqual(compute_output_token_budget(2048), 4096)
        self.assertEqual(compute_output_token_budget(2048, is_compound=True), 6144)
        self.assertEqual(compute_output_token_budget(2048, retry_boost=True), 8192)

        g4_cfg = build_gemini_generation_config(
            fake_types, "gemini-4-hydrogen", "SYS", [], max_output_tokens=4096, is_compound=False
        )
        self.assertNotIn("temperature", g4_cfg)
        self.assertEqual(g4_cfg["max_output_tokens"], 4096)
        self.assertEqual(g4_cfg["thinking_config"], {"thinking_config": {"thinking_level": "LEVEL_LOW"}})

        g4_compound_cfg = build_gemini_generation_config(
            fake_types, "gemini-4-hydrogen", "SYS", [], max_output_tokens=6144, is_compound=True
        )
        self.assertEqual(g4_compound_cfg["thinking_config"], {"thinking_config": {"thinking_level": "LEVEL_MEDIUM"}})

        g3_cfg = build_gemini_generation_config(
            fake_types, "gemini-3.5-flash-lite", "SYS", [], max_output_tokens=4096, is_compound=False
        )
        self.assertEqual(g3_cfg["temperature"], 0.3)

        # 5) Token-starvation detector + end-to-end auto-recovery inside run_agent
        starved_resp = SimpleNamespace(
            text="",
            candidates=[
                SimpleNamespace(
                    finish_reason="MAX_TOKENS",
                    content=SimpleNamespace(parts=[SimpleNamespace(thought=True, text="deep reasoning...")]),
                )
            ],
        )
        good_resp = SimpleNamespace(
            text="الإجابة الواضحة بالعربي بعد رفع حدود التفكير.",
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(parts=[SimpleNamespace(thought=False, text="الإجابة الواضحة بالعربي بعد رفع حدود التفكير.")]),
                )
            ],
        )
        self.assertTrue(response_was_token_starved(starved_resp, ""))
        self.assertFalse(response_was_token_starved(good_resp, "الإجابة الواضحة"))

        created_configs: list[dict] = []

        class _StarveThenRecoverChat:
            def __init__(self, idx: int):
                self._idx = idx

            async def send_message(self, _parts):
                return starved_resp if self._idx == 0 else good_resp

        class _StarveClient:
            def __init__(self):
                self.call_idx = 0
                self.aio = SimpleNamespace(chats=SimpleNamespace(create=self._create))

            def _create(self, *, model, history, config):
                created_configs.append({"model": model, "config": config})
                ch = _StarveThenRecoverChat(self.call_idx)
                self.call_idx += 1
                return ch

        fake_client = _StarveClient()
        mock_types_run = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda data=b"", mime_type="": data),
            Content=lambda role="", parts=None: {"role": role, "parts": parts or []},
            ThinkingLevel=_FakeThinkingLevel,
            ThinkingConfig=lambda **kw: {"thinking_config": kw},
            GenerateContentConfig=lambda **kw: kw,
        )
        with (
            patch.object(agent_mod, "types", mock_types_run),
            patch.object(agent_mod, "get_genai_client", return_value=fake_client),
            patch.object(agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS_PROMPT")),
            patch.object(agent_mod, "build_user_tools", return_value=[]),
            patch.object(agent_mod, "record_training_trace", new=AsyncMock()),
            patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=[])),
            patch("core.agent_runtime.runner.get_effective_student_routing_mode", new=AsyncMock(return_value="off")),
        ):
            recovered_reply, _ = await agent_mod.run_agent(
                bot=None, user_id=uid, chat_id=uid, user_message="اشرحلي الفرق بين REST و GraphQL"
            )
        self.assertIn("الإجابة الواضحة", recovered_reply)
        self.assertEqual(len(created_configs), 2)
        self.assertGreaterEqual(created_configs[0]["config"]["max_output_tokens"], 4096)
        self.assertGreaterEqual(created_configs[1]["config"]["max_output_tokens"], 8192)

        # 6) Groq fallback prompt preserves dynamic DB truth tail even when full system prompt exceeds 10,000 chars!
        huge_system = (
            "You are A3MELY, a sharp personal AI assistant.\n"
            + ("STATIC_RULES_PADDING " * 500)
            + "\nNow: Friday 2026-12-11 02:30 PM (24h: 14:30)\n"
            "Open Tasks (authoritative SQLite DB): NONE (0)\n"
            "Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):\n"
            "- [ID 7] مراقبة مشاريع Next.js فوق $150\n"
            "STRICT LANGUAGE POLICY: Reply in natural Egyptian Arabic."
        )
        self.assertGreater(len(huge_system), 10000)
        groq_sys = build_groq_fallback_system_prompt(huge_system, max_chars=5600)
        self.assertLessEqual(len(groq_sys), 5700)
        self.assertIn("Now: Friday 2026-12-11", groq_sys)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", groq_sys)
        self.assertIn("مراقبة مشاريع Next.js", groq_sys)
        self.assertIn("STRICT LANGUAGE POLICY", groq_sys)
        self.assertIn("FALLBACK MODE RULE", groq_sys)

    async def test_tool_capable_groq_fallback_and_context_aware_tool_router(self):
        """Test #78: Tool-capable Groq fallback (OpenAI schema bridge + real async tool execution
        with untruncated DB-truth prompt during Gemini 503 outage) + Context-Aware Tool Router
        (history-inherited follow-up domains, lean pure chat, and gated stale web/PDF sessions)."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        from core.agent_runtime.groq_fallback import python_tool_to_openai_schema
        from core.agent_runtime.model_config import build_groq_fallback_system_prompt
        from core.db import init_db
        from core.tool_router import detect_tool_domains, filter_tools_for_message
        from core.tools import build_user_tools
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
        )
        from features.pdf_editor import clear_active_pdf_doc, save_active_pdf_doc
        from knowledge.fts_store import init_knowledge_tables

        await init_db()
        await init_knowledge_tables()
        await init_web_session_memory_tables()

        # 1) Python -> OpenAI JSON Schema conversion handles types, defaults, and required params cleanly
        async def create_reminder(text: str, minutes_from_now: int = 10, urgent: bool = False) -> str:
            """Schedule a Telegram chat reminder for the user."""
            return f"REMINDER_SET:{text}:{minutes_from_now}:{urgent}"

        schema = python_tool_to_openai_schema(create_reminder)
        self.assertEqual(schema["type"], "function")
        self.assertEqual(schema["function"]["name"], "create_reminder")
        params = schema["function"]["parameters"]
        self.assertEqual(params["required"], ["text"])
        self.assertEqual(params["properties"]["minutes_from_now"]["type"], "integer")
        self.assertEqual(params["properties"]["urgent"]["type"], "boolean")

        # 2) Tool-capable Groq fallback during Gemini 503 outage EXECUTES real async tools & preserves DB truth!
        executed_calls: list[dict] = []

        async def _real_create_reminder(text: str, minutes_from_now: int = 10) -> str:
            """Create a real reminder in SQLite."""
            executed_calls.append({"text": text, "minutes_from_now": minutes_from_now})
            return f"تم تسجيل التذكير ({text}) بعد {minutes_from_now} دقايق فعلياً."

        _real_create_reminder.__name__ = "create_reminder"

        groq_captured_msgs: list[list[dict]] = []

        def _fake_groq_with_tools(messages, tools_schema=None, **kwargs):
            groq_captured_msgs.append(list(messages))
            if len(groq_captured_msgs) == 1:
                self.assertTrue(tools_schema and any(t["function"]["name"] == "create_reminder" for t in tools_schema))
                return {
                    "content": "",
                    "model": "openai/gpt-oss-120b",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "create_reminder",
                                "arguments": '{"text": "أشرب مية", "minutes_from_now": "15"}',
                            },
                        }
                    ],
                }
            # Second round receives tool output and writes clean verified confirmation
            tool_msgs = [m for m in messages if m.get("role") == "tool"]
            self.assertEqual(len(tool_msgs), 1)
            self.assertIn("تم تسجيل التذكير", tool_msgs[0]["content"])
            return {
                "content": "تمام يا محمد، سجلتلك التذكير فعلياً وهفكرك تشرب مية بعد 15 دقيقة.",
                "model": "openai/gpt-oss-120b",
                "tool_calls": [],
            }

        class _Always503Chat:
            async def send_message(self, _parts):
                raise RuntimeError("503 UNAVAILABLE: overloaded")

        class _Always503Client:
            def __init__(self):
                self.aio = SimpleNamespace(
                    chats=SimpleNamespace(create=lambda **kw: _Always503Chat())
                )

        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        huge_sys = (
            "You are A3MELY.\n"
            + ("STATIC_RULE " * 550)
            + "\nNow: Friday 2026-12-11 03:00 PM (24h: 15:00)\n"
            "Open Tasks (authoritative SQLite DB): NONE (0)\n"
            "STRICT LANGUAGE POLICY: Reply in Egyptian Arabic."
        )
        uid = 990078
        with (
            patch.object(agent_mod, "types", fake_types),
            patch.object(agent_mod, "get_genai_client", return_value=_Always503Client()),
            patch.object(agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value=huge_sys)),
            patch.object(agent_mod, "build_user_tools", return_value=[_real_create_reminder]),
            patch.object(agent_mod, "groq_chat_with_tools_sync", side_effect=_fake_groq_with_tools),
            patch.object(agent_mod, "record_training_trace", new=AsyncMock()),
            patch.object(agent_mod.asyncio, "sleep", new=AsyncMock()),
            patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=[])),
            patch("core.agent_runtime.runner.get_effective_student_routing_mode", new=AsyncMock(return_value="off")),
        ):
            reply, _ = await agent_mod.run_agent(
                bot=None,
                user_id=uid,
                chat_id=uid,
                user_message="فكرني بعد 15 دقيقة أشرب مية",
                user_first_name="محمد",
            )
        self.assertEqual(len(executed_calls), 1)
        self.assertEqual(executed_calls[0], {"text": "أشرب مية", "minutes_from_now": 15})
        self.assertIn("سجلتلك التذكير", reply)
        self.assertNotIn("ماتسجلش فعلياً", reply)
        # Verify the system prompt passed to Groq kept the dynamic DB tail (`Now:` + `Open Tasks`) + tool mode rule!
        first_sys = groq_captured_msgs[0][0]["content"]
        self.assertIn("Now: Friday 2026-12-11", first_sys)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", first_sys)
        self.assertIn("FALLBACK TOOL MODE RULE", first_sys)
        self.assertIn("FALLBACK MODE RULE", build_groq_fallback_system_prompt(huge_sys, allow_tools=False))

        # 3) Context-Aware Tool Router inherits EXACT active domains from recent history on follow-ups/corrections
        def _mk(n: str):
            def _f():
                return n
            _f.__name__ = n
            return _f

        pool = [
            _mk("save_personal_memory"),
            _mk("web_search"),
            _mk("log_expense"),
            _mk("send_or_draft_gmail"),
            _mk("schedule_google_meet"),
            _mk("add_user_medication"),
            _mk("create_reminder"),
            _mk("generate_excel_or_pdf_file"),
            _mk("control_phone_screen_or_hardware"),
            _mk("get_islamic_prayer_times"),
        ]

        # 3a) Expense correction follow-up ("لا خليها 200") inherits `finance`, NOT `documents`/`islamic`/`phone_hw`
        fin_hist = [
            {"role": "user", "content": "سجل مصروف 150 جنيه غدا"},
            {"role": "model", "content": "تم تسجيل مصروف 150 جنيه."},
        ]
        fin_domains = detect_tool_domains("لا خليها 200", recent_history=fin_hist)
        self.assertIn("finance", fin_domains)
        self.assertNotIn("documents", fin_domains)
        self.assertNotIn("islamic", fin_domains)
        fin_tools = {f.__name__ for f in filter_tools_for_message(pool, "لا خليها 200", recent_history=fin_hist)}
        self.assertIn("log_expense", fin_tools)
        self.assertNotIn("generate_excel_or_pdf_file", fin_tools)

        # 3b) Gmail retry follow-up ("ابعته تاني") inherits `google`, exposing `send_or_draft_gmail`!
        mail_hist = [
            {"role": "user", "content": "ابعت ايميل على جيميل للعميل أحمد"},
            {"role": "model", "content": "تمام جهزتلك الإيميل."},
        ]
        mail_tools = {f.__name__ for f in filter_tools_for_message(pool, "ابعته تاني", recent_history=mail_hist)}
        self.assertIn("send_or_draft_gmail", mail_tools)
        self.assertNotIn("generate_excel_or_pdf_file", mail_tools)

        # 3c) Medication follow-up ("شيلها") inherits `health_vault`!
        med_hist = [
            {"role": "user", "content": "سجل دوا بنادول كل يوم الساعة 9"},
            {"role": "model", "content": "سجلتلك جرعة الدواء."},
        ]
        med_domains = detect_tool_domains("شيلها", recent_history=med_hist)
        self.assertIn("health_vault", med_domains)

        # 3d) Pure conceptual/educational chat stays ultra-lean (`core` only — NO PDF/phone/alarm bloat!)
        chat_domains = detect_tool_domains("اشرحلي الفرق بين TCP و UDP")
        self.assertEqual(chat_domains, {"core"})
        chat_tools = {f.__name__ for f in filter_tools_for_message(pool, "اشرحلي الفرق بين TCP و UDP")}
        self.assertIn("web_search", chat_tools)
        self.assertNotIn("generate_excel_or_pdf_file", chat_tools)
        self.assertNotIn("control_phone_screen_or_hardware", chat_tools)
        self.assertNotIn("create_reminder", chat_tools)

        # 3e) Stale active web session & active PDF do NOT pollute unrelated chat via `compute_session_extra_domains`!
        from core.tools import compute_session_extra_domains

        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)
        record_browsed_output(uid, "https://mostaql.com/projects", "LINKS:\n- مشروع -> https://mostaql.com/project/1")
        save_active_pdf_doc(uid, "# محاضرة\nمحتوى المحاضرة " * 15, title="محاضرة", filename="lec.pdf")
        self.assertEqual(compute_session_extra_domains(uid, "اشرحلي الفرق بين TCP و UDP"), set())
        self.assertIn("web", compute_session_extra_domains(uid, "افتح أول واحد"))
        self.assertIn("documents", compute_session_extra_domains(uid, "شيل الجزء ده من الملف"))
        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)

    # 79. Alarm Anti-Hijack (Delete/Self-Correction), Weekday EXTRA_DAYS & Native Dismiss Alarm (APK v51.0)
    async def test_alarm_anti_hijack_weekday_extra_days_and_dismiss_native_alarm_v51(self):
        from datetime import datetime
        from pathlib import Path
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from core.alarm_parser import (
            parse_compound_reminders,
            parse_daily_reminder,
            parse_relative_minutes,
            parse_scheduled_alarm,
        )
        from core.db import add_reminder, get_user_active_reminders
        from core.intent_guard import requires_ai_reasoning
        from core.local_brain import try_local_brain
        from core.tool_router import detect_tool_domains, filter_tools_for_message
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.text_utils import normalize_text
        from phone.smart_fallback import init_deferred_commands_table, set_alarm_with_smart_fallback
        from phone.tools.alarm_helpers import (
            format_android_days_ar,
            next_datetime_for_android_days,
            parse_android_calendar_days,
            target_days_differ_from_next_occurrence,
        )
        from phone.tools.device_tools import build_device_control_tools

        await init_knowledge_tables()
        await init_deferred_commands_table()
        tz = ZoneInfo("Africa/Cairo")
        uid = 997901
        fake_bot = AsyncMock()

        # 1. Exact user transcript Bug #3: "في منبه الساعه 8 بكرا امسحه" MUST NEVER hijack into creating a new alarm!
        del_msg = "في منبه الساعه 8 بكرا امسحه"
        self.assertTrue(requires_ai_reasoning(del_msg, normalize_text(del_msg)))
        self.assertEqual(parse_compound_reminders(del_msg, tz), [])
        self.assertIsNone(parse_scheduled_alarm(del_msg, tz))
        self.assertIsNone(parse_daily_reminder(del_msg))
        self.assertIsNone(parse_relative_minutes(del_msg))
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, del_msg, tz))

        # 2. Exact user transcript Bug #1: Mid-sentence self-correction MUST bypass local parsers to full AI reasoning!
        corr_msg = "ظبطلي منبه بكرة 7 الصبح... لأ استنى، خليه 7 ونص، وبلاش بكرة خليه يوم الأحد"
        self.assertTrue(requires_ai_reasoning(corr_msg, normalize_text(corr_msg)))
        self.assertEqual(parse_compound_reminders(corr_msg, tz), [])
        self.assertIsNone(parse_scheduled_alarm(corr_msg, tz))
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, corr_msg, tz))

        # 3. Exact user transcript Bug #2: "خلاص اقفل كل المنبهات" routes to alarms+phone_hw and exposes dismiss tool
        close_all_msg = "خلاص اقفل كل المنبهات"
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, close_all_msg, tz))
        close_domains = detect_tool_domains(close_all_msg)
        self.assertIn("alarms", close_domains)
        self.assertIn("phone_hw", close_domains)

        called: list[tuple[str, dict]] = []
        device_tools = build_device_control_tools(
            uid, lambda name, **kw: called.append((name, kw)), bot=fake_bot, chat_id=uid, tz=tz
        )
        filtered_names = {f.__name__ for f in filter_tools_for_message(device_tools, close_all_msg)}
        self.assertIn("dismiss_phone_native_alarm", filtered_names)
        tool_map = {f.__name__: f for f in device_tools}

        # 4. Alarm weekday helpers: Arabic/English -> Android Calendar constants (Sun=1..Sat=7)
        self.assertEqual(parse_android_calendar_days("الأحد"), [1])
        self.assertEqual(parse_android_calendar_days("الحد و الثلاثاء"), [1, 3])
        self.assertEqual(format_android_days_ar([1]), "يوم الأحد")
        # Friday 13:27 -> next 07:30 is Saturday, so Sunday [1] differs from next occurrence!
        friday_now = datetime(2026, 4, 17, 13, 27, tzinfo=tz)  # Friday
        self.assertTrue(target_days_differ_from_next_occurrence(friday_now, 7, 30, [1]))
        next_sun = next_datetime_for_android_days(friday_now, 7, 30, [1])
        self.assertEqual(next_sun.weekday(), 6)  # Python Sunday
        self.assertEqual((next_sun.hour, next_sun.minute), (7, 30))

        # 5. set_phone_native_alarm(hour=7, minute=30, days_of_week="الأحد") on APK v51 sends `days: [1]`!
        dispatched_v51: list[tuple[str, dict]] = []

        async def _fake_send_v51(user_id, action, params, timeout_sec=15.0):
            dispatched_v51.append((action, dict(params)))
            return True, "تم ضبط المنبه مباشرة في ساعة الموبايل يوم الأحد على 07:30 (منبه) ✅"

        with (
            patch("phone.android_bridge.get_paired_device", AsyncMock(return_value={"app_version": 51})),
            patch("phone.android_bridge.send_command_to_phone", side_effect=_fake_send_v51),
        ):
            res_v51 = await tool_map["set_phone_native_alarm"](
                hour=7, minute=30, label="منبه", daily=False, days_of_week="الأحد"
            )
        self.assertIn("الأحد", res_v51)
        self.assertEqual(len(dispatched_v51), 1)
        self.assertEqual(dispatched_v51[0][0], "set_alarm")
        self.assertEqual(dispatched_v51[0][1]["days"], [1])
        self.assertEqual((dispatched_v51[0][1]["hour"], dispatched_v51[0][1]["minute"]), (7, 30))

        # 6. Legacy APK v50 safety: on Friday requesting Sunday 7:30 MUST NOT send wrong-day `set_alarm`!
        dispatched_v50: list[tuple[str, dict]] = []

        async def _fake_send_v50(user_id, action, params, timeout_sec=15.0):
            dispatched_v50.append((action, dict(params)))
            return True, "SHOULD NOT BE CALLED"

        class _FrozenFridayDatetime(datetime):
            @classmethod
            def now(cls, tz_arg=None):
                return friday_now

        with (
            patch("phone.smart_fallback.datetime", _FrozenFridayDatetime),
            patch("phone.smart_fallback.schedule_reminder"),
            patch("phone.android_bridge.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_bridge.send_command_to_phone", side_effect=_fake_send_v50),
        ):
            ok_v50, msg_v50 = await set_alarm_with_smart_fallback(
                bot=fake_bot,
                user_id=uid,
                chat_id=uid,
                tz=tz,
                hour=7,
                minute=30,
                message="منبه الأحد",
                daily=False,
                days=[1],
            )
        self.assertTrue(ok_v50)
        self.assertEqual(dispatched_v50, [])  # Never sets a Saturday alarm on legacy v50!
        self.assertIn("v51", msg_v50)
        self.assertIn("الأحد", msg_v50)

        # 7. dismiss_phone_native_alarm(mode='all', also_cancel_chat_reminders=True) on v51 cancels DB reminders AND sends dismiss_alarm!
        await add_reminder(uid, uid, "تذكير قديم", "2026-12-20T09:00:00+02:00")
        self.assertGreaterEqual(len(await get_user_active_reminders(uid)), 1)

        dismiss_calls_v51: list[tuple[str, dict]] = []

        async def _fake_dismiss_v51(user_id, action, params, timeout_sec=15.0):
            dismiss_calls_v51.append((action, dict(params)))
            return True, "أرسلت أمر إغلاق/إيقاف كل المنبهات النشطة لتطبيق الساعة على موبايلك ✅"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 51})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_dismiss_v51),
            patch("core.scheduler.unschedule_reminder"),
        ):
            dismiss_all_res = await tool_map["dismiss_phone_native_alarm"](
                mode="all", also_cancel_chat_reminders=True
            )
            dismiss_time_res = await tool_map["dismiss_phone_native_alarm"](
                mode="time", hour=8, minute=0
            )
        self.assertEqual(await get_user_active_reminders(uid), [])
        self.assertIn("تليجرام", dismiss_all_res)
        self.assertEqual(dismiss_calls_v51[0], ("dismiss_alarm", {"mode": "all"}))
        self.assertEqual(dismiss_calls_v51[1], ("dismiss_alarm", {"mode": "time", "hour": 8, "minute": 0}))
        self.assertIn("✅", dismiss_time_res)

        # 8. dismiss_phone_native_alarm on legacy APK v50 honestly opens Clock UI instead of pretending!
        dismiss_calls_v50: list[tuple[str, dict]] = []

        async def _fake_dismiss_v50(user_id, action, params, timeout_sec=15.0):
            dismiss_calls_v50.append((action, dict(params)))
            return True, "opened"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_dismiss_v50),
        ):
            legacy_dismiss_res = await tool_map["dismiss_phone_native_alarm"](mode="all")
        self.assertEqual(dismiss_calls_v50, [("get_alarms", {"open_ui": True})])
        self.assertIn("v51", legacy_dismiss_res)

        # 9. Java & Manifest v51.0 source audit
        root_dir = Path(__file__).resolve().parent.parent
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(
            encoding="utf-8"
        )
        manifest_txt = (root_dir / "android-app" / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn('case "dismiss_alarm":', exec_java)
        self.assertIn("AlarmClock.ACTION_DISMISS_ALARM", exec_java)
        self.assertIn('p.optJSONArray("days")', exec_java)
        self.assertIn("android.intent.action.DISMISS_ALARM", manifest_txt)
        self.assertNotIn("BIND_ACCESSIBILITY_SERVICE", manifest_txt)
        self.assertNotIn("BIND_NOTIFICATION_LISTENER_SERVICE", manifest_txt)

    # 80. Universal Installed-App Discovery, Multi-App User Choice & Real-App-First Phone Notes (APK v52.0)
    async def test_universal_app_discovery_multi_app_selection_and_real_notes_app_targeting_v52(self):
        import json
        from pathlib import Path
        from unittest.mock import AsyncMock, patch

        from core.tool_router import filter_tools_for_message
        from features.vault import init_vault_table
        from phone.phone_notes import build_phone_notes_agent_tools
        from phone.tools.app_discovery import (
            discover_phone_apps_for_task,
            get_preferred_app,
            init_app_preferences_table,
        )
        from phone.tools.apps_and_sites import init_learned_apps_table
        from phone.tools.device_tools import build_device_control_tools

        await init_vault_table()
        await init_learned_apps_table()
        await init_app_preferences_table()

        uid = 998001
        marks: list = []
        notes_tool = build_phone_notes_agent_tools(uid, lambda *a, **kw: marks.append((a, kw)))[0]
        device_tools = build_device_control_tools(uid, lambda *a, **kw: marks.append((a, kw)))
        dev_map = {f.__name__: f for f in device_tools}

        # Tool router must expose `find_installed_phone_apps` alongside `manage_phone_notes`
        routed_names = {
            f.__name__
            for f in filter_tools_for_message(
                [notes_tool, dev_map["find_installed_phone_apps"], dev_map["launch_phone_app_or_action"]],
                "احفظلي سعر الدولار في نوتة على الموبايل",
            )
        }
        self.assertIn("manage_phone_notes", routed_names)
        self.assertIn("find_installed_phone_apps", routed_names)

        # 1. Generic note save when phone has 2 Notes apps (Samsung Notes + ColorNote) -> asks user to choose!
        two_notes_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "notes",
                "count": 2,
                "apps": [
                    {"label": "Samsung Notes", "package": "com.samsung.android.app.notes"},
                    {"label": "ColorNote", "package": "com.socialnmobile.dictapps.notepad.color.note"},
                ],
            },
            ensure_ascii=False,
        )
        sent_step1: list[tuple[str, dict]] = []

        async def _fake_phone_two_notes(user_id, action, params, timeout_sec=14.0):
            sent_step1.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, "unexpected"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_two_notes),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_two_notes),
        ):
            choose_res = await notes_tool(
                action="save",
                title="سعر الصرف",
                content="الشراء: 54.19 — البيع: 54.33",
            )
        self.assertIn("CHOOSE_APP_REQUIRED:", choose_res)
        self.assertIn("Samsung Notes", choose_res)
        self.assertIn("ColorNote", choose_res)
        self.assertEqual([a for a, _ in sent_step1], ["find_apps"])  # Did NOT silently dump to system DB!

        # 2. Exact user transcript: user specifies `colornote` -> targets ColorNote directly & remembers preference!
        sent_step2: list[tuple[str, dict]] = []

        async def _fake_phone_colornote(user_id, action, params, timeout_sec=14.0):
            sent_step2.append((action, dict(params)))
            return True, "تم إرسال الملاحظة «سعر الصرف» مكتوبة جاهزة داخل تطبيق ColorNote على موبايلك ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_colornote),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_colornote),
        ):
            cn_res = await notes_tool(
                action="save",
                title="سعر الصرف",
                content="الجمعة 11 ديسمبر 2026\nالشراء: 54.19 جنيه\nالبيع: 54.33 جنيه",
                target_app="colornote",
            )
        self.assertIn("ColorNote", cn_res)
        self.assertEqual(sent_step2[0][0], "save_note")
        self.assertTrue(sent_step2[0][1]["show_on_screen"])
        self.assertEqual(sent_step2[0][1]["target_package"], "com.socialnmobile.dictapps.notepad.color.note")
        saved_pref = await get_preferred_app(uid, "notes")
        self.assertIsNotNone(saved_pref)
        self.assertEqual(saved_pref["package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 3. Subsequent note save WITHOUT naming app automatically uses saved ColorNote preference!
        sent_step3: list[tuple[str, dict]] = []

        async def _fake_phone_pref(user_id, action, params, timeout_sec=14.0):
            sent_step3.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, "تم إرسال الملاحظة «مشتريات» مكتوبة جاهزة داخل تطبيق ColorNote على موبايلك ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_pref),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_pref),
        ):
            auto_res = await notes_tool(action="save", title="مشتريات", content="لبن وخبز")
        self.assertIn("ColorNote", auto_res)
        self.assertEqual(sent_step3[-1][0], "save_note")
        self.assertEqual(sent_step3[-1][1]["target_package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 4. UNIVERSAL (NON-NOTES): Generic "افتح تطبيق موسيقى" with 2 installed music apps -> asks user, remembers choice!
        two_music_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "music",
                "count": 2,
                "apps": [
                    {"label": "Spotify", "package": "com.spotify.music"},
                    {"label": "Anghami", "package": "com.anghami"},
                ],
            },
            ensure_ascii=False,
        )
        music_cmds: list[tuple[str, dict]] = []

        async def _fake_music_phone(user_id, action, params, timeout_sec=14.0):
            music_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_music_payload
            if action == "open_app":
                return True, f"تم فتح «{params.get('label')}» على الهاتف ✅"
            return True, "ok"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_music_phone),
        ):
            ask_music = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("CHOOSE_APP_REQUIRED:", ask_music)
            self.assertIn("Spotify", ask_music)
            self.assertIn("Anghami", ask_music)

            # User chooses Spotify -> saved via `find_installed_phone_apps`
            save_choice = await dev_map["find_installed_phone_apps"](
                category="music", save_choice_app="Spotify", save_choice_package="com.spotify.music"
            )
            self.assertIn("Spotify", save_choice)

            # Next generic "تطبيق موسيقى" opens Spotify automatically!
            opened_music = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("Spotify", opened_music)
            self.assertEqual(music_cmds[-1], ("open_app", {"package": "com.spotify.music", "label": "Spotify"}))

        # 5. Legacy APK (<52) fallback: falls back cleanly to `list_apps` + local filtering!
        legacy_list = (
            "التطبيقات المثبتة:\n"
            "• ColorNote (com.socialnmobile.dictapps.notepad.color.note)\n"
            "• Chrome (com.android.chrome)\n"
        )
        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_tools.send_command_to_phone", AsyncMock(return_value=(True, legacy_list))),
        ):
            leg = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
        self.assertEqual(leg["status"], "single")
        self.assertEqual(leg["chosen"]["package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 6. Android v52.0 Java & Manifest audit
        root_dir = Path(__file__).resolve().parent.parent
        apps_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "InstalledAppsHelper.java").read_text(
            encoding="utf-8"
        )
        notes_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "PhoneNotesHelper.java").read_text(
            encoding="utf-8"
        )
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("APPS_JSON:", apps_java)
        self.assertIn("findMatchingApps", apps_java)
        self.assertNotIn("androidx.", apps_java)
        self.assertNotIn("new Comparator", apps_java)
        self.assertEqual(apps_java.count("{"), apps_java.count("}"))
        self.assertEqual(apps_java.count("("), apps_java.count(")"))
        self.assertIn('case "find_apps":', exec_java)
        self.assertIn("TARGET_APP_NOT_FOUND:", notes_java)
        self.assertIn("opened_external:", notes_java)

    # 81. History-Aware Prompt Domains, Compound Anti-Hijack, Anti-Claim Guard, Instant App Cache & 1-Tap Inline App Picker
    async def test_followup_prompt_domains_compound_anti_hijack_app_cache_and_inline_picker(self):
        import json
        from pathlib import Path
        from zoneinfo import ZoneInfo

        from core.agent_runtime.context_gates import select_prompt_domains
        from core.agent_runtime.post_processors import CLAIM_WITHOUT_TOOL_KWS
        from core.local_brain import try_local_brain
        from core.local_brain_helpers import _has_compound_intents
        from features.vault import init_vault_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables
        from phone.android_tools import init_learned_apps_table
        from phone.phone_notes import build_phone_notes_agent_tools
        from phone.tools.app_cache import init_app_cache_table, invalidate_app_cache
        from phone.tools.app_discovery import (
            discover_phone_apps_for_task,
            get_preferred_app,
            init_app_preferences_table,
        )
        from phone.tools.app_picker_ui import (
            handle_app_picker_callback,
            init_pending_app_choices_table,
        )
        from phone.tools.device_tools import build_device_control_tools

        await init_knowledge_tables()
        await init_device_tables()
        await init_learned_apps_table()
        await init_app_preferences_table()
        await init_app_cache_table()
        await init_pending_app_choices_table()
        await init_vault_table()

        uid = 990081
        tz = ZoneInfo("Africa/Cairo")

        # 1. History-aware prompt domains: short follow-ups ("2", "ColorNote") inherit phone_hw rules; chitchat stays lean!
        notes_history = [
            {"role": "user", "content": "احفظلي سعر الدولار في نوتة على الموبايل"},
            {"role": "model", "content": "لقيت تطبيقين على موبايلك: 1. Samsung Notes و 2. ColorNote — تحب أحفظ في أنهي واحد؟"},
        ]
        self.assertIn("phone_hw", select_prompt_domains("2", recent_history=notes_history))
        self.assertIn("phone_hw", select_prompt_domains("ColorNote", recent_history=notes_history))
        self.assertEqual(select_prompt_domains("ازيك عامل ايه", recent_history=notes_history), set())

        # 2. Compound cross-domain anti-hijack: live rate + phone note MUST bypass single-intent local_brain handlers!
        compound_prompt = "شوفلي سعر الدولار في البنك المركزي المصري النهاردة كام واحفظهولي في نوتة على الموبايل باسم سعر الصرف"
        self.assertTrue(_has_compound_intents(compound_prompt))
        fake_bot = _FakeBot()
        with (
            patch("core.local_brain.try_local_gold_currency", AsyncMock(return_value="HIJACKED_GOLD")),
            patch("core.local_brain.try_local_vault_command", AsyncMock(return_value="HIJACKED_VAULT")),
        ):
            lb_res = await try_local_brain(fake_bot, uid, uid, compound_prompt, tz)
        self.assertIsNone(lb_res, "Compound cross-domain prompt must NOT be hijacked by single-intent local handlers!")

        # 3. Anti-claim guardrail catches fake note-save & fake alarm-dismiss claims when no tool ran
        fake_note_claim = "حفظتلك البيانات في ColorNote على موبايلك ✅"
        fake_alarm_claim = "قفلت كل المنبهات ومسحت منبه الساعة 8 زي ما طلبت"
        self.assertTrue(any(kw in fake_note_claim for kw in CLAIM_WITHOUT_TOOL_KWS))
        self.assertTrue(any(kw in fake_alarm_claim for kw in CLAIM_WITHOUT_TOOL_KWS))

        # 4. Instant 6-hour SQLite Installed Apps Cache (first call queries phone, second is 0ms SQLite hit, force_refresh/invalidate re-queries!)
        two_notes_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "notes",
                "count": 2,
                "apps": [
                    {"label": "Samsung Notes", "package": "com.samsung.android.app.notes"},
                    {"label": "ColorNote", "package": "com.socialnmobile.dictapps.notepad.color.note"},
                ],
            },
            ensure_ascii=False,
        )
        find_calls = {"n": 0}

        async def _counting_find_apps(user_id, action, params, timeout_sec=14.0):
            if action == "find_apps":
                find_calls["n"] += 1
                return True, two_notes_payload
            return True, "ok"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_counting_find_apps),
        ):
            r1 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertFalse(r1.get("from_cache"))
            self.assertEqual(find_calls["n"], 1)

            r2 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertTrue(r2.get("from_cache"))
            self.assertEqual(find_calls["n"], 1, "Second discovery within TTL must serve instantly from SQLite cache!")

            r3 = await discover_phone_apps_for_task(
                uid, category="notes", respect_saved_preference=False, force_refresh=True
            )
            self.assertFalse(r3.get("from_cache"))
            self.assertEqual(find_calls["n"], 2, "force_refresh=True must bypass cache and re-query phone!")

            await invalidate_app_cache(uid)
            r4 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertFalse(r4.get("from_cache"))
            self.assertEqual(find_calls["n"], 3, "invalidate_app_cache must force fresh phone query!")

        # 5. 1-Tap Inline App Picker Buttons + $0 Auto-Resume (Notes + Generic Music App)
        picker_bot = _FakeBot()
        notes_tool = build_phone_notes_agent_tools(uid, lambda *_a, **_kw: None, bot=picker_bot, chat_id=uid)[0]
        dev_tools = build_device_control_tools(uid, lambda *_a, **_kw: None, bot=picker_bot, chat_id=uid, tz=tz)
        dev_map = {fn.__name__: fn for fn in dev_tools}

        resumed_note_cmds: list[tuple[str, dict]] = []

        async def _fake_note_exec(user_id, action, params, timeout_sec=14.0):
            resumed_note_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, f"تم حفظ الملاحظة «{params.get('title')}» داخل {params.get('target_app')} ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_note_exec),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_note_exec),
        ):
            pick_res = await notes_tool(action="save", title="سعر الصرف", content="الشراء 54.19")
            self.assertIn("CHOOSE_APP_REQUIRED:", pick_res)
            self.assertEqual(len(picker_bot.sent_messages), 1)
            kb = picker_bot.sent_messages[0]["kwargs"]["reply_markup"]
            buttons = [btn for row in kb.inline_keyboard for btn in row]
            self.assertEqual(len(buttons), 2)
            cn_btn = next(b for b in buttons if "ColorNote" in b.text)
            self.assertTrue(cn_btn.callback_data.startswith("apick:"))

            # User taps [📱 ColorNote] -> $0 auto-resume saves preference + sends `save_note` with ColorNote package!
            ok_tap, tap_msg = await handle_app_picker_callback(uid, cn_btn.callback_data)
            self.assertTrue(ok_tap)
            self.assertIn("ColorNote", tap_msg)
            self.assertEqual(resumed_note_cmds[-1][0], "save_note")
            self.assertEqual(
                resumed_note_cmds[-1][1]["target_package"],
                "com.socialnmobile.dictapps.notepad.color.note",
            )
            saved_notes_pref = await get_preferred_app(uid, "notes")
            self.assertEqual(saved_notes_pref["package"], "com.socialnmobile.dictapps.notepad.color.note")

            # Double-tap on already-consumed button is safely rejected (idempotent)
            ok_dup, _ = await handle_app_picker_callback(uid, cn_btn.callback_data)
            self.assertFalse(ok_dup)

        # 5b. Generic Music App 1-tap inline picker -> tapping [📱 Spotify] saves pref + sends `open_app`!
        two_music_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "music",
                "count": 2,
                "apps": [
                    {"label": "Spotify", "package": "com.spotify.music"},
                    {"label": "Anghami", "package": "com.anghami"},
                ],
            },
            ensure_ascii=False,
        )
        music_cmds: list[tuple[str, dict]] = []

        async def _fake_music_exec(user_id, action, params, timeout_sec=14.0):
            music_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_music_payload
            return True, f"تم فتح «{params.get('label')}» على الهاتف ✅"

        picker_bot.sent_messages.clear()
        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_music_exec),
        ):
            m_res = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("CHOOSE_APP_REQUIRED:", m_res)
            self.assertEqual(len(picker_bot.sent_messages), 1)
            m_btns = [btn for row in picker_bot.sent_messages[0]["kwargs"]["reply_markup"].inline_keyboard for btn in row]
            sp_btn = next(b for b in m_btns if "Spotify" in b.text)

            ok_sp, sp_msg = await handle_app_picker_callback(uid, sp_btn.callback_data)
            self.assertTrue(ok_sp)
            self.assertIn("Spotify", sp_msg)
            self.assertEqual(music_cmds[-1], ("open_app", {"package": "com.spotify.music", "label": "Spotify"}))
            saved_music_pref = await get_preferred_app(uid, "music")
            self.assertEqual(saved_music_pref["package"], "com.spotify.music")

        # 6. Startup DB init & callback routing audit
        root_dir = Path(__file__).resolve().parent.parent
        app_src = (root_dir / "app.py").read_text(encoding="utf-8")
        bot_src = (root_dir / "core" / "bot.py").read_text(encoding="utf-8")
        cb_src = (root_dir / "handlers" / "bot_callbacks.py").read_text(encoding="utf-8")
        for fn_name in ("init_app_cache_table", "init_pending_app_choices_table"):
            self.assertIn(fn_name, app_src)
            self.assertIn(fn_name, bot_src)
        self.assertIn('F.data.startswith("apick:")', cb_src)

    # 82. Reminder Deduplication, Atomic Single-Fire, History Visibility & Smart Arabic Cancel (Real Transcript Fix)
    async def test_reminder_dedup_atomic_fire_history_visibility_and_smart_arabic_cancel(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        from core.agent_runtime.context_sections import build_schedule_and_tasks_sections
        from core.db import (
            add_reminder,
            get_recent_fired_reminders,
            get_recent_messages,
            get_user_active_reminders,
        )
        from core.local_brain import try_local_brain
        from core.scheduler import _send_reminder
        from core.tools_productivity import build_productivity_tools
        from features.exam_coach import init_exams_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables

        await init_knowledge_tables()
        await init_exams_table()
        await init_device_tables()

        uid = 990082
        tz = ZoneInfo("Africa/Cairo")
        now_dt = datetime.now(tz)

        # 1. Deduplication in add_reminder: creating the same active reminder twice within 2 min reuses the same ID!
        t1 = (now_dt + timedelta(seconds=25)).isoformat()
        t2 = (now_dt + timedelta(seconds=40)).isoformat()
        rid1 = await add_reminder(uid, uid, "أكلم أحمد", t1)
        rid2 = await add_reminder(uid, uid, "اكلم احمد", t2)
        self.assertEqual(rid1, rid2, "Identical active reminders within 2 min must deduplicate instead of firing twice!")

        # 2. Imminent active reminder (<30s away) MUST remain visible in AI context (never hidden by round(sec/60) <= 0!)
        sections = await build_schedule_and_tasks_sections(uid, tz, now_dt)
        joined_sec = "\n".join(sections)
        self.assertIn("أكلم أحمد", joined_sec)
        self.assertIn("<1m", joined_sec)

        # 3. Atomic single-fire + chat history persistence: calling _send_reminder twice fires ONLY ONCE and saves to messages!
        bot = _FakeBot()
        await _send_reminder(bot, rid1, uid, "أكلم أحمد", is_recurring=False, user_id=uid)
        await _send_reminder(bot, rid1, uid, "أكلم أحمد", is_recurring=False, user_id=uid)
        self.assertEqual(len(bot.sent_messages), 1, "Atomic claim must prevent a one-time reminder from ever firing twice!")

        hist = await get_recent_messages(uid, limit=5)
        self.assertTrue(
            any("أكلم أحمد" in str(m.get("content", "")) for m in hist),
            "Fired reminder must be recorded in chat history so follow-ups like 'الغي التذكير ده' have full context!",
        )
        recent = await get_recent_fired_reminders(uid, within_minutes=15, limit=5)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["text"], "أكلم أحمد")

        # 4. Exact user transcript after 1-time reminder just fired:
        #    "الغي التذكير ده" & "قصدي تذكير كلم احمد الغيه" -> honest response (NEVER "ماكنش اتسجل أصلاً"!)
        res_this = await try_local_brain(bot, uid, uid, "الغي التذكير ده", tz)
        self.assertIsNotNone(res_this)
        self.assertIn("أكلم أحمد", res_this[0])
        self.assertIn("لمرة واحدة", res_this[0])
        self.assertNotIn("ماكنش اتسجل", res_this[0])

        res_named = await try_local_brain(bot, uid, uid, "قصدي تذكير كلم احمد الغيه", tz)
        self.assertIsNotNone(res_named)
        self.assertIn("أكلم أحمد", res_named[0])
        self.assertNotIn("ماكنش اتسجل", res_named[0])

        # 5. Active recurring/upcoming reminder: fuzzy Arabic cancel ("قصدي تذكير كلم احمد الغيه") cancels it immediately!
        rid_daily = await add_reminder(
            uid, uid, "أكلم أحمد", (now_dt + timedelta(hours=2)).isoformat(), cron_expr="15:00"
        )
        self.assertEqual(len(await get_user_active_reminders(uid)), 1)
        cancel_active = await try_local_brain(bot, uid, uid, "قصدي تذكير كلم احمد الغيه", tz)
        self.assertIsNotNone(cancel_active)
        self.assertIn("ألغيت تذكير «أكلم أحمد»", cancel_active[0])
        self.assertEqual(len(await get_user_active_reminders(uid)), 0)

        # 6. Tool-level cancel_user_reminder supports fuzzy `query` + `cancel_all` + phone alarm guard stays untouched!
        await add_reminder(uid, uid, "أكلم أحمد بخصوص المشروع", (now_dt + timedelta(hours=3)).isoformat())
        prod_tools = {fn.__name__: fn for fn in build_productivity_tools(bot, uid, uid, tz, lambda *_a, **_kw: None)}
        tool_out = await prod_tools["cancel_user_reminder"](query="كلم احمد")
        self.assertIn("ألغيت", tool_out)
        self.assertEqual(len(await get_user_active_reminders(uid)), 0)

        # Phone alarm cancellation MUST NOT be hijacked by chat reminder cancel fast-path
        alarm_res = await try_local_brain(bot, uid, uid, "الغي منبه الساعة 8", tz)
        self.assertIsNone(alarm_res)


if __name__ == "__main__":
    unittest.main()













