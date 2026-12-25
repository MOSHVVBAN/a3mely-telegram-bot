"""FastAPI WebSocket proxy & recap endpoints for the A3MELY Live Study Room.

Routes:
- WS   /api/web/study/live   : Authenticated bidirectional bridge to Gemini Multimodal Live API
- POST /api/web/study/recap  : Generates a structured summary + quiz after the meeting ends
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from core.study_live_protocol import (
    _FALLBACK_LIVE_MODELS,
    _GEMINI_WS_URL,
    _LIVE_MODEL,
    _MAX_SESSION_SECONDS,
    _append_recent_turn,
    _build_setup_message,
    _client_to_gemini_payload,
    _extract_ws_error_msg,
    _parse_gemini_event,
    build_reconnect_restore_payload,
    extract_recap_title_and_body,
    generate_study_recap_text,
)
from core.study_memory import format_weak_points_for_prompt, get_recent_weak_points
from core.study_prompts import STUDY_MODES
from core.web_security import (
    client_ip,
    enforce_rate_limit,
    require_authenticated_user,
    verify_web_session_token,
)

logger = logging.getLogger("a3mely.study_live")

_LAST_GOOD_MODEL: str | None = None
_MODEL_COOLDOWN: dict[str, float] = {}


class RecapRequest(BaseModel):
    topic: str = Field(default="", max_length=160)
    mode: str = Field(default="explain", max_length=24)
    transcript: str = Field(default="", max_length=16000)


def build_study_live_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/study", tags=["web-study-live"])

    @router.get("/modes")
    async def list_study_modes() -> dict[str, Any]:
        return {
            "ok": True,
            "modes": [{"id": k, "label": v["label"]} for k, v in STUDY_MODES.items()],
            "max_seconds": _MAX_SESSION_SECONDS,
        }

    @router.get("/weak-points")
    async def list_weak_points(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        try:
            items = get_recent_weak_points(auth_uid, limit=10)
        except Exception:
            items = []
        return {"ok": True, "items": items}

    @router.post("/recap")
    async def generate_study_recap(req: RecapRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"study_recap:{client_ip(request)}:{auth_uid}", max_hits=10, window_sec=60)
        transcript = (req.transcript or "").strip()
        if len(transcript) < 120:
            return {"ok": True, "skip": True, "recap": ""}
        recap_text = await generate_study_recap_text(req.topic, req.mode, transcript)
        if recap_text:
            from core.api_usage_tracker import record_api_call

            record_api_call("study_recap", ok=True)
            if "NO_STUDY_CONTENT" in recap_text.strip().upper():
                return {"ok": True, "skip": True, "recap": ""}
            title, clean_body = extract_recap_title_and_body(recap_text, fallback_topic=req.topic)
            return {"ok": True, "skip": False, "title": title, "recap": clean_body}
        from core.api_usage_tracker import notify_admins_of_error, record_api_call

        record_api_call("study_recap", ok=False, detail="all_providers_failed")
        notify_admins_of_error("study_recap_failed", "All providers failed to generate recap", user_id=auth_uid)
        raise HTTPException(status_code=502, detail="تعذر إنشاء ملخص الجلسة حالياً")

    @router.websocket("/live")
    async def study_live_ws(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token", "")
        uid = verify_web_session_token(token)
        if uid is None:
            await websocket.close(code=4401, reason="Unauthorized")
            return

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            await websocket.accept()
            await websocket.send_json({"type": "error", "message": "مفتاح Gemini غير متوفر على السيرفر"})
            await websocket.close(code=1011)
            return

        mode = websocket.query_params.get("mode", "explain")
        topic = websocket.query_params.get("topic", "")[:160]
        await websocket.accept()

        try:
            import websockets
        except ImportError:
            await websocket.send_json({"type": "error", "message": "حزمة websockets غير مثبتة على السيرفر"})
            await websocket.close(code=1011)
            return

        global _LAST_GOOD_MODEL
        memory_context = format_weak_points_for_prompt(uid) if topic.strip() else ""
        gemini_url = f"{_GEMINI_WS_URL}?key={api_key}"
        last_frame: dict[str, str] = {}
        vision_state: dict[str, Any] = {"hash": "", "desc": "", "ts": 0.0, "busy": False}
        recent_turns: list[str] = []
        session_state: dict[str, Any] = {
            "handle": "", "handle_model": "", "tool_busy": False, "audio_pause_until": 0.0,
            "enable_compression": True, "enable_tools": True, "enable_video": True,
            "go_away": False, "last_vision_hash": "", "pending_user_text": "", "pending_since": 0.0,
        }
        session_deadline = time.monotonic() + _MAX_SESSION_SECONDS
        silent_retries = 0
        max_silent_retries = 8

        async def _ensure_vision_desc(b64_data: str, mime: str, *, force: bool = False) -> str:
            from core.study_vision_sync import _frame_hash, describe_study_frame_sync

            fh = _frame_hash(b64_data)
            if fh == vision_state["hash"] and vision_state["desc"]:
                return vision_state["desc"]
            if not force and vision_state["desc"] and (time.time() - float(vision_state["ts"])) < 10.0:
                return vision_state["desc"]
            if not force and vision_state.get("busy"):
                return vision_state["desc"]
            if force and vision_state.get("busy"):
                for _ in range(15):
                    if not vision_state.get("busy"):
                        break
                    await asyncio.sleep(0.2)
                if fh == vision_state["hash"] and vision_state["desc"]:
                    return vision_state["desc"]
            vision_state["busy"] = True
            try:
                desc = await asyncio.to_thread(describe_study_frame_sync, b64_data, mime)
                # Guard against clear_media racing with an in-flight Vision request
                if desc and last_frame.get("data") == b64_data:
                    vision_state["hash"] = fh
                    vision_state["desc"] = desc
                    vision_state["ts"] = time.time()
                return desc if last_frame.get("data") == b64_data else ""
            finally:
                vision_state["busy"] = False

        async def _enter_fallback() -> None:
            from core.study_voice_fallback import run_classic_voice_fallback
            await run_classic_voice_fallback(
                websocket, uid=uid, mode=mode, topic=topic, last_frame=last_frame,
                vision_state=vision_state, recent_turns=recent_turns,
                ensure_vision_fn=_ensure_vision_desc, memory_context=memory_context,
            )

        if os.getenv("STUDY_FORCE_FALLBACK", "0").strip() == "1":
            await _enter_fallback()
            return

        try:
            while True:
                remaining_sec = max(5.0, session_deadline - time.monotonic())
                now_ts = time.time()
                ordered_models = ([_LAST_GOOD_MODEL] if _LAST_GOOD_MODEL else []) + _FALLBACK_LIVE_MODELS
                seen_models: list[str] = []
                candidates = [
                    m for m in ordered_models
                    if m and not (m in seen_models or seen_models.append(m)) and _MODEL_COOLDOWN.get(m, 0.0) <= now_ts
                ] or [m for m in seen_models if m]

                gem_ws = None
                for model_name in candidates:
                    try:
                        conn = await asyncio.wait_for(
                            websockets.connect(
                                gemini_url,
                                max_size=8 * 1024 * 1024,
                                ping_interval=20,
                                ping_timeout=20,
                                close_timeout=5,
                            ),
                            timeout=6.0,
                        )
                        resume_for_model = str(session_state.get("handle") or "") if session_state.get("handle_model") == model_name else ""
                        used_resume_handle = bool(resume_for_model)
                        await conn.send(json.dumps(_build_setup_message(
                            mode=mode, topic=topic, model_name=model_name, memory_context=memory_context,
                            resume_handle=resume_for_model,
                            enable_compression=bool(session_state.get("enable_compression", True)),
                            enable_tools=bool(session_state.get("enable_tools", True)),
                        )))
                        first_raw = await asyncio.wait_for(conn.recv(), timeout=4.5)
                        first_events, _ = _parse_gemini_event(first_raw, user_id=uid, topic=topic)
                        if any(ev.get("type") == "ready" for ev in first_events):
                            from core.api_usage_tracker import record_api_call

                            record_api_call("gemini_live", ok=True, detail=model_name)
                            gem_ws = conn
                            _LAST_GOOD_MODEL = model_name
                            if silent_retries == 0:
                                await websocket.send_json({"type": "ready"})
                            elif not used_resume_handle:
                                pending_txt = str(session_state.get("pending_user_text") or "").strip()
                                if vision_state.get("desc"):
                                    session_state["last_vision_hash"] = vision_state.get("hash") or ""
                                restore_payload = build_reconnect_restore_payload(
                                    vision_desc=str(vision_state.get("desc") or ""),
                                    recent_turns=recent_turns,
                                    pending_user_text=pending_txt,
                                )
                                if restore_payload:
                                    await conn.send(json.dumps(restore_payload))
                                    if pending_txt:
                                        session_state["pending_since"] = time.monotonic()
                            break
                        logger.warning("Gemini Live model %s rejected setup: %s", model_name, str(first_raw)[:300])
                        await conn.close()
                    except Exception as exc:
                        if "1008" in str(exc) or "session not found" in str(exc).lower():
                            session_state["handle"] = session_state["handle_model"] = ""
                        logger.warning("Gemini Live model %s failed: %s", model_name, exc)

                if gem_ws is None:
                    await _enter_fallback()
                    return

                should_silent_retry = False
                conn_started_at = time.monotonic()
                diag: dict[str, Any] = {"last_sent": "setup", "audio_pkts": 0, "tool_calls": 0}
                gem_send_lock = asyncio.Lock()

                async def _gem_send(obj: dict[str, Any], tag: str = "") -> None:
                    async with gem_send_lock:
                        if tag:
                            diag["last_sent"] = tag
                        await gem_ws.send(json.dumps(obj))

                async with gem_ws:
                    async def client_to_gemini() -> None:
                        while True:
                            raw = await websocket.receive_text()
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            kind = msg.get("type")
                            if kind == "ping":
                                await websocket.send_json({"type": "pong"})
                                continue
                            if kind == "audio" and (
                                session_state.get("tool_busy")
                                or time.monotonic() < float(session_state.get("audio_pause_until") or 0.0)
                            ):
                                continue
                            if kind == "image" and msg.get("data"):
                                b64 = str(msg["data"])
                                mime = str(msg.get("mime") or "image/jpeg")
                                last_frame["data"] = b64
                                last_frame["mime"] = mime
                                asyncio.create_task(_ensure_vision_desc(b64, mime))
                                now_m = time.monotonic()
                                if session_state.get("enable_video", True) and not session_state.get("tool_busy") and now_m - float(session_state.get("last_vid_ts") or 0.0) >= 5.0:
                                    session_state["last_vid_ts"] = now_m
                                    await _gem_send({"realtimeInput": {"video": {"mimeType": mime, "data": b64}}}, tag="video")
                                continue
                            if kind == "clear_media":
                                last_frame.clear()
                                vision_state["hash"] = ""
                                vision_state["desc"] = ""
                                session_state["last_vision_hash"] = ""
                                continue
                            if kind == "text" and msg.get("text"):
                                raw_user_txt = str(msg["text"]).strip()
                                is_sys_nudge = raw_user_txt.startswith("[") and raw_user_txt.endswith("]")
                                if not is_sys_nudge:
                                    _append_recent_turn(recent_turns, "الطالب", raw_user_txt)
                                session_state["audio_pause_until"] = time.monotonic() + 0.45
                                if not raw_user_txt.startswith(("[الطالب ساكت", "[الطالب أوقف")):
                                    session_state["pending_user_text"] = raw_user_txt[:600]
                                    session_state["pending_since"] = time.monotonic()
                            if kind == "text" and last_frame.get("data"):
                                try:
                                    desc = await asyncio.wait_for(
                                        _ensure_vision_desc(
                                            last_frame["data"],
                                            last_frame.get("mime") or "image/jpeg",
                                            force=not bool(vision_state.get("desc")),
                                        ),
                                        timeout=7.0,
                                    )
                                except asyncio.TimeoutError:
                                    desc = vision_state.get("desc") or ""
                                cur_vh = vision_state.get("hash") or ""
                                if desc and cur_vh != session_state.get("last_vision_hash"):
                                    session_state["last_vision_hash"] = cur_vh
                                    msg = {**msg, "text": f"[محتوى الشاشة الحالي الفعلي (التزم به حرفياً ولا تخمن أي مادة أخرى):\n{desc}]\n\n{msg.get('text') or ''}"}
                                elif not desc and not session_state.get("last_vision_hash"):
                                    msg = {**msg, "text": f"[تنبيه: لم أستطع قراءة نص الشاشة الآن — ممنوع التخمين! اطلب من الطالب بلطف يقرأ السؤال أو يرفع صورة أوضح.]\n\n{msg.get('text') or ''}"}
                            payload = _client_to_gemini_payload(msg)
                            if payload is not None:
                                if kind == "audio":
                                    diag["audio_pkts"] += 1
                                await _gem_send(payload, tag=str(kind or "msg"))

                    async def gemini_to_client() -> None:
                        try:
                            async for raw in gem_ws:
                                try:
                                    raw_obj = json.loads(raw)
                                except Exception:
                                    raw_obj = {}
                                sru = raw_obj.get("sessionResumptionUpdate")
                                if isinstance(sru, dict) and sru.get("resumable") is not False and sru.get("newHandle"):
                                    session_state["handle"] = str(sru["newHandle"])
                                    session_state["handle_model"] = _LAST_GOOD_MODEL or ""
                                if raw_obj.get("goAway"):
                                    session_state["go_away"] = True
                                    logger.info("Gemini Live goAway received (uid=%s); will reconnect cleanly after turn", uid)
                                if raw_obj.get("toolCall"):
                                    session_state["tool_busy"] = True
                                    diag["tool_calls"] += 1
                                events, tool_resps = _parse_gemini_event(raw, user_id=uid, topic=topic)
                                for event in events:
                                    ev_type = event.get("type")
                                    ev_text = event.get("text")
                                    if ev_type in ("audio", "text", "turn_complete"):
                                        session_state["pending_user_text"] = ""
                                        session_state["pending_since"] = 0.0
                                    if ev_type in ("user_text", "text") and ev_text:
                                        _append_recent_turn(recent_turns, "الطالب" if ev_type == "user_text" else "اعملي", str(ev_text))
                                    elif ev_type == "transcript" and ev_text:
                                        _append_recent_turn(recent_turns, "الطالب" if event.get("role") == "user" else "اعملي", str(ev_text))
                                    await websocket.send_json(event)
                                if session_state.get("go_away") and any(e.get("type") == "turn_complete" for e in events):
                                    session_state["go_away"] = False
                                    return
                                if tool_resps:
                                    try:
                                        await _gem_send({"toolResponse": {"functionResponses": tool_resps}}, tag="toolResponse")
                                    finally:
                                        session_state["audio_pause_until"] = time.monotonic() + 0.30
                                        session_state["tool_busy"] = False
                                elif raw_obj.get("toolCall"):
                                    session_state["tool_busy"] = False
                        finally:
                            code = getattr(gem_ws, "close_code", None)
                            is_expected_close = code is None or code == 1000 or (code in (1007, 1008, 1011) and silent_retries < max_silent_retries)
                            log_end = logger.info if is_expected_close else logger.warning
                            log_end(
                                "Gemini Live upstream stream ended (uid=%s, code=%s, alive=%.1fs, last=%s, tools=%d, audio=%d)",
                                uid,
                                code,
                                time.monotonic() - conn_started_at,
                                diag["last_sent"],
                                diag["tool_calls"],
                                diag["audio_pkts"],
                            )

                    async def silence_watchdog() -> None:
                        while True:
                            await asyncio.sleep(1.5)
                            if (
                                session_state.get("pending_user_text")
                                and session_state.get("pending_since")
                                and (time.monotonic() - float(session_state["pending_since"])) >= 9.0
                            ):
                                logger.warning(
                                    "STUDY_LIVE_STALL uid=%s no reply after 9s for pending text; reconnecting silently",
                                    uid,
                                )
                                return

                    c2g = asyncio.create_task(client_to_gemini())
                    g2c = asyncio.create_task(gemini_to_client())
                    wdg = asyncio.create_task(silence_watchdog())
                    done, pending = await asyncio.wait(
                        [c2g, g2c, wdg],
                        timeout=remaining_sec,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p in pending:
                        p.cancel()
                    if wdg in done and c2g not in done and g2c not in done:
                        session_state["handle"] = ""
                        if silent_retries < max_silent_retries:
                            silent_retries += 1
                            should_silent_retry = True
                            continue
                        await _enter_fallback()
                        return
                    if not done:
                        try:
                            await websocket.send_json({"type": "timeout", "message": "انتهى وقت الجلسة — جاري تجهيز الملخص"})
                        except Exception:
                            pass
                        break
                    if g2c in done and c2g not in done:
                        exc = g2c.exception() if not g2c.cancelled() else None
                        close_code = getattr(gem_ws, "close_code", None)
                        close_reason = str(getattr(gem_ws, "close_reason", "") or "").strip()
                        recoverable = close_code in (1007, 1008, 1011) or session_state.get("go_away")
                        if close_code is None and not exc and session_state.get("handle"):
                            recoverable = True
                        log_fn = logger.info if (recoverable and silent_retries < max_silent_retries) else logger.error
                        log_fn(
                            "STUDY_LIVE_DROP uid=%s model=%s code=%s reason=%r exc=%r retry=%d/%d",
                            uid, _LAST_GOOD_MODEL, close_code, close_reason, exc, silent_retries, max_silent_retries,
                        )
                        if recoverable:
                            alive_sec = time.monotonic() - conn_started_at
                            if close_code in (1007, 1008) or alive_sec < 25.0:
                                session_state["handle"] = session_state["handle_model"] = ""
                                if diag["last_sent"] == "video" and session_state.get("enable_video"):
                                    session_state["enable_video"] = False
                                elif session_state.get("enable_compression"):
                                    session_state["enable_compression"] = False
                                elif diag["tool_calls"] > 0 and session_state.get("enable_tools"):
                                    session_state["enable_tools"] = False
                            else:
                                silent_retries = 0
                            session_state["tool_busy"] = False
                            if _LAST_GOOD_MODEL:
                                _MODEL_COOLDOWN[_LAST_GOOD_MODEL] = time.time() + 20.0
                            _LAST_GOOD_MODEL = None
                            if silent_retries < max_silent_retries:
                                silent_retries += 1
                                should_silent_retry = True
                                await asyncio.sleep(min(1.2, 0.35 * silent_retries))
                        if not should_silent_retry:
                            if recoverable:
                                await _enter_fallback()
                                return
                            detail = f" ({close_code}: {close_reason[:90]})" if (close_code or close_reason) else ""
                            try:
                                await websocket.send_json({"type": "error", "message": f"انقطع الاتصال الصوتي مؤقتاً{detail}"})
                            except Exception:
                                pass
                            break
                    elif c2g in done and g2c not in done:
                        exc = c2g.exception() if not c2g.cancelled() else None
                        if isinstance(exc, WebSocketDisconnect):
                            logger.info("Study live client disconnected (uid=%s)", uid)
                            break
                        logger.error("STUDY_LIVE_C2G_EXIT uid=%s model=%s exc=%r", uid, _LAST_GOOD_MODEL, exc)
                        if exc:
                            try:
                                await websocket.send_json({"type": "error", "message": f"خطأ في إرسال البيانات ({type(exc).__name__}: {str(exc)[:80]})"})
                            except Exception:
                                pass
                        break
                    else:
                        break
                    if not should_silent_retry:
                        break
        except WebSocketDisconnect:
            logger.info("Study live client disconnected (uid=%s)", uid)
        except Exception as exc:
            logger.warning("Study live WS error (uid=%s): %s", uid, exc)
            try:
                await websocket.send_json({"type": "error", "message": _extract_ws_error_msg(exc)})
            except Exception:
                pass
        finally:
            try:
                await websocket.close()
            except Exception:
                pass

    return router
