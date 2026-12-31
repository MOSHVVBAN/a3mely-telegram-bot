"""Protocol helpers for the A3MELY Normal Voice Call (Gemini Multimodal Live API).

Tuned specifically for ultra-low-latency voice responsiveness and parallel tool calls.
"""
from __future__ import annotations

import json
import os
from typing import Any

from core.study_live_protocol import _FALLBACK_LIVE_MODELS, _GEMINI_WS_URL, _LIVE_MODEL
from core.voice_call_prompts import build_voice_call_prompt
from core.voice_call_tools import VOICE_CALL_TOOL_DECL, get_voice_call_tool_decl

VOICE_CALL_MAX_SECONDS = int(os.getenv("VOICE_CALL_MAX_SECONDS", "900"))


def build_voice_call_setup(
    *,
    model_name: str = _LIVE_MODEL,
    voice_name: str | None = None,
    user_name: str = "",
    dossier_context: str = "",
    devices_summary: str = "",
    resume_handle: str = "",
    enable_compression: bool = True,
    enable_tools: bool = True,
    is_android: bool = False,
    is_desktop: bool = False,
    pc_available: bool = True,
    phone_available: bool = True,
) -> dict[str, Any]:
    """Build Gemini Live setup payload with snappy VAD for instant command response."""
    resolved_voice = (voice_name or os.getenv("VOICE_CALL_VOICE", "Zephyr")).strip() or "Zephyr"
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
            "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
            "automaticActivityDetection": {
                "disabled": False,
                "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                "prefixPaddingMs": 180,
                "silenceDurationMs": 350,
            },
        },
        "outputAudioTranscription": {},
        "inputAudioTranscription": {},
        "sessionResumption": {"handle": resume_handle} if resume_handle else {},
        "systemInstruction": {
            "parts": [
                {
                    "text": build_voice_call_prompt(
                        user_name=user_name,
                        dossier_context=dossier_context,
                        devices_summary=devices_summary,
                        is_android=is_android,
                        is_desktop=is_desktop,
                    )
                }
            ]
        },
    }
    if enable_tools:
        setup["tools"] = [
            get_voice_call_tool_decl(
                is_android=is_android,
                is_desktop=is_desktop,
                pc_available=pc_available,
                phone_available=phone_available,
            )
        ]
    if enable_compression and os.getenv("VOICE_CALL_COMPRESSION", "1").strip() == "1":
        setup["contextWindowCompression"] = {
            "triggerTokens": "80000",
            "slidingWindow": {"targetTokens": "24000"},
        }
    return {"setup": setup}


def client_to_voice_call_payload(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Convert browser JSON message (`audio` or `text`) to Gemini Live wire format."""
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
    if kind == "text":
        text = str(msg.get("text") or "").strip()[:1600]
        if not text:
            return None
        return {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turnComplete": True,
            }
        }
    return None


def parse_voice_call_event(raw: str | bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse one Gemini Live server frame into `(client_events, pending_function_calls)`.

    Separating `pending_function_calls` allows the WebSocket handler to execute ALL
    function calls concurrently via `asyncio.gather`!
    """
    try:
        data = json.loads(raw)
    except Exception:
        return [], []

    events: list[dict[str, Any]] = []
    fn_calls: list[dict[str, Any]] = []

    if "setupComplete" in data:
        events.append({"type": "ready"})

    resumption = data.get("sessionResumptionUpdate")
    if isinstance(resumption, dict):
        new_handle = str(resumption.get("newHandle") or "").strip()
        if new_handle:
            events.append({"type": "_session_handle", "handle": new_handle})

    if "goAway" in data:
        events.append({"type": "_go_away"})

    tool_call = data.get("toolCall")
    if isinstance(tool_call, dict):
        for fc in tool_call.get("functionCalls") or []:
            if isinstance(fc, dict) and fc.get("name"):
                fn_calls.append(fc)

    sc = data.get("serverContent")
    if not isinstance(sc, dict):
        return events, fn_calls

    if sc.get("interrupted"):
        events.append({"type": "interrupted"})

    mt = sc.get("modelTurn")
    if isinstance(mt, dict):
        for part in mt.get("parts") or []:
            if not isinstance(part, dict) or part.get("thought") is True:
                continue
            inline = part.get("inlineData")
            if isinstance(inline, dict) and inline.get("data"):
                mime = str(inline.get("mimeType") or "audio/pcm;rate=24000")
                if mime.startswith("audio/"):
                    events.append({"type": "audio", "data": inline["data"], "mime": mime})

    in_tr = sc.get("inputTranscription")
    if isinstance(in_tr, dict) and in_tr.get("text"):
        events.append({"type": "user_transcript", "text": str(in_tr["text"])})

    out_tr = sc.get("outputTranscription")
    if isinstance(out_tr, dict) and out_tr.get("text"):
        events.append({"type": "ai_transcript", "text": str(out_tr["text"])})

    if sc.get("turnComplete"):
        events.append({"type": "turn_complete"})

    return events, fn_calls


def build_voice_call_restore_payload(recent_turns: list[str]) -> dict[str, Any] | None:
    """Silently restore brief call history after a transparent reconnect."""
    if not recent_turns:
        return None
    snippet = "\n".join(recent_turns[-8:])[:1800]
    return {
        "clientContent": {
            "turns": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                "[سياق استكمال المكالمة — لا تعيد السلام، استكمل فوراً:]\n"
                                f"{snippet}"
                            )
                        }
                    ],
                }
            ],
            "turnComplete": False,
        }
    }


__all__ = [
    "_FALLBACK_LIVE_MODELS",
    "_GEMINI_WS_URL",
    "_LIVE_MODEL",
    "VOICE_CALL_MAX_SECONDS",
    "build_voice_call_restore_payload",
    "build_voice_call_setup",
    "client_to_voice_call_payload",
    "parse_voice_call_event",
]
