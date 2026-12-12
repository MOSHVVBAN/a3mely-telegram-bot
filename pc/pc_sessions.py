"""Persistent SQLite schema migration and session storage for A3MELY PC Companion."""
from __future__ import annotations

import time
from typing import Any

from core.db import get_db

_PAIRED_PCS_DDL = """
CREATE TABLE IF NOT EXISTS paired_pcs (
    user_id INTEGER PRIMARY KEY,
    device_token TEXT UNIQUE NOT NULL,
    session_secret TEXT NOT NULL DEFAULT '',
    device_name TEXT DEFAULT 'Windows PC',
    os_name TEXT DEFAULT 'Windows',
    agent_version INTEGER DEFAULT 0,
    workspace_dir TEXT DEFAULT '',
    active_window TEXT DEFAULT '',
    clipboard_watch INTEGER DEFAULT 0,
    instant_drop_auto INTEGER DEFAULT 0,
    focus_until INTEGER DEFAULT 0,
    last_seen INTEGER DEFAULT 0,
    paired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_PC_PAIRING_CODES_DDL = """
CREATE TABLE IF NOT EXISTS pc_pairing_codes (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
)
"""

_PC_COPILOT_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS pc_copilot_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'screen',
    window_title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    suggested_text TEXT NOT NULL DEFAULT '',
    raw_content TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_PAIRED_PCS_MIGRATION_COLS: tuple[tuple[str, str], ...] = (
    ("session_secret", "TEXT NOT NULL DEFAULT ''"),
    ("device_name", "TEXT DEFAULT 'Windows PC'"),
    ("os_name", "TEXT DEFAULT 'Windows'"),
    ("agent_version", "INTEGER DEFAULT 0"),
    ("workspace_dir", "TEXT DEFAULT ''"),
    ("active_window", "TEXT DEFAULT ''"),
    ("clipboard_watch", "INTEGER DEFAULT 0"),
    ("instant_drop_auto", "INTEGER DEFAULT 0"),
    ("focus_until", "INTEGER DEFAULT 0"),
    ("last_seen", "INTEGER DEFAULT 0"),
    ("paired_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP"),
)


async def _table_columns(db, table_name: str) -> dict[str, dict[str, Any]]:
    rows = await (await db.execute(f"PRAGMA table_info({table_name})")).fetchall()
    return {str(r["name"]): dict(r) for r in rows}


async def ensure_pc_schema(db) -> None:
    """Create or safely migrate PC Companion tables (handles legacy `paired_pcs` from restored DBs)."""
    await db.execute(_PAIRED_PCS_DDL)
    cols = await _table_columns(db, "paired_pcs")
    has_device_token = "device_token" in cols
    uid_is_pk = bool(cols.get("user_id") and int(cols["user_id"].get("pk") or 0) == 1)

    if not has_device_token or not uid_is_pk:
        legacy_name = f"paired_pcs_legacy_{int(time.time())}"
        await db.execute(f"ALTER TABLE paired_pcs RENAME TO {legacy_name}")
        await db.execute(_PAIRED_PCS_DDL)
    else:
        for col_name, col_def in _PAIRED_PCS_MIGRATION_COLS:
            if col_name not in cols:
                try:
                    await db.execute(f"ALTER TABLE paired_pcs ADD COLUMN {col_name} {col_def}")
                except Exception:
                    pass

    await db.execute(_PC_PAIRING_CODES_DDL)
    code_cols = await _table_columns(db, "pc_pairing_codes")
    if not {"code", "user_id", "expires_at"}.issubset(code_cols.keys()):
        legacy_codes = f"pc_pairing_codes_legacy_{int(time.time())}"
        await db.execute(f"ALTER TABLE pc_pairing_codes RENAME TO {legacy_codes}")
        await db.execute(_PC_PAIRING_CODES_DDL)

    await db.execute(_PC_COPILOT_SESSIONS_DDL)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_pc_copilot_user ON pc_copilot_sessions(user_id, id DESC)"
    )
    await db.commit()


async def save_pc_copilot_session(
    user_id: int,
    *,
    source_type: str,
    window_title: str,
    summary: str,
    suggested_text: str,
    raw_content: str = "",
) -> int:
    from pc.pc_bridge import init_pc_tables

    await init_pc_tables()
    db = await get_db()
    cur = await db.execute(
        "INSERT INTO pc_copilot_sessions (user_id, source_type, window_title, summary, suggested_text, raw_content) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            int(user_id),
            source_type[:30],
            window_title[:160],
            summary[:1500],
            suggested_text[:2500],
            raw_content[:4000],
        ),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def get_pc_copilot_session(user_id: int, session_id: int) -> dict[str, Any] | None:
    from pc.pc_bridge import init_pc_tables

    await init_pc_tables()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT id, source_type, window_title, summary, suggested_text, raw_content "
            "FROM pc_copilot_sessions WHERE id = ? AND user_id = ?",
            (int(session_id), int(user_id)),
        )
    ).fetchone()
    return dict(row) if row else None
