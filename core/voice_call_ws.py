"""FastAPI WebSocket router for the A3MELY Normal Voice Call (`/api/web/call/live`).

Ultra-low-latency bidirectional Gemini Multimodal Live bridge with concurrent
parallel multi-command tool execution (`asyncio.gather`) and instant browser actions.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from core.study_live_protocol import _append_recent_turn, _extract_ws_error_msg
from core.voice_call_protocol import (
    _FALLBACK_LIVE_MODELS,
    _GEMINI_WS_URL,
    VOICE_CALL_MAX_SECONDS,
    build_voice_call_restore_payload,
    build_voice_call_setup,
    client_to_voice_call_payload,
    parse_voice_call_event,
)
from core.voice_call_steering import MidTaskVoiceListener
from core.voice_call_tools import execute_voice_call_tools_parallel
from core.voice_call_trace import VoiceTurnTracer
from core.web_security import verify_web_session_token

logger = logging.getLogger("a3mely.voice_call")

_INFO_SPEAKING_TOOLS = frozenset({"see_screen", "quick_web_search", "deep_action"})
_VOICE_REPLY_CUES = (
    "رد بصوت", "رد عليا بصوت", "اتكلم", "كلمني", "قولي", "قلي", "احكي", "اشرح", "اقرا", "اقرأ",
    "إيه", "ايه", "كام", "ليه", "إزاي", "ازاي", "مين", "فين", "امتى", "هل", "?", "؟",
    "speak", "talk", "tell me", "explain", "read", "what", "how", "why", "who",
)
_LAST_GOOD_CALL_MODEL: str | None = None
_CALL_MODEL_COOLDOWN: dict[str, float] = {}


def _user_requested_voice_reply(text: str) -> bool:
    low = (text or "").strip().lower()
    return any(cue in low for cue in _VOICE_REPLY_CUES)


async def _load_call_context(user_id: int, *, is_desktop: bool = False, is_android: bool = False) -> tuple[str, str, bool, bool]:
    """Load compact device status, user dossier, and (pc_avail, phone_avail) concurrently."""
    async def _get_devices() -> tuple[str, bool, bool]:
        try:
            from pc.device_orchestrator import get_devices_availability
            av = await asyncio.wait_for(get_devices_availability(user_id), timeout=1.5)
            lines = []
            pc_ok = is_desktop or bool(av.get("pc_online"))
            ph_ok = is_android or bool(av.get("phone_online"))
            if is_android:
                lines.append(f"- موبايل أندرويد ({av.get('phone_name') or 'Android'}): متصل محلياً وفورياً (<50ms — الجهاز الحالي، نفّذ كل الأوامر هنا افتراضياً)")
            elif av.get("phone_paired"):
                lines.append(f"- موبايل ({av.get('phone_name', 'Phone')}): {'متصل أونلاين' if av.get('phone_online') else 'مربوط (أوفلاين)'}")
            if is_desktop:
                lines.append(f"- كمبيوتر ويندوز ({av.get('pc_name') or 'Windows PC'}): متصل محلياً وفورياً (<20ms — الجهاز الحالي، نفّذ كل الأوامر هنا افتراضياً)")
            elif av.get("pc_paired"):
                lines.append(f"- كمبيوتر ({av.get('pc_name', 'PC')}): {'متصل أونلاين' if av.get('pc_online') else 'مربوط (أوفلاين)'}")
            return ("\n".join(lines) if lines else "المتصفح الحالي فقط."), pc_ok, ph_ok
        except Exception:
            if is_android: return "- موبايل أندرويد: متصل محلياً وفورياً (<50ms).", False, True
            if is_desktop: return "- كمبيوتر ويندوز: متصل محلياً وفورياً (<20ms).", True, False
            return "المتصفح الحالي.", True, True

    async def _get_dossier() -> str:
        try:
            from features.user_dossier import build_compact_user_dossier
            return await asyncio.wait_for(build_compact_user_dossier(user_id), timeout=1.5) or ""
        except Exception: return ""

    (dev_summary, pc_ok, ph_ok), dossier = await asyncio.gather(_get_devices(), _get_dossier())
    return dev_summary, dossier, pc_ok, ph_ok


def _ordered_call_models() -> list[str]:
    now = time.monotonic()
    base = list(dict.fromkeys(([m for m in (_LAST_GOOD_CALL_MODEL,) if m] + list(_FALLBACK_LIVE_MODELS))))
    fresh = [m for m in base if _CALL_MODEL_COOLDOWN.get(m, 0.0) <= now]
    cooling = [m for m in base if m not in fresh]
    return fresh + cooling


def build_voice_call_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/call", tags=["web-voice-call"])

    @router.websocket("/live")
    async def voice_call_live_ws(websocket: WebSocket) -> None:
        uid = verify_web_session_token(websocket.query_params.get("token", ""))
        if uid is None:
            await websocket.close(code=4401, reason="Unauthorized"); return

        from core.api_key_pool import get_gemini_api_key
        api_key = get_gemini_api_key("live", ai_studio_only=True)
        if not api_key:
            await websocket.accept()
            await websocket.send_json({"type": "error", "message": "مفتاح Gemini غير متوفر على السيرفر"})
            await websocket.close(code=1011); return

        user_name = (websocket.query_params.get("name") or "")[:40]
        is_desktop = str(websocket.query_params.get("desktop") or "").strip() in ("1", "true", "yes")
        is_android = str(websocket.query_params.get("android") or "").strip() in ("1", "true", "yes")
        init_mode = "guide" if str(websocket.query_params.get("mode") or "").strip().lower() == "guide" else "drive"
        await websocket.accept()
        try:
            import websockets
        except ImportError:
            await websocket.send_json({"type": "error", "message": "حزمة websockets غير مثبتة على السيرفر"})
            await websocket.close(code=1011); return

        global _LAST_GOOD_CALL_MODEL
        devices_summary, dossier_context, pc_avail, phone_avail = await _load_call_context(uid, is_desktop=is_desktop, is_android=is_android)
        gemini_url = f"{_GEMINI_WS_URL}?key={api_key}"
        recent_turns: list[str] = []
        pending_local_exec: dict[str, asyncio.Future] = {}
        tracer = VoiceTurnTracer(uid)
        session_state: dict[str, Any] = {
            "handle": "", "handle_model": "", "tool_busy": False, "audio_pause_until": 0.0,
            "enable_compression": True, "enable_tools": True, "go_away": False,
            "suppress_audio": False, "last_user_wants_voice": False, "call_mode": init_mode,
        }
        from core.autonomous_device_executor import (
            register_pc_local_runner, register_phone_local_runner, register_progress_emitter,
            unregister_pc_local_runner, unregister_phone_local_runner, unregister_progress_emitter,
        )
        async def _emit_ws_progress(txt: str) -> None:
            await websocket.send_json({"type": "call_progress", "text": txt})
        register_progress_emitter(uid, _emit_ws_progress)
        loc_seq = 0
        if is_desktop:
            async def _ws_local_pc_runner(pc_act: str, params: dict[str, Any], wait_sec: float = 10.0) -> tuple[bool, str, dict[str, Any]]:
                nonlocal loc_seq
                loc_seq += 1; eid = f"auto_{loc_seq}_{int(time.monotonic() * 1000)}"
                fut = asyncio.get_running_loop().create_future(); pending_local_exec[eid] = fut; tracer.mark_local_dispatch(eid)
                await websocket.send_json({"type": "call_action", "action": "pc_local_exec", "pc_action": pc_act, "params": params, "label": pc_act, "exec_id": eid})
                try: return await asyncio.wait_for(fut, timeout=wait_sec)
                except Exception: pending_local_exec.pop(eid, None); return False, "انتهت مهلة التنفيذ المحلي على الكمبيوتر.", {}
            register_pc_local_runner(uid, _ws_local_pc_runner)
        if is_android:
            async def _ws_local_ph_runner(ph_act: str, params: dict[str, Any], wait_sec: float = 4.0) -> tuple[bool, str]:
                nonlocal loc_seq
                loc_seq += 1; eid = f"autoph_{loc_seq}_{int(time.monotonic() * 1000)}"
                fut = asyncio.get_running_loop().create_future(); pending_local_exec[eid] = fut; tracer.mark_local_dispatch(eid)
                await websocket.send_json({"type": "call_action", "action": "android_local_exec", "android_action": ph_act, "params": params, "label": ph_act, "exec_id": eid})
                try:
                    ok_l, msg_l, _ = await asyncio.wait_for(fut, timeout=wait_sec)
                    return ok_l, msg_l
                except Exception: pending_local_exec.pop(eid, None); return False, "انتهت مهلة التنفيذ المحلي على الموبايل."
            register_phone_local_runner(uid, _ws_local_ph_runner)
        session_deadline = time.monotonic() + VOICE_CALL_MAX_SECONDS
        silent_retries = 0
        max_silent_retries = 6

        async def _run_bridge(gemini_ws: Any, model_name: str, is_reconnect: bool) -> bool:
            """Return True if upstream dropped transiently and should silently reconnect."""
            client_closed = False
            transient_drop = False
            got_ready = False
            ready_ev = asyncio.Event()
            send_lock = asyncio.Lock()
            voice_listener = MidTaskVoiceListener()
            trace_tok = tracer.bind_context()

            async def _safe_gemini_send(payload: dict[str, Any]) -> None:
                async with send_lock:
                    await gemini_ws.send(json.dumps(payload))

            use_handle = session_state["handle"] if (session_state["handle"] and session_state.get("handle_model") == model_name) else ""
            setup_payload = build_voice_call_setup(
                model_name=model_name, user_name=user_name, dossier_context=dossier_context, devices_summary=devices_summary,
                resume_handle=use_handle, enable_compression=bool(session_state.get("enable_compression", True)),
                enable_tools=bool(session_state.get("enable_tools", True)),
                is_android=is_android, is_desktop=is_desktop, pc_available=pc_avail, phone_available=phone_avail,
            )
            await _safe_gemini_send(setup_payload)
            if is_reconnect and not use_handle:
                restore = build_voice_call_restore_payload(recent_turns)
                if restore: await _safe_gemini_send(restore)

            async def _client_to_gemini() -> None:
                nonlocal client_closed
                try:
                    while time.monotonic() < session_deadline:
                        raw_msg = await websocket.receive_text()
                        try: msg = json.loads(raw_msg)
                        except Exception: continue
                        kind = msg.get("type")
                        if kind == "stop":
                            client_closed = True; return
                        if kind == "ping":
                            await websocket.send_json({"type": "pong"}); continue
                        if kind == "trace_start":
                            if not session_state["tool_busy"]: tracer.start_turn(str(msg.get("trace_id") or ""), vad_ms=int(msg.get("vad_ms") or 0), source=str(msg.get("source") or "voice"))
                            continue
                        if kind == "set_mode":
                            m = "guide" if str(msg.get("mode") or "").strip().lower() == "guide" else "drive"
                            session_state["call_mode"] = m
                            if m == "guide":
                                session_state["suppress_audio"] = False
                            note = (
                                "[وضع وجّهني مفعّل الآن: ممنوع تضغط أو تكتب مكان المستخدم! اقرأ الشاشة فقط ووجّهه بصوتك خطوة بخطوة فين يدوس]"
                                if m == "guide"
                                else "[وضع نفّذ مفعّل الآن: نفّذ الأوامر مباشرة على الجهاز كالمعتاد]"
                            )
                            await _safe_gemini_send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": note}]}], "turnComplete": False}})
                            await websocket.send_json({"type": "call_feedback", "ok": True, "message": "وضع وجّهني: سأشرح لك بدون لمس الجهاز" if m == "guide" else "وضع نفّذ: التحكم التلقائي مفعّل"})
                            continue
                        if kind == "local_exec_result":
                            eid = str(msg.get("exec_id") or "")
                            tracer.mark_local_result(eid, msg.get("exec_ms"))
                            fut = pending_local_exec.pop(eid, None)
                            if fut is not None and not fut.done():
                                fut.set_result((bool(msg.get("ok")), str(msg.get("message") or ""), msg.get("data") if isinstance(msg.get("data"), dict) else {}))
                            continue
                        if kind == "audio":
                            if not ready_ev.is_set():
                                continue
                            if session_state["tool_busy"] or voice_listener.is_capturing:
                                started_now, completed_pcm = voice_listener.feed_base64(str(msg.get("data") or ""))
                                if started_now and session_state["tool_busy"]:
                                    try: await websocket.send_json({"type": "call_progress", "text": "بيسمعك..."})
                                    except Exception: pass
                                if completed_pcm:
                                    voice_listener.spawn_handle(completed_pcm, uid=uid, recent_turns=recent_turns, websocket=websocket, send_to_gemini_fn=_safe_gemini_send)
                                continue
                        if kind == "text":
                            user_txt = str(msg.get("text") or "").strip()
                            if user_txt:
                                if not ready_ev.is_set():
                                    try: await asyncio.wait_for(ready_ev.wait(), timeout=6.0)
                                    except Exception: pass
                                tracer.start_turn(str(msg.get("trace_id") or ""), vad_ms=0, source="text")
                                _append_recent_turn(recent_turns, "المستخدم", user_txt)
                                from core.autonomous_device_executor import inject_user_steering
                                sr = inject_user_steering(uid, user_txt)
                                if sr == "abort":
                                    await websocket.send_json({"type": "call_feedback", "ok": True, "message": "تم إيقاف المهمة فوراً."}); continue
                                if sr == "steered":
                                    await websocket.send_json({"type": "call_progress", "text": "وصلت ملاحظتك — جاري التعديل..."})
                                    await websocket.send_json({"type": "call_feedback", "ok": True, "message": "وصلت ملاحظتك — هطبّقها دلوقتي."}); continue
                        payload = client_to_voice_call_payload(msg)
                        if payload:
                            await _safe_gemini_send(payload)
                except WebSocketDisconnect:
                    client_closed = True
                except Exception as exc:
                    logger.debug("voice_call client_to_gemini ended: %s", exc)

            async def _gemini_to_client() -> None:
                nonlocal got_ready, transient_drop
                try:
                    async for raw in gemini_ws:
                        events, fn_calls = parse_voice_call_event(raw)
                        for ev in events:
                            ev_type = ev.get("type")
                            if ev_type == "ready":
                                got_ready = True
                                ready_ev.set()
                                if is_reconnect:
                                    continue
                            elif ev_type == "_session_handle":
                                session_state["handle"] = str(ev.get("handle") or "")
                                session_state["handle_model"] = model_name
                                continue
                            elif ev_type == "_go_away":
                                session_state["go_away"] = True
                                continue
                            elif ev_type == "user_transcript":
                                tracer.mark_stt()
                                u_txt = str(ev.get("text") or "")
                                _append_recent_turn(recent_turns, "المستخدم", u_txt)
                                session_state["last_user_wants_voice"] = _user_requested_voice_reply(u_txt)
                                session_state["suppress_audio"] = False
                            elif ev_type == "audio":
                                if session_state.get("suppress_audio"): continue
                                tracer.mark_tts_or_reply()
                            elif ev_type == "ai_transcript":
                                _append_recent_turn(recent_turns, "اعملي", str(ev.get("text") or ""))
                                if session_state.get("suppress_audio"): continue
                                tracer.mark_tts_or_reply()
                            elif ev_type == "interrupted":
                                if session_state.get("tool_busy"): continue
                                session_state["suppress_audio"] = False
                            elif ev_type == "turn_complete":
                                session_state["suppress_audio"] = False
                                summary = tracer.finish_turn()
                                if summary: await websocket.send_json(summary)
                                if session_state.get("go_away"):
                                    session_state["go_away"] = False
                                    await websocket.send_json(ev)
                                    transient_drop = True
                                    return
                            await websocket.send_json(ev)

                        if fn_calls:
                            session_state["tool_busy"] = True
                            try:
                                if session_state.get("call_mode") == "guide":
                                    from core.voice_call_tools import filter_guide_mode_calls
                                    fn_calls, blocked_resps = filter_guide_mode_calls(fn_calls)
                                    if blocked_resps and not fn_calls:
                                        session_state["suppress_audio"] = False
                                        await _safe_gemini_send({"toolResponse": {"functionResponses": blocked_resps}})
                                        continue
                                fn_names = [str(fc.get("name") or "") for fc in fn_calls]
                                tid = tracer.mark_tool_calls(fn_names)
                                await websocket.send_json({"type": "tools_running", "count": len(fn_calls), "names": fn_names, "trace_id": tid})
                                client_actions, tool_resp = await execute_voice_call_tools_parallel(
                                    fn_calls, user_id=uid, recent_turns=recent_turns, is_desktop=is_desktop, is_android=is_android
                                )
                                loop = asyncio.get_running_loop()
                                fn_resps = (
                                    tool_resp.get("toolResponse", {}).get("functionResponses") or []
                                    if tool_resp
                                    else []
                                )

                                exec_seq = 0

                                async def _run_local_pc_once(pc_act: str, params: dict[str, Any], label: str, wait_sec: float = 4.5) -> tuple[bool, str, dict[str, Any]]:
                                    nonlocal exec_seq
                                    exec_seq += 1
                                    eid = f"loc_{exec_seq}_{int(time.monotonic() * 1000)}"
                                    fut = loop.create_future()
                                    pending_local_exec[eid] = fut
                                    await websocket.send_json({"type": "call_action", "action": "pc_local_exec", "pc_action": pc_act, "params": params, "label": label, "exec_id": eid})
                                    try:
                                        return await asyncio.wait_for(fut, timeout=wait_sec)
                                    except Exception:
                                        pending_local_exec.pop(eid, None)
                                        return False, "انتهت مهلة التنفيذ على الكمبيوتر.", {}

                                async def _dispatch_and_await(batch: list[dict[str, Any]]) -> None:
                                    nonlocal exec_seq
                                    awaited: list[tuple[str, str, str, asyncio.Future]] = []
                                    for act in batch:
                                        p_raw = act.get("params") if isinstance(act.get("params"), dict) else {}
                                        if act.get("action") == "pc_local_exec" and act.get("pc_action") == "mouse_action" and str(p_raw.get("mode") or "") in ("click", "double_click", "right_click") and (str(p_raw.get("target") or "").strip() or not p_raw.get("has_explicit_xy")):
                                            p_dict = dict(p_raw)
                                            tgt_label = str(p_dict.get("target") or "").strip()
                                            cid = str(act.get("call_id") or "")
                                            matched_fr = next((fr for fr in fn_resps if (str(fr.get("id") or "") == cid if cid else fr.get("name") == "computer_action")), None)
                                            if tgt_label:
                                                cap_ok, cap_msg, cap_data = await _run_local_pc_once("capture_screen", {}, "تحديد مكان الزرار...", wait_sec=5.0)
                                                img_b64 = str((cap_data or {}).get("image_b64") or "")
                                                if not cap_ok or not img_b64:
                                                    if matched_fr is not None:
                                                        matched_fr["response"]["result"] = f"تعذر قراءة الشاشة لتحديد «{tgt_label}»: {cap_msg}"
                                                    continue
                                                from core.voice_call_vision import locate_ui_target_on_screen
                                                loc = await locate_ui_target_on_screen(img_b64, tgt_label, mime=str(cap_data.get("mime") or "image/jpeg"))
                                                if not loc.get("found"):
                                                    if matched_fr is not None:
                                                        matched_fr["response"]["result"] = f"ملقتش زرار أو عنصر باسم «{tgt_label}» ظاهر على الشاشة حالياً."
                                                    continue
                                                p_dict["x"], p_dict["y"] = int(loc["x"]), int(loc["y"])
                                                act = {**act, "params": p_dict, "label": f"ضغط على {loc.get('label') or tgt_label}"}

                                        if act.get("action") in ("pc_local_exec", "android_local_exec"):
                                            exec_seq += 1
                                            eid = f"loc_{exec_seq}_{int(time.monotonic() * 1000)}"
                                            act["exec_id"] = eid
                                            fut = loop.create_future()
                                            pending_local_exec[eid] = fut
                                            tracer.mark_local_dispatch(eid)
                                            awaited.append((eid, str(act.get("call_id") or ""), str(act.get("tool") or ""), act, fut))
                                        await websocket.send_json(act)
                                    for eid, cid, tool_name, orig_act, fut in awaited:
                                        wait_sec = 6.5 if tool_name in ("see_screen", "phone_screen_action") else 4.0
                                        try:
                                            loc_ok, loc_msg, loc_data = await asyncio.wait_for(fut, timeout=wait_sec)
                                        except Exception:
                                            pending_local_exec.pop(eid, None)
                                            continue
                                        if not loc_ok and orig_act.get("action") == "pc_local_exec":
                                            from core.voice_call_mobile import fallback_local_pc_to_relay

                                            loc_ok, loc_msg = await fallback_local_pc_to_relay(
                                                uid, str(orig_act.get("pc_action") or ""), dict(orig_act.get("params") or {}), loc_ok, loc_msg
                                            )
                                        if loc_ok and isinstance(loc_data, dict) and loc_data.get("image_b64"):
                                            await _safe_gemini_send({"realtimeInput": {"video": {"mimeType": str(loc_data.get("mime") or "image/jpeg"), "data": str(loc_data["image_b64"])}}})
                                        matched_fr = next((fr for fr in fn_resps if cid and str(fr.get("id") or "") == cid), None) or next((fr for fr in fn_resps if fr.get("name") == tool_name), None)
                                        if matched_fr is not None and loc_msg:
                                            matched_fr["response"]["result"] = loc_msg if loc_ok else f"فشل التنفيذ على الكمبيوتر: {loc_msg}"

                                openers = [a for a in client_actions if a.get("action") == "pc_local_exec" and a.get("pc_action") in ("app_launch", "web_open", "file_open")]
                                comp_acts = [a for a in client_actions if a.get("action") == "pc_local_exec" and a.get("pc_action") in ("type_text", "press_keys", "mouse_action")]
                                if openers and comp_acts:
                                    others = [a for a in client_actions if a not in openers and a not in comp_acts]
                                    await _dispatch_and_await(openers + others)
                                    await asyncio.sleep(1.15)
                                    await _dispatch_and_await(comp_acts)
                                else:
                                    await _dispatch_and_await(client_actions)
                                if tool_resp:
                                    tool_names = [str(fc.get("name") or "") for fc in fn_calls]
                                    all_control = bool(tool_names) and all(n not in _INFO_SPEAKING_TOOLS for n in tool_names)
                                    failed_msgs = [str((fr.get("response") or {}).get("result") or "") for fr in fn_resps if any(w in str((fr.get("response") or {}).get("result") or "") for w in ("فشل", "تعذر", "غير موجود", "غير مربوط", "غير معروف", "not allowed"))]
                                    if failed_msgs:
                                        await websocket.send_json({"type": "call_feedback", "ok": False, "message": failed_msgs[0][:160]})
                                    elif all_control:
                                        ok_summary = next((r.split("\n")[0].strip() for fr in fn_resps if (r := str((fr.get("response") or {}).get("result") or "").strip()) and not r.startswith(("APP:", "STEPS_EXECUTED", "ELEMENTS:"))), "")
                                        if ok_summary:
                                            tracer.mark_tts_or_reply()
                                            await websocket.send_json({"type": "call_feedback", "ok": True, "message": ok_summary[:120]})
                                    if all_control and not failed_msgs and not session_state.get("last_user_wants_voice") and session_state.get("call_mode") != "guide":
                                        session_state["suppress_audio"] = True
                                        for fr in fn_resps:
                                            resp_obj = fr.get("response")
                                            if isinstance(resp_obj, dict) and resp_obj.get("result"):
                                                resp_obj["result"] = f"{resp_obj['result']} [SILENT_OK: نُفّذ بنجاح — لا ترد بصوت أبداً]"
                                    else:
                                        session_state["suppress_audio"] = False
                                    await _safe_gemini_send(tool_resp)
                            finally:
                                tracer.mark_tools_done()
                                was_silent = bool(session_state.get("suppress_audio"))
                                session_state["tool_busy"] = False
                                session_state["audio_pause_until"] = 0.0
                                try:
                                    await websocket.send_json({"type": "tools_done", "silent_ok": was_silent})
                                    if was_silent:
                                        summary = tracer.finish_turn()
                                        if summary: await websocket.send_json(summary)
                                        session_state["suppress_audio"] = False
                                except Exception: pass
                except Exception as exc:
                    code = getattr(exc, "code", None) or getattr(getattr(exc, "rcvd", None), "code", None)
                    logger.warning("voice_call gemini_to_client ended (model=%s, code=%s): %s", model_name, code, exc)
                    if code == 1007:
                        session_state["handle"] = ""; session_state["handle_model"] = ""; session_state["enable_compression"] = False
                    elif code == 1008:
                        session_state["handle"] = ""; session_state["handle_model"] = ""
                    if got_ready and not client_closed and code in (1000, 1001, 1006, 1007, 1008, 1011, 1012, 1013, None):
                        transient_drop = True

            t1 = asyncio.create_task(_client_to_gemini()); t2 = asyncio.create_task(_gemini_to_client())
            try:
                _, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending: p.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            finally:
                tracer.reset_context(trace_tok)
                voice_listener.cancel_all()
                if client_closed:
                    from core.autonomous_device_executor import request_abort_autonomous_task
                    request_abort_autonomous_task(uid)
                for t in (t1, t2):
                    if not t.done(): t.cancel()
            return transient_drop and not client_closed

        last_err: Exception | None = None
        is_reconnect = False
        while time.monotonic() < session_deadline:
            connected_this_round = False
            should_retry = False
            for model_name in _ordered_call_models():
                try:
                    async with websockets.connect(gemini_url, max_size=8 * 1024 * 1024, open_timeout=10, ping_interval=15, ping_timeout=20) as gemini_ws:
                        _LAST_GOOD_CALL_MODEL = model_name
                        connected_this_round = True
                        from core.api_usage_tracker import record_api_call

                        record_api_call("voice_live_call", ok=True, detail=model_name)
                        should_retry = await _run_bridge(gemini_ws, model_name, is_reconnect)
                        break
                except Exception as exc:
                    last_err = exc
                    _CALL_MODEL_COOLDOWN[model_name] = time.monotonic() + 20.0
                    logger.warning("voice_call connect failed for %s: %s", model_name, exc)
                    continue

            if should_retry and silent_retries < max_silent_retries:
                silent_retries += 1
                is_reconnect = True
                await asyncio.sleep(0.25)
                continue

            if not connected_this_round and last_err is not None:
                try: await websocket.send_json({"type": "error", "message": _extract_ws_error_msg(last_err)})
                except Exception: pass
            break

        unregister_progress_emitter(uid)
        unregister_pc_local_runner(uid)
        unregister_phone_local_runner(uid)
        try: await websocket.close()
        except Exception: pass

    return router
