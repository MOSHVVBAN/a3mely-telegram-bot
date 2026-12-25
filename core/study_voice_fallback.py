"""Zero-1011 Classic Voice Fallback for A3MELY Live Study Room.

Activated automatically inside `core/study_live_ws.py` (default when `STUDY_FORCE_FALLBACK=1`,
or if all Gemini Live native-audio reconnect attempts fail).
Supports mic VAD + STT, full interactive Study Room tools (`write_whiteboard`,
`draw_on_board`, `laser_point`, `flag_weak_point`, `mark_concept_mastered`),
cross-meeting `memory_context`, and natural Egyptian Arabic `Aoede` REST TTS.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from core.study_memory import format_weak_points_for_prompt
from core.study_prompts import build_live_tutor_prompt
from core.study_tools import build_rest_gemini_tools, execute_study_tool_call
from core.study_voice_stt import StudyPcmVadBuffer, transcribe_pcm16_sync

logger = logging.getLogger("a3mely.study_fallback")

_DEFAULT_VOICE = os.getenv("STUDY_FALLBACK_TTS_VOICE", "ar-EG-SalmaNeural")
_REST_MODELS = (
    os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip(),
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-2.5-flash",
)
_GENAI_CLIENT: Any = None
_GENAI_CLIENT_KEY: str = ""


def _get_genai_client() -> Any | None:
    global _GENAI_CLIENT, _GENAI_CLIENT_KEY
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    if _GENAI_CLIENT is not None and _GENAI_CLIENT_KEY == api_key:
        return _GENAI_CLIENT
    from google import genai

    _GENAI_CLIENT = genai.Client(api_key=api_key)
    _GENAI_CLIENT_KEY = api_key
    return _GENAI_CLIENT


def _extract_parts_and_tools(
    resp: Any,
    *,
    uid: int | None,
    topic: str,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], Any]:
    """Return `(reply_text, client_tool_events, gemini_fn_responses, model_content)`."""
    text_parts: list[str] = []
    client_events: list[dict[str, Any]] = []
    fn_responses: list[dict[str, Any]] = []
    model_content = None

    cands = getattr(resp, "candidates", None) or []
    if cands:
        model_content = getattr(cands[0], "content", None)
        for part in getattr(model_content, "parts", None) or []:
            if getattr(part, "thought", False):
                continue
            ptxt = getattr(part, "text", None)
            if ptxt:
                text_parts.append(str(ptxt).strip())
            fc = getattr(part, "function_call", None)
            if fc and getattr(fc, "name", None):
                fc_name = str(fc.name)
                fc_args = dict(getattr(fc, "args", None) or {})
                ev, tool_resp = execute_study_tool_call(
                    fc_name,
                    fc_args,
                    user_id=uid,
                    topic=topic,
                )
                if ev:
                    client_events.append(ev)
                if tool_resp:
                    fn_responses.append(tool_resp)

    reply_text = "\n".join(t for t in text_parts if t).strip()
    if not reply_text and not fn_responses:
        reply_text = (getattr(resp, "text", None) or "").strip()
    return reply_text, client_events, fn_responses, model_content


def _generate_tutor_turn_sync(
    user_text: str,
    *,
    uid: int | None = None,
    mode: str,
    topic: str,
    vision_desc: str,
    recent_turns: list[str],
    memory_context: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """Generate `(spoken_reply, tool_events)` via Gemini REST with interactive tools (Groq fallback)."""
    sys_prompt = build_live_tutor_prompt(mode=mode, topic=topic, memory_context=memory_context)
    ctx_blocks: list[str] = []
    if vision_desc:
        ctx_blocks.append(f"[محتوى الشاشة الحالي الفعلي (التزم به حرفياً):\n{vision_desc}]")
    if recent_turns:
        ctx_blocks.append("[آخر جزء من الحوار:\n" + "\n".join(recent_turns[-8:]) + "]")
    ctx_blocks.append(f"رسالة الطالب الآن: {user_text}")
    prompt = "\n\n".join(ctx_blocks)

    client = None
    try:
        client = _get_genai_client()
    except Exception as exc:
        logger.warning("Fallback Gemini client init failed: %s", exc)

    if client is not None:
        from google.genai import types

        rest_tools = build_rest_gemini_tools()
        for model_name in _REST_MODELS:
            if not model_name:
                continue
            try:
                cfg = types.GenerateContentConfig(
                    system_instruction=sys_prompt,
                    temperature=0.35,
                    max_output_tokens=420,
                    tools=rest_tools,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                )
                resp = client.models.generate_content(model=model_name, contents=prompt, config=cfg)
                reply, tool_events, fn_resps, model_content = _extract_parts_and_tools(
                    resp, uid=uid, topic=topic
                )
                # If the model invoked visual/memory tools without spoken text, run a quick follow-up turn
                if fn_resps and not reply and model_content is not None:
                    fn_parts = [
                        types.Part.from_function_response(name=r["name"], response=r["response"])
                        for r in fn_resps
                    ]
                    followup_contents = [
                        types.Content(role="user", parts=[types.Part.from_text(text=prompt)]),
                        model_content,
                        types.Content(role="user", parts=fn_parts),
                    ]
                    resp2 = client.models.generate_content(
                        model=model_name,
                        contents=followup_contents,
                        config=types.GenerateContentConfig(
                            system_instruction=sys_prompt,
                            temperature=0.35,
                            max_output_tokens=360,
                            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                        ),
                    )
                    reply = (getattr(resp2, "text", None) or "").strip()
                if reply or tool_events:
                    return (
                        reply or "تمام، وضّحتلك النقطة دي قدامك على السبورة.",
                        tool_events,
                    )
            except Exception as exc:
                logger.warning("Fallback REST model %s failed: %s", model_name, exc)

    try:
        from core.groq_client import groq_chat_sync

        ans = groq_chat_sync(
            user_prompt=prompt,
            system_prompt=sys_prompt,
            model=None,
            temperature=0.35,
            max_tokens=320,
            record_trace=False,
        )
        if ans:
            return ans.strip(), []
    except Exception as exc:
        logger.warning("Fallback Groq chat failed: %s", exc)
    return "ثانية واحدة معايا — تقدر تكتب السؤال أو تقوله تاني وأنا هشرحهولك فوراً.", []


def _generate_tutor_reply_sync(
    user_text: str,
    *,
    mode: str,
    topic: str,
    vision_desc: str,
    recent_turns: list[str],
    memory_context: str = "",
) -> str:
    """Backward-compatible wrapper returning only the spoken reply text."""
    reply, _ = _generate_tutor_turn_sync(
        user_text,
        mode=mode,
        topic=topic,
        vision_desc=vision_desc,
        recent_turns=recent_turns,
        memory_context=memory_context,
    )
    return reply


def _clean_text_for_speech(text: str) -> str:
    """Strip Markdown/bullets/code ticks so TTS sounds natural instead of robotic."""
    s = (text or "").strip()
    s = re.sub(r"```[\s\S]*?```", " ", s)
    s = re.sub(r"[`*_#~]+", "", s)
    s = re.sub(r"^\s*[-•]\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:900]


def _synthesize_gemini_tts_pcm_sync(text: str, voice_name: str | None = None) -> bytes:
    """Synthesize natural human Egyptian Arabic speech (24kHz PCM16) using Gemini REST TTS."""
    spoken = _clean_text_for_speech(text)
    if not spoken:
        return b""
    resolved_voice = (voice_name or os.getenv("STUDY_LIVE_VOICE", "Aoede")).strip() or "Aoede"
    try:
        client = _get_genai_client()
        if client is None:
            return b""
        from google.genai import types

        primary_tts = os.getenv("STUDY_TTS_MODEL", "gemini-2.5-flash-preview-tts").strip()
        tts_models = [primary_tts, "gemini-2.5-pro-preview-tts"]
        seen: list[str] = []
        for tts_model in tts_models:
            if not tts_model or tts_model in seen:
                continue
            seen.append(tts_model)
            try:
                resp = client.models.generate_content(
                    model=tts_model,
                    contents=(
                        "Speak naturally in warm, lively, conversational Egyptian Arabic like a real human tutor "
                        "on a friendly voice call (natural pauses, warm human tone, zero robotic cadence):\n"
                        f"{spoken}"
                    ),
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        speech_config=types.SpeechConfig(
                            voice_config=types.VoiceConfig(
                                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=resolved_voice)
                            )
                        ),
                    ),
                )
                for cand in getattr(resp, "candidates", None) or []:
                    content = getattr(cand, "content", None)
                    for part in getattr(content, "parts", None) or []:
                        inline = getattr(part, "inline_data", None)
                        raw_data = getattr(inline, "data", None) if inline else None
                        if raw_data:
                            if isinstance(raw_data, str):
                                return base64.b64decode(raw_data)
                            return bytes(raw_data)
            except Exception as exc:
                logger.warning("Gemini REST TTS (%s) failed: %s", tts_model, exc)
    except Exception as exc:
        logger.warning("Gemini REST TTS init failed: %s", exc)
    return b""


def _synthesize_elevenlabs_mp3_sync(text: str) -> bytes:
    """Optional ultra-realistic ElevenLabs Arabic TTS if `ELEVENLABS_API_KEY` is configured."""
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    spoken = _clean_text_for_speech(text)
    if not api_key or not spoken:
        return b""
    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "EXAVITQu4vr4xnSDxMaL").strip()
    try:
        import requests

        resp = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
            json={
                "text": spoken,
                "model_id": os.getenv("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5"),
                "voice_settings": {"stability": 0.45, "similarity_boost": 0.78, "style": 0.35},
            },
            timeout=12,
        )
        if resp.ok and resp.content:
            return resp.content
        logger.warning("ElevenLabs TTS status %s: %s", resp.status_code, resp.text[:140])
    except Exception as exc:
        logger.warning("ElevenLabs TTS failed: %s", exc)
    return b""


async def _synthesize_edge_tts_mp3(text: str, voice: str = _DEFAULT_VOICE) -> bytes:
    """Emergency last-resort TTS via edge-tts at natural speed (returns empty bytes if unavailable)."""
    spoken = _clean_text_for_speech(text)
    if not spoken:
        return b""
    try:
        import edge_tts

        communicate = edge_tts.Communicate(spoken, voice=voice, rate="+0%")
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        return b"".join(chunks)
    except Exception as exc:
        logger.warning("Fallback edge-tts synthesis skipped: %s", exc)
        return b""


async def run_classic_voice_fallback(
    websocket: WebSocket,
    *,
    uid: int,
    mode: str,
    topic: str,
    last_frame: dict[str, str],
    vision_state: dict[str, Any],
    recent_turns: list[str],
    ensure_vision_fn,
    memory_context: str = "",
) -> None:
    """Seamless zero-1011 fallback loop over the SAME browser WebSocket (Mic + Text + Tools)."""
    logger.info("Activating zero-1011 fallback voice mode (uid=%s)", uid)
    resolved_memory = memory_context or (format_weak_points_for_prompt(uid) if (topic or "").strip() else "")
    try:
        await websocket.send_json({"type": "ready", "fallback": True})
    except Exception:
        return

    vad = StudyPcmVadBuffer()
    turn_lock = asyncio.Lock()
    active_tasks: set[asyncio.Task[Any]] = set()
    turn_seq = 0
    ws_closed = False

    async def _safe_send(payload: dict[str, Any]) -> bool:
        if ws_closed:
            return False
        try:
            await websocket.send_json(payload)
            return True
        except Exception:
            return False

    async def _process_user_turn(user_text: str, *, my_seq: int, emit_user_text: bool = False) -> None:
        clean = (user_text or "").strip()[:1500]
        if not clean:
            return
        async with turn_lock:
            if ws_closed or my_seq != turn_seq:
                return
            if emit_user_text:
                await _safe_send({"type": "user_text", "text": clean})
            is_sys_nudge = clean.startswith("[") and clean.endswith("]")
            if not is_sys_nudge:
                recent_turns.append(f"الطالب: {clean[:240]}")
                if len(recent_turns) > 10:
                    del recent_turns[:-10]

            vision_desc = vision_state.get("desc") or ""
            if last_frame.get("data"):
                try:
                    vision_desc = await asyncio.wait_for(
                        ensure_vision_fn(
                            last_frame["data"],
                            last_frame.get("mime") or "image/jpeg",
                            force=True,
                        ),
                        timeout=8.0,
                    ) or vision_desc
                except asyncio.TimeoutError:
                    pass

            reply, tool_events = await asyncio.to_thread(
                _generate_tutor_turn_sync,
                clean,
                uid=uid,
                mode=mode,
                topic=topic,
                vision_desc=vision_desc,
                recent_turns=recent_turns,
                memory_context=resolved_memory,
            )
            if ws_closed or my_seq != turn_seq:
                return
            recent_turns.append(f"اعملي: {reply[:240]}")
            if len(recent_turns) > 10:
                del recent_turns[:-10]

            for ev in tool_events:
                await _safe_send(ev)
            await _safe_send({"type": "text", "text": reply})

        if ws_closed or my_seq != turn_seq:
            return
        try:
            pcm_bytes = await asyncio.wait_for(asyncio.to_thread(_synthesize_gemini_tts_pcm_sync, reply), timeout=12.0)
        except asyncio.TimeoutError:
            pcm_bytes = b""
        if ws_closed or my_seq != turn_seq:
            return
        if pcm_bytes:
            await _safe_send(
                {
                    "type": "audio",
                    "data": base64.b64encode(pcm_bytes).decode("ascii"),
                }
            )
        else:
            mp3_bytes = await asyncio.to_thread(_synthesize_elevenlabs_mp3_sync, reply)
            if not mp3_bytes:
                mp3_bytes = await _synthesize_edge_tts_mp3(reply)
            if mp3_bytes and not ws_closed and my_seq == turn_seq:
                await _safe_send(
                    {
                        "type": "audio_mp3",
                        "data": base64.b64encode(mp3_bytes).decode("ascii"),
                        "mime": "audio/mpeg",
                    }
                )
        if not ws_closed and my_seq == turn_seq:
            await _safe_send({"type": "turn_complete"})

    async def _transcribe_and_reply(pcm_bytes: bytes, *, my_seq: int) -> None:
        user_text = await asyncio.to_thread(transcribe_pcm16_sync, pcm_bytes)
        if not user_text or ws_closed or my_seq != turn_seq:
            return
        await _process_user_turn(user_text, my_seq=my_seq, emit_user_text=True)

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        active_tasks.add(task)
        task.add_done_callback(active_tasks.discard)

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            kind = msg.get("type")
            if kind == "ping":
                await _safe_send({"type": "pong"})
                continue
            if kind == "audio" and msg.get("data"):
                started_now, completed_pcm = vad.feed_base64(str(msg["data"]))
                if started_now:
                    await _safe_send({"type": "interrupted"})
                if completed_pcm:
                    turn_seq += 1
                    _spawn(_transcribe_and_reply(completed_pcm, my_seq=turn_seq))
                continue
            if kind == "image" and msg.get("data"):
                b64 = str(msg["data"])
                mime = str(msg.get("mime") or "image/jpeg")
                last_frame["data"] = b64
                last_frame["mime"] = mime
                _spawn(ensure_vision_fn(b64, mime))
                continue
            if kind == "clear_media":
                last_frame.clear()
                vision_state["hash"] = ""
                vision_state["desc"] = ""
                continue
            if kind != "text":
                continue

            user_text = str(msg.get("text") or "").strip()[:1500]
            if not user_text:
                continue
            turn_seq += 1
            await _safe_send({"type": "interrupted"})
            _spawn(_process_user_turn(user_text, my_seq=turn_seq, emit_user_text=False))
    except WebSocketDisconnect:
        logger.info("Study fallback client disconnected (uid=%s)", uid)
    except Exception as exc:
        logger.warning("Study fallback loop ended (uid=%s): %s", uid, exc)
    finally:
        ws_closed = True
        for task in list(active_tasks):
            task.cancel()
