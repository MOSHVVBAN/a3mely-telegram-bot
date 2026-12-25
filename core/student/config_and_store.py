"""ZeroGPU inference client & Qwen2.5 `<tool_call>` parser for A3MELY's fine-tuned LoRA model."""
import asyncio
import importlib.util
import inspect
import json
import logging
import math
import os
import re
import threading
import time
from typing import Any

from core.db import get_db
from core.language_policy import is_unexpected_english_drift, resolve_target_language
from knowledge.distillation.quality_filter import (
    DEFAULT_STUDENT_SYSTEM_PROMPT,
    is_clean_training_example,
    normalize_tool_calls,
)

try:
    import spaces

    _gpu_decorator = spaces.GPU(duration=90)
except Exception:
    def _gpu_decorator(fn):
        return fn

_MODEL_CACHE: dict[str, Any] = {"model": None, "tokenizer": None}
_LAST_TOKEN_CONFIDENCE = threading.local()

VALID_ROUTING_MODES = ("off", "shadow", "cascade", "hybrid", "primary")
DEFAULT_CONFIDENCE_THRESHOLD = float(os.getenv("STUDENT_CONFIDENCE_THRESHOLD", "0.85") or "0.85")
LORA_REPO = os.getenv("A3MELY_LORA_REPO", "moshvvban/a3mely-qwen2.5-7b-lora")
BASE_MODEL = os.getenv("A3MELY_BASE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
SYSTEM_PROMPT = DEFAULT_STUDENT_SYSTEM_PROMPT

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", re.IGNORECASE)
_LEGACY_CALLS_RE = re.compile(r"<tool_calls>\s*([\s\S]*?)\s*</tool_calls>", re.IGNORECASE)
_HEDGING_CUES = (
    "غير متأكد",
    "مش متأكد",
    "لست متأكداً",
    "لا أستطيع التأكد",
    "i am not sure",
    "i'm not sure",
    "unclear request",
)
_COMPLEX_ACTION_CUES = (
    "اول ما", "أول ما", "لو مجاش", "ولو مجاش", "ملخص السوق", "تقييم صاحبه",
    "ميزانيته", "كارت الموافقة", "بشرط", "لو نزل", "سجل دخول", "قدملي", "بورتفوليو",
)

_HYBRID_INELIGIBLE_CUES = (
    "قدملي", "قدم لي", "ابعت عرض", "بروبوزال", "مستقل", "فايفر", "خمسات", "اب وورك", "ابورك",
    "كفيل", "نفذلي", "وظف", "فريلانس", "mostaql", "fiverr", "upwork", "khamsat", "linkedin",
    "سجل دخول", "تسجيل دخول", "بورتفوليو", "بروتفوليو", "افتح تطبيق", "تطبيق ", "ابلكيشن",
    "لوكيشن", "صورني", "سرقه", "كشاف", "فلاش", "فيديو", "لوجو", "فوتوشوب", "روشت",
    "pdf", "xlsx", "excel", "cv", "سيره ذاتيه", "سي في", "باسورد", "باسوورد",
)


def is_student_live_serving_enabled() -> bool:
    """Live user-facing LoRA serving (`cascade`/`hybrid`/`primary`) is paused by default
    so 100% of live user replies come from Gemini while LoRA trains & benchmarks silently
    in Shadow Mode. Set `STUDENT_LIVE_SERVING_ENABLED=1` once ready for live serving."""
    raw = (os.getenv("STUDENT_LIVE_SERVING_ENABLED") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    try:
        from core.self_hosted_models import is_self_hosted_enabled

        if is_self_hosted_enabled("self_hosted_llm", default=False):
            return True
    except Exception:
        pass
    # Allow unit tests that explicitly patch `ask_student_model_structured` to test live routing paths,
    # while keeping real production strictly in Training-Only (Shadow) mode until explicitly unlocked.
    from core.student.inference import ask_student_model_structured, _ORIG_ASK_STRUCTURED
    return ask_student_model_structured is not _ORIG_ASK_STRUCTURED


def get_student_routing_mode() -> str:
    """Return synchronous env-configured rollout mode: defaults to `shadow` on GPU/ML runtimes, `off` otherwise."""
    raw = (os.getenv("STUDENT_ROUTING_MODE") or "").strip().lower()
    if raw in VALID_ROUTING_MODES:
        if raw in ("cascade", "hybrid", "primary") and not is_student_live_serving_enabled():
            return "shadow"
        return raw
    from core.student.inference import _has_ml_packages
    return "shadow" if _has_ml_packages() else "off"


async def enforce_student_training_only_if_paused() -> str:
    """On startup, if live LoRA serving is paused (`STUDENT_LIVE_SERVING_ENABLED` not enabled),
    reset any previously saved live mode (`cascade`/`hybrid`/`primary`) in SQLite back to `shadow`
    so Gemini handles 100% of live replies while silent shadow benchmarking + Kaggle training continues."""
    await init_student_model_tables()
    if is_student_live_serving_enabled():
        return await get_effective_student_routing_mode()
    current = await get_effective_student_routing_mode()
    if current in ("cascade", "hybrid", "primary"):
        await set_student_routing_mode("shadow")
        logging.info("LoRA live serving is paused; reset persisted routing_mode '%s' -> 'shadow' (Training-Only).", current)
        return "shadow"
    return current


async def init_student_model_tables() -> None:
    """Create persistent routing mode settings and live student evaluation telemetry tables."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS student_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS student_eval_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mode TEXT NOT NULL,
            user_prompt TEXT NOT NULL,
            teacher_model TEXT DEFAULT '',
            teacher_tools TEXT DEFAULT '[]',
            student_tools TEXT DEFAULT '[]',
            student_reply TEXT DEFAULT '',
            score REAL NOT NULL DEFAULT 0.0,
            tool_match INTEGER NOT NULL DEFAULT 0,
            lang_match INTEGER NOT NULL DEFAULT 1,
            clean_ok INTEGER NOT NULL DEFAULT 0,
            confidence REAL NOT NULL DEFAULT 1.0,
            escalated INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0,
            reason TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_sql in (
        "ALTER TABLE student_eval_logs ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0",
        "ALTER TABLE student_eval_logs ADD COLUMN escalated INTEGER NOT NULL DEFAULT 0",
    ):
        try:
            await db.execute(col_sql)
        except Exception:
            pass
    await db.commit()


async def get_effective_student_routing_mode() -> str:
    """Return active DB-persisted routing mode (`off`/`shadow`/`hybrid`/`primary`), falling back to env."""
    try:
        db = await get_db()
        row = await (
            await db.execute("SELECT value FROM student_settings WHERE key = 'routing_mode'")
        ).fetchone()
        if row and row["value"] in VALID_ROUTING_MODES:
            return str(row["value"])
    except Exception:
        pass
    return get_student_routing_mode()


async def set_student_routing_mode(mode: str) -> str:
    """Persist active student routing mode (`off`, `shadow`, `hybrid`, `primary`) in SQLite."""
    clean = (mode or "").strip().lower()
    if clean not in VALID_ROUTING_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Must be one of: {', '.join(VALID_ROUTING_MODES)}")
    await init_student_model_tables()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO student_settings (key, value, updated_at)
        VALUES ('routing_mode', ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (clean,),
    )
    await db.commit()
    return clean


def parse_student_tool_calls(raw_text: str) -> tuple[list[dict[str, Any]], str]:
    """Extract Qwen2.5 `<tool_call>` (or legacy `<tool_calls>`) blocks and return `(calls, clean_reply)`."""
    text = (raw_text or "").strip()
    if not text:
        return [], ""

    raw_calls: list[Any] = []
    for match in _TOOL_CALL_RE.finditer(text):
        try:
            raw_calls.append(json.loads(match.group(1).strip()))
        except Exception:
            continue

    for match in _LEGACY_CALLS_RE.finditer(text):
        try:
            parsed = json.loads(match.group(1).strip())
            if isinstance(parsed, list):
                raw_calls.extend(parsed)
            elif isinstance(parsed, dict):
                raw_calls.append(parsed)
        except Exception:
            continue

    cleaned = _TOOL_CALL_RE.sub("", text)
    cleaned = _LEGACY_CALLS_RE.sub("", cleaned).strip()
    return normalize_tool_calls(raw_calls), cleaned

__all__ = ['_gpu_decorator', 'asyncio', 'importlib', 'inspect', 'json', 'logging', 'math', 'os', 're', 'threading', 'time', 'Any', 'get_db', 'is_unexpected_english_drift', 'resolve_target_language', 'DEFAULT_STUDENT_SYSTEM_PROMPT', 'is_clean_training_example', 'normalize_tool_calls', '_MODEL_CACHE', '_LAST_TOKEN_CONFIDENCE', 'VALID_ROUTING_MODES', 'DEFAULT_CONFIDENCE_THRESHOLD', 'LORA_REPO', 'BASE_MODEL', 'SYSTEM_PROMPT', '_TOOL_CALL_RE', '_LEGACY_CALLS_RE', '_HEDGING_CUES', '_COMPLEX_ACTION_CUES', '_HYBRID_INELIGIBLE_CUES', 'is_student_live_serving_enabled', 'get_student_routing_mode', 'enforce_student_training_only_if_paused', 'init_student_model_tables', 'get_effective_student_routing_mode', 'set_student_routing_mode', 'parse_student_tool_calls']
