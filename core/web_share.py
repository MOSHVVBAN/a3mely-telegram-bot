"""SQLite store for shareable read-only Web App conversations (`/api/web/share`)."""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"


def _share_db() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_shared_threads (
            share_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            messages_json TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    return conn


def create_shared_thread(title: str, messages: list[dict[str, Any]]) -> str:
    """Persist a sanitized read-only snapshot of a conversation and return its `share_id`."""
    share_id = secrets.token_urlsafe(8)
    clean_title = (title or "محادثة A3MELY").strip()[:80]
    clean_msgs: list[dict[str, str]] = []
    for m in (messages or [])[-50:]:
        if not isinstance(m, dict):
            continue
        role = "user" if str(m.get("role", "")).lower() == "user" else "model"
        content = str(m.get("content") or "").strip()[:12000]
        if content:
            clean_msgs.append({"role": role, "content": content})
    with _share_db() as conn:
        conn.execute(
            "INSERT INTO web_shared_threads (share_id, title, messages_json, created_at) VALUES (?, ?, ?, ?)",
            (share_id, clean_title, json.dumps(clean_msgs, ensure_ascii=False), time.time()),
        )
        conn.commit()
    return share_id


def get_shared_thread(share_id: str) -> dict[str, Any] | None:
    """Fetch a shared conversation snapshot by `share_id`."""
    clean_id = (share_id or "").strip()[:32]
    if not clean_id:
        return None
    try:
        with _share_db() as conn:
            row = conn.execute(
                "SELECT title, messages_json, created_at FROM web_shared_threads WHERE share_id = ?",
                (clean_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "share_id": clean_id,
                "title": str(row[0] or "محادثة A3MELY"),
                "messages": json.loads(row[1] or "[]"),
                "created_at": float(row[2] or 0),
            }
    except Exception:
        return None
