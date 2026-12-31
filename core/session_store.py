"""Persistent SQLite Session Store for interactive multi-step user sessions
(Flashcards decks, Images-to-PDF collector, PDF Merger collector).
Prevents user progress loss when the server or Hugging Face Space restarts!
"""
from __future__ import annotations

import base64
import json
import sqlite3
import time
from pathlib import Path

import core.db as _core_db
from core.db import get_db

SESSION_TTL_SEC = 24 * 3600


async def init_user_sessions_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_sessions (
            user_id INTEGER NOT NULL,
            session_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (user_id, session_type)
        )
        """
    )
    await db.commit()


def _sync_conn() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_core_db.DB_PATH, timeout=5.0)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_sessions (
            user_id INTEGER NOT NULL,
            session_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (user_id, session_type)
        )
        """
    )
    return conn


def save_session_sync(user_id: int, session_type: str, data: dict) -> None:
    """Persist JSON-serializable session state synchronously (safe for both sync & async callers)."""
    conn = None
    try:
        conn = _sync_conn()
        with conn:
            conn.execute(
                """
                INSERT INTO user_sessions (user_id, session_type, payload_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, session_type) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (user_id, session_type, json.dumps(data, ensure_ascii=False), int(time.time())),
            )
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def load_session_sync(user_id: int, session_type: str) -> dict | None:
    """Load unexpired session state from SQLite synchronously."""
    conn = None
    try:
        conn = _sync_conn()
        with conn:
            row = conn.execute(
                "SELECT payload_json, updated_at FROM user_sessions WHERE user_id = ? AND session_type = ?",
                (user_id, session_type),
            ).fetchone()
            if not row:
                return None
            if int(time.time()) - int(row[1]) > SESSION_TTL_SEC:
                conn.execute(
                    "DELETE FROM user_sessions WHERE user_id = ? AND session_type = ?",
                    (user_id, session_type),
                )
                return None
            return json.loads(row[0])
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def delete_session_sync(user_id: int, session_type: str) -> None:
    conn = None
    try:
        conn = _sync_conn()
        with conn:
            conn.execute(
                "DELETE FROM user_sessions WHERE user_id = ? AND session_type = ?",
                (user_id, session_type),
            )
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def encode_bytes_list(items: list[bytes]) -> list[str]:
    return [base64.b64encode(b).decode("ascii") for b in items]


def decode_bytes_list(items: list[str]) -> list[bytes]:
    out: list[bytes] = []
    for s in items:
        try:
            out.append(base64.b64decode(s))
        except Exception:
            pass
    return out
