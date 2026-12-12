"""Persistent SQLite storage for A3MELY PC Screen Co-Pilot & Smart Clipboard sessions."""
from __future__ import annotations

from typing import Any

from core.db import get_db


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
