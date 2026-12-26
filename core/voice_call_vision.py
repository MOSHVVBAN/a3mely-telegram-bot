"""High-precision Vision UI coordinate grounder for A3MELY Voice Call `computer_action(click)`.

Audio-first Gemini Live models frequently mis-estimate 0..1000 pixel coordinates (often guessing 500,500).
This lightweight module sends a live `<30ms` PC screenshot + spoken target description (e.g. "متابعة",
"Search", "Send") to a fast Vision REST model to resolve the EXACT button center `(x, y)` before clicking.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
from typing import Any

logger = logging.getLogger("a3mely.voice_call_vision")

_VISION_MODELS = (
    os.getenv("GEMINI_VISION_GROUNDING_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
    "gemini-2.0-flash",
)


def _locate_sync(image_b64: str, target_desc: str, mime: str = "image/jpeg") -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not image_b64 or not target_desc.strip():
        return {"found": False}

    try:
        from google import genai
        from google.genai import types
    except Exception as exc:
        logger.debug("voice_call_vision import failed: %s", exc)
        return {"found": False}

    raw_bytes = base64.b64decode(image_b64)
    prompt = (
        f"Find the exact UI element on this Windows desktop screenshot matching: «{target_desc.strip()}».\n"
        "Return ONLY valid JSON with normalized 0..1000 integer coordinates of the EXACT CENTER of the clickable button/link/field:\n"
        '{"found": true, "x": <0..1000 from left>, "y": <0..1000 from top>, "label": "<visible text>"}\n'
        'If the element is NOT clearly visible on screen, return ONLY: {"found": false}.\n'
        "Rules: x=0 is left edge, x=1000 is right edge; y=0 is top edge, y=1000 is bottom edge. Be pixel-accurate."
    )

    client = genai.Client(api_key=api_key)
    for model in _VISION_MODELS:
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[
                    types.Part.from_bytes(data=raw_bytes, mime_type=mime or "image/jpeg"),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=120,
                    response_mime_type="application/json",
                ),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if not txt:
                continue
            m = re.search(r"\{.*\}", txt, re.S)
            data = json.loads(m.group(0) if m else txt)
            if isinstance(data, dict) and data.get("found"):
                x = int(round(float(data.get("x", -1))))
                y = int(round(float(data.get("y", -1))))
                if 0 <= x <= 1000 and 0 <= y <= 1000:
                    return {
                        "found": True,
                        "x": x,
                        "y": y,
                        "label": str(data.get("label") or target_desc).strip()[:60],
                    }
            if isinstance(data, dict) and data.get("found") is False:
                return {"found": False}
        except Exception as exc:
            logger.debug("voice_call_vision model %s failed: %s", model, exc)
            continue
    return {"found": False}


async def locate_ui_target_on_screen(
    image_b64: str,
    target_desc: str,
    *,
    mime: str = "image/jpeg",
    timeout_sec: float = 5.5,
) -> dict[str, Any]:
    """Async wrapper returning `{"found": True, "x": int, "y": int, "label": str}` or `{"found": False}`."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_locate_sync, image_b64, target_desc, mime),
            timeout=timeout_sec,
        )
    except Exception:
        return {"found": False}
