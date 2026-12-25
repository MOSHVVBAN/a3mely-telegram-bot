"""Lightweight SQLite API Usage Tracker & Instant Admin Error Notifier for A3MELY.

Tracks per-API call counts, error counts, and latencies (Gemini, Groq, OpenRouter,
Gemini Live, Gemini Vision, Gemini TTS, Groq Whisper STT, Edge TTS, Web Chat, etc.)
and pushes instant Web + Telegram notifications to admins whenever an error occurs.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("a3mely.api_usage")

_DB_PATH = Path(os.getenv("A3MELY_DB_PATH", str(Path(__file__).resolve().parent.parent / "a3mely.db")))
_INITIALIZED_DBS: set[str] = set()
_TG_ERR_DEDUP: dict[str, float] = {}


def _db() -> sqlite3.Connection:
    db_str = str(_DB_PATH)
    conn = sqlite3.connect(db_str, timeout=5.0)
    conn.row_factory = sqlite3.Row
    if db_str not in _INITIALIZED_DBS:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                ok INTEGER NOT NULL DEFAULT 1,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                detail TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_usage_time ON api_usage_logs(created_at DESC, provider)")
        conn.commit()
        _INITIALIZED_DBS.add(db_str)
    return conn


def record_api_call(
    provider: str,
    *,
    ok: bool = True,
    latency_ms: int = 0,
    detail: str = "",
) -> None:
    """Record a single external/internal API call (never raises)."""
    clean_prov = (provider or "").strip()[:48]
    if not clean_prov:
        return
    now = time.time()
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO api_usage_logs (provider, ok, latency_ms, detail, created_at) VALUES (?, ?, ?, ?, ?)",
                (clean_prov, 1 if ok else 0, max(0, int(latency_ms)), str(detail or "")[:200], now),
            )
            if int(now) % 25 == 0:
                conn.execute("DELETE FROM api_usage_logs WHERE created_at < ?", (now - 14 * 86400,))
            conn.commit()
    except Exception:
        pass


def get_api_usage_summary() -> dict[str, Any]:
    """Return 24h and 7d usage breakdown per API provider."""
    now = time.time()
    cut_24h = now - 86400
    cut_7d = now - 7 * 86400
    try:
        with _db() as conn:
            rows = conn.execute(
                """
                SELECT
                    provider,
                    SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS calls_24h,
                    SUM(CASE WHEN created_at >= ? AND ok = 1 THEN 1 ELSE 0 END) AS ok_24h,
                    SUM(CASE WHEN created_at >= ? AND ok = 0 THEN 1 ELSE 0 END) AS err_24h,
                    AVG(CASE WHEN created_at >= ? AND latency_ms > 0 THEN latency_ms END) AS avg_ms,
                    COUNT(*) AS calls_7d
                FROM api_usage_logs
                WHERE created_at >= ?
                GROUP BY provider
                ORDER BY calls_24h DESC, calls_7d DESC
                LIMIT 25
                """,
                (cut_24h, cut_24h, cut_24h, cut_24h, cut_7d),
            ).fetchall()
            providers = [
                {
                    "provider": str(r["provider"]),
                    "calls_24h": int(r["calls_24h"] or 0),
                    "ok_24h": int(r["ok_24h"] or 0),
                    "err_24h": int(r["err_24h"] or 0),
                    "avg_ms": int(round(float(r["avg_ms"] or 0))),
                    "calls_7d": int(r["calls_7d"] or 0),
                }
                for r in rows
            ]
            return {
                "providers": providers,
                "total_calls_24h": sum(p["calls_24h"] for p in providers),
                "total_errors_24h": sum(p["err_24h"] for p in providers),
                "total_calls_7d": sum(p["calls_7d"] for p in providers),
            }
    except Exception:
        return {"providers": [], "total_calls_24h": 0, "total_errors_24h": 0, "total_calls_7d": 0}


def get_admin_user_ids() -> list[int]:
    """Collect all admin user IDs (env OWNER_USER_ID/ADMIN_USER_IDS + immutable web admin account)."""
    ids: set[int] = set()
    raw = os.getenv("OWNER_USER_ID", "") + "," + os.getenv("ADMIN_USER_IDS", "")
    for part in raw.split(","):
        s = part.strip()
        if s.isdigit():
            ids.add(int(s))
    try:
        from core.web_auth import IMMUTABLE_ADMIN_EMAIL

        with _db() as conn:
            row = conn.execute(
                "SELECT user_id FROM web_auth_users WHERE lower(email) = lower(?) LIMIT 1",
                (IMMUTABLE_ADMIN_EMAIL,),
            ).fetchone()
            if row and row[0]:
                ids.add(int(row[0]))
    except Exception:
        pass
    return sorted(ids)


def notify_admins_of_error(source: str, detail: str = "", *, user_id: int = 0) -> None:
    """Push an instant Web App OS notification + optional Telegram alert to admins (5-min dedup)."""
    clean_src = (source or "error").strip()[:80]
    clean_det = (detail or "").strip()[:240]
    admins = get_admin_user_ids()
    if not admins:
        return

    body_text = f"{clean_src}" + (f" — {clean_det[:160]}" if clean_det else "")
    if user_id:
        body_text += f" (user:{user_id})"

    # 1. Enqueue Web App proactive OS notification for every admin UID (5-min dedup)
    try:
        from features.proactive_alerts_store import enqueue_proactive_alert

        for aid in admins:
            enqueue_proactive_alert(
                aid,
                kind="admin_error",
                title="تنبيه خطأ في A3MELY",
                body=body_text[:340],
                dedup_key=f"adm_err:{clean_src[:60]}",
                dedup_hours=0.08,  # ~5 minutes
            )
    except Exception:
        pass

    # 2. Optional instant Telegram alert to OWNER_USER_ID if bot loop is live
    owner_raw = os.getenv("OWNER_USER_ID", "").strip()
    if not owner_raw.isdigit():
        return
    now = time.time()
    last_sent = _TG_ERR_DEDUP.get(clean_src, 0.0)
    if now - last_sent < 300.0:
        return
    _TG_ERR_DEDUP[clean_src] = now
    try:
        import sys

        app_mod = sys.modules.get("app")
        state = getattr(app_mod, "STATE", None) if app_mod else None
        bot = state.get("bot") if isinstance(state, dict) else None
        loop = state.get("loop") if isinstance(state, dict) else None
        if bot is not None and loop is not None and loop.is_running():
            msg_txt = f"⚠️ تنبيه خطأ في A3MELY\n• المصدر: {clean_src}\n• التفاصيل: {clean_det or 'غير محدد'}"
            if user_id:
                msg_txt += f"\n• المستخدم: {user_id}"
            asyncio.run_coroutine_threadsafe(bot.send_message(chat_id=int(owner_raw), text=msg_txt[:900]), loop)
    except Exception:
        pass
