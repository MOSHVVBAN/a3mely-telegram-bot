"""Modular Self-Hosted Model Router (Dedicated OpenAI-compatible GPU Server + Local CPU Whisper).

NOTE: Free HF ZeroGPU limits FastAPI/background calls to ~50s/day IP quota, so LLM/Vision
only route to a dedicated `SELF_HOSTED_LLM_URL` (Ollama / vLLM / RunPod / Modal) when set.
Local `faster-whisper` STT runs on CPU at $0 with zero GPU quota limits.
All tiers are gated by live Admin Feature Flags and fall back to Gemini/Groq in 0ms.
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
_SELF_HOSTED_URL = os.getenv("SELF_HOSTED_LLM_URL", "").strip().rstrip("/")
_SELF_HOSTED_KEY = os.getenv("SELF_HOSTED_API_KEY", "").strip()
_SELF_HOSTED_LLM_MODEL = os.getenv("SELF_HOSTED_LLM_MODEL", "qwen2.5:7b").strip()
_SELF_HOSTED_VISION_MODEL = os.getenv("SELF_HOSTED_VISION_MODEL", "qwen2.5vl:7b").strip()

_FLAGS_CACHE: dict[str, Any] = {"ts": 0.0, "flags": {}}
_CIRCUIT_OPEN_UNTIL: dict[str, float] = {}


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


def _call_dedicated_endpoint_sync(
    messages: list[dict[str, Any]],
    *,
    model: str,
    max_tokens: int = 900,
    temperature: float = 0.25,
    timeout: int = 20,
) -> str:
    if not _SELF_HOSTED_URL:
        return ""
    url = _SELF_HOSTED_URL if _SELF_HOSTED_URL.endswith("/chat/completions") else f"{_SELF_HOSTED_URL}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if _SELF_HOSTED_KEY:
        headers["Authorization"] = f"Bearer {_SELF_HOSTED_KEY}"
    resp = requests.post(
        url,
        headers=headers,
        json={"model": model, "messages": messages, "max_tokens": int(max_tokens), "temperature": float(temperature)},
        timeout=timeout,
    )
    if resp.ok:
        choices = (resp.json() or {}).get("choices") or []
        if choices:
            return str((choices[0].get("message") or {}).get("content") or "").strip()
    return ""


def generate_self_hosted_text_sync(
    user_prompt: str,
    *,
    system_prompt: str = "",
    max_tokens: int = 900,
) -> str:
    """Generate text via dedicated `SELF_HOSTED_LLM_URL` if configured & enabled; 0ms fallback otherwise."""
    if not _SELF_HOSTED_URL or not is_self_hosted_enabled("self_hosted_llm", default=False):
        return ""
    if time.monotonic() < float(_CIRCUIT_OPEN_UNTIL.get("llm", 0.0)):
        return ""
    t0 = time.monotonic()
    try:
        msgs: list[dict[str, Any]] = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_prompt})
        out = _call_dedicated_endpoint_sync(msgs, model=_SELF_HOSTED_LLM_MODEL, max_tokens=max_tokens)
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_llm", ok=True, latency_ms=ms)
            return out
        record_api_call("self_hosted_llm", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        _CIRCUIT_OPEN_UNTIL["llm"] = time.monotonic() + 300.0
        record_api_call("self_hosted_llm", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
    return ""


def describe_image_self_hosted_sync(b64_data: str, mime: str, prompt: str) -> str:
    """Read study screen via dedicated `SELF_HOSTED_LLM_URL` Vision model if configured & enabled."""
    if not _SELF_HOSTED_URL or not is_self_hosted_enabled("self_hosted_vision", default=False):
        return ""
    if time.monotonic() < float(_CIRCUIT_OPEN_UNTIL.get("vision", 0.0)):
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
        out = _call_dedicated_endpoint_sync(msgs, model=_SELF_HOSTED_VISION_MODEL, max_tokens=360, temperature=0.0, timeout=15)
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_vision", ok=True, latency_ms=ms)
            return out
        record_api_call("self_hosted_vision", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        _CIRCUIT_OPEN_UNTIL["vision"] = time.monotonic() + 300.0
        record_api_call("self_hosted_vision", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
    return ""


def transcribe_wav_self_hosted_sync(wav_bytes: bytes) -> str:
    """Transcribe WAV speech locally on CPU via `faster-whisper` at $0 API cost when enabled."""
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
        from core.db_pg_sync import get_sync_db
        with get_sync_db(_DB_PATH, timeout=3.0) as conn:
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
