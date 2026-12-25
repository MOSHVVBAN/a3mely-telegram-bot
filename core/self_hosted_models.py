"""Modular Self-Hosted Model Router (Qwen2.5 LoRA, Qwen2.5-VL, faster-whisper) with Instant Kill-Switches.

Design guarantees:
1. Every self-hosted tier is gated by a live Admin Feature Flag (`self_hosted_llm`,
   `self_hosted_vision`, `self_hosted_stt`) — default OFF so existing cloud pipelines
   are 100% untouched until explicitly enabled from the Admin Panel.
2. Any error, empty output, or timeout falls back immediately to Gemini/Groq with zero
   user-visible disruption, while logging calls & latency to `api_usage_tracker`.
3. Feeds clean cloud responses into `training_traces` (when `auto_distill_training` is ON)
   so `moshvvban/a3mely-qwen2.5-7b-lora` improves continuously via Kaggle QLoRA.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import requests

from core.api_usage_tracker import record_api_call

logger = logging.getLogger("a3mely.self_hosted")

_DB_PATH = Path(os.getenv("A3MELY_DB_PATH", str(Path(__file__).resolve().parent.parent / "a3mely.db")))
_HF_ROUTER_URL = os.getenv("HF_INFERENCE_ROUTER_URL", "https://router.huggingface.co/v1/chat/completions").strip()
_SELF_HOSTED_LLM_MODEL = os.getenv("SELF_HOSTED_LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct").strip()
_SELF_HOSTED_VISION_MODEL = os.getenv("SELF_HOSTED_VISION_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct").strip()

_FLAGS_CACHE: dict[str, Any] = {"ts": 0.0, "flags": {}}


def _get_hf_token() -> str:
    return (os.getenv("HF_STORAGE_TOKEN") or os.getenv("HF_TOKEN") or "").strip()


def is_self_hosted_enabled(flag_key: str, *, default: bool = False) -> bool:
    """Fast 5-second cached lookup of a live Admin feature flag."""
    now = time.monotonic()
    if now - float(_FLAGS_CACHE["ts"]) > 5.0:
        try:
            from core.web_telemetry import get_feature_flags

            _FLAGS_CACHE["flags"] = get_feature_flags()
            _FLAGS_CACHE["ts"] = now
        except Exception:
            return default
    return bool(_FLAGS_CACHE["flags"].get(flag_key, default))


def invalidate_self_hosted_flags_cache() -> None:
    _FLAGS_CACHE["ts"] = 0.0


def _call_hf_router_sync(
    messages: list[dict[str, Any]],
    *,
    model: str,
    max_tokens: int = 900,
    temperature: float = 0.25,
    timeout: int = 25,
) -> str:
    tok = _get_hf_token()
    if not tok or not _HF_ROUTER_URL:
        return ""
    resp = requests.post(
        _HF_ROUTER_URL,
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": messages,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
        },
        timeout=timeout,
    )
    if resp.ok:
        choices = (resp.json() or {}).get("choices") or []
        if choices:
            return str((choices[0].get("message") or {}).get("content") or "").strip()
    logger.warning("HF Router (%s) status %s: %s", model, resp.status_code, resp.text[:140])
    return ""


def generate_self_hosted_text_sync(
    user_prompt: str,
    *,
    system_prompt: str = "",
    max_tokens: int = 900,
) -> str:
    """Generate text using A3MELY's fine-tuned LoRA on ZeroGPU (or HF Router Qwen2.5-7B)."""
    if not is_self_hosted_enabled("self_hosted_llm", default=False):
        return ""
    t0 = time.monotonic()
    try:
        from core.student.inference import _generate_sync, _has_ml_packages

        if _has_ml_packages():
            out = (_generate_sync(user_prompt, max_new_tokens=min(max_tokens, 900), system_prompt=system_prompt) or "").strip()
            ms = int((time.monotonic() - t0) * 1000)
            if out:
                record_api_call("self_hosted_llm", ok=True, latency_ms=ms, detail="lora_zerogpu")
                return out
    except Exception as exc:
        logger.warning("Self-hosted LoRA ZeroGPU failed (trying HF Router): %s", exc)

    try:
        msgs: list[dict[str, Any]] = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_prompt})
        out = _call_hf_router_sync(msgs, model=_SELF_HOSTED_LLM_MODEL, max_tokens=max_tokens)
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_llm", ok=True, latency_ms=ms, detail="hf_router")
            return out
        record_api_call("self_hosted_llm", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        record_api_call("self_hosted_llm", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
        logger.warning("Self-hosted HF Router LLM failed: %s", exc)
    return ""


def describe_image_self_hosted_sync(b64_data: str, mime: str, prompt: str) -> str:
    """Read study slides/screens/equations via `Qwen/Qwen2.5-VL-7B-Instruct` when enabled."""
    if not is_self_hosted_enabled("self_hosted_vision", default=False):
        return ""
    clean_b64 = (b64_data or "").strip()
    if not clean_b64:
        return ""
    t0 = time.monotonic()
    try:
        data_uri = f"data:{mime or 'image/jpeg'};base64,{clean_b64}"
        msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }
        ]
        out = _call_hf_router_sync(
            msgs,
            model=_SELF_HOSTED_VISION_MODEL,
            max_tokens=360,
            temperature=0.0,
            timeout=18,
        )
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_vision", ok=True, latency_ms=ms, detail="qwen2.5_vl")
            return out
        record_api_call("self_hosted_vision", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        record_api_call("self_hosted_vision", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
        logger.warning("Self-hosted Qwen2.5-VL vision failed: %s", exc)
    return ""


def transcribe_wav_self_hosted_sync(wav_bytes: bytes) -> str:
    """Transcribe WAV speech locally via `faster-whisper` at $0 API cost when enabled."""
    if not is_self_hosted_enabled("self_hosted_stt", default=False):
        return ""
    if not wav_bytes:
        return ""
    t0 = time.monotonic()
    try:
        from voice.local_stt import _transcribe_sync

        txt = (_transcribe_sync(wav_bytes) or "").strip()
        ms = int((time.monotonic() - t0) * 1000)
        if txt:
            record_api_call("self_hosted_stt", ok=True, latency_ms=ms, detail="faster_whisper")
            return txt
        record_api_call("self_hosted_stt", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        record_api_call("self_hosted_stt", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
        logger.warning("Self-hosted faster-whisper STT failed: %s", exc)
    return ""


def record_self_improvement_trace(user_prompt: str, assistant_reply: str, *, source: str = "study_recap") -> bool:
    """Persist clean cloud Q&A pairs into `training_traces` so Kaggle QLoRA continuously improves LoRA."""
    if not is_self_hosted_enabled("auto_distill_training", default=True):
        return False
    u = (user_prompt or "").strip()
    a = (assistant_reply or "").strip()
    if len(u) < 12 or len(a) < 20:
        return False
    try:
        with sqlite3.connect(str(_DB_PATH), timeout=3.0) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS training_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_prompt TEXT NOT NULL,
                    assistant_reply TEXT NOT NULL,
                    tool_calls_json TEXT DEFAULT '[]',
                    model_name TEXT DEFAULT '',
                    quality_score REAL DEFAULT 1.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                "INSERT INTO training_traces (user_prompt, assistant_reply, tool_calls_json, model_name, quality_score) "
                "VALUES (?, ?, '[]', ?, 1.0)",
                (u[:4000], a[:4000], f"flywheel:{source[:32]}"),
            )
            conn.commit()
        return True
    except Exception:
        return False
