import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from db import (
    get_expenses_summary,
    get_pending_reminders,
    get_tasks,
    get_user_active_reminders,
    get_users_for_briefing,
    mark_reminder_sent,
)

scheduler = AsyncIOScheduler()


def get_tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))


def _reminder_keyboard(reminder_id: int, is_recurring: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text="⏰ غفوة 10 د", callback_data=f"rem_snooze:{reminder_id}:10"),
        InlineKeyboardButton(text="✅ تمام", callback_data=f"rem_ack:{reminder_id}"),
    ]
    rows = [buttons]
    if is_recurring:
        rows.append(
            [InlineKeyboardButton(text="🔕 إيقاف التكرار اليومي", callback_data=f"rem_cancel:{reminder_id}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_reminder(
    bot: Bot, reminder_id: int, chat_id: int, text: str, is_recurring: bool = False
) -> None:
    """Send a scheduled reminder message with interactive action buttons."""
    prefix = "🔁 تذكير يومي:" if is_recurring else "⏰ تذكير:"
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=f"{prefix}\n{text}",
            reply_markup=_reminder_keyboard(reminder_id, is_recurring=is_recurring),
        )
    except Exception:
        logging.exception("Failed to send reminder %s", reminder_id)
    if not is_recurring:
        await mark_reminder_sent(reminder_id)


def schedule_reminder(bot: Bot, reminder_id: int, chat_id: int, text: str, run_at: datetime) -> None:
    """Schedule a one-shot reminder job."""
    scheduler.add_job(
        _send_reminder,
        trigger="date",
        run_date=run_at,
        args=[bot, reminder_id, chat_id, text, False],
        id=f"reminder_{reminder_id}",
        replace_existing=True,
    )


def schedule_daily_reminder(
    bot: Bot, reminder_id: int, chat_id: int, text: str, hour: int, minute: int
) -> None:
    """Schedule a recurring daily reminder at hour:minute in user timezone."""
    scheduler.add_job(
        _send_reminder,
        trigger=CronTrigger(hour=hour, minute=minute, timezone=get_tz()),
        args=[bot, reminder_id, chat_id, text, True],
        id=f"reminder_{reminder_id}",
        replace_existing=True,
    )


def unschedule_reminder(reminder_id: int) -> None:
    """Remove a scheduled reminder job if it exists."""
    job_id = f"reminder_{reminder_id}"
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)


async def build_briefing_text(user_id: int, first_name: str = "") -> str:
    """Build a proactive summary of pending tasks, active reminders, and recent expenses."""
    tz = get_tz()
    today_str = datetime.now(tz).strftime("%Y-%m-%d (%A)")
    greeting = f"صباح الخير يا {first_name}! ☀️" if first_name else "صباح الخير! ☀️"
    lines = [f"{greeting}", f"📅 ملخص يومك — {today_str}\n"]

    tasks = await get_tasks(user_id, include_done=False)
    if tasks:
        lines.append(f"📋 مهامك المفتوحة ({len(tasks)}):")
        for t in tasks[:8]:
            due = f" (ميعادها: {t['due_date']})" if t["due_date"] else ""
            lines.append(f"  • [{t['id']}] {t['title']}{due}")
    else:
        lines.append("📋 مفيش مهام متأخرة عليك النهاردة!")

    reminders = await get_user_active_reminders(user_id)
    if reminders:
        lines.append(f"\n⏰ التذكيرات النشطة ({len(reminders)}):")
        for r in reminders[:6]:
            when = f"يومياً الساعة {r['cron_expr']}" if r["cron_expr"] else r["run_at"][:16].replace("T", " ")
            lines.append(f"  • {r['text']} ({when})")

    exp = await get_expenses_summary(user_id, days=7)
    if exp["by_category"]:
        totals_by_curr: dict[str, float] = {}
        for row in exp["by_category"]:
            totals_by_curr[row["currency"]] = totals_by_curr.get(row["currency"], 0.0) + row["total"]
        totals_str = " | ".join(f"{amt:,.0f} {curr}" for curr, amt in totals_by_curr.items())
        lines.append(f"\n💸 مصاريف آخر 7 أيام: {totals_str}")

    lines.append("\nقولي لو حابب نرتب حاجة أو نضيف مهمة جديدة النهاردة! 🚀")
    return "\n".join(lines)


async def _run_hourly_briefings(bot: Bot) -> None:
    """Check if any users should receive their proactive daily briefing this hour."""
    current_hour = datetime.now(get_tz()).hour
    users = await get_users_for_briefing(current_hour)
    for u in users:
        try:
            text = await build_briefing_text(u["user_id"], u.get("first_name", ""))
            await bot.send_message(chat_id=u["chat_id"], text=text)
        except Exception:
            logging.exception("Failed sending briefing to user %s", u["user_id"])


async def load_pending_reminders(bot: Bot) -> None:
    """Restore unsent one-shot and recurring reminders from SQLite, and start hourly briefing job."""
    pending = await get_pending_reminders()
    now = datetime.now(get_tz())
    for r in pending:
        if r.get("cron_expr"):
            parts = r["cron_expr"].split(":")
            hour, minute = int(parts[0]), int(parts[1])
            schedule_daily_reminder(bot, r["id"], r["chat_id"], r["text"], hour, minute)
        else:
            run_at = datetime.fromisoformat(r["run_at"])
            if run_at.tzinfo is None:
                run_at = run_at.replace(tzinfo=get_tz())
            if run_at <= now:
                await _send_reminder(bot, r["id"], r["chat_id"], r["text"], is_recurring=False)
            else:
                schedule_reminder(bot, r["id"], r["chat_id"], r["text"], run_at)

    scheduler.add_job(
        _run_hourly_briefings,
        trigger=CronTrigger(minute=0, timezone=get_tz()),
        args=[bot],
        id="hourly_proactive_briefings",
        replace_existing=True,
    )
