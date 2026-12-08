"""Medication & Dose Reminder Tracker (متابعة مواعيد الأدوية — 0 API, SQLite + APScheduler)."""
import logging
import re
from datetime import datetime, timedelta
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger

from core.db import get_db, record_local_brain_hit

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


async def init_med_tracker_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS med_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            med_name TEXT NOT NULL,
            interval_hours INTEGER NOT NULL,
            next_run_iso TEXT NOT NULL,
            taken_count INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_meds_due ON med_schedules(active, next_run_iso)")
    await db.commit()


async def add_medication(user_id: int, chat_id: int, med_name: str, interval_hours: int, tz) -> int:
    hrs = max(1, min(72, int(interval_hours)))
    next_run = (datetime.now(tz) + timedelta(hours=hrs)).isoformat()
    db = await get_db()
    cur = await db.execute(
        "INSERT INTO med_schedules (user_id, chat_id, med_name, interval_hours, next_run_iso) VALUES (?, ?, ?, ?, ?)",
        (user_id, chat_id, med_name.strip(), hrs, next_run),
    )
    await db.commit()
    return cur.lastrowid


async def mark_med_taken(user_id: int, med_id: int) -> str:
    db = await get_db()
    cur = await db.execute(
        "SELECT med_name, taken_count FROM med_schedules WHERE id=? AND user_id=?",
        (med_id, user_id),
    )
    row = await cur.fetchone()
    if not row:
        return "الدواء غير موجود."
    new_cnt = (row["taken_count"] or 0) + 1
    await db.execute("UPDATE med_schedules SET taken_count=? WHERE id=?", (new_cnt, med_id))
    await db.commit()
    return f"✅ بالشفاء والعافية! تم تسجيل الجرعة #{new_cnt} من ({row['med_name']})."


async def stop_medication(user_id: int, med_id: int) -> bool:
    db = await get_db()
    cur = await db.execute("UPDATE med_schedules SET active=0 WHERE id=? AND user_id=?", (med_id, user_id))
    await db.commit()
    return cur.rowcount > 0


async def list_medications_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    db = await get_db()
    cur = await db.execute(
        "SELECT id, med_name, interval_hours, taken_count FROM med_schedules WHERE user_id=? AND active=1 ORDER BY id DESC",
        (user_id,),
    )
    rows = await cur.fetchall()
    if not rows:
        return (
            "💊 مفيش أدوية مسجلة حالياً.\n"
            "لإضافة دواء ابعت رسالة زي:\n"
            "• دواء بنادول كل 8 ساعات\n"
            "• دواء أوجمنتين كل 12 ساعة",
            InlineKeyboardMarkup(inline_keyboard=[]),
        )
    lines = ["💊 مواعيد أدويتك النشطة:\n"]
    buttons: list[list[InlineKeyboardButton]] = []
    for r in rows:
        lines.append(f"• {r['med_name']} — كل {r['interval_hours']} ساعات (أخدت {r['taken_count']} جرعة)")
        buttons.append(
            [InlineKeyboardButton(text=f"🛑 إيقاف {r['med_name']}", callback_data=f"med_stop:{r['id']}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


def register_med_tracker_job(scheduler, bot: Bot) -> None:
    """Check every 5 minutes for due medication doses and send interactive reminder."""

    async def _check_due_meds() -> None:
        from core.scheduler import get_tz

        tz = get_tz()
        now = datetime.now(tz)
        db = await get_db()
        cur = await db.execute(
            "SELECT id, user_id, chat_id, med_name, interval_hours, next_run_iso FROM med_schedules WHERE active=1"
        )
        rows = await cur.fetchall()
        for r in rows:
            try:
                due_dt = datetime.fromisoformat(r["next_run_iso"])
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=tz)
                if due_dt <= now:
                    next_iso = (now + timedelta(hours=int(r["interval_hours"]))).isoformat()
                    await db.execute("UPDATE med_schedules SET next_run_iso=? WHERE id=?", (next_iso, r["id"]))
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [InlineKeyboardButton(text="✅ أخدت الجرعة", callback_data=f"med_taken:{r['id']}")]
                        ]
                    )
                    await bot.send_message(
                        chat_id=r["chat_id"],
                        text=f"💊 ميعاد جرعة الدواء:\n• {r['med_name']} (كل {r['interval_hours']} ساعات)\n\nألف سلامة عليك! اضغط تحت لما تاخدها:",
                        reply_markup=kb,
                    )
            except Exception:
                logging.debug("Med reminder #%s failed", r["id"])
        await db.commit()

    scheduler.add_job(_check_due_meds, trigger=IntervalTrigger(minutes=5), id="med_tracker_check", replace_existing=True)


async def try_local_med_command(user_id: int, chat_id: int, norm: str, clean_raw: str, tz, today_str: str) -> str | None:
    """Zero-API NLU for adding/viewing medications."""
    t = clean_raw.translate(_AR_DIGITS).strip()

    if norm in ("ادويتي", "أدويتي", "مواعيد الادويه", "مواعيد الأدوية", "الادويه"):
        await record_local_brain_hit(today_str)
        txt, _ = await list_medications_view(user_id)
        return txt

    m = re.search(
        r"(?:دواء|دوا|برشام|علاج)\s+(.+?)\s+كل\s+(\d+)\s*(?:ساعة|ساعات|ساعه|س)",
        t,
    )
    if m:
        med_name, hrs = m.group(1).strip(), int(m.group(2))
        await add_medication(user_id, chat_id, med_name, hrs, tz)
        await record_local_brain_hit(today_str)
        return (
            f"💊 تم تسجيل الدواء بنجاح:\n"
            f"• {med_name} — كل {hrs} ساعات\n"
            f"🔔 هفكرك في ميعاد كل جرعة بزرار «أخدت الجرعة ✅» (ألف سلامة!)."
        )
    return None


def build_med_agent_tools(user_id: int, chat_id: int, tz, _mark) -> list:
    """Expose medication tracking to Gemini Agent for prescription Photo-to-Workflow pipelines."""

    async def add_user_medication(med_name: str, interval_hours: int = 8) -> str:
        """Register a medication in the user's recurring dose tracker (`interval_hours`: 1..72)."""
        _mark("add_user_medication", med_name=med_name, interval_hours=interval_hours)
        med_id = await add_medication(user_id, chat_id, med_name, interval_hours, tz)
        return f"Registered medication #{med_id}: {med_name} every {interval_hours}h with Telegram dose reminders."

    return [add_user_medication]

