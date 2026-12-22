"""Modular FastAPI Web App Router (`/api/web/*`) powering the Vercel A3MELY PWA.

Exposes the full A3MELY AI Agent (`run_agent`), live tasks, reminders, proactive monitors,
and compact user dossier over clean JSON endpoints with a lightweight WebBot adapter
that captures screenshots and interactive buttons for the browser UI.
"""
from __future__ import annotations

import base64
import logging
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.web_bot_adapter import WebBotAdapter

_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"
_BOT_USERNAME = "A3mely_bot"


def _link_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_link_codes (
            code TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL DEFAULT 0,
            user_name TEXT NOT NULL DEFAULT '',
            expires_at REAL NOT NULL
        )
        """
    )
    return conn


def confirm_web_link_code(code: str, user_id: int, user_name: str) -> bool:
    clean = (code or "").strip().upper()
    if not clean:
        return False
    try:
        with _link_db() as conn:
            row = conn.execute("SELECT expires_at FROM web_link_codes WHERE code = ?", (clean,)).fetchone()
            if not row or time.time() > float(row[0] or 0):
                return False
            conn.execute(
                "UPDATE web_link_codes SET user_id = ?, user_name = ? WHERE code = ?",
                (int(user_id), (user_name or "").strip()[:40], clean),
            )
            conn.commit()
            return True
    except Exception:
        return False


class ChatRequest(BaseModel):
    user_id: int = 1001
    user_name: str = "صديقي"
    message: str = ""
    image_base64: str | None = None
    image_mime: str | None = None
    file_base64: str | None = None
    file_mime: str | None = None
    file_name: str | None = None
    audio_base64: str | None = None
    audio_mime: str | None = None
    history: list[dict[str, str]] | None = None


class TaskRequest(BaseModel):
    user_id: int = 1001
    action: str = "add"
    title: str = ""
    task_id: int = 0


class MonitorRequest(BaseModel):
    user_id: int = 1001
    action: str = "create"
    url: str = ""
    label: str = ""
    condition: str = ""
    interval_min: int = 15
    monitor_id: int = 0


def build_web_api_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-app"])

    @router.get("/health")
    async def web_health() -> dict[str, Any]:
        return {"ok": True, "brand": "A3MELY", "tagline": "say it, done."}

    @router.post("/link/start")
    async def web_link_start() -> dict[str, Any]:
        code = secrets.token_hex(4).upper()
        with _link_db() as conn:
            conn.execute("DELETE FROM web_link_codes WHERE expires_at < ?", (time.time(),))
            conn.execute(
                "INSERT INTO web_link_codes (code, user_id, user_name, expires_at) VALUES (?, 0, '', ?)",
                (code, time.time() + 600),
            )
            conn.commit()
        return {
            "ok": True,
            "code": code,
            "telegram_url": f"https://t.me/{_BOT_USERNAME}?start=weblink_{code}",
        }

    @router.get("/link/poll")
    async def web_link_poll(code: str = "") -> dict[str, Any]:
        clean = (code or "").strip().upper()
        if not clean:
            return {"ok": False, "linked": False}
        with _link_db() as conn:
            row = conn.execute(
                "SELECT user_id, user_name, expires_at FROM web_link_codes WHERE code = ?",
                (clean,),
            ).fetchone()
            if not row or time.time() > float(row[2] or 0):
                return {"ok": True, "linked": False, "expired": True}
            uid, uname = int(row[0] or 0), str(row[1] or "")
            if uid > 0:
                conn.execute("DELETE FROM web_link_codes WHERE code = ?", (clean,))
                conn.commit()
                return {"ok": True, "linked": True, "user_id": uid, "user_name": uname}
        return {"ok": True, "linked": False}

    @router.get("/dashboard")
    async def web_dashboard(user_id: int = 1001, user_name: str = "") -> dict[str, Any]:
        from core.db import get_recent_messages, get_tasks, get_user_active_reminders
        from features.proactive_web_monitor import list_proactive_monitors
        from features.user_dossier import build_compact_user_dossier

        tasks = []
        reminders = []
        messages = []
        monitors = []
        dossier = ""
        try:
            tasks = [dict(t) for t in await get_tasks(user_id, include_done=False)]
        except Exception:
            pass
        try:
            reminders = [dict(r) for r in await get_user_active_reminders(user_id)]
        except Exception:
            pass
        try:
            messages = list(await get_recent_messages(user_id, limit=24))
        except Exception:
            pass
        try:
            monitors = list_proactive_monitors(user_id)
        except Exception:
            pass
        try:
            raw_d = build_compact_user_dossier(user_id, user_first_name=user_name)
            if raw_d:
                lines = [ln for ln in raw_d.splitlines() if not ln.startswith("Compact User Dossier")]
                dossier = "\n".join(lines).replace("• User:", "• الاسم:").replace("• Education:", "• الدراسة:").replace("• Skills:", "• المهارات:").replace("• Connected Sites (auto-login ready):", "• المواقع المربوطة:").replace("• Active Proactive Monitors:", "• المراقبات النشطة:").replace("• Note:", "• ملاحظة:")
        except Exception:
            pass
        return {
            "ok": True,
            "tasks": tasks[:30],
            "reminders": reminders[:20],
            "monitors": monitors[:20],
            "messages": messages,
            "dossier": dossier,
        }

    @router.post("/chat")
    async def web_chat(req: ChatRequest) -> dict[str, Any]:
        msg = (req.message or "").strip()
        uploaded_b64 = req.file_base64 or req.image_base64
        if not msg and not uploaded_b64 and not req.audio_base64:
            raise HTTPException(status_code=400, detail="Empty message")

        from core.agent import run_agent
        from core.db import save_message
        from core.web_file_parser import extract_uploaded_file_for_agent

        media_bytes = None
        media_mime = None
        transcript = ""
        attached_label = ""
        if uploaded_b64:
            try:
                raw_b64 = uploaded_b64.split(",", 1)[-1]
                raw_bytes = base64.b64decode(raw_b64)
                fname = (req.file_name or "").strip()
                fmime = (req.file_mime or req.image_mime or "").strip()
                attached_label = fname or "ملف مرفق"
                extracted_txt, media_bytes, media_mime = extract_uploaded_file_for_agent(
                    raw_bytes, filename=fname, mime=fmime
                )
                if extracted_txt:
                    try:
                        from features.pdf_editor import save_active_pdf_doc

                        save_active_pdf_doc(req.user_id, extracted_txt, title=fname or "مستند مرفق", filename=fname or "document.pdf")
                    except Exception:
                        pass
                    header = f"[محتوى الملف المرفق: {fname or 'document'}]\n{extracted_txt}"
                    msg = f"{msg}\n\n{header}".strip() if msg else f"حلّل ولخّص محتوى الملف المرفق:\n\n{header}"
            except Exception:
                media_bytes = None
        elif req.audio_base64:
            try:
                raw_b64 = req.audio_base64.split(",", 1)[-1]
                audio_bytes = base64.b64decode(raw_b64)
                try:
                    from voice.local_stt import transcribe_audio_bytes_local

                    transcript = (await transcribe_audio_bytes_local(audio_bytes) or "").strip()
                except Exception:
                    transcript = ""
                if transcript:
                    msg = f"{msg} {transcript}".strip() if msg else transcript
                else:
                    media_bytes = audio_bytes
                    media_mime = (req.audio_mime or "audio/webm").split(";")[0].strip()
            except Exception:
                media_bytes = None

        web_bot = WebBotAdapter()
        try:
            reply, _ = await run_agent(
                web_bot,  # type: ignore[arg-type]
                req.user_id,
                req.user_id,
                user_message=msg,
                user_first_name=req.user_name or "صديقي",
                media_bytes=media_bytes,
                media_mime_type=media_mime,
                history_override=req.history,
            )
            await save_message(
                req.user_id,
                "user",
                (req.message or "").strip() or (f"[ملف: {attached_label}]" if attached_label else ("[رسالة صوتية]" if req.audio_base64 else "[صورة]")),
            )
            if reply and reply.strip() != "__SILENT__":
                await save_message(req.user_id, "model", reply)
            return {
                "ok": True,
                "reply": "" if reply == "__SILENT__" else reply,
                "transcript": transcript,
                **web_bot.to_payload(),
            }
        except Exception as exc:
            logging.exception("Web API chat failed")
            return {
                "ok": False,
                "reply": f"⚠️ حصل خطأ مؤقت: {str(exc)[:180]}",
                "transcript": "",
                "images": [],
                "files": [],
                "polls": [],
                "cards": [],
            }

    @router.post("/tasks")
    async def web_tasks(req: TaskRequest) -> dict[str, Any]:
        from core.db import add_task, complete_task, delete_task

        act = req.action.strip().lower()
        if act == "add" and req.title.strip():
            tid = await add_task(req.user_id, req.title.strip()[:200])
            return {"ok": True, "id": tid}
        if act == "complete" and req.task_id:
            await complete_task(req.user_id, req.task_id)
            return {"ok": True}
        if act == "delete" and req.task_id:
            await delete_task(req.user_id, req.task_id)
            return {"ok": True}
        return {"ok": False, "error": "Invalid task action"}

    @router.post("/monitors")
    async def web_monitors(req: MonitorRequest) -> dict[str, Any]:
        from features.proactive_web_monitor import create_proactive_monitor, delete_proactive_monitor

        act = req.action.strip().lower()
        if act == "create" and req.url.strip():
            mid = create_proactive_monitor(
                req.user_id,
                req.user_id,
                req.url.strip(),
                label=req.label or req.url[:45],
                condition_text=req.condition,
                interval_min=req.interval_min,
            )
            return {"ok": True, "id": mid}
        if act == "delete" and req.monitor_id:
            ok = delete_proactive_monitor(req.user_id, req.monitor_id)
            return {"ok": ok}
        return {"ok": False, "error": "Invalid monitor action"}

    return router
