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


def _link_db() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DB_PATH, timeout=5.0)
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


class ThreadSyncRequest(BaseModel):
    action: str = "upsert"
    thread_id: str = ""
    thread: dict[str, Any] | None = None
    threads: list[dict[str, Any]] | None = None


async def prepare_web_chat_turn(req: ChatRequest, auth_uid: int) -> dict[str, Any]:
    """Single source of truth preparing attachments, local STT & history for `/chat` and `/chat/stream`."""
    validate_base64_limit(req.file_base64)
    validate_base64_limit(req.image_base64)
    validate_base64_limit(req.audio_base64)

    from core.web_file_parser import extract_uploaded_file_for_agent
    from core.web_uploads import get_thread_documents_context, get_web_upload, remember_thread_document

    msg = (req.message or "").strip()
    uploaded_b64 = req.file_base64 or req.image_base64
    req_file_ids: list[str] = []
    for fid in (req.file_ids or []):
        if fid and fid not in req_file_ids:
            req_file_ids.append(fid)
    if req.file_id and req.file_id not in req_file_ids:
        req_file_ids.insert(0, req.file_id)
    preuploads = [item for fid in req_file_ids[:3] if (item := get_web_upload(fid, auth_uid)) is not None]
    if not msg and not uploaded_b64 and not preuploads and not req.audio_base64:
        raise HTTPException(status_code=400, detail="Empty message")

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
                remember_thread_document(auth_uid, req.thread_id or "default", clean_name, extracted_txt)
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
                msg = (
                    f"{msg}\n\n{combined}{compare_hint}".strip()
                    if msg
                    else f"قارن وحلّل الملفات المرفقة في جدول واضح:\n\n{combined}{compare_hint}"
                )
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
                remember_thread_document(auth_uid, req.thread_id or "default", fname or "document.pdf", extracted_txt)
                try:
                    from features.pdf_editor import save_active_pdf_doc

                    save_active_pdf_doc(
                        auth_uid, extracted_txt, title=fname or "مستند مرفق", filename=fname or "document.pdf"
                    )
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

    # Inject earlier uploaded thread documents (e.g., 6 lectures uploaded across turns) so follow-ups never lose them
    current_upload_names = {lbl for lbl in attached_label.split(" + ") if lbl}
    prev_docs_ctx = get_thread_documents_context(
        auth_uid,
        req.thread_id or "default",
        exclude_filenames=current_upload_names,
        max_total_chars=18000 if preuploads else 24000,
    )
    if prev_docs_ctx:
        msg = f"{msg}\n\n{prev_docs_ctx}".strip()

    return {
        "msg": msg,
        "media_bytes": media_bytes,
        "media_mime": media_mime,
        "transcript": transcript,
        "attached_label": attached_label,
        "safe_history": sanitize_client_history(req.history),
        "has_image": bool(req.image_base64 or (req.file_mime or "").startswith("image/") or (media_mime or "").startswith("image/")),
        "has_file": bool(preuploads or req.file_base64),
        "has_audio": bool(req.audio_base64),
    }


async def finalize_web_chat_turn(
    req: ChatRequest,
    auth_uid: int,
    reply: str,
    transcript: str,
    attached_label: str,
    bot_payload: dict[str, Any],
) -> tuple[str, str]:
    """Persist finished user/model messages, compute smart thread title & update cloud thread."""
    from core.db import save_message

    await save_message(
        auth_uid,
        "user",
        (req.message or "").strip()
        or (f"[ملف: {attached_label}]" if attached_label else ("[رسالة صوتية]" if req.audio_base64 else "[صورة]")),
    )
    if reply and reply.strip() != "__SILENT__":
        await save_message(auth_uid, "model", reply)
    suggested_title = ""
    should_title = bool(req.want_title) or (bool(req.thread_id) and len(req.history or []) <= 1)
    if should_title:
        try:
            from core.thread_titles import generate_smart_thread_title

            suggested_title = await generate_smart_thread_title(
                (req.message or "").strip() or transcript,
                reply if reply != "__SILENT__" else "",
                attached_label,
            )
        except Exception:
            suggested_title = ""
    clean_reply = "" if reply == "__SILENT__" else reply
    if req.thread_id and (clean_reply or bot_payload.get("files") or bot_payload.get("images")):
        try:
            from core.web_threads import append_model_reply_to_thread, update_thread_title

            append_model_reply_to_thread(auth_uid, req.thread_id, clean_reply, bot_payload)
            if suggested_title:
                update_thread_title(auth_uid, req.thread_id, suggested_title)
        except Exception:
            pass
    try:
        from core.web_suggestions_api import invalidate_suggestions_cache

        invalidate_suggestions_cache(auth_uid)
    except Exception:
        pass
    return clean_reply, suggested_title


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
    async def web_link_poll(request: Request, code: str = "") -> dict[str, Any]:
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
                # Strict 1-to-1 sync: link standalone Email account (800B+) -> Telegram uid ONLY if
                # that Telegram uid is not already bound to a different Email account.
                from core.web_auth import get_account_identity, is_telegram_uid

                auth_hdr = (request.headers.get("x-user-authorization") or request.headers.get("authorization") or "").strip()
                if auth_hdr.lower().startswith("bearer "):
                    from core.web_security import verify_web_session_token

                    old_uid = verify_web_session_token(auth_hdr[7:].strip())
                    if old_uid and int(old_uid) != uid and not is_telegram_uid(old_uid):
                        old_email_row = conn.execute(
                            "SELECT email FROM web_accounts WHERE user_id = ? LIMIT 1", (int(old_uid),)
                        ).fetchone()
                        new_email_row = conn.execute(
                            "SELECT email FROM web_accounts WHERE user_id = ? LIMIT 1", (uid,)
                        ).fetchone()
                        if old_email_row and new_email_row and str(old_email_row[0]).lower() != str(new_email_row[0]).lower():
                            conn.commit()
                            return {
                                "ok": False,
                                "linked": False,
                                "error": "حساب تيليجرام ده مربوط ببريد إلكتروني تاني بالفعل — سجّل خروج الأول لو حابب تبدّل الحساب",
                            }
                        for tbl in ("web_accounts", "paired_pcs", "paired_devices", "web_user_threads"):
                            try:
                                if tbl == "web_user_threads":
                                    conn.execute(
                                        "UPDATE web_user_threads SET user_id = ? "
                                        "WHERE user_id = ? AND thread_id NOT IN ("
                                        "SELECT thread_id FROM web_user_threads WHERE user_id = ?)",
                                        (uid, int(old_uid), uid),
                                    )
                                    continue
                                exists_new = conn.execute(
                                    f"SELECT 1 FROM {tbl} WHERE user_id = ? LIMIT 1", (uid,)
                                ).fetchone()
                                if not exists_new:
                                    conn.execute(
                                        f"UPDATE {tbl} SET user_id = ? WHERE user_id = ?",
                                        (uid, int(old_uid)),
                                    )
                            except Exception:
                                pass
                conn.commit()
                identity = get_account_identity(uid, fallback_name=uname)
                token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
                return {
                    "ok": True,
                    "linked": True,
                    "user_id": uid,
                    "user_name": identity["user_name"] or uname,
                    "email": identity["email"],
                    "telegram_linked": True,
                    "session_token": token,
                }
        return {"ok": True, "linked": False}

    @router.post("/upload")
    async def web_upload(req: UploadRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"upload:{auth_uid}", max_hits=20, window_sec=3600, ip=client_ip(request), endpoint="/api/web/upload")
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
        import asyncio
        from core.agent import run_agent
        from features.smart_reactions import pick_smart_reaction_contextual_async

        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"chat:{client_ip(request)}:{auth_uid}", max_hits=18, window_sec=60)
        from core.limiter import check_user_daily_quota, record_user_tokens

        ok_q, q_msg = check_user_daily_quota(auth_uid, kind="chat", consume=True)
        if not ok_q:
            raise HTTPException(status_code=429, detail=q_msg)
        prep = await prepare_web_chat_turn(req, auth_uid)

        web_bot = WebBotAdapter()
        raw_for_react = (req.message or "").strip() or prep["transcript"]
        react_task = asyncio.create_task(
            pick_smart_reaction_contextual_async(
                raw_for_react,
                has_image=prep["has_image"],
                has_file=prep["has_file"],
                has_audio=prep["has_audio"],
            )
        )
        try:
            from core.agent_runtime.helpers import compute_adaptive_turn_timeout
            from core.media_video_ingest import VideoIngestError, ingest_turn_videos

            raw_mime = str(prep.get("media_mime") or "")
            is_direct_video = raw_mime.startswith("video/")
            video_refs, _ = await ingest_turn_videos(
                auth_uid,
                req.thread_id or "",
                prep["msg"],
                direct_video_bytes=(prep["media_bytes"] if is_direct_video else None),
                direct_video_mime=(raw_mime if is_direct_video else ""),
                direct_video_name=(prep.get("attached_label") or ""),
            )
            turn_timeout = compute_adaptive_turn_timeout(
                prep["msg"],
                has_media=bool(prep["media_bytes"] or prep["has_image"] or prep["has_audio"] or video_refs),
                has_file=bool(prep["has_file"]),
                is_long_doc=len(str(prep.get("msg") or "")) > 600 or "[ملفات المحادثة" in str(prep.get("msg") or ""),
            )
            reply, _ = await asyncio.wait_for(
                run_agent(
                    web_bot,  # type: ignore[arg-type]
                    auth_uid,
                    auth_uid,
                    user_message=prep["msg"],
                    user_first_name=(req.user_name or "صديقي")[:40],
                    media_bytes=(None if is_direct_video else prep["media_bytes"]),
                    media_mime_type=(None if is_direct_video else prep["media_mime"]),
                    history_override=prep["safe_history"],
                    video_refs=video_refs or None,
                ),
                timeout=turn_timeout + 30.0,
            )
            try:
                user_reaction = (await asyncio.wait_for(react_task, timeout=0.5)) or ""
            except Exception:
                user_reaction = ""
            bot_payload = web_bot.to_payload()
            clean_reply, suggested_title = await finalize_web_chat_turn(
                req, auth_uid, reply, prep["transcript"], prep["attached_label"], bot_payload
            )
            extra_tokens = max(0, (len(str(prep.get("msg") or "")) + len(str(clean_reply or ""))) // 3 - 900)
            if extra_tokens > 0:
                record_user_tokens(auth_uid, extra_tokens)
            return {
                "ok": True,
                "reply": clean_reply,
                "transcript": prep["transcript"],
                "reaction": user_reaction,
                "suggested_title": suggested_title,
                **bot_payload,
            }
        except Exception as exc:
            logging.exception("Web API chat failed")
            err_detail = str(exc).strip() or type(exc).__name__
            try:
                from core.web_telemetry import record_telemetry_batch

                record_telemetry_batch(
                    int(auth_uid) if "auth_uid" in locals() else 0,
                    [{"type": "error", "name": f"web_chat:{type(exc).__name__}", "detail": err_detail[:280]}],
                )
            except Exception:
                pass
            friendly = (
                str(exc)
                if type(exc).__name__ in ("VideoIngestError", "DriveAccessDeniedError")
                else (
                    "الطلب أخذ وقتاً أطول من المعتاد — جرّب تقسيمه أو إعادة الإرسال."
                    if isinstance(exc, TimeoutError)
                    else "حصل خطأ مؤقت أثناء معالجة طلبك — جرّب مرة تانية بعد لحظات."
                )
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

    @router.get("/quota")
    async def web_user_quota(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"quota:{auth_uid}", max_hits=60, window_sec=60)
        from core.limiter import get_user_quota_status

        return {"ok": True, "quota": get_user_quota_status(auth_uid)}

    @router.get("/threads")
    async def web_threads_list(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"threads_get:{auth_uid}", max_hits=40, window_sec=60)
        from core.web_threads import list_deleted_thread_ids, list_user_threads

        return {
            "ok": True,
            "threads": list_user_threads(auth_uid),
            "deleted_ids": list_deleted_thread_ids(auth_uid),
        }

    @router.get("/threads/{thread_id}")
    async def web_thread_get_one(thread_id: str, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"threads_get_one:{auth_uid}", max_hits=60, window_sec=60)
        from core.web_threads import list_user_threads

        tid = (thread_id or "").strip()
        match = next((t for t in list_user_threads(auth_uid, limit=60) if t.get("id") == tid), None)
        return {"ok": True, "thread": match}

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
                        from_bulk_merge=True,
                    )
            return {"ok": True}
        return {"ok": False, "error": "Invalid thread sync action"}

    return router
