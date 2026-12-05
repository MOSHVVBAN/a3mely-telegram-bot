import asyncio
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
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
    update_briefing_settings,
)

scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "max_instances": 2, "misfire_grace_time": 120})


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


async def _safe_send_message(
    bot: Bot, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None, user_id: int | None = None
) -> bool:
    """Send a Telegram message safely, handling 429 RetryAfter and user blocks."""
    for attempt in range(2):
        try:
            await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
            return True
        except TelegramRetryAfter as e:
            if attempt == 0:
                await asyncio.sleep(min(e.retry_after + 0.5, 30.0))
                continue
            return False
        except TelegramForbiddenError:
            # User blocked the bot; disable proactive briefings automatically
            if user_id:
                await update_briefing_settings(user_id, enabled=False, hour=9)
            return False
        except Exception:
            logging.exception("Failed sending message to chat %s", chat_id)
            return False
    return False


async def _send_reminder(
    bot: Bot, reminder_id: int, chat_id: int, text: str, is_recurring: bool = False
) -> None:
    """Send a scheduled reminder message with interactive action buttons."""
    prefix = "🔁 تذكير يومي:" if is_recurring else "⏰ تذكير:"
    await _safe_send_message(
        bot,
        chat_id=chat_id,
        text=f"{prefix}\n{text}",
        reply_markup=_reminder_keyboard(reminder_id, is_recurring=is_recurring),
    )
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


async def build_briefing_text(
    user_id: int, first_name: str = "", skip_if_empty: bool = False
) -> str | None:
    """Build a zero-AI-token proactive summary (100% free DB query, costs $0 for 100k users)."""
    tasks = await get_tasks(user_id, include_done=False)
    reminders = await get_user_active_reminders(user_id)
    if skip_if_empty and not tasks and not reminders:
        return None

    tz = get_tz()
    today_str = datetime.now(tz).strftime("%Y-%m-%d (%A)")
    greeting = f"صباح الخير يا {first_name}! ☀️" if first_name else "صباح الخير! ☀️"
    lines = [greeting, f"📅 ملخص يومك — {today_str}\n"]

    if tasks:
        lines.append(f"📋 مهامك المفتوحة ({len(tasks)}):")
        for t in tasks[:8]:
            due = f" (ميعادها: {t['due_date']})" if t["due_date"] else ""
            lines.append(f"  • [{t['id']}] {t['title']}{due}")
    else:
        lines.append("📋 مفيش مهام متأخرة عليك النهاردة!")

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
    """Rate-limited broadcast (max 25 msgs/sec) to stay safely under Telegram's 30 msg/sec cap."""
    current_hour = datetime.now(get_tz()).hour
    users = await get_users_for_briefing(current_hour)
    for u in users:
        text = await build_briefing_text(
            u["user_id"], u.get("first_name", ""), skip_if_empty=True
        )
        if not text:
            continue
        await _safe_send_message(bot, chat_id=u["chat_id"], text=text, user_id=u["user_id"])
        # Respect Telegram global broadcast limit (~25 messages/sec)
        await asyncio.sleep(0.04)


async def load_pending_reminders(bot: Bot) -> None:
    """Restore unsent reminders on startup (throttled if overdue) and schedule hourly briefings."""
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
                await asyncio.sleep(0.04)
            else:
                schedule_reminder(bot, r["id"], r["chat_id"], r["text"], run_at)

    scheduler.add_job(
        _run_hourly_briefings,
        trigger=CronTrigger(minute=0, timezone=get_tz()),
        args=[bot],
        id="hourly_proactive_briefings",
        replace_existing=True,
    )
