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

_DEFAULT_VISION_MODELS = ("gemini-2.5-flash", "gemini-2.5-flash-lite")


def get_vision_model_chain() -> list[str]:
    """Single source of truth for Vision grounding & Hybrid UI multimodal planning."""
    try:
        from core.agent_runtime.helpers import get_agent_model_chain

        pref = os.getenv("GEMINI_VISION_GROUNDING_MODEL", "").strip() or os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
        chain = get_agent_model_chain(pref)
        if chain:
            return list(chain[:4])
    except Exception:
        pass
    return list(_DEFAULT_VISION_MODELS)


def _extract_json_dict(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I | re.S).strip()
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        obj = json.loads(m.group(0) if m else txt)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def plan_multimodal_ui_step_sync(
    prompt: str,
    image_b64: str,
    *,
    system_instruction: str,
    mime: str = "image/jpeg",
    max_output_tokens: int = 380,
) -> dict[str, Any]:
    """Unified Hybrid UI+Vision planner step using live screenshot + UI tree."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not image_b64:
        return {}
    try:
        from google import genai
        from google.genai import types

        raw_bytes = base64.b64decode(image_b64)
        client = genai.Client(api_key=api_key)
        for model in get_vision_model_chain():
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        types.Part.from_bytes(data=raw_bytes, mime_type=mime or "image/jpeg"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.1,
                        max_output_tokens=max_output_tokens,
                        response_mime_type="application/json",
                    ),
                )
                parsed = _extract_json_dict(getattr(resp, "text", "") or "")
                if parsed.get("status"):
                    return parsed
            except Exception as exc:
                logger.debug("hybrid vision planner %s failed: %s", model, exc)
    except Exception as exc:
        logger.debug("hybrid vision planner init failed: %s", exc)
    return {}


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
    for model in get_vision_model_chain():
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
            data = _extract_json_dict(getattr(resp, "text", "") or "")
            if data.get("found"):
                x = int(round(float(data.get("x", -1))))
                y = int(round(float(data.get("y", -1))))
                if 0 <= x <= 1000 and 0 <= y <= 1000:
                    return {
                        "found": True,
                        "x": x,
                        "y": y,
                        "label": str(data.get("label") or target_desc).strip()[:60],
                    }
            if data.get("found") is False:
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
