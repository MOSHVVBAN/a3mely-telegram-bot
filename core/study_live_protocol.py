"""Protocol helpers & multi-provider recap generator for the A3MELY Live Study Room.

Extracted from `core/study_live_ws.py` to keep every module strictly `< 500` lines.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from core.study_prompts import build_live_tutor_prompt, build_recap_prompt
from core.study_tools import STUDY_LIVE_TOOL_DECL, execute_study_tool_call

logger = logging.getLogger("a3mely.study_live")

_LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "models/gemini-2.5-flash-native-audio-preview-12-2025")
_FALLBACK_LIVE_MODELS = [
    _LIVE_MODEL,
    "models/gemini-3.1-flash-live-preview",
    "models/gemini-2.5-flash-native-audio-preview-09-2025",
]
_GEMINI_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
_MAX_SESSION_SECONDS = int(os.getenv("STUDY_LIVE_MAX_SECONDS", "900"))  # 15 min default


def _extract_ws_error_msg(exc: Exception) -> str:
    txt = str(exc)
    if "403" in txt or "API_KEY" in txt:
        return "مشكلة في صلاحيات مفتاح Gemini للجلسة الصوتية"
    if "429" in txt or "quota" in txt.lower():
        return "تم الوصول للحد المؤقت لخدمة الصوت، جرب بعد شوية"
    return "تعذر الاتصال بغرفة المذاكرة حالياً"


def _build_setup_message(
    mode: str,
    topic: str,
    model_name: str = _LIVE_MODEL,
    voice_name: str | None = None,
    memory_context: str = "",
    resume_handle: str = "",
    enable_compression: bool = True,
    enable_tools: bool = True,
) -> dict[str, Any]:
    resolved_voice = (voice_name or os.getenv("STUDY_LIVE_VOICE", "Aoede")).strip() or "Aoede"
    setup: dict[str, Any] = {
        "model": model_name,
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {
                        "voiceName": resolved_voice,
                    }
                }
            },
        },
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
    if enable_tools:
        setup["tools"] = [STUDY_LIVE_TOOL_DECL]
    if enable_compression and os.getenv("STUDY_LIVE_COMPRESSION", "1").strip() == "1":
        setup["contextWindowCompression"] = {
            "triggerTokens": "100000",
            "slidingWindow": {"targetTokens": "30000"},
        }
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
        text = str(msg.get("text") or "").strip()[:2400]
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
        ev, resp = execute_study_tool_call(
            str(fc.get("name") or ""),
            fc.get("args") or {},
            call_id=str(fc.get("id") or ""),
            user_id=user_id,
            topic=topic,
        )
        if ev:
            out.append(ev)
        if resp and fc.get("id"):
            tool_resps.append(resp)

    sc = data.get("serverContent") or {}
    if sc.get("interrupted"):
        out.append({"type": "interrupted"})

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


def build_reconnect_restore_payload(
    *,
    vision_desc: str = "",
    recent_turns: list[str] | None = None,
    pending_user_text: str = "",
) -> dict[str, Any] | None:
    """Build a silent context restoration payload for a fresh Gemini Live socket."""
    ctx_parts: list[str] = []
    if vision_desc:
        ctx_parts.append(f"[محتوى الشاشة الحالي الفعلي:\n{vision_desc}]")
    if recent_turns:
        ctx_parts.append("[آخر جزء من الحوار:\n" + "\n".join(recent_turns[-8:]) + "]")
    pending = (pending_user_text or "").strip()
    if not ctx_parts and not pending:
        return None
    if pending:
        restore_text = (
            "سياق استمرار نفس الجلسة (لا ترحّب من جديد — رد مباشرة على آخر رسالة للطالب):\n\n"
            + "\n\n".join(ctx_parts)
            + f"\n\nرسالة الطالب الآن: {pending}"
        )
    else:
        restore_text = (
            "سياق استمرار نفس الجلسة (لا ترحّب من جديد ولا تسأل نكمل إيه — كمّل الشرح من آخر نقطة وقفنا عندها مباشرة):\n\n"
            + "\n\n".join(ctx_parts)
        )
    return {
        "clientContent": {
            "turns": [{"role": "user", "parts": [{"text": restore_text}]}],
            "turnComplete": bool(pending),
        }
    }


def extract_recap_title_and_body(raw_text: str, fallback_topic: str = "") -> tuple[str, str]:
    """Extract optional `TITLE: ...` header from recap output and return `(clean_title, clean_body)`."""
    text = (raw_text or "").strip()
    title = ""
    lines = text.splitlines()
    if lines:
        m = re.match(r"^\s*(?:\*{0,2})?(?:TITLE|العنوان)\s*[:：\-]\s*(.+?)(?:\*{0,2})?\s*$", lines[0], re.IGNORECASE)
        if m:
            title = re.sub(r"[`*_#\"'<>]+", "", m.group(1)).strip()[:54]
            text = "\n".join(lines[1:]).lstrip()

    if not title:
        clean_topic = (fallback_topic or "").strip()
        if clean_topic and clean_topic != "جلسة مذاكرة":
            title = clean_topic[:54]
        else:
            # Fallback: extract concise phrase from first meaningful line of recap
            for ln in text.splitlines():
                cand = re.sub(r"^[#*\-•\d.\s]+", "", ln).strip()
                cand = re.sub(r"[`*_]+", "", cand).strip()
                if len(cand) >= 6 and not cand.startswith(("أهم ", "النقط ", "مراجعة ", "ملخص ")):
                    title = cand[:48].rstrip(".,،:- ")
                    break
    return (title or "ملخص مذاكرة"), text


async def generate_study_recap_text(topic: str, mode: str, transcript: str) -> str | None:
    """Generate a structured Arabic study recap (Self-Hosted LoRA if enabled -> Groq -> OpenRouter -> Gemini)."""
    prompt = build_recap_prompt(topic, mode, transcript)
    sys_msg = "أنت مدرس خبير بتلخّص جلسات المذاكرة بالعربي بشكل منظم ومختصر."

    try:
        from core.self_hosted_models import generate_self_hosted_text_sync, record_self_improvement_trace

        self_text = await asyncio.to_thread(
            lambda: generate_self_hosted_text_sync(prompt, system_prompt=sys_msg, max_tokens=1400)
        )
        if (self_text or "").strip():
            return self_text.strip()
    except Exception as exc:
        logger.warning("Study recap self-hosted failed: %s", exc)
        record_self_improvement_trace = None  # type: ignore[assignment]

    try:
        from core.groq_client import groq_chat_sync

        groq_text = await asyncio.to_thread(
            lambda: groq_chat_sync(system_prompt=sys_msg, user_prompt=prompt, max_tokens=1600)
        )
        if (groq_text or "").strip():
            if record_self_improvement_trace:
                await asyncio.to_thread(record_self_improvement_trace, prompt, groq_text.strip(), source="study_recap_groq")
            return groq_text.strip()
    except Exception as exc:
        logger.warning("Study recap Groq failed: %s", exc)

    try:
        from core.openrouter_client import openrouter_chat_sync

        or_text = await asyncio.to_thread(
            lambda: openrouter_chat_sync(system_prompt=sys_msg, user_prompt=prompt, max_tokens=1600)
        )
        if (or_text or "").strip():
            return or_text.strip()
    except Exception as exc:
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
                    return text
            except Exception as exc:
                logger.warning("Study recap Gemini model %s failed: %s", model_name, exc)
    except Exception as exc:
        logger.warning("Study recap Gemini init failed: %s", exc)
    return None
