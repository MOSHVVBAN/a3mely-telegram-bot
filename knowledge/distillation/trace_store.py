"""Async + sync SQLite storage for API teacher trajectories (`training_traces`)."""
import json
import logging
import re
import sqlite3
from pathlib import Path

from core.db import get_db

_DB_PATH = Path(__file__).resolve().parents[2] / "a3mely.db"

_PII_PATTERNS = (
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[EMAIL]"),
    (re.compile(r"\b(?:\+?20|0)?1[0125]\d{8}\b"), "[PHONE]"),
    (re.compile(r"\b(?:sk-|AIza|hf_|gsk_)[A-Za-z0-9_\-]{12,}\b"), "[SECRET]"),
)


def _sanitize_text(text: str, max_len: int = 3500) -> str:
    s = (text or "").strip()[:max_len]
    for pattern, repl in _PII_PATTERNS:
        s = pattern.sub(repl, s)
    return s


async def init_training_traces_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS training_traces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            model_name TEXT NOT NULL DEFAULT '',
            system_hint TEXT NOT NULL DEFAULT '',
            user_prompt TEXT NOT NULL,
            tool_calls_json TEXT NOT NULL DEFAULT '[]',
            assistant_reply TEXT NOT NULL,
            quality_score INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_traces_source_created ON training_traces(source, created_at)"
    )
    await db.commit()


async def record_training_trace(
    source: str,
    user_prompt: str,
    assistant_reply: str,
    tool_calls: list | None = None,
    model_name: str = "",
    system_hint: str = "",
    quality_score: int = 1,
) -> None:
    """Safely record a successful teacher trajectory for future LoRA distillation."""
    clean_prompt = _sanitize_text(user_prompt, 2000)
    clean_reply = _sanitize_text(assistant_reply, 3500)
    if not clean_prompt or not clean_reply or clean_reply == "__SILENT__":
        return
    # NEVER store user credentials/passwords in training_traces!
    low_p = clean_prompt.lower()
    if any(k in low_p for k in ("باسورد", "باسوورد", "كلمة السر", "كلمه السر", "password", "pass:")):
        return
    if any("login_and_browse_website" in str(c) or "secure_website_login_and_read" in str(c) for c in (tool_calls or [])):
        return
    try:
        tools_json = json.dumps(tool_calls or [], ensure_ascii=False, default=str)[:4000]
        db = await get_db()
        await db.execute(
            """
            INSERT INTO training_traces
            (source, model_name, system_hint, user_prompt, tool_calls_json, assistant_reply, quality_score)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source[:32],
                model_name[:80],
                _sanitize_text(system_hint, 600),
                clean_prompt,
                tools_json,
                clean_reply,
                int(quality_score),
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Skipping training trace insert", exc_info=True)


def record_groq_trace_sync(
    user_prompt: str,
    assistant_reply: str,
    model_name: str = "",
    system_prompt: str = "",
) -> None:
    """Lightweight sync recorder used inside `core/groq_client.py`."""
    clean_prompt = _sanitize_text(user_prompt, 2000)
    clean_reply = _sanitize_text(assistant_reply, 4000)
    if not clean_prompt or not clean_reply or not _DB_PATH.exists():
        return
    try:
        conn = sqlite3.connect(str(_DB_PATH), timeout=3.0)
        try:
            conn.execute(
                """
                INSERT INTO training_traces
                (source, model_name, system_hint, user_prompt, tool_calls_json, assistant_reply, quality_score)
                VALUES ('groq', ?, ?, ?, '[]', ?, 1)
                """,
                (model_name[:80], _sanitize_text(system_prompt, 600), clean_prompt, clean_reply),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logging.debug("Skipping sync groq trace insert", exc_info=True)


async def get_trace_stats() -> dict[str, int]:
    db = await get_db()
    stats: dict[str, int] = {"total": 0, "gemini_tool": 0, "gemini_chat": 0, "groq": 0}
    async with db.execute("SELECT source, COUNT(*) FROM training_traces GROUP BY source") as cur:
        async for src, cnt in cur:
            stats[src] = int(cnt)
            stats["total"] += int(cnt)
    return stats
