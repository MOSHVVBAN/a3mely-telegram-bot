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

logger = logging.getLogger("a3mely.study_vision")

_VISION_MODELS = (
    os.getenv("STUDY_VISION_MODEL", "").strip(),
    os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip(),
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)
_CACHE: dict[str, str] = {}
_MAX_CACHE = 40
_VISION_CLIENT = None
_VISION_CLIENT_KEY = ""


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
    for model_name in _VISION_MODELS:
        if not model_name or model_name in seen:
            continue
        seen.append(model_name)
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

            record_api_call("gemini_vision", ok=False, detail=str(exc)[:100])
            logger.warning("Study vision model %s failed: %s", model_name, exc)
    return ""
