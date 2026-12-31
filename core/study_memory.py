"""Persistent cross-meeting study weak-points memory (SQLite, per authenticated user).

Allows the Live Study Room tutor to remember concepts a student struggled with or
missed during an oral quiz, and gently follow up on them in the next meeting.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

_DB_PATH = Path(os.getenv("A3MELY_DB_PATH", str(Path(__file__).resolve().parent.parent / "a3mely.db")))
_INITIALIZED_DBS: set[str] = set()


def _conn() -> Any:
    from core.db_pg_sync import get_sync_db
    db_str = str(_DB_PATH)
    con = get_sync_db(_DB_PATH, timeout=10.0)
    con.row_factory = sqlite3.Row
    if db_str not in _INITIALIZED_DBS:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS study_weak_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                topic TEXT NOT NULL DEFAULT '',
                concept TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                hits INTEGER NOT NULL DEFAULT 1,
                mastered INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_study_wp_user ON study_weak_points(user_id, mastered, updated_at DESC)"
        )
        con.commit()
        _INITIALIZED_DBS.add(db_str)
    return con


def record_weak_point(user_id: int, concept: str, *, topic: str = "", note: str = "") -> dict[str, Any]:
    clean_concept = (concept or "").strip()[:140]
    if not clean_concept:
        return {"ok": False}
    clean_topic = (topic or "").strip()[:140]
    clean_note = (note or "").strip()[:320]
    now = int(time.time())

    with _conn() as con:
        row = con.execute(
            "SELECT id, hits FROM study_weak_points WHERE user_id = ? AND lower(concept) = lower(?) LIMIT 1",
            (int(user_id), clean_concept),
        ).fetchone()
        if row:
            new_hits = int(row["hits"]) + 1
            con.execute(
                """
                UPDATE study_weak_points
                SET hits = ?, mastered = 0, note = COALESCE(NULLIF(?, ''), note),
                    topic = COALESCE(NULLIF(?, ''), topic), updated_at = ?
                WHERE id = ?
                """,
                (new_hits, clean_note, clean_topic, now, int(row["id"])),
            )
            return {"ok": True, "concept": clean_concept, "hits": new_hits, "updated": True}
        con.execute(
            """
            INSERT INTO study_weak_points (user_id, topic, concept, note, hits, mastered, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, 0, ?, ?)
            """,
            (int(user_id), clean_topic, clean_concept, clean_note, now, now),
        )
    return {"ok": True, "concept": clean_concept, "hits": 1, "updated": False}


def mark_concept_mastered(user_id: int, concept: str) -> bool:
    clean_concept = (concept or "").strip()[:140]
    if not clean_concept:
        return False
    now = int(time.time())
    with _conn() as con:
        cur = con.execute(
            """
            UPDATE study_weak_points
            SET mastered = 1, updated_at = ?
            WHERE user_id = ? AND lower(concept) LIKE lower(?)
            """,
            (now, int(user_id), f"%{clean_concept}%"),
        )
        return cur.rowcount > 0


def get_recent_weak_points(user_id: int, *, limit: int = 5) -> list[dict[str, Any]]:
    with _conn() as con:
        rows = con.execute(
            """
            SELECT concept, topic, note, hits, updated_at
            FROM study_weak_points
            WHERE user_id = ? AND mastered = 0
            ORDER BY hits DESC, updated_at DESC
            LIMIT ?
            """,
            (int(user_id), max(1, min(15, int(limit)))),
        ).fetchall()
    return [dict(r) for r in rows]


def format_weak_points_for_prompt(user_id: int | None) -> str:
    if not user_id:
        return ""
    try:
        items = get_recent_weak_points(int(user_id), limit=5)
    except Exception:
        return ""
    if not items:
        return ""
    lines = ["\nنقاط استصعبها الطالب في جلسات سابقة (راجعها معاه بلطف في أول دقيقة لو مناسب):"]
    for it in items:
        note_part = f" — {it['note']}" if it.get("note") else ""
        lines.append(f"- {it['concept']} (تكررت {it['hits']}x){note_part}")
    lines.append(
        "لو الطالب جاوبها صح المرة دي أو فهمها كويس، استخدم أداة `mark_concept_mastered` عشان تتشال من قائمة المراجعة.\n"
    )
    return "\n".join(lines)
