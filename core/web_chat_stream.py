"""Real-time Server-Sent Events (SSE) router (`POST /api/web/chat/stream`) with true server-side Stop cancellation.

Streams live events to the Web App:
- `reaction`: smart emoji reaction on the user's bubble (~300ms)
- `status`: real tool execution step labels from `LiveProgressTracker`
- `delta`: live token chunks as Gemini generates them
- `done`: authoritative post-processed reply, attachments, transcript & smart title
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from core.web_api import ChatRequest, finalize_web_chat_turn, prepare_web_chat_turn
from core.web_bot_adapter import WebBotAdapter
from core.web_security import client_ip, enforce_rate_limit, require_authenticated_user


_SSE_HEARTBEAT_SEC = 10.0


def _sse_pack(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def build_web_chat_stream_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-chat-stream"])

    @router.post("/chat/stream")
    async def web_chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"chat:{client_ip(request)}:{auth_uid}", max_hits=18, window_sec=60)
        from core.limiter import check_user_daily_quota, record_user_tokens

        ok_q, q_msg = check_user_daily_quota(auth_uid, kind="chat", consume=True)
        if not ok_q:
            raise HTTPException(status_code=429, detail=q_msg)
        prep = await prepare_web_chat_turn(req, auth_uid)

        async def event_generator() -> AsyncIterator[str]:
            from core.agent import run_agent
            from features.smart_reactions import pick_smart_reaction_contextual_async

            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            def on_progress(label: str) -> None:
                if label:
                    queue.put_nowait({"type": "status", "label": label})

            def on_chunk(piece: str) -> None:
                if piece:
                    queue.put_nowait({"type": "delta", "text": piece})

            web_bot = WebBotAdapter(on_progress=on_progress)
            raw_for_react = (req.message or "").strip() or prep["transcript"]
            user_reaction_box = {"val": ""}

            async def _run_reaction() -> None:
                try:
                    emoji = (
                        await asyncio.wait_for(
                            pick_smart_reaction_contextual_async(
                                raw_for_react,
                                has_image=prep["has_image"],
                                has_file=prep["has_file"],
                                has_audio=prep["has_audio"],
                            ),
                            timeout=1.5,
                        )
                        or ""
                    )
                    if emoji:
                        user_reaction_box["val"] = emoji
                        queue.put_nowait({"type": "reaction", "reaction": emoji})
                except Exception:
                    pass

            async def _run_turn() -> None:
                try:
                    from core.agent_runtime.helpers import compute_adaptive_turn_timeout
                    from core.media_video_ingest import VideoIngestError, ingest_turn_videos

                    raw_mime = str(prep.get("media_mime") or "")
                    is_direct_video = raw_mime.startswith("video/")
                    video_refs, new_vbadges = await ingest_turn_videos(
                        auth_uid,
                        req.thread_id or "",
                        prep["msg"],
                        direct_video_bytes=(prep["media_bytes"] if is_direct_video else None),
                        direct_video_mime=(raw_mime if is_direct_video else ""),
                        direct_video_name=(prep.get("attached_label") or ""),
                        on_status=on_progress,
                    )
                    if new_vbadges:
                        queue.put_nowait({"type": "video_ready", "videos": new_vbadges})

                    turn_timeout = compute_adaptive_turn_timeout(
                        prep["msg"],
                        has_media=bool(prep["media_bytes"] or prep["has_image"] or prep["has_audio"] or video_refs),
                        has_file=bool(prep["has_file"]),
                        is_long_doc=len(str(prep.get("msg") or "")) > 600 or "[ملفات المحادثة" in str(prep.get("msg") or ""),
                    )
                    if (prep["has_file"] or prep["has_image"]) and not video_refs:
                        on_progress("جاري قراءة وتحليل الملفات المرفقة...")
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
                            on_stream_chunk=on_chunk,
                            video_refs=video_refs or None,
                        ),
                        timeout=turn_timeout + 30.0,
                    )
                    bot_payload = web_bot.to_payload()
                    clean_reply, suggested_title = await finalize_web_chat_turn(
                        req, auth_uid, reply, prep["transcript"], prep["attached_label"], bot_payload
                    )
                    extra_tokens = max(0, (len(str(prep.get("msg") or "")) + len(str(clean_reply or ""))) // 3 - 900)
                    if extra_tokens > 0:
                        record_user_tokens(auth_uid, extra_tokens)
                    if suggested_title:
                        queue.put_nowait(
                            {
                                "type": "thread_title_updated",
                                "thread_id": req.thread_id or "",
                                "title": suggested_title,
                            }
                        )
                    queue.put_nowait(
                        {
                            "type": "done",
                            "ok": True,
                            "reply": clean_reply,
                            "transcript": prep["transcript"],
                            "reaction": user_reaction_box["val"],
                            "suggested_title": suggested_title,
                            **bot_payload,
                        }
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logging.exception("Web API stream chat failed")
                    err_detail = str(exc).strip() or type(exc).__name__
                    try:
                        from core.web_telemetry import record_telemetry_batch

                        record_telemetry_batch(
                            int(auth_uid),
                            [{"type": "error", "name": f"stream_chat:{type(exc).__name__}", "detail": err_detail[:280]}],
                        )
                    except Exception:
                        pass
                    friendly = (
                        str(exc)
                        if isinstance(exc, VideoIngestError)
                        else (
                            "الطلب أخذ وقتاً أطول من المعتاد — جرّب تقسيمه أو إعادة الإرسال."
                            if isinstance(exc, TimeoutError)
                            else "حصل خطأ مؤقت أثناء معالجة طلبك — جرّب مرة تانية بعد لحظات."
                        )
                    )
                    queue.put_nowait(
                        {
                            "type": "done",
                            "ok": False,
                            "reply": friendly,
                            "transcript": prep["transcript"],
                            "reaction": user_reaction_box["val"],
                            "suggested_title": "",
                            "images": [],
                            "files": [],
                            "polls": [],
                            "cards": [],
                        }
                    )
                finally:
                    queue.put_nowait(None)

            react_task = asyncio.create_task(_run_reaction())
            turn_task = asyncio.create_task(_run_turn())
            try:
                yield ": ping\n\n"
                if prep["transcript"]:
                    yield _sse_pack({"type": "transcript", "transcript": prep["transcript"]})
                while True:
                    if await request.is_disconnected():
                        turn_task.cancel()
                        break
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=_SSE_HEARTBEAT_SEC)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    if item is None:
                        break
                    yield _sse_pack(item)
            finally:
                if not turn_task.done():
                    turn_task.cancel()
                if not react_task.done():
                    react_task.cancel()

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
