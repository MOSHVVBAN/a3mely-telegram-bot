"""Async + sync SQLite storage for API teacher trajectories (`training_traces`)."""
import json
import logging
import re
import sqlite3
from pathlib import Path

from core.db import get_db
from knowledge.distillation.quality_filter import is_clean_training_example, normalize_tool_calls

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
) -> bool:
    """Safely validate and record a clean teacher trajectory for LoRA distillation."""
    norm_calls = normalize_tool_calls(tool_calls)
    ok, reason = is_clean_training_example(user_prompt, assistant_reply, norm_calls)
    if not ok:
        logging.debug("Rejected training trace (%s)", reason)
        return False

    clean_prompt = _sanitize_text(user_prompt, 2000)
    clean_reply = _sanitize_text(assistant_reply, 3500)
    if not clean_prompt or not clean_reply:
        return False

    try:
        tools_json = json.dumps(norm_calls, ensure_ascii=False, default=str)[:4000]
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
        return True
    except Exception:
        logging.debug("Skipping training trace insert", exc_info=True)
        return False


def record_groq_trace_sync(
    user_prompt: str,
    assistant_reply: str,
    model_name: str = "",
    system_prompt: str = "",
) -> bool:
    """Lightweight sync recorder used inside `core/groq_client.py` (gated by quality filter)."""
    ok, _ = is_clean_training_example(user_prompt, assistant_reply, [])
    if not ok or not _DB_PATH.exists():
        return False
    clean_prompt = _sanitize_text(user_prompt, 2000)
    clean_reply = _sanitize_text(assistant_reply, 4000)
    if not clean_prompt or not clean_reply:
        return False
    try:
        from core.db_pg_sync import get_sync_db
        conn = get_sync_db(_DB_PATH, timeout=3.0)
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
            return True
        finally:
            conn.close()
    except Exception:
        logging.debug("Skipping sync groq trace insert", exc_info=True)
        return False


async def purge_low_quality_traces() -> int:
    """Remove any historical error, hallucinated, or leaked traces from `training_traces`."""
    db = await get_db()
    bad_ids: list[int] = []
    cur = await db.execute(
        "SELECT id, user_prompt, tool_calls_json, assistant_reply FROM training_traces"
    )
    rows = await cur.fetchall()
    for row in rows:
        row_id, u_prompt, tc_json, reply = row[0], row[1], row[2], row[3]
        ok, _ = is_clean_training_example(u_prompt or "", reply or "", tc_json or "[]")
        if not ok:
            bad_ids.append(int(row_id))
    if not bad_ids:
        return 0
    for i in range(0, len(bad_ids), 200):
        chunk = bad_ids[i : i + 200]
        placeholders = ",".join("?" for _ in chunk)
        await db.execute(f"DELETE FROM training_traces WHERE id IN ({placeholders})", chunk)
    await db.commit()
    return len(bad_ids)


async def get_trace_stats() -> dict[str, int]:
    db = await get_db()
    stats: dict[str, int] = {
        "total": 0,
        "gemini_tool": 0,
        "gemini_chat": 0,
        "groq": 0,
        "regression_correction": 0,
    }
    cur = await db.execute("SELECT source, COUNT(*) FROM training_traces GROUP BY source")
    for row in await cur.fetchall():
        src, cnt = row[0], int(row[1])
        stats[src] = cnt
        stats["total"] += cnt
    return stats
