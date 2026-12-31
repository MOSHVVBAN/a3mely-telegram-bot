"""Universal Proactive Alerts, Daily Digest & Smart Follow-Up engine (SQLite).

100% user-agnostic: adapts dynamically to ANY user's real tasks, deadlines, reminders,
and monitored pages (zero hardcoded student/freelance/store scenarios).
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"


def _db() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS proactive_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            action_label TEXT NOT NULL DEFAULT '',
            action_prompt TEXT NOT NULL DEFAULT '',
            dedup_key TEXT NOT NULL DEFAULT '',
            delivered INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_digest_prefs (
            user_id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 1,
            time_hhmm TEXT NOT NULL DEFAULT '08:00',
            tz_name TEXT NOT NULL DEFAULT 'Africa/Cairo',
            last_sent_date TEXT NOT NULL DEFAULT ''
        )
        """
    )
    return conn


def enqueue_proactive_alert(
    user_id: int,
    *,
    kind: str,
    title: str,
    body: str,
    action_label: str = "",
    action_prompt: str = "",
    dedup_key: str = "",
    dedup_hours: float = 12.0,
) -> int | None:
    """Create a proactive alert once per `dedup_key` within `dedup_hours`."""
    now = time.time()
    with _db() as conn:
        if dedup_key:
            cutoff = now - (dedup_hours * 3600)
            exists = conn.execute(
                "SELECT id FROM proactive_alerts WHERE user_id = ? AND dedup_key = ? AND created_at > ?",
                (int(user_id), dedup_key[:120], cutoff),
            ).fetchone()
            if exists:
                return None
        cur = conn.execute(
            """
            INSERT INTO proactive_alerts
            (user_id, kind, title, body, action_label, action_prompt, dedup_key, delivered, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                int(user_id),
                kind[:32],
                title.strip()[:90],
                body.strip()[:350],
                action_label.strip()[:40],
                action_prompt.strip()[:280],
                dedup_key[:120],
                now,
            ),
        )
        conn.commit()
        alert_id = int(cur.lastrowid)
    try:
        from features.device_push_notifier import schedule_device_push_notification

        schedule_device_push_notification(int(user_id), title.strip()[:90], body.strip()[:280])
    except Exception:
        pass
    return alert_id


def list_pending_alerts(user_id: int, limit: int = 8) -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, kind, title, body, action_label, action_prompt, created_at "
            "FROM proactive_alerts WHERE user_id = ? AND delivered = 0 ORDER BY id DESC LIMIT ?",
            (int(user_id), int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]


def ack_alert(user_id: int, alert_id: int) -> bool:
    with _db() as conn:
        cur = conn.execute(
            "UPDATE proactive_alerts SET delivered = 1 WHERE user_id = ? AND id = ?",
            (int(user_id), int(alert_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def get_digest_prefs(user_id: int) -> dict[str, Any]:
    with _db() as conn:
        row = conn.execute(
            "SELECT enabled, time_hhmm, tz_name, last_sent_date FROM web_digest_prefs WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
        if not row:
            return {"enabled": False, "time_hhmm": "08:00", "tz_name": "Africa/Cairo", "last_sent_date": ""}
        return {
            "enabled": bool(row["enabled"]),
            "time_hhmm": str(row["time_hhmm"] or "08:00"),
            "tz_name": str(row["tz_name"] or "Africa/Cairo"),
            "last_sent_date": str(row["last_sent_date"] or ""),
        }


def save_digest_prefs(user_id: int, *, enabled: bool, time_hhmm: str = "08:00", tz_name: str = "Africa/Cairo") -> dict[str, Any]:
    clean_time = time_hhmm.strip()[:5]
    if len(clean_time) != 5 or ":" not in clean_time:
        clean_time = "08:00"
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO web_digest_prefs (user_id, enabled, time_hhmm, tz_name, last_sent_date)
            VALUES (?, ?, ?, ?, '')
            ON CONFLICT(user_id) DO UPDATE SET
                enabled = excluded.enabled,
                time_hhmm = excluded.time_hhmm,
                tz_name = excluded.tz_name
            """,
            (int(user_id), 1 if enabled else 0, clean_time, (tz_name or "Africa/Cairo")[:50]),
        )
        conn.commit()
    return get_digest_prefs(user_id)


def _craft_followup_message_sync(item_title: str, timing_note: str) -> tuple[str, str]:
    """Generate a concise, context-appropriate nudge & 1-click prompt for ANY task/event."""
    try:
        from core.groq_client import groq_chat_sync

        raw = groq_chat_sync(
            user_prompt=f"Item: {item_title}\nTiming: {timing_note}",
            system_prompt=(
                "Write a JSON object with two short Arabic keys: "
                '{"body": "<1 friendly helpful proactive sentence offering next-step help>", '
                '"action_prompt": "<short natural Arabic command the user could send to get help with this item>"}. '
                "Adapt naturally to whatever the item actually is (study, work, errand, health, personal, etc.). "
                "Output ONLY valid JSON."
            ),
            model=None,
            temperature=0.3,
            max_tokens=120,
            record_trace=False,
        ) or ""
        raw = raw.strip().strip("`")
        if raw.startswith("json"):
            raw = raw[4:].strip()
        data = json.loads(raw)
        body = str(data.get("body") or "").strip()
        prompt = str(data.get("action_prompt") or "").strip()
        if body and prompt:
            return body[:260], prompt[:220]
    except Exception:
        pass
    return (
        f"لديك «{item_title}» ({timing_note}) — هل تريد أن أساعدك في إنجازها أو تنظيم خطواتها الآن؟",
        f"ساعدني في إنجاز وتنظيم: {item_title}",
    )


def evaluate_user_proactive_triggers(user_id: int) -> None:
    """Evaluate Daily Digest schedule + Smart Follow-Ups on approaching/overdue items."""
    prefs = get_digest_prefs(user_id)
    try:
        tz = ZoneInfo(prefs.get("tz_name") or "Africa/Cairo")
    except Exception:
        tz = ZoneInfo("Africa/Cairo")
    now_dt = datetime.now(tz)
    today_s = now_dt.strftime("%Y-%m-%d")

    with _db() as conn:
        # 1. Fetch open tasks & upcoming reminders
        tasks = []
        reminders = []
        monitors = []
        try:
            tasks = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, title, due_date FROM tasks WHERE user_id = ? AND done = 0 ORDER BY id DESC LIMIT 20",
                    (int(user_id),),
                ).fetchall()
            ]
        except Exception:
            pass
        try:
            reminders = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, text, run_at FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY id ASC LIMIT 20",
                    (int(user_id),),
                ).fetchall()
            ]
        except Exception:
            pass
        try:
            monitors = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, label, url FROM proactive_monitors WHERE user_id = ? AND active = 1 LIMIT 10",
                    (int(user_id),),
                ).fetchall()
            ]
        except Exception:
            pass

    # 2. Daily Digest check
    if prefs["enabled"] and prefs["last_sent_date"] != today_s:
        if now_dt.strftime("%H:%M") >= prefs["time_hhmm"] and (tasks or reminders or monitors):
            urgent = [t["title"] for t in tasks if "[عاجل]" in str(t.get("title") or "") or "[مهم]" in str(t.get("title") or "")]
            summary_bits = []
            if tasks:
                summary_bits.append(f"{len(tasks)} مهام مفتوحة" + (f" ({len(urgent)} مهمة/عاجلة)" if urgent else ""))
            if reminders:
                summary_bits.append(f"{len(reminders)} تذكيرات قادمة")
            if monitors:
                summary_bits.append(f"{len(monitors)} مراقبات نشطة")
            enqueue_proactive_alert(
                user_id,
                kind="digest",
                title="ملخص يومك من A3MELY",
                body=" · ".join(summary_bits),
                action_label="اعرض الخطة",
                action_prompt="رتّب لي أولويات مهامي ومواعيدي لليوم في خطة سريعة واضحة.",
                dedup_key=f"digest:{today_s}",
                dedup_hours=20,
            )
            with _db() as conn:
                conn.execute(
                    "UPDATE web_digest_prefs SET last_sent_date = ? WHERE user_id = ?",
                    (today_s, int(user_id)),
                )
                conn.commit()

    # 3. Smart Follow-Up on tasks with approaching/overdue due_date
    for t in tasks[:8]:
        due_raw = str(t.get("due_date") or "").strip().replace("T", " ")[:16]
        if not due_raw:
            continue
        try:
            due_dt = datetime.strptime(due_raw, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        except Exception:
            continue
        delta = due_dt - now_dt
        if timedelta(hours=-24) <= delta <= timedelta(hours=3):
            timing = "تأخر موعدها" if delta.total_seconds() < 0 else "اقترب موعدها"
            dedup = f"task_fu:{t['id']}:{today_s}"
            title_clean = str(t.get("title") or "").replace("[عاجل]", "").replace("[مهم]", "").strip()
            with _db() as conn:
                seen = conn.execute(
                    "SELECT 1 FROM proactive_alerts WHERE user_id = ? AND dedup_key = ?",
                    (int(user_id), dedup),
                ).fetchone()
            if not seen:
                body, prompt = _craft_followup_message_sync(title_clean, timing)
                enqueue_proactive_alert(
                    user_id,
                    kind="followup",
                    title=f"متابعة: {title_clean[:45]}",
                    body=body,
                    action_label="ابدأ الآن",
                    action_prompt=prompt,
                    dedup_key=dedup,
                    dedup_hours=18,
                )
                break  # At most 1 follow-up nudge per tick to stay polite & anti-spam
