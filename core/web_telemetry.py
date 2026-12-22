"""Lightweight SQLite Telemetry, Error Tracking & Feature Flags for A3MELY Web App."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"

DEFAULT_FEATURE_FLAGS: dict[str, tuple[str, bool]] = {
    "camera_lens": ("الكاميرا الذكية (Smart Lens)", True),
    "voice_input": ("الإدخال الصوتي", True),
    "proactive_alerts": ("المبادرة والإشعارات", True),
    "pdf_export": ("تصدير ومعاينة PDF", True),
    "excel_export": ("تصدير جداول Excel", True),
    "add_to_tasks": ("تحويل الخطط لمهام", True),
    "web_search_sources": ("عرض المصادر", True),
    "share_chat": ("مشاركة المحادثات", True),
}


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_feature_flags (
            flag_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_telemetry_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 0,
            event_type TEXT NOT NULL,
            name TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL
        )
        """
    )
    now = time.time()
    for k, (lbl, default_on) in DEFAULT_FEATURE_FLAGS.items():
        conn.execute(
            "INSERT OR IGNORE INTO web_feature_flags (flag_key, label, enabled, updated_at) VALUES (?, ?, ?, ?)",
            (k, lbl, 1 if default_on else 0, now),
        )
    return conn


def get_feature_flags() -> dict[str, bool]:
    try:
        with _db() as conn:
            rows = conn.execute("SELECT flag_key, enabled FROM web_feature_flags").fetchall()
            out = {k: v[1] for k, v in DEFAULT_FEATURE_FLAGS.items()}
            for r in rows:
                out[str(r["flag_key"])] = bool(r["enabled"])
            return out
    except Exception:
        return {k: v[1] for k, v in DEFAULT_FEATURE_FLAGS.items()}


def list_feature_flags_detailed() -> list[dict[str, Any]]:
    try:
        with _db() as conn:
            rows = conn.execute(
                "SELECT flag_key, label, enabled, updated_at FROM web_feature_flags ORDER BY flag_key"
            ).fetchall()
            return [
                {
                    "key": str(r["flag_key"]),
                    "label": str(r["label"]),
                    "enabled": bool(r["enabled"]),
                    "updated_at": float(r["updated_at"]),
                }
                for r in rows
            ]
    except Exception:
        return [
            {"key": k, "label": lbl, "enabled": en, "updated_at": 0.0}
            for k, (lbl, en) in DEFAULT_FEATURE_FLAGS.items()
        ]


def set_feature_flag(flag_key: str, enabled: bool) -> bool:
    key = (flag_key or "").strip()[:64]
    if not key:
        return False
    now = time.time()
    lbl = DEFAULT_FEATURE_FLAGS.get(key, (key, True))[0]
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO web_feature_flags (flag_key, label, enabled, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(flag_key) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at
            """,
            (key, lbl, 1 if enabled else 0, now),
        )
        conn.commit()
    return True


def record_telemetry_batch(user_id: int, events: list[dict[str, Any]]) -> int:
    if not events:
        return 0
    now = time.time()
    rows: list[tuple[int, str, str, str, float]] = []
    for ev in events[:40]:
        if not isinstance(ev, dict):
            continue
        etype = str(ev.get("type") or "click")[:24]
        name = str(ev.get("name") or "")[:80].strip()
        detail = str(ev.get("detail") or "")[:300].strip()
        if not name:
            continue
        rows.append((int(user_id), etype, name, detail, now))
    if not rows:
        return 0
    with _db() as conn:
        conn.executemany(
            "INSERT INTO web_telemetry_events (user_id, event_type, name, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        # Keep DB lean: prune telemetry older than 14 days
        conn.execute("DELETE FROM web_telemetry_events WHERE created_at < ?", (now - 14 * 86400,))
        conn.commit()
    return len(rows)


def get_telemetry_summary(limit_errors: int = 20) -> dict[str, Any]:
    with _db() as conn:
        top_clicks = conn.execute(
            "SELECT name, COUNT(*) AS hits FROM web_telemetry_events "
            "WHERE event_type = 'click' GROUP BY name ORDER BY hits DESC LIMIT 15"
        ).fetchall()
        recent_errors = conn.execute(
            "SELECT user_id, name, detail, created_at FROM web_telemetry_events "
            "WHERE event_type = 'error' ORDER BY id DESC LIMIT ?",
            (int(limit_errors),),
        ).fetchall()
        return {
            "flags": list_feature_flags_detailed(),
            "top_clicks": [{"name": r["name"], "hits": int(r["hits"])} for r in top_clicks],
            "recent_errors": [dict(r) for r in recent_errors],
        }
