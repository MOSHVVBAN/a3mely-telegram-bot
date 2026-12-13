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


class BaseEvolutionTestCase(unittest.IsolatedAsyncioTestCase):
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

__all__ = ['annotations', 'asyncio', 'importlib', 'os', 'sqlite3', 'sys', 'tempfile', 'types', 'unittest', 'datetime', 'AsyncMock', 'patch', 'ZoneInfo', 'PROJECT_ROOT', '_install_minimal_shims_if_needed', '_FakeSentMsg', '_FakeBot', 'BaseEvolutionTestCase']
