"""Modular FastAPI Web App Router (`/api/web/*`) powering the Vercel A3MELY PWA.

Exposes the full A3MELY AI Agent (`run_agent`), live tasks, reminders, proactive monitors,
and compact user dossier over clean JSON endpoints with a lightweight WebBot adapter
that captures screenshots and interactive buttons for the browser UI.
"""
from __future__ import annotations

import base64
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel


class _WebBotAdapter:
    """Minimal Bot-compatible adapter that collects screenshots & portal links for Web UI JSON responses."""

    def __init__(self) -> None:
        self.images: list[dict[str, str]] = []
        self.cards: list[dict[str, Any]] = []

    async def send_chat_action(self, **_kwargs) -> None:
        return None

    async def send_message(self, chat_id: int = 0, text: str = "", reply_markup=None, **_kwargs):
        btns: list[dict[str, str]] = []
        if reply_markup is not None and getattr(reply_markup, "inline_keyboard", None):
            for row in reply_markup.inline_keyboard:
                for b in row:
                    if getattr(b, "url", None):
                        btns.append({"text": str(getattr(b, "text", "")), "url": str(b.url)})
        if text or btns:
            self.cards.append({"text": str(text or ""), "buttons": btns})
        return type("_Msg", (), {"message_id": len(self.cards)})()

    async def edit_message_text(self, **_kwargs) -> None:
        return None

    async def delete_message(self, **_kwargs) -> None:
        return None

    async def send_photo(self, chat_id: int = 0, photo=None, caption: str = "", **_kwargs):
        raw = getattr(photo, "data", None)
        if isinstance(raw, (bytes, bytearray)) and raw:
            b64 = base64.b64encode(bytes(raw)).decode("ascii")
            self.images.append({"data_url": f"data:image/png;base64,{b64}", "caption": str(caption or "")})
        return None


class ChatRequest(BaseModel):
    user_id: int = 1001
    user_name: str = "صديقي"
    message: str
    image_base64: str | None = None
    image_mime: str | None = None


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
            dossier = build_compact_user_dossier(user_id, user_first_name=user_name)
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
        if not msg and not req.image_base64:
            raise HTTPException(status_code=400, detail="Empty message")

        from core.agent import run_agent
        from core.db import save_message

        media_bytes = None
        media_mime = None
        if req.image_base64:
            try:
                raw_b64 = req.image_base64.split(",", 1)[-1]
                media_bytes = base64.b64decode(raw_b64)
                media_mime = req.image_mime or "image/jpeg"
            except Exception:
                media_bytes = None

        web_bot = _WebBotAdapter()
        try:
            reply, _ = await run_agent(
                web_bot,  # type: ignore[arg-type]
                req.user_id,
                req.user_id,
                user_message=msg,
                user_first_name=req.user_name or "صديقي",
                media_bytes=media_bytes,
                media_mime_type=media_mime,
            )
            await save_message(req.user_id, "user", msg or "[صورة]")
            if reply and reply.strip() != "__SILENT__":
                await save_message(req.user_id, "model", reply)
            return {
                "ok": True,
                "reply": "" if reply == "__SILENT__" else reply,
                "images": web_bot.images,
                "cards": web_bot.cards,
            }
        except Exception as exc:
            logging.exception("Web API chat failed")
            return {"ok": False, "reply": f"⚠️ حصل خطأ مؤقت: {str(exc)[:180]}", "images": [], "cards": []}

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
