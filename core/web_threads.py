"""Cloud-synced Web App conversation threads in SQLite (`web_user_threads`).

Keeps Laptop and Mobile Web App conversations synchronized for the same Telegram-linked
`user_id`, while stripping heavy >48KB base64 media blobs so sync stays sub-50ms.
"""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from core.thread_titles import sanitize_thread_title

_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"
_URL_RE = re.compile(r"https?://\S+", re.I)


_TITLE_FILLER_RE = re.compile(
    r"^(?:أنا|انا)?\s*(?:عايزك|عايز|محتاجك|محتاج|ممكن|لو سمحت|من فضلك|يا اعملي|اعملي|اعمل|قولي|قوللي|ابعتلي|هاتلي|اشرحلي|لخصلي)\s+",
    re.I,
)


def _trim_title_clean(text: str, max_len: int = 28) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip('"\'«».:،-؟?! ')
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].strip('"\'«».:،-؟?! ')
    return cut if len(cut) >= 8 else s[:max_len].strip()


def _fallback_thread_title(user_msg: str, attached_label: str = "") -> str:
    if attached_label:
        stem = Path(attached_label).stem.replace("_", " ").replace("-", " ").strip()
        if stem:
            return _trim_title_clean(f"ملف {stem}", 28)
    raw = _URL_RE.sub("", (user_msg or "").strip())
    raw = re.sub(r"\[محتوى الملف المرفق:[^\]]*\]", "", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" .,:-؟?!")
    for _ in range(2):
        raw = _TITLE_FILLER_RE.sub("", raw).strip()
    if not raw:
        return "محادثة جديدة"
    words = raw.split()[:4]
    return _trim_title_clean(" ".join(words), 28) or "محادثة جديدة"


def _generate_title_groq_sync(user_msg: str, reply: str, attached_label: str = "") -> str:
    try:
        from core.groq_client import groq_chat_sync

        ctx = f"User: {user_msg[:450]}\n"
        if attached_label:
            ctx += f"Attached file: {attached_label}\n"
        if reply:
            ctx += f"Assistant: {reply[:300]}\n"
        ans = (
            groq_chat_sync(
                user_prompt=ctx,
                system_prompt=(
                    "Write an ultra-concise, meaningful conversation title (2 to 4 words MAX, strictly under 26 characters) "
                    "matching the user's language (natural Arabic for Arabic/bilingual chats). "
                    "NEVER copy conversational filler like 'أنا عايزك' or 'ممكن'. "
                    "NO quotes, NO emojis, NO URLs, NO trailing punctuation, NO prefixes like 'Title:'. "
                    "Summarize the core subject cleanly so it fits inside a narrow sidebar without truncation."
                ),
                model=None,
                temperature=0.2,
                max_tokens=20,
                record_trace=False,
            )
            or ""
        ).strip().strip('"\'«».:،-؟?! ')
        ans = _trim_title_clean(ans, 28)
        if 2 <= len(ans) <= 28:
            return ans
    except Exception:
        pass
    return _fallback_thread_title(user_msg, attached_label)


async def generate_smart_thread_title(user_msg: str, reply: str = "", attached_label: str = "") -> str:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_generate_title_groq_sync, user_msg, reply, attached_label),
            timeout=3.5,
        )
    except Exception:
        return _fallback_thread_title(user_msg, attached_label)


def _threads_db() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_user_threads (
            user_id INTEGER NOT NULL,
            thread_id TEXT NOT NULL,
            title TEXT NOT NULL,
            messages_json TEXT NOT NULL,
            updated_at REAL NOT NULL,
            pinned INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            deleted_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, thread_id)
        )
        """
    )
    # Safe lightweight migration for pre-existing tables
    for col_def in (
        "ALTER TABLE web_user_threads ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE web_user_threads ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE web_user_threads ADD COLUMN deleted_at REAL NOT NULL DEFAULT 0",
    ):
        try:
            conn.execute(col_def)
        except Exception:
            pass
    return conn


def _compact_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in (messages or [])[-60:]:
        if not isinstance(m, dict):
            continue
        item = {
            "role": "user" if str(m.get("role", "")).lower() == "user" else "model",
            "content": str(m.get("content") or "")[:14000],
            "ts": int(m.get("ts") or time.time() * 1000),
        }
        if m.get("reaction"):
            item["reaction"] = str(m["reaction"])[:12]
        if isinstance(m.get("cards"), list) and m["cards"]:
            item["cards"] = m["cards"][:6]
        if isinstance(m.get("polls"), list) and m["polls"]:
            item["polls"] = m["polls"][:10]
        if isinstance(m.get("files"), list) and m["files"]:
            item["files"] = [
                {k: v for k, v in f.items() if k != "data_url" or len(str(v or "")) <= 48000}
                for f in m["files"][:4]
                if isinstance(f, dict)
            ]
        if isinstance(m.get("images"), list) and m["images"]:
            item["images"] = [
                {k: v for k, v in im.items() if k != "data_url" or len(str(v or "")) <= 48000}
                for im in m["images"][:4]
                if isinstance(im, dict)
            ]
        out.append(item)
    return out


def list_user_threads(user_id: int, limit: int = 40) -> list[dict[str, Any]]:
    try:
        with _threads_db() as conn:
            rows = conn.execute(
                "SELECT thread_id, title, messages_json, updated_at, COALESCE(pinned, 0), COALESCE(archived, 0) "
                "FROM web_user_threads WHERE user_id = ? AND COALESCE(deleted_at, 0) = 0 "
                "ORDER BY COALESCE(pinned, 0) DESC, updated_at DESC LIMIT ?",
                (int(user_id), int(limit)),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for tid, title, mjson, uat, pinned, archived in rows:
                try:
                    msgs = json.loads(mjson or "[]")
                except Exception:
                    msgs = []
                out.append(
                    {
                        "id": str(tid),
                        "title": sanitize_thread_title(str(title or "محادثة")),
                        "messages": msgs,
                        "updatedAt": int(float(uat or 0) * 1000) if float(uat or 0) < 1e12 else int(float(uat or 0)),
                        "pinned": bool(pinned),
                        "archived": bool(archived),
                    }
                )
            return out
    except Exception:
        return []


def list_deleted_thread_ids(user_id: int, limit: int = 120) -> list[str]:
    """Return recently deleted thread IDs (tombstones) so other devices/tabs prune them cleanly."""
    try:
        with _threads_db() as conn:
            rows = conn.execute(
                "SELECT thread_id FROM web_user_threads "
                "WHERE user_id = ? AND COALESCE(deleted_at, 0) > 0 "
                "ORDER BY deleted_at DESC LIMIT ?",
                (int(user_id), int(limit)),
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]
    except Exception:
        return []


def upsert_user_thread(
    user_id: int,
    thread_id: str,
    title: str,
    messages: list[dict[str, Any]],
    updated_at: float | int = 0,
    pinned: bool = False,
    archived: bool = False,
    from_bulk_merge: bool = False,
) -> None:
    tid = (thread_id or "").strip()[:64]
    if not tid:
        return
    uat = float(updated_at or time.time())
    if uat > 1e12:
        uat = uat / 1000.0
    clean_title = sanitize_thread_title(title or "محادثة جديدة", max_len=60)
    compact = _compact_messages(messages)
    with _threads_db() as conn:
        existing = conn.execute(
            "SELECT COALESCE(deleted_at, 0) FROM web_user_threads WHERE user_id = ? AND thread_id = ?",
            (int(user_id), tid),
        ).fetchone()
        if existing and float(existing[0] or 0) > 0:
            # Never resurrect a deleted thread via stale bulk_merge or older client state
            if from_bulk_merge or uat <= float(existing[0]):
                return
        conn.execute(
            """
            INSERT INTO web_user_threads (user_id, thread_id, title, messages_json, updated_at, pinned, archived, deleted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT(user_id, thread_id) DO UPDATE SET
                title = excluded.title,
                messages_json = excluded.messages_json,
                updated_at = excluded.updated_at,
                pinned = excluded.pinned,
                archived = excluded.archived,
                deleted_at = 0
            """,
            (
                int(user_id),
                tid,
                clean_title,
                json.dumps(compact, ensure_ascii=False),
                uat,
                1 if pinned else 0,
                1 if archived else 0,
            ),
        )
        conn.commit()


def update_thread_title(user_id: int, thread_id: str, title: str) -> bool:
    """Update a thread's title in DB with strict Markdown sanitization."""
    tid = (thread_id or "").strip()[:64]
    clean = sanitize_thread_title(title, max_len=60)
    if not tid or not clean:
        return False
    try:
        with _threads_db() as conn:
            conn.execute(
                "UPDATE web_user_threads SET title = ?, updated_at = ? WHERE user_id = ? AND thread_id = ? AND COALESCE(deleted_at, 0) = 0",
                (clean, time.time(), int(user_id), tid),
            )
            conn.commit()
        return True
    except Exception:
        return False


def delete_user_thread(user_id: int, thread_id: str) -> None:
    tid = (thread_id or "").strip()[:64]
    if not tid:
        return
    now = time.time()
    with _threads_db() as conn:
        conn.execute(
            """
            INSERT INTO web_user_threads (user_id, thread_id, title, messages_json, updated_at, pinned, archived, deleted_at)
            VALUES (?, ?, '', '[]', ?, 0, 0, ?)
            ON CONFLICT(user_id, thread_id) DO UPDATE SET
                messages_json = '[]',
                pinned = 0,
                archived = 0,
                updated_at = excluded.updated_at,
                deleted_at = excluded.deleted_at
            """,
            (int(user_id), tid, now, now),
        )
        # Prune very old tombstones (> 30 days)
        conn.execute(
            "DELETE FROM web_user_threads WHERE user_id = ? AND deleted_at > 0 AND deleted_at < ?",
            (int(user_id), now - 30 * 86400),
        )
        conn.commit()


def append_model_reply_to_thread(
    user_id: int,
    thread_id: str,
    content: str,
    payload: dict[str, Any] | None = None,
) -> bool:
    """Persist a completed model reply directly to the cloud thread so refreshes never lose in-flight work."""
    tid = (thread_id or "").strip()[:64]
    if not tid:
        return False
    try:
        with _threads_db() as conn:
            row = conn.execute(
                "SELECT title, messages_json FROM web_user_threads WHERE user_id = ? AND thread_id = ?",
                (int(user_id), tid),
            ).fetchone()
            if not row:
                return False
            title, mjson = row
            try:
                msgs = json.loads(mjson or "[]")
            except Exception:
                msgs = []
            if not isinstance(msgs, list):
                msgs = []
            # Avoid duplicate append if the client already synced the reply
            if msgs and msgs[-1].get("role") == "model" and (msgs[-1].get("content") or "").strip() == (content or "").strip():
                return False
            p = payload or {}
            msgs.append(
                {
                    "role": "model",
                    "content": str(content or "")[:14000],
                    "images": p.get("images") or [],
                    "files": p.get("files") or [],
                    "polls": p.get("polls") or [],
                    "cards": p.get("cards") or [],
                    "ts": int(time.time() * 1000),
                }
            )
            now_ts = time.time()
            conn.execute(
                "UPDATE web_user_threads SET messages_json = ?, updated_at = ? WHERE user_id = ? AND thread_id = ?",
                (json.dumps(_compact_messages(msgs), ensure_ascii=False), now_ts, int(user_id), tid),
            )
            conn.commit()
            return True
    except Exception:
        return False
