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

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_bot_adapter import WebBotAdapter
from core.web_security import (
    client_ip,
    enforce_rate_limit,
    issue_guest_session,
    issue_web_session_token,
    require_authenticated_user,
    sanitize_client_history,
    validate_base64_limit,
)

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
    thread_id: str | None = None
    file_id: str | None = None
    file_ids: list[str] | None = None
    image_base64: str | None = None
    image_mime: str | None = None
    file_base64: str | None = None
    file_mime: str | None = None
    file_name: str | None = None
    audio_base64: str | None = None
    audio_mime: str | None = None
    history: list[dict[str, str]] | None = None
    want_title: bool = False


class UploadRequest(BaseModel):
    file_base64: str
    file_mime: str = ""
    file_name: str = "file"


class TaskRequest(BaseModel):
    user_id: int = 1001
    action: str = "add"
    title: str = ""
    due_date: str = ""
    priority: str = ""
    task_id: int = 0


class ReminderRequest(BaseModel):
    action: str = "delete"
    reminder_id: int = 0


class ExportPdfRequest(BaseModel):
    title: str = ""
    content: str = ""


class ShareThreadRequest(BaseModel):
    title: str = ""
    messages: list[dict[str, Any]] = []


class ThreadSyncRequest(BaseModel):
    action: str = "upsert"
    thread_id: str = ""
    thread: dict[str, Any] | None = None
    threads: list[dict[str, Any]] | None = None


class MonitorRequest(BaseModel):
    user_id: int = 1001
    action: str = "create"
    url: str = ""
    label: str = ""
    condition: str = ""
    interval_min: int = 15
    monitor_id: int = 0


def _build_personalized_suggestions(
    tasks: list[dict],
    reminders: list[dict],
    monitors: list[dict],
    dossier: str,
) -> list[str]:
    """Generate 4 contextual, personalized quick prompts based on this specific user's real state."""
    out: list[str] = []

    # 1. Upcoming exam/study reminder
    for r in reminders:
        txt = str(r.get("text") or "")
        if any(k in txt for k in ("امتحان", "مذاكرة", "كويز", "Final", "Quiz", "Midterm")):
            import re as _re

            m = _re.search(r"«([^»]{3,45})»", txt)
            subj = m.group(1).strip() if m else ""
            if subj:
                out.append(f"ساعدني أراجع لـ {subj} واعمل كويز سريع")
            else:
                out.append("رتّب خطة مراجعة سريعة لامتحاناتي القادمة")
            break

    # 2. Connected site from dossier
    for ln in (dossier or "").splitlines():
        if "المواقع المربوطة:" in ln:
            host = ln.split(":", 1)[1].split(",")[0].strip()
            if host:
                out.append(f"ادخل على {host} واعرض أحدث التحديثات")
            break

    # 3. Active proactive monitors
    if monitors:
        lbl = str(monitors[0].get("label") or "").strip()[:36]
        out.append(f"افحص آخر تحديث في {lbl}" if lbl else "اعرض ملخص آخر نتائج المراقبات النشطة")

    # 4. Open tasks or reminders
    if tasks or reminders:
        out.append("رتّب أولويات مهامي ومواعيدي اليوم")

    # Clean universal fallbacks for new users or remaining slots
    defaults = [
        "لخّص ملف PDF أو مستند واستخرج أهم النقاط",
        "ابحث عن أحدث الأخبار والمعلومات من الويب",
        "ساعدني في تنظيم خطة يومي ومهامي",
        "اكتب مسودة رسالة أو تقرير احترافي",
    ]
    for d in defaults:
        if len(out) >= 4:
            break
        if d not in out:
            out.append(d)
    return out[:4]


def build_web_api_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-app"])

    @router.get("/health")
    async def web_health() -> dict[str, Any]:
        return {"ok": True, "brand": "A3MELY"}

    @router.post("/guest")
    async def web_guest(request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"guest:{client_ip(request)}", max_hits=12, window_sec=60)
        guest_id, token = issue_guest_session()
        return {"ok": True, "user_id": guest_id, "session_token": token}

    @router.post("/link/start")
    async def web_link_start(request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"link:{client_ip(request)}", max_hits=8, window_sec=60)
        code = secrets.token_hex(8).upper()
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
                token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
                return {
                    "ok": True,
                    "linked": True,
                    "user_id": uid,
                    "user_name": uname,
                    "session_token": token,
                }
        return {"ok": True, "linked": False}

    @router.get("/dashboard")
    async def web_dashboard(request: Request, user_name: str = "") -> dict[str, Any]:
        user_id = require_authenticated_user(request)
        enforce_rate_limit(f"dash:{user_id}", max_hits=40, window_sec=60)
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
                clean_lines: list[str] = []
                for ln in raw_d.splitlines():
                    if ln.startswith("Compact User Dossier"):
                        continue
                    # Hide noisy internal LLM prompt facts & bare generic hosting domains from the user-facing Settings card
                    if ln.startswith("• Note:"):
                        note_body = ln.split(":", 1)[1].strip()
                        if note_body.lower().startswith("user ") or "- not " in note_body.lower():
                            continue
                    if ln.startswith("• Connected Sites"):
                        hosts = [
                            h.strip()
                            for h in ln.split(":", 1)[1].split(",")
                            if h.strip() and h.strip().lower() not in ("vercel.app", "netlify.app", "hf.space", "github.io")
                        ]
                        if not hosts:
                            continue
                        clean_lines.append("• المواقع المربوطة: " + ", ".join(hosts))
                        continue
                    clean_lines.append(ln)
                dossier = (
                    "\n".join(clean_lines)
                    .replace("• User:", "• الاسم:")
                    .replace("• Education:", "• الدراسة:")
                    .replace("• Skills:", "• المهارات:")
                    .replace("• Active Proactive Monitors:", "• المراقبات النشطة:")
                    .replace("• Note:", "• ملاحظة:")
                )
        except Exception:
            pass
        return {
            "ok": True,
            "tasks": tasks[:30],
            "reminders": reminders[:20],
            "monitors": monitors[:20],
            "dossier": dossier,
            "suggestions": _build_personalized_suggestions(tasks, reminders, monitors, dossier),
        }

    @router.post("/upload")
    async def web_upload(req: UploadRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"upload:{auth_uid}", max_hits=20, window_sec=60)
        validate_base64_limit(req.file_base64)
        try:
            raw_b64 = req.file_base64.split(",", 1)[-1]
            raw_bytes = base64.b64decode(raw_b64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid file data") from exc
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty file")

        from core.web_uploads import store_web_upload

        file_id = store_web_upload(auth_uid, req.file_name, req.file_mime, raw_bytes)
        return {
            "ok": True,
            "file_id": file_id,
            "filename": (req.file_name or "file").strip()[:120],
            "size_kb": max(1, round(len(raw_bytes) / 1024)),
        }

    @router.post("/chat")
    async def web_chat(req: ChatRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"chat:{client_ip(request)}:{auth_uid}", max_hits=18, window_sec=60)
        validate_base64_limit(req.file_base64)
        validate_base64_limit(req.image_base64)
        validate_base64_limit(req.audio_base64)

        from core.web_uploads import get_web_upload

        msg = (req.message or "").strip()
        uploaded_b64 = req.file_base64 or req.image_base64
        req_file_ids: list[str] = []
        for fid in (req.file_ids or []):
            if fid and fid not in req_file_ids:
                req_file_ids.append(fid)
        if req.file_id and req.file_id not in req_file_ids:
            req_file_ids.insert(0, req.file_id)
        preuploads = [
            item
            for fid in req_file_ids[:3]
            if (item := get_web_upload(fid, auth_uid)) is not None
        ]
        if not msg and not uploaded_b64 and not preuploads and not req.audio_base64:
            raise HTTPException(status_code=400, detail="Empty message")

        from core.agent import run_agent
        from core.db import save_message
        from core.web_file_parser import extract_uploaded_file_for_agent

        media_bytes = None
        media_mime = None
        transcript = ""
        attached_label = ""
        if preuploads:
            doc_blocks: list[str] = []
            labels: list[str] = []
            per_file_cap = 28000 if len(preuploads) == 1 else max(10000, 32000 // len(preuploads))
            for idx, (fname, fmime, raw_bytes) in enumerate(preuploads, 1):
                clean_name = fname or f"document_{idx}"
                labels.append(clean_name)
                extracted_txt, m_bytes, m_mime = extract_uploaded_file_for_agent(
                    raw_bytes, filename=clean_name, mime=fmime
                )
                if m_bytes and media_bytes is None:
                    media_bytes = m_bytes
                    media_mime = m_mime
                if extracted_txt:
                    trimmed = extracted_txt[:per_file_cap]
                    if len(preuploads) == 1:
                        try:
                            from features.pdf_editor import save_active_pdf_doc

                            save_active_pdf_doc(auth_uid, extracted_txt, title=clean_name, filename=clean_name)
                        except Exception:
                            pass
                        doc_blocks.append(f"[محتوى الملف المرفق: {clean_name}]\n{trimmed}")
                    else:
                        doc_blocks.append(f"[ملف {idx}: {clean_name}]\n{trimmed}")
            attached_label = " + ".join(labels)[:80]
            if doc_blocks:
                combined = "\n\n".join(doc_blocks)
                if len(preuploads) >= 2:
                    compare_hint = (
                        "\n\n(ملاحظة: المستخدم أرفق أكثر من ملف؛ لو طلب مقارنة أو فروقات أعرضها في جدول واضح ومرتب، "
                        "ولو طلب ملف Excel أو PDF جديد متظبط استخدم أداة generate_excel_or_pdf_file.)"
                    )
                    msg = f"{msg}\n\n{combined}{compare_hint}".strip() if msg else f"قارن وحلّل الملفات المرفقة في جدول واضح:\n\n{combined}{compare_hint}"
                else:
                    msg = f"{msg}\n\n{combined}".strip() if msg else f"حلّل ولخّص محتوى الملف المرفق:\n\n{combined}"
        elif uploaded_b64:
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

                        save_active_pdf_doc(auth_uid, extracted_txt, title=fname or "مستند مرفق", filename=fname or "document.pdf")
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

        import asyncio
        from features.smart_reactions import pick_smart_reaction_contextual_async

        web_bot = WebBotAdapter()
        safe_history = sanitize_client_history(req.history)
        raw_for_react = (req.message or "").strip() or transcript
        react_task = asyncio.create_task(
            pick_smart_reaction_contextual_async(
                raw_for_react,
                has_image=bool(req.image_base64 or (req.file_mime or "").startswith("image/")),
                has_file=bool(req.file_base64),
                has_audio=bool(req.audio_base64),
            )
        )
        try:
            reply, _ = await run_agent(
                web_bot,  # type: ignore[arg-type]
                auth_uid,
                auth_uid,
                user_message=msg,
                user_first_name=(req.user_name or "صديقي")[:40],
                media_bytes=media_bytes,
                media_mime_type=media_mime,
                history_override=safe_history,
            )
            try:
                user_reaction = (await asyncio.wait_for(react_task, timeout=0.5)) or ""
            except Exception:
                user_reaction = ""
            await save_message(
                auth_uid,
                "user",
                (req.message or "").strip() or (f"[ملف: {attached_label}]" if attached_label else ("[رسالة صوتية]" if req.audio_base64 else "[صورة]")),
            )
            if reply and reply.strip() != "__SILENT__":
                await save_message(auth_uid, "model", reply)
            suggested_title = ""
            if req.want_title:
                try:
                    from core.web_threads import generate_smart_thread_title

                    suggested_title = await generate_smart_thread_title(
                        (req.message or "").strip() or transcript,
                        reply if reply != "__SILENT__" else "",
                        attached_label,
                    )
                except Exception:
                    suggested_title = ""
            bot_payload = web_bot.to_payload()
            clean_reply = "" if reply == "__SILENT__" else reply
            # Persist finished reply directly to the cloud thread so a browser refresh won't lose in-flight tasks/PDFs
            if req.thread_id and (clean_reply or bot_payload.get("files") or bot_payload.get("images")):
                try:
                    from core.web_threads import append_model_reply_to_thread

                    append_model_reply_to_thread(auth_uid, req.thread_id, clean_reply, bot_payload)
                except Exception:
                    pass
            return {
                "ok": True,
                "reply": clean_reply,
                "transcript": transcript,
                "reaction": user_reaction,
                "suggested_title": suggested_title,
                **bot_payload,
            }
        except Exception as exc:
            logging.exception("Web API chat failed")
            err_detail = str(exc).strip() or type(exc).__name__
            friendly = (
                "الطلب أخذ وقتاً أطول من المعتاد — جرّب تقسيمه أو إعادة الإرسال."
                if isinstance(exc, TimeoutError)
                else f"حصل خطأ مؤقت: {err_detail[:180]}"
            )
            return {
                "ok": False,
                "reply": friendly,
                "transcript": "",
                "reaction": "",
                "images": [],
                "files": [],
                "polls": [],
                "cards": [],
            }

    @router.post("/tasks")
    async def web_tasks(req: TaskRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"tasks:{auth_uid}", max_hits=30, window_sec=60)
        from core.db import add_task, complete_task, delete_task

        act = req.action.strip().lower()
        if act == "add" and req.title.strip():
            clean_title = req.title.strip()[:200]
            prio = req.priority.strip().lower()
            if prio == "urgent" and not clean_title.startswith("[عاجل]"):
                clean_title = f"[عاجل] {clean_title}"
            elif prio == "high" and not clean_title.startswith("[مهم]"):
                clean_title = f"[مهم] {clean_title}"
            due = req.due_date.strip().replace("T", " ")[:40]
            tid = await add_task(auth_uid, clean_title, due_date=due)
            return {"ok": True, "id": tid}
        if act == "complete" and req.task_id:
            await complete_task(auth_uid, req.task_id)
            return {"ok": True}
        if act == "delete" and req.task_id:
            await delete_task(auth_uid, req.task_id)
            return {"ok": True}
        return {"ok": False, "error": "Invalid task action"}

    @router.post("/reminders")
    async def web_reminders(req: ReminderRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"rem:{auth_uid}", max_hits=30, window_sec=60)
        from core.db import cancel_reminder

        if req.action.strip().lower() == "delete" and req.reminder_id:
            ok = await cancel_reminder(auth_uid, req.reminder_id)
            return {"ok": ok}
        return {"ok": False, "error": "Invalid reminder action"}

    @router.post("/export-pdf")
    async def web_export_pdf(req: ExportPdfRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"pdf:{auth_uid}", max_hits=20, window_sec=60)
        body = (req.content or "").strip()
        if not body:
            raise HTTPException(status_code=400, detail="Empty content")

        from core.tools_web_docs import _build_descriptive_filename
        from features.rich_pdf_maker import build_full_lecture_pdf_bytes, derive_document_title

        title = (req.title or "").strip() or derive_document_title(body, fallback="ملخص_A3MELY")
        raw_pdf, resolved_title = await build_full_lecture_pdf_bytes(
            body, title=title, allow_ai_structuring=False
        )
        fname = _build_descriptive_filename(resolved_title, "pdf")
        b64 = base64.b64encode(raw_pdf).decode("ascii")
        return {
            "ok": True,
            "filename": fname,
            "mime": "application/pdf",
            "data_url": f"data:application/pdf;base64,{b64}",
            "size_kb": max(1, round(len(raw_pdf) / 1024)),
        }

    @router.post("/share")
    async def web_share_create(req: ShareThreadRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"share:{auth_uid}", max_hits=15, window_sec=60)
        if not req.messages:
            raise HTTPException(status_code=400, detail="Empty conversation")
        from core.web_share import create_shared_thread

        sid = create_shared_thread(req.title, req.messages)
        return {"ok": True, "share_id": sid}

    @router.get("/share/{share_id}")
    async def web_share_get(share_id: str, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"share_get:{client_ip(request)}", max_hits=40, window_sec=60)
        from core.web_share import get_shared_thread

        data = get_shared_thread(share_id)
        if not data:
            raise HTTPException(status_code=404, detail="Shared conversation not found")
        return {"ok": True, **data}

    @router.post("/monitors")
    async def web_monitors(req: MonitorRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"mon:{auth_uid}", max_hits=20, window_sec=60)
        from features.proactive_web_monitor import create_proactive_monitor, delete_proactive_monitor

        act = req.action.strip().lower()
        if act == "create" and req.url.strip():
            mid = create_proactive_monitor(
                auth_uid,
                auth_uid,
                req.url.strip(),
                label=req.label or req.url[:45],
                condition_text=req.condition,
                interval_min=req.interval_min,
            )
            return {"ok": True, "id": mid}
        if act == "delete" and req.monitor_id:
            ok = delete_proactive_monitor(auth_uid, req.monitor_id)
            return {"ok": ok}
        return {"ok": False, "error": "Invalid monitor action"}

    @router.get("/threads")
    async def web_threads_list(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"threads_get:{auth_uid}", max_hits=40, window_sec=60)
        from core.web_threads import list_user_threads

        return {"ok": True, "threads": list_user_threads(auth_uid)}

    @router.post("/threads/sync")
    async def web_threads_sync(req: ThreadSyncRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"threads_sync:{auth_uid}", max_hits=60, window_sec=60)
        from core.web_threads import delete_user_thread, upsert_user_thread

        act = req.action.strip().lower()
        if act == "delete" and req.thread_id:
            delete_user_thread(auth_uid, req.thread_id)
            return {"ok": True}
        if act == "upsert" and isinstance(req.thread, dict):
            t = req.thread
            upsert_user_thread(
                auth_uid,
                str(t.get("id") or ""),
                str(t.get("title") or ""),
                list(t.get("messages") or []),
                float(t.get("updatedAt") or time.time()),
                pinned=bool(t.get("pinned")),
                archived=bool(t.get("archived")),
            )
            return {"ok": True}
        if act == "bulk_merge" and isinstance(req.threads, list):
            for t in req.threads[:20]:
                if isinstance(t, dict) and t.get("id"):
                    upsert_user_thread(
                        auth_uid,
                        str(t.get("id") or ""),
                        str(t.get("title") or ""),
                        list(t.get("messages") or []),
                        float(t.get("updatedAt") or time.time()),
                        pinned=bool(t.get("pinned")),
                        archived=bool(t.get("archived")),
                    )
            return {"ok": True}
        return {"ok": False, "error": "Invalid thread sync action"}

    return router
