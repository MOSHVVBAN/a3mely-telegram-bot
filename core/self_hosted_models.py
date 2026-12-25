"""Modular Self-Hosted Model Router (ZeroGPU Qwen2.5 LoRA, ZeroGPU Qwen2.5-VL, local faster-whisper).

Design guarantees:
1. Runs 100% on your own HF Space ZeroGPU / CPU ($0 forever, ZERO paid HF Router billing).
2. Every self-hosted tier is gated by a live Admin Feature Flag (`self_hosted_llm`,
   `self_hosted_vision`, `self_hosted_stt`) — default OFF until enabled from the Admin Panel.
3. Any error, empty output, or missing GPU falls back immediately to Gemini/Groq with zero
   user-visible disruption, while logging calls & latency to `api_usage_tracker`.
4. Feeds clean cloud responses into `training_traces` (when `auto_distill_training` is ON)
   so `moshvvban/a3mely-qwen2.5-7b-lora` improves continuously via Kaggle QLoRA.
"""
from __future__ import annotations

import base64
import io
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from core.api_usage_tracker import record_api_call

logger = logging.getLogger("a3mely.self_hosted")

try:
    import spaces

    _vision_gpu = spaces.GPU(duration=45)
except Exception:
    def _vision_gpu(fn):
        return fn

_DB_PATH = Path(os.getenv("A3MELY_DB_PATH", str(Path(__file__).resolve().parent.parent / "a3mely.db")))
_ZEROGPU_VISION_MODEL = os.getenv("SELF_HOSTED_VISION_MODEL", "Qwen/Qwen2.5-VL-3B-Instruct").strip()

_FLAGS_CACHE: dict[str, Any] = {"ts": 0.0, "flags": {}}
_VL_CACHE: dict[str, Any] = {"model": None, "processor": None}
_CIRCUIT_OPEN_UNTIL: dict[str, float] = {}


def _is_circuit_open(key: str) -> bool:
    return time.monotonic() < float(_CIRCUIT_OPEN_UNTIL.get(key, 0.0))


def _trip_circuit(key: str, exc: Exception) -> None:
    msg = str(exc).lower()
    if isinstance(exc, ImportError) or "zerogpu" in msg or "proxy token" in msg or "cuda" in msg:
        _CIRCUIT_OPEN_UNTIL[key] = time.monotonic() + 600.0
        logger.warning("Self-hosted %s circuit opened for 10m (%s); using cloud fallback.", key, type(exc).__name__)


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


def generate_self_hosted_text_sync(
    user_prompt: str,
    *,
    system_prompt: str = "",
    max_tokens: int = 900,
) -> str:
    """Generate text using A3MELY's fine-tuned LoRA directly on ZeroGPU ($0, zero API limits)."""
    if not is_self_hosted_enabled("self_hosted_llm", default=False) or _is_circuit_open("llm"):
        return ""
    t0 = time.monotonic()
    try:
        from core.student.inference import _generate_sync, _has_ml_packages

        if not _has_ml_packages():
            return ""
        out = (
            _generate_sync(user_prompt, max_new_tokens=min(max_tokens, 900), system_prompt=system_prompt) or ""
        ).strip()
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_llm", ok=True, latency_ms=ms, detail="lora_zerogpu")
            return out
        record_api_call("self_hosted_llm", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        record_api_call("self_hosted_llm", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
        _trip_circuit("llm", exc)
        logger.warning("Self-hosted LoRA ZeroGPU failed: %s", exc)
    return ""


def _load_vl_model_if_needed():
    if _VL_CACHE["model"] is not None:
        return _VL_CACHE["model"], _VL_CACHE["processor"]

    import torch
    from transformers import AutoProcessor, BitsAndBytesConfig, Qwen2_5_VLForConditionalGeneration

    token = _get_hf_token() or None
    bnb_cfg = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_quant_type="nf4",
    )
    processor = AutoProcessor.from_pretrained(_ZEROGPU_VISION_MODEL, token=token)
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        _ZEROGPU_VISION_MODEL,
        quantization_config=bnb_cfg,
        device_map="auto",
        token=token,
    )
    model.eval()
    _VL_CACHE["model"] = model
    _VL_CACHE["processor"] = processor
    return model, processor


@_vision_gpu
def _run_vl_zerogpu_sync(raw_bytes: bytes, prompt: str) -> str:
    import torch
    from PIL import Image

    model, processor = _load_vl_model_if_needed()
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": img},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = processor(text=[text], images=[img], padding=True, return_tensors="pt").to(model.device)
    with torch.no_grad():
        out_ids = model.generate(**inputs, max_new_tokens=320, do_sample=False)
    trimmed = out_ids[0][inputs["input_ids"].shape[1]:]
    return processor.decode(trimmed, skip_special_tokens=True).strip()


def describe_image_self_hosted_sync(b64_data: str, mime: str, prompt: str) -> str:
    """Read study slides/screens/equations directly on ZeroGPU via `Qwen/Qwen2.5-VL-3B-Instruct` ($0)."""
    if not is_self_hosted_enabled("self_hosted_vision", default=False) or _is_circuit_open("vision"):
        return ""
    clean_b64 = (b64_data or "").strip()
    if not clean_b64:
        return ""
    t0 = time.monotonic()
    try:
        from core.student.inference import _has_ml_packages

        if not _has_ml_packages():
            return ""
        raw_bytes = base64.b64decode(clean_b64)
        out = _run_vl_zerogpu_sync(raw_bytes, prompt)
        ms = int((time.monotonic() - t0) * 1000)
        if out:
            record_api_call("self_hosted_vision", ok=True, latency_ms=ms, detail="qwen2.5_vl_zerogpu")
            return out
        record_api_call("self_hosted_vision", ok=False, latency_ms=ms, detail="empty")
    except Exception as exc:
        record_api_call("self_hosted_vision", ok=False, latency_ms=int((time.monotonic() - t0) * 1000), detail=str(exc)[:80])
        _trip_circuit("vision", exc)
        logger.warning("Self-hosted ZeroGPU Vision failed: %s", exc)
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
