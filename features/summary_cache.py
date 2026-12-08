"""Self-Learning Summary Cache for YouTube videos.
1. Caches every video summary in SQLite by video_id (0 API on repeat requests).
2. Feeds the learned video topic & summary into the local FTS5 Knowledge Base
   so future questions on the same topic are answered locally at 0 API cost."""
import logging
import re

from core.db import get_db
from knowledge import store_knowledge_entry

_VIDEO_ID_RE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))([\w-]{11})")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def extract_video_id(url: str) -> str | None:
    m = _VIDEO_ID_RE.search(url or "")
    return m.group(1) if m else None


async def init_summary_cache_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS video_summaries (
            video_id TEXT PRIMARY KEY,
            title TEXT DEFAULT '',
            summary TEXT NOT NULL,
            hits INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


async def get_cached_video_summary(video_id: str) -> str | None:
    if not video_id:
        return None
    db = await get_db()
    cur = await db.execute(
        "SELECT summary FROM video_summaries WHERE video_id = ?",
        (video_id,),
    )
    row = await cur.fetchone()
    if not row:
        return None
    await db.execute(
        "UPDATE video_summaries SET hits = hits + 1 WHERE video_id = ?",
        (video_id,),
    )
    await db.commit()
    return row["summary"]


def _extract_topic_from_summary(summary: str) -> str:
    """Pull the video topic line so the FTS5 brain can index it as a general knowledge Q&A."""
    plain = _HTML_TAG_RE.sub("", summary)
    for line in plain.splitlines():
        s = line.strip()
        if "عنوان وموضوع الفيديو" in s or "ملخص فيديو يوتيوب:" in s:
            parts = s.split(":", 1)
            if len(parts) == 2 and len(parts[1].strip()) >= 8:
                return parts[1].strip()
    return ""


async def save_video_summary_and_learn(video_id: str, summary: str) -> None:
    """Persist summary in SQLite and teach the local FTS5 brain the topic."""
    if not video_id or not summary:
        return
    topic = _extract_topic_from_summary(summary)
    db = await get_db()
    await db.execute(
        """
        INSERT INTO video_summaries (video_id, title, summary, hits)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(video_id) DO UPDATE SET title=excluded.title, summary=excluded.summary
        """,
        (video_id, topic, summary),
    )
    await db.commit()

    # Teach the local FTS5 Knowledge Base so future questions on this topic cost 0 API
    if topic:
        try:
            plain_answer = _HTML_TAG_RE.sub("", summary).strip()
            await store_knowledge_entry(topic, plain_answer)
        except Exception:
            logging.debug("Skipping FTS5 indexing for video %s", video_id)
