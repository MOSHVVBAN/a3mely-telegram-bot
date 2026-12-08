"""Proactive custom lead-day exam & quiz study reminders (for both existing & future exams)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from core.db import add_reminder, get_db


async def init_exam_prefs_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_exam_prefs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            lead_days INTEGER NOT NULL DEFAULT 1,
            remind_hour INTEGER NOT NULL DEFAULT 18,
            custom_note TEXT NOT NULL DEFAULT ''
        )
        """
    )
    try:
        await db.execute("ALTER TABLE user_exams ADD COLUMN notified_lead INTEGER DEFAULT 0")
    except Exception:
        pass
    await db.commit()


async def get_exam_reminder_pref(user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT user_id, chat_id, lead_days, remind_hour, custom_note FROM user_exam_prefs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    return dict(row) if row else None


async def set_exam_lead_reminders(
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    days_before: int,
    remind_hour: int = 18,
    custom_note: str = "",
    bot=None,
) -> dict:
    """Persist custom lead-day preference (auto-applies to all future exams) AND schedule real
    Telegram reminders for every currently saved upcoming exam."""
    lead_days = max(1, min(int(days_before), 30))
    hour = max(0, min(int(remind_hour), 23))
    note = (custom_note or "").strip()[:180]

    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_exam_prefs (user_id, chat_id, lead_days, remind_hour, custom_note)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id = excluded.chat_id,
            lead_days = excluded.lead_days,
            remind_hour = excluded.remind_hour,
            custom_note = excluded.custom_note
        """,
        (user_id, chat_id, lead_days, hour, note),
    )
    await db.execute(
        "UPDATE user_exams SET notified_lead = 0 WHERE user_id = ?",
        (user_id,),
    )
    await db.commit()

    now = datetime.now(tz)
    today_str = now.strftime("%Y-%m-%d")
    rows = await (
        await db.execute(
            "SELECT id, subject, exam_date, exam_time FROM user_exams WHERE user_id = ? AND exam_date >= ? ORDER BY exam_date ASC LIMIT 20",
            (user_id, today_str),
        )
    ).fetchall()

    scheduled: list[dict] = []
    skipped_past: list[dict] = []

    for r in rows:
        subj = r["subject"]
        edate_str = r["exam_date"]
        try:
            exam_dt = datetime.strptime(edate_str, "%Y-%m-%d").replace(hour=hour, minute=0, tzinfo=tz)
        except Exception:
            continue
        rem_dt = exam_dt - timedelta(days=lead_days)
        if rem_dt <= now:
            skipped_past.append({"subject": subj, "exam_date": edate_str, "target_date": rem_dt.strftime("%Y-%m-%d")})
            continue

        note_part = f" — {note}" if note else ""
        rem_text = f"📚 تذكير مذاكرة قبل «{subj}» ({edate_str}) بـ {lead_days} يوم{note_part}"
        rem_id = await add_reminder(user_id, chat_id, rem_text, rem_dt.isoformat())
        if bot is not None:
            try:
                from core.scheduler import schedule_reminder

                schedule_reminder(bot, rem_id, chat_id, rem_text, rem_dt)
            except Exception:
                pass
        scheduled.append(
            {
                "reminder_id": rem_id,
                "subject": subj,
                "exam_date": edate_str,
                "remind_at": rem_dt.strftime("%Y-%m-%d %H:%M"),
            }
        )

    return {
        "lead_days": lead_days,
        "remind_hour": hour,
        "custom_note": note,
        "scheduled": scheduled,
        "skipped_past": skipped_past,
    }


async def process_custom_lead_exam_alerts(bot, now: datetime) -> int:
    """Send proactive custom lead-day alerts for any user who configured `user_exam_prefs`
    (covers newly added future exams automatically!)."""
    today_d = now.date()
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT e.id, e.chat_id, e.subject, e.exam_date, e.notified_lead,
                   p.lead_days, p.remind_hour, p.custom_note
            FROM user_exams e
            JOIN user_exam_prefs p ON p.user_id = e.user_id
            WHERE e.exam_date >= ? AND COALESCE(e.notified_lead, 0) = 0
            """,
            (today_d.strftime("%Y-%m-%d"),),
        )
    ).fetchall()

    sent = 0
    for r in rows:
        try:
            ed = datetime.strptime(r["exam_date"], "%Y-%m-%d").date()
            diff = (ed - today_d).days
        except Exception:
            continue
        lead_days = int(r["lead_days"] or 1)
        remind_hour = int(r["remind_hour"] or 18)
        if diff == lead_days and now.hour >= remind_hour:
            extra = f"\n📝 {r['custom_note']}" if (r["custom_note"] or "").strip() else ""
            msg = (
                f"📚 تذكير مذاكرة! باقي {lead_days} يوم على «{r['subject']}» ({r['exam_date']}).\n"
                f"ابدأ راجعله من دلوقتي بهدوء عشان تدخل مقفلها بإذن الله 💪{extra}"
            )
            try:
                await bot.send_message(chat_id=r["chat_id"], text=msg)
                await db.execute("UPDATE user_exams SET notified_lead = 1 WHERE id = ?", (r["id"],))
                await db.commit()
                sent += 1
            except Exception:
                pass
    return sent
