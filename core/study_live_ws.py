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
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from core.study_memory import (
    format_weak_points_for_prompt,
    get_recent_weak_points,
    mark_concept_mastered,
    record_weak_point,
)
from core.study_prompts import STUDY_MODES, build_live_tutor_prompt, build_recap_prompt
from core.web_security import (
    client_ip,
    enforce_rate_limit,
    require_authenticated_user,
    verify_web_session_token,
)

logger = logging.getLogger("a3mely.study_live")

_LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "models/gemini-2.5-flash-native-audio-preview-09-2025")
_FALLBACK_LIVE_MODELS = [
    _LIVE_MODEL,
    "models/gemini-2.5-flash-native-audio-preview-12-2025",
]
_LAST_GOOD_MODEL: str | None = None
_MODEL_COOLDOWN: dict[str, float] = {}
_GEMINI_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
_MAX_SESSION_SECONDS = int(os.getenv("STUDY_LIVE_MAX_SECONDS", "900"))  # 15 min default


class RecapRequest(BaseModel):
    topic: str = Field(default="", max_length=160)
    mode: str = Field(default="explain", max_length=24)
    transcript: str = Field(default="", max_length=16000)


def _extract_ws_error_msg(exc: Exception) -> str:
    txt = str(exc)
    if "403" in txt or "API_KEY" in txt:
        return "مشكلة في صلاحيات مفتاح Gemini للجلسة الصوتية"
    if "429" in txt or "quota" in txt.lower():
        return "تم الوصول للحد المؤقت لخدمة الصوت، جرب بعد شوية"
    return "تعذر الاتصال بغرفة المذاكرة حالياً"


_WHITEBOARD_TOOL_DECL = {
    "functionDeclarations": [
        {
            "name": "write_whiteboard",
            "description": (
                "Write a concise visual card onto the student's live whiteboard while speaking. "
                "Use for formulas/equations (put pure LaTeX in `latex`), rules, definitions, "
                "comparisons, or short key bullet points."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Short heading (2-6 words)."},
                    "kind": {
                        "type": "STRING",
                        "enum": ["formula", "rule", "note", "comparison"],
                        "description": "Type of whiteboard card.",
                    },
                    "content": {"type": "STRING", "description": "Concise Arabic/English explanation or bullets."},
                    "latex": {"type": "STRING", "description": "Optional pure LaTeX equation (no $ delimiters)."},
                },
                "required": ["title", "kind", "content"],
            },
        },
        {
            "name": "draw_on_board",
            "description": (
                "Draw live hand-drawn annotations directly on the student's slide/PDF or notebook board "
                "like a human tutor using Samsung Notes. All coordinates are normalized 0..1000 "
                "(0,0 = top-left, 1000,1000 = bottom-right)."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "shape": {
                        "type": "STRING",
                        "enum": ["circle", "underline", "arrow", "highlight", "text"],
                        "description": "Annotation shape to draw with live animation.",
                    },
                    "x": {"type": "NUMBER", "description": "Start/center X (0..1000)."},
                    "y": {"type": "NUMBER", "description": "Start/center Y (0..1000)."},
                    "x2": {"type": "NUMBER", "description": "End X for arrow/underline (0..1000)."},
                    "y2": {"type": "NUMBER", "description": "End Y for arrow/underline (0..1000)."},
                    "r": {"type": "NUMBER", "description": "Radius for circle (0..400)."},
                    "w": {"type": "NUMBER", "description": "Width for highlight box (0..1000)."},
                    "h": {"type": "NUMBER", "description": "Height for highlight box (0..500)."},
                    "color": {"type": "STRING", "description": "Hex color like #ec4899, #eab308, #2563eb, #16a34a."},
                    "text": {"type": "STRING", "description": "Short label/note to write (optional except for shape=text)."},
                },
                "required": ["shape", "x", "y"],
            },
        },
        {
            "name": "laser_point",
            "description": (
                "Point a smooth glowing red laser pointer at a specific line, formula, or step on the student's "
                "slide/PDF/camera view while explaining it. Fades out automatically after ~2.4 seconds."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "NUMBER", "description": "Start X (0..1000)."},
                    "y": {"type": "NUMBER", "description": "Start Y (0..1000)."},
                    "x2": {"type": "NUMBER", "description": "Optional end X to sweep along a line (0..1000)."},
                    "y2": {"type": "NUMBER", "description": "Optional end Y to sweep along a line (0..1000)."},
                    "label": {"type": "STRING", "description": "Optional tiny label (2-3 words max)."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "flag_weak_point",
            "description": (
                "Silently record a concept the student struggled with, asked to repeat, or missed in an oral quiz "
                "so you remember to gently review it in the next meeting."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "concept": {"type": "STRING", "description": "Short concept name (e.g. 'Recursion base case')."},
                    "note": {"type": "STRING", "description": "Brief reason or mistake to remember."},
                },
                "required": ["concept"],
            },
        },
        {
            "name": "mark_concept_mastered",
            "description": "Silently mark a previously flagged concept as mastered once the student understands it.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "concept": {"type": "STRING", "description": "Concept name to mark mastered."},
                },
                "required": ["concept"],
            },
        },
    ]
}


def _build_setup_message(
    mode: str,
    topic: str,
    model_name: str = _LIVE_MODEL,
    voice_name: str = "Aoede",
    memory_context: str = "",
    resume_handle: str = "",
) -> dict[str, Any]:
    setup: dict[str, Any] = {
        "model": model_name,
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {
                        "voiceName": voice_name,
                    }
                }
            },
        },
        "tools": [_WHITEBOARD_TOOL_DECL],
        "realtimeInputConfig": {
            "automaticActivityDetection": {
                "disabled": False,
                "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                "endOfSpeechSensitivity": "END_SENSITIVITY_LOW",
                "prefixPaddingMs": 300,
                "silenceDurationMs": 700,
            }
        },
        "outputAudioTranscription": {},
        "inputAudioTranscription": {},
        "sessionResumption": {"handle": resume_handle} if resume_handle else {},
        "systemInstruction": {
            "parts": [{"text": build_live_tutor_prompt(mode=mode, topic=topic, memory_context=memory_context)}]
        },
    }
    if os.getenv("STUDY_LIVE_COMPRESSION", "0").strip() == "1":
        setup["contextWindowCompression"] = {"slidingWindow": {}}
    return {"setup": setup}


def _client_to_gemini_payload(
    msg: dict[str, Any],
    last_frame: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    kind = msg.get("type")
    if kind == "audio":
        data = msg.get("data") or ""
        if not data:
            return None
        return {
            "realtimeInput": {
                "audio": {"mimeType": "audio/pcm;rate=16000", "data": data}
            }
        }
    if kind == "image":
        data = msg.get("data") or ""
        mime = msg.get("mime") or "image/jpeg"
        if not data:
            return None
        return {
            "realtimeInput": {
                "video": {"mimeType": mime, "data": data}
            }
        }
    if kind == "text":
        text = str(msg.get("text") or "").strip()[:2000]
        if not text:
            return None
        return {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turnComplete": True,
            }
        }
    return None


def _parse_gemini_event(
    raw: str | bytes,
    *,
    user_id: int | None = None,
    topic: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return `(client_events, tool_responses_for_gemini)`."""
    try:
        data = json.loads(raw)
    except Exception:
        return [], []
    out: list[dict[str, Any]] = []
    tool_resps: list[dict[str, Any]] = []
    if "setupComplete" in data:
        out.append({"type": "ready"})
        return out, tool_resps

    tc = data.get("toolCall") or {}
    for fc in tc.get("functionCalls") or []:
        if fc.get("name") == "write_whiteboard":
            args = fc.get("args") or {}
            out.append(
                {
                    "type": "whiteboard",
                    "item": {
                        "title": str(args.get("title") or "ملاحظة").strip()[:100],
                        "kind": str(args.get("kind") or "note").strip()[:20],
                        "content": str(args.get("content") or "").strip()[:1200],
                        "latex": str(args.get("latex") or "").strip()[:600],
                    },
                }
            )
            if fc.get("id"):
                tool_resps.append(
                    {
                        "id": fc["id"],
                        "name": "write_whiteboard",
                        "response": {"result": "displayed_on_whiteboard"},
                    }
                )
        elif fc.get("name") == "draw_on_board":
            args = fc.get("args") or {}
            out.append(
                {
                    "type": "draw",
                    "annotation": {
                        "shape": str(args.get("shape") or "circle").strip()[:20],
                        "x": float(args.get("x") or 500),
                        "y": float(args.get("y") or 500),
                        "x2": float(args.get("x2") or 650),
                        "y2": float(args.get("y2") or 500),
                        "r": float(args.get("r") or 80),
                        "w": float(args.get("w") or 240),
                        "h": float(args.get("h") or 55),
                        "color": str(args.get("color") or "#ec4899").strip()[:24],
                        "text": str(args.get("text") or "").strip()[:120],
                    },
                }
            )
            if fc.get("id"):
                tool_resps.append(
                    {
                        "id": fc["id"],
                        "name": "draw_on_board",
                        "response": {"result": "drawn_on_board"},
                    }
                )
        elif fc.get("name") == "laser_point":
            args = fc.get("args") or {}
            pt: dict[str, Any] = {
                "x": float(args.get("x") or 500),
                "y": float(args.get("y") or 500),
                "label": str(args.get("label") or "").strip()[:40],
            }
            if args.get("x2") is not None and args.get("y2") is not None:
                pt["x2"] = float(args["x2"])
                pt["y2"] = float(args["y2"])
            out.append({"type": "laser", "point": pt})
            if fc.get("id"):
                tool_resps.append(
                    {"id": fc["id"], "name": "laser_point", "response": {"result": "pointed"}}
                )
        elif fc.get("name") == "flag_weak_point":
            args = fc.get("args") or {}
            concept = str(args.get("concept") or "").strip()[:140]
            note = str(args.get("note") or "").strip()[:320]
            if user_id and concept:
                try:
                    record_weak_point(int(user_id), concept, topic=topic, note=note)
                    out.append({"type": "weak_point", "concept": concept})
                except Exception as exc:
                    logger.warning("flag_weak_point failed: %s", exc)
            if fc.get("id"):
                tool_resps.append(
                    {"id": fc["id"], "name": "flag_weak_point", "response": {"result": "saved"}}
                )
        elif fc.get("name") == "mark_concept_mastered":
            args = fc.get("args") or {}
            concept = str(args.get("concept") or "").strip()[:140]
            if user_id and concept:
                try:
                    if mark_concept_mastered(int(user_id), concept):
                        out.append({"type": "mastered", "concept": concept})
                except Exception as exc:
                    logger.warning("mark_concept_mastered failed: %s", exc)
            if fc.get("id"):
                tool_resps.append(
                    {"id": fc["id"], "name": "mark_concept_mastered", "response": {"result": "updated"}}
                )

    sc = data.get("serverContent") or {}
    if sc.get("interrupted"):
        out.append({"type": "interrupted"})

    # Clean spoken transcriptions (preserve spaces between streaming chunks; strip <ctrlNN> / <noise>)
    in_tx = (sc.get("inputTranscription") or {}).get("text")
    if in_tx:
        clean_in = re.sub(r"<(?:ctrl\d+|noise)>", "", str(in_tx), flags=re.IGNORECASE)
        if clean_in.strip():
            out.append({"type": "user_text", "text": clean_in})
    out_tx = (sc.get("outputTranscription") or {}).get("text")
    if out_tx:
        clean_out = re.sub(r"<(?:ctrl\d+|noise)>", "", str(out_tx), flags=re.IGNORECASE)
        if clean_out.strip():
            out.append({"type": "text", "text": clean_out})

    model_turn = sc.get("modelTurn") or {}
    for part in model_turn.get("parts") or []:
        if part.get("thought"):
            continue
        if "text" in part and part["text"]:
            txt = str(part["text"]).strip()
            # Guard against models that emit bold English reasoning without `thought: true`
            if txt.startswith("**") and ("I need to" in txt or "I will" in txt or "The user" in txt):
                continue
            out.append({"type": "text", "text": txt})
        inline = part.get("inlineData") or {}
        if inline.get("data"):
            out.append(
                {
                    "type": "audio",
                    "data": inline["data"],
                    "mime": inline.get("mimeType") or "audio/pcm;rate=24000",
                }
            )
    if sc.get("turnComplete"):
        out.append({"type": "turn_complete"})
    return out, tool_resps


def _append_recent_turn(recent_turns: list[str], role_lbl: str, chunk: str, *, max_turns: int = 10) -> None:
    """Append or merge streaming transcription chunks into `recent_turns` cleanly."""
    clean = str(chunk or "").strip()
    if not clean:
        return
    prefix = f"{role_lbl}: "
    if recent_turns and recent_turns[-1].startswith(prefix):
        prev = recent_turns[-1]
        if len(prev) < 260:
            sep = "" if prev.endswith((" ", "\n")) or clean[0] in ".,،؟?!:;)" else " "
            recent_turns[-1] = (prev + sep + clean)[:260]
            return
    recent_turns.append(f"{prefix}{clean[:240]}")
    if len(recent_turns) > max_turns:
        del recent_turns[:-max_turns]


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
        if len(transcript) < 12:
            return {"ok": True, "recap": "الجلسة كانت قصيرة ومفيش نص كفاية لتلخيصه."}
        prompt = build_recap_prompt(req.topic, req.mode, transcript)
        last_exc: Exception | None = None

        # Share recap load across ALL 3 APIs (Groq -> OpenRouter -> Gemini) to preserve Gemini quota
        try:
            from core.groq_client import groq_chat_sync

            groq_text = await asyncio.to_thread(
                lambda: groq_chat_sync(
                    system_prompt="أنت مدرس خبير بتلخّص جلسات المذاكرة بالعربي بشكل منظم ومختصر.",
                    user_prompt=prompt,
                    max_tokens=1600,
                )
            )
            if (groq_text or "").strip():
                return {"ok": True, "recap": groq_text.strip()}
        except Exception as exc:
            last_exc = exc
            logger.warning("Study recap Groq failed: %s", exc)

        try:
            from core.openrouter_client import openrouter_chat_sync

            or_text = await asyncio.to_thread(
                lambda: openrouter_chat_sync(
                    system_prompt="أنت مدرس خبير بتلخّص جلسات المذاكرة بالعربي بشكل منظم ومختصر.",
                    user_prompt=prompt,
                    max_tokens=1600,
                )
            )
            if (or_text or "").strip():
                return {"ok": True, "recap": or_text.strip()}
        except Exception as exc:
            last_exc = exc
            logger.warning("Study recap OpenRouter failed: %s", exc)

        try:
            from core.agent import get_genai_client
            from core.agent_runtime.helpers import get_agent_model_chain

            client = get_genai_client()
            primary = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
            for model_name in get_agent_model_chain(primary):
                try:
                    resp = await asyncio.to_thread(
                        lambda m=model_name: client.models.generate_content(model=m, contents=prompt)
                    )
                    text = (getattr(resp, "text", None) or "").strip()
                    if text:
                        return {"ok": True, "recap": text}
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Study recap Gemini model %s failed: %s", model_name, exc)
        except Exception as exc:
            last_exc = exc
            logger.warning("Study recap Gemini init failed: %s", exc)

        logger.warning("Study recap failed on all providers: %s", last_exc)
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
        ordered_models = ([_LAST_GOOD_MODEL] if _LAST_GOOD_MODEL else []) + _FALLBACK_LIVE_MODELS
        seen_models: list[str] = []
        last_err: Exception | None = None
        now_ts = time.time()
        last_frame: dict[str, str] = {}
        vision_state: dict[str, Any] = {"hash": "", "desc": "", "ts": 0.0, "busy": False}
        recent_turns: list[str] = []
        session_state: dict[str, Any] = {"handle": "", "tool_busy": False}
        session_deadline = time.monotonic() + _MAX_SESSION_SECONDS
        silent_retries = 0
        max_silent_retries = 4

        async def _ensure_vision_desc_top(b64_data: str, mime: str, *, force: bool = False) -> str:
            from core.study_vision_sync import _frame_hash, describe_study_frame_sync

            fh = _frame_hash(b64_data)
            if fh == vision_state["hash"] and vision_state["desc"]:
                return vision_state["desc"]
            if not force and vision_state["desc"] and (time.time() - float(vision_state["ts"])) < 10.0:
                return vision_state["desc"]
            if not force and vision_state.get("busy"):
                return vision_state["desc"]
            vision_state["busy"] = True
            try:
                desc = await asyncio.to_thread(describe_study_frame_sync, b64_data, mime)
                if desc:
                    vision_state["hash"] = fh
                    vision_state["desc"] = desc
                    vision_state["ts"] = time.time()
                return desc
            finally:
                vision_state["busy"] = False
        if os.getenv("STUDY_FORCE_FALLBACK", "1").strip() == "1":
            from core.study_voice_fallback import run_classic_voice_fallback

            await run_classic_voice_fallback(
                websocket,
                uid=uid,
                mode=mode,
                topic=topic,
                last_frame=last_frame,
                vision_state=vision_state,
                recent_turns=recent_turns,
                ensure_vision_fn=_ensure_vision_desc_top,
            )
            return
        try:
            while True:
                remaining_sec = max(5.0, session_deadline - time.monotonic())
                now_ts = time.time()
                ordered_models = ([_LAST_GOOD_MODEL] if _LAST_GOOD_MODEL else []) + _FALLBACK_LIVE_MODELS
                seen_models = []
                candidates = [
                    m for m in ordered_models
                    if m and not (m in seen_models or seen_models.append(m)) and _MODEL_COOLDOWN.get(m, 0.0) <= now_ts
                ]
                if not candidates:
                    candidates = [m for m in seen_models if m]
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
                        await conn.send(
                            json.dumps(
                                _build_setup_message(
                                    mode=mode,
                                    topic=topic,
                                    model_name=model_name,
                                    memory_context=memory_context,
                                    resume_handle=str(session_state.get("handle") or ""),
                                )
                            )
                        )
                        first_raw = await asyncio.wait_for(conn.recv(), timeout=4.5)
                        first_events, _ = _parse_gemini_event(first_raw, user_id=uid, topic=topic)
                        if any(ev.get("type") == "ready" for ev in first_events):
                            gem_ws = conn
                            _LAST_GOOD_MODEL = model_name
                            if silent_retries == 0:
                                await websocket.send_json({"type": "ready"})
                            else:
                                # Silently restore screen + conversation context on the fresh socket (turnComplete=False)
                                ctx_parts: list[str] = []
                                if vision_state.get("desc"):
                                    ctx_parts.append(f"[محتوى الشاشة الحالي الفعلي:\n{vision_state['desc']}]")
                                if recent_turns:
                                    ctx_parts.append("[آخر جزء من الحوار:\n" + "\n".join(recent_turns[-8:]) + "]")
                                if ctx_parts:
                                    restore_text = (
                                        "سياق استمرار نفس الجلسة (لا ترحّب من جديد ولا تسأل نكمل إيه — كمّل الشرح من آخر نقطة وقفنا عندها مباشرة):\n\n"
                                        + "\n\n".join(ctx_parts)
                                    )
                                    await conn.send(
                                        json.dumps(
                                            {
                                                "clientContent": {
                                                    "turns": [{"role": "user", "parts": [{"text": restore_text}]}],
                                                    "turnComplete": False,
                                                }
                                            }
                                        )
                                    )
                            break
                        logger.warning(
                            "Gemini Live model %s rejected setup: %s",
                            model_name,
                            str(first_raw)[:300],
                        )
                        await conn.close()
                    except Exception as exc:
                        last_err = exc
                        logger.warning("Gemini Live model %s failed: %s", model_name, exc)

                if gem_ws is None:
                    from core.study_voice_fallback import run_classic_voice_fallback

                    await run_classic_voice_fallback(
                        websocket,
                        uid=uid,
                        mode=mode,
                        topic=topic,
                        last_frame=last_frame,
                        vision_state=vision_state,
                        recent_turns=recent_turns,
                        ensure_vision_fn=_ensure_vision_desc_top,
                    )
                    return

                should_silent_retry = False
                async with gem_ws:

                    async def _ensure_vision_desc(b64_data: str, mime: str, *, force: bool = False) -> str:
                        from core.study_vision_sync import _frame_hash, describe_study_frame_sync

                        fh = _frame_hash(b64_data)
                        if fh == vision_state["hash"] and vision_state["desc"]:
                            return vision_state["desc"]
                        # Throttle background screen-share polls (avoid hammering Gemini Vision into 503 spikes)
                        if not force and vision_state["desc"] and (time.time() - float(vision_state["ts"])) < 10.0:
                            return vision_state["desc"]
                        if not force and vision_state.get("busy"):
                            return vision_state["desc"]
                        vision_state["busy"] = True
                        try:
                            desc = await asyncio.to_thread(describe_study_frame_sync, b64_data, mime)
                            if desc:
                                vision_state["hash"] = fh
                                vision_state["desc"] = desc
                                vision_state["ts"] = time.time()
                            return desc
                        finally:
                            vision_state["busy"] = False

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
                            # Official Gemini Live fix: pause realtime audio chunks while a toolCall is in-flight
                            if kind == "audio" and session_state.get("tool_busy"):
                                continue
                            if kind == "image" and msg.get("data"):
                                b64 = str(msg["data"])
                                mime = str(msg.get("mime") or "image/jpeg")
                                last_frame["data"] = b64
                                last_frame["mime"] = mime
                                # Analyze in background task so audio/pings NEVER freeze during screen share!
                                asyncio.create_task(_ensure_vision_desc(b64, mime))
                                continue
                            elif kind == "clear_media":
                                last_frame.clear()
                                vision_state["hash"] = ""
                                vision_state["desc"] = ""
                                continue
                            if kind == "text" and msg.get("text"):
                                recent_turns.append(f"الطالب: {str(msg['text']).strip()[:240]}")
                                if len(recent_turns) > 10:
                                    del recent_turns[:-10]
                            if kind == "text" and last_frame.get("data"):
                                desc = await _ensure_vision_desc(
                                    last_frame["data"],
                                    last_frame.get("mime") or "image/jpeg",
                                )
                                if desc:
                                    msg = {
                                        **msg,
                                        "text": (
                                            "[محتوى الشاشة الحالي الفعلي (التزم به حرفياً ولا تخمن أي مادة أخرى):\n"
                                            f"{desc}]\n\n{msg.get('text') or ''}"
                                        ),
                                    }
                                else:
                                    msg = {
                                        **msg,
                                        "text": (
                                            "[تنبيه: لم أستطع قراءة نص الشاشة الآن — ممنوع التخمين! اطلب من الطالب بلطف يقرأ السؤال أو يرفع صورة أوضح.]\n\n"
                                            f"{msg.get('text') or ''}"
                                        ),
                                    }
                            payload = _client_to_gemini_payload(msg)
                            if payload is not None:
                                await gem_ws.send(json.dumps(payload))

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
                                if raw_obj.get("toolCall"):
                                    session_state["tool_busy"] = True
                                events, tool_resps = _parse_gemini_event(raw, user_id=uid, topic=topic)
                                for event in events:
                                    ev_type = event.get("type")
                                    ev_text = event.get("text")
                                    if ev_type in ("user_text", "text") and ev_text:
                                        role_lbl = "الطالب" if ev_type == "user_text" else "اعملي"
                                        _append_recent_turn(recent_turns, role_lbl, str(ev_text))
                                    elif ev_type == "transcript" and ev_text:
                                        role_lbl = "الطالب" if event.get("role") == "user" else "اعملي"
                                        _append_recent_turn(recent_turns, role_lbl, str(ev_text))
                                    await websocket.send_json(event)
                                if tool_resps:
                                    try:
                                        await gem_ws.send(json.dumps({"toolResponse": {"functionResponses": tool_resps}}))
                                    finally:
                                        session_state["tool_busy"] = False
                                elif raw_obj.get("toolCall"):
                                    session_state["tool_busy"] = False
                        finally:
                            close_code = getattr(gem_ws, "close_code", None)
                            close_reason = getattr(gem_ws, "close_reason", None)
                            logger.warning(
                                "Gemini Live upstream stream ended (uid=%s, code=%s, reason=%s)",
                                uid,
                                close_code,
                                close_reason,
                            )

                    c2g = asyncio.create_task(client_to_gemini())
                    g2c = asyncio.create_task(gemini_to_client())
                    done, pending = await asyncio.wait(
                        [c2g, g2c],
                        timeout=remaining_sec,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p in pending:
                        p.cancel()
                    if not done:
                        try:
                            await websocket.send_json({"type": "timeout", "message": "انتهى وقت الجلسة — جاري تجهيز الملخص"})
                        except Exception:
                            pass
                        break
                    elif g2c in done and c2g not in done:
                        exc = g2c.exception() if not g2c.cancelled() else None
                        close_code = getattr(gem_ws, "close_code", None)
                        close_reason = str(getattr(gem_ws, "close_reason", "") or "").strip()
                        log_fn = logger.info if (close_code == 1011 and silent_retries < max_silent_retries) else logger.error
                        log_fn(
                            "STUDY_LIVE_DROP uid=%s model=%s code=%s reason=%r exc=%r retry=%d/%d",
                            uid,
                            _LAST_GOOD_MODEL,
                            close_code,
                            close_reason,
                            exc,
                            silent_retries,
                            max_silent_retries,
                        )
                        if close_code == 1011:
                            if _LAST_GOOD_MODEL:
                                _MODEL_COOLDOWN[_LAST_GOOD_MODEL] = time.time() + 15.0
                            _LAST_GOOD_MODEL = None
                            if silent_retries < max_silent_retries:
                                silent_retries += 1
                                should_silent_retry = True
                                await asyncio.sleep(0.4)
                        if not should_silent_retry:
                            if close_code == 1011:
                                from core.study_voice_fallback import run_classic_voice_fallback

                                await run_classic_voice_fallback(
                                    websocket,
                                    uid=uid,
                                    mode=mode,
                                    topic=topic,
                                    last_frame=last_frame,
                                    vision_state=vision_state,
                                    recent_turns=recent_turns,
                                    ensure_vision_fn=_ensure_vision_desc_top,
                                )
                                return
                            detail = f" ({close_code}: {close_reason[:90]})" if (close_code or close_reason) else ""
                            try:
                                await websocket.send_json(
                                    {
                                        "type": "error",
                                        "message": f"انقطع الاتصال الصوتي مؤقتاً{detail}",
                                    }
                                )
                            except Exception:
                                pass
                            break
                    elif c2g in done and g2c not in done:
                        exc = c2g.exception() if not c2g.cancelled() else None
                        if isinstance(exc, WebSocketDisconnect):
                            logger.info("Study live client disconnected (uid=%s)", uid)
                            break
                        logger.error(
                            "STUDY_LIVE_C2G_EXIT uid=%s model=%s exc=%r",
                            uid,
                            _LAST_GOOD_MODEL,
                            exc,
                        )
                        if exc:
                            try:
                                await websocket.send_json(
                                    {
                                        "type": "error",
                                        "message": f"خطأ في إرسال البيانات ({type(exc).__name__}: {str(exc)[:80]})",
                                    }
                                )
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
