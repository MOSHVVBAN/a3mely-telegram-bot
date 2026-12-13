"""SQLite persistence for in-flight Secure Login Portal sessions so server restarts resume them seamlessly."""
from __future__ import annotations

import logging
import time
from typing import Any

from core.db import get_db


async def init_pending_secure_logins_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_secure_logins (
            sid TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            site_label TEXT NOT NULL,
            login_url TEXT NOT NULL,
            target_url TEXT DEFAULT '',
            key_b64 TEXT NOT NULL,
            expires_at REAL NOT NULL,
            retry_depth INTEGER DEFAULT 0
        )
        """
    )
    await db.commit()


async def save_pending_secure_login(
    *,
    sid: str,
    user_id: int,
    chat_id: int,
    site_label: str,
    login_url: str,
    target_url: str,
    key_b64: str,
    expires_at: float,
    retry_depth: int = 0,
) -> None:
    try:
        db = await get_db()
        await db.execute(
            """
            INSERT OR REPLACE INTO pending_secure_logins
            (sid, user_id, chat_id, site_label, login_url, target_url, key_b64, expires_at, retry_depth)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, int(user_id), int(chat_id), site_label, login_url, target_url, key_b64, float(expires_at), int(retry_depth)),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed saving pending_secure_login %s", sid, exc_info=True)


async def delete_pending_secure_login(sid: str) -> None:
    try:
        db = await get_db()
        await db.execute("DELETE FROM pending_secure_logins WHERE sid = ?", (sid,))
        await db.commit()
    except Exception:
        logging.debug("Failed deleting pending_secure_login %s", sid, exc_info=True)


async def load_active_pending_secure_logins() -> list[dict[str, Any]]:
    try:
        now = time.time()
        db = await get_db()
        await db.execute("DELETE FROM pending_secure_logins WHERE expires_at <= ?", (now,))
        await db.commit()
        cur = await db.execute(
            "SELECT sid, user_id, chat_id, site_label, login_url, target_url, key_b64, expires_at, retry_depth "
            "FROM pending_secure_logins WHERE expires_at > ?",
            (now,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]
    except Exception:
        logging.debug("Failed loading pending_secure_logins", exc_info=True)
        return []
