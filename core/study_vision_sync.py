"""Fast Vision-to-Live-Tutor bridge for the A3MELY Study Room.

Because Gemini Live native-audio preview models can either ignore `realtimeInput.video`
or throw `1011 Internal error` when mixing `clientContent.inlineData` with live video,
we extract the exact visible text/math/options from the latest frame via Gemini Vision
and feed that verified ground-truth description directly to the Live audio tutor.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import time

import requests

logger = logging.getLogger("a3mely.study_vision")

_VISION_MODELS = (
    os.getenv("STUDY_VISION_MODEL", "").strip(),
    os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip(),
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-2.5-flash",
)
_CACHE: dict[str, str] = {}
_MAX_CACHE = 40
_VISION_CLIENT = None
_VISION_CLIENT_KEY = ""
_VISION_COOLDOWN: dict[str, float] = {}


def _describe_via_groq_vision_sync(b64_data: str, mime: str, prompt: str) -> str:
    """Fast non-Gemini Vision fallback via Groq Llama-4 Scout when Gemini Vision has 503 spikes."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return ""
    model = os.getenv("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip()
    if time.monotonic() < float(_VISION_COOLDOWN.get(model, 0.0)):
        return ""
    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime or 'image/jpeg'};base64,{b64_data}"}},
                        ],
                    }
                ],
                "temperature": 0.0,
                "max_completion_tokens": 360,
            },
            timeout=10,
        )
        if resp.ok:
            choices = (resp.json() or {}).get("choices") or []
            txt = str((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
            if txt:
                from core.api_usage_tracker import record_api_call

                record_api_call("groq_vision", ok=True, detail=model)
                return txt
        elif resp.status_code in (404, 429, 503):
            _VISION_COOLDOWN[model] = time.monotonic() + 90.0
    except Exception:
        pass
    return ""


def _get_vision_client():
    global _VISION_CLIENT, _VISION_CLIENT_KEY
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    if _VISION_CLIENT is not None and _VISION_CLIENT_KEY == api_key:
        return _VISION_CLIENT
    from google import genai

    _VISION_CLIENT = genai.Client(api_key=api_key)
    _VISION_CLIENT_KEY = api_key
    return _VISION_CLIENT


def _frame_hash(b64_data: str) -> str:
    return hashlib.sha1((b64_data or "")[:20000].encode("utf-8", errors="ignore")).hexdigest()[:16]


def describe_study_frame_sync(b64_data: str, mime: str = "image/jpeg") -> str:
    """Return a concise, exact Arabic/English readout of the study screen/slide image."""
    clean_b64 = (b64_data or "").strip()
    if not clean_b64:
        return ""
    h = _frame_hash(clean_b64)
    if h in _CACHE:
        return _CACHE[h]

    vision_prompt = (
        "Read the EXACT visible content of this study screen/slide/page. "
        "Transcribe every question, math equation, matrix, code snippet, and multiple-choice option accurately. "
        "Identify the exact subject/topic strictly from what is visibly written (do NOT guess if unclear). "
        "Also add a short `REGIONS:` section at the end listing 2-5 key visible elements with normalized 0..1000 coordinates "
        "`label: x=<left>, y=<top>, w=<width>, h=<height>` (e.g. main prompt, main equation/diagram/block, options list) "
        "so a tutor can highlight or laser-point accurately. Be concise and factual (max 220 words)."
    )

    try:
        from core.self_hosted_models import describe_image_self_hosted_sync

        self_desc = describe_image_self_hosted_sync(clean_b64, mime or "image/jpeg", vision_prompt)
        if self_desc:
            if len(_CACHE) >= _MAX_CACHE:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[h] = self_desc
            logger.info("Study vision OK (self-hosted Qwen2.5-VL, chars=%d)", len(self_desc))
            return self_desc
    except Exception as exc:
        logger.warning("Self-hosted study vision skipped: %s", exc)

    client = _get_vision_client()
    if client is None:
        return ""
    from google.genai import types

    raw = base64.b64decode(clean_b64)
    seen: list[str] = []
    now_m = time.monotonic()
    for model_name in _VISION_MODELS:
        if not model_name or model_name in seen:
            continue
        seen.append(model_name)
        if now_m < float(_VISION_COOLDOWN.get(model_name, 0.0)):
            continue
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=raw, mime_type=mime or "image/jpeg"),
                    vision_prompt,
                ],
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=360,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if txt:
                from core.api_usage_tracker import record_api_call

                record_api_call("gemini_vision", ok=True, detail=model_name)
                if len(_CACHE) >= _MAX_CACHE:
                    _CACHE.pop(next(iter(_CACHE)))
                _CACHE[h] = txt
                logger.info("Study vision OK (model=%s, chars=%d)", model_name, len(txt))
                return txt
        except Exception as exc:
            from core.api_usage_tracker import record_api_call

            err_s = str(exc)
            if "503" in err_s or "429" in err_s or "UNAVAILABLE" in err_s:
                _VISION_COOLDOWN[model_name] = time.monotonic() + 60.0
            record_api_call("gemini_vision", ok=False, detail=err_s[:100])
            logger.warning("Study vision model %s failed: %s", model_name, exc)

    groq_txt = _describe_via_groq_vision_sync(clean_b64, mime or "image/jpeg", vision_prompt)
    if groq_txt:
        if len(_CACHE) >= _MAX_CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[h] = groq_txt
        return groq_txt
    return ""
