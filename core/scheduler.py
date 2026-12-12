import asyncio
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from phone.android_bridge import get_paired_device, send_command_to_phone
from core.db import (
    claim_reminder_for_sending,
    get_expenses_summary,
    get_pending_reminders,
    get_tasks,
    get_user_active_reminders,
    get_users_for_briefing,
    mark_reminder_fired,
    mark_reminder_sent,
    save_message,
    update_briefing_settings,
)
from features.exam_coach import build_exams_briefing_section
from features.bills_splitter import build_bills_briefing_section
from features.habits import build_habits_briefing_section
from core.nag_alarm import acknowledge_nag, start_nagging_sequence
from features.weather_service import get_briefing_weather_line

scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "max_instances": 4, "misfire_grace_time": 900})


def get_tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))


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
            if user_id:
                await update_briefing_settings(user_id, enabled=False, hour=9)
            return False
        except Exception:
            logging.exception("Failed sending message to chat %s", chat_id)
            return False
    return False


_URGENT_KEYWORDS = ("مهم", "ضروري", "عاجل", "برنه", "برنة", "رنه", "رنة", "اصحي", "اصحى", "urgent", "important")


async def _send_reminder(
    bot: Bot,
    reminder_id: int,
    chat_id: int,
    text: str,
    is_recurring: bool = False,
    user_id: int | None = None,
) -> None:
    """Trigger persona-aware multi-wave nagging alarm + urgent phone ring if important."""
    uid = user_id or chat_id
    now_iso = datetime.now(get_tz()).isoformat()
    if not is_recurring:
        claimed = await claim_reminder_for_sending(reminder_id, now_iso)
        if not claimed:
            return
    else:
        await mark_reminder_fired(reminder_id, now_iso)
    if any(kw in text.lower() for kw in _URGENT_KEYWORDS):
        try:
            if await get_paired_device(uid):
                asyncio.create_task(
                    send_command_to_phone(uid, "urgent_ring", {"label": text, "seconds": 10}, timeout_sec=5.0)
                )
        except Exception:
            pass
    await start_nagging_sequence(
        _safe_send_message,
        bot,
        reminder_id=reminder_id,
        user_id=uid,
        chat_id=chat_id,
        text=text,
        is_recurring=is_recurring,
    )
    try:
        kind_tag = "تذكير يومي" if is_recurring else "تذكير"
        await save_message(uid, "model", f"🔔 {kind_tag} (#{reminder_id}): «{text}»")
    except Exception:
        pass


def schedule_reminder(
    bot: Bot, reminder_id: int, chat_id: int, text: str, run_at: datetime, user_id: int | None = None
) -> None:
    """Schedule a one-shot nagging alarm job."""
    scheduler.add_job(
        _send_reminder,
        trigger="date",
        run_date=run_at,
        args=[bot, reminder_id, chat_id, text, False, user_id or chat_id],
        id=f"reminder_{reminder_id}",
        replace_existing=True,
    )


def schedule_daily_reminder(
    bot: Bot, reminder_id: int, chat_id: int, text: str, hour: int, minute: int, user_id: int | None = None
) -> None:
    """Schedule a recurring daily nagging alarm at hour:minute in user timezone."""
    scheduler.add_job(
        _send_reminder,
        trigger=CronTrigger(hour=hour, minute=minute, timezone=get_tz()),
        args=[bot, reminder_id, chat_id, text, True, user_id or chat_id],
        id=f"reminder_{reminder_id}",
        replace_existing=True,
    )


def unschedule_reminder(reminder_id: int) -> None:
    """Remove a scheduled reminder job and silence any active nagging loop."""
    acknowledge_nag(reminder_id)
    job_id = f"reminder_{reminder_id}"
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)


async def build_briefing_text(
    user_id: int, first_name: str = "", skip_if_empty: bool = False
) -> str | None:
    """Build a zero-AI-token proactive morning summary ($0 API cost)."""
    tasks = await get_tasks(user_id, include_done=False)
    reminders = await get_user_active_reminders(user_id)
    if skip_if_empty and not tasks and not reminders:
        return None

    tz = get_tz()
    today_str = datetime.now(tz).strftime("%Y-%m-%d (%A)")
    greeting = f"صباح الخير يا {first_name}! ☀️" if first_name else "صباح الخير! ☀️"
    lines = [greeting, f"📅 ملخص يومك — {today_str}\n"]
    w_line = await get_briefing_weather_line(user_id)
    if w_line:
        lines.append(w_line + "\n")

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

    habits_sec = await build_habits_briefing_section(user_id, tz)
    if habits_sec:
        lines.append(habits_sec)

    exams_sec = await build_exams_briefing_section(user_id, tz)
    if exams_sec:
        lines.append(exams_sec)

    bills_sec = await build_bills_briefing_section(user_id, tz)
    if bills_sec:
        lines.append(bills_sec)

    lines.append("\nقولي لو حابب نرتب حاجة أو نضيف مهمة جديدة النهاردة! 🚀")
    return "\n".join(lines)


async def _run_hourly_briefings(bot: Bot) -> None:
    current_hour = datetime.now(get_tz()).hour
    users = await get_users_for_briefing(current_hour)
    for u in users:
        text = await build_briefing_text(u["user_id"], u.get("first_name", ""), skip_if_empty=True)
        if not text:
            continue
        await _safe_send_message(bot, chat_id=u["chat_id"], text=text, user_id=u["user_id"])
        await asyncio.sleep(0.04)


async def load_pending_reminders(bot: Bot) -> None:
    """Restore unsent reminders on startup and schedule hourly briefings."""
    pending = await get_pending_reminders()
    now = datetime.now(get_tz())
    for r in pending:
        uid = r["user_id"]
        if r.get("cron_expr"):
            parts = r["cron_expr"].split(":")
            schedule_daily_reminder(bot, r["id"], r["chat_id"], r["text"], int(parts[0]), int(parts[1]), user_id=uid)
        else:
            run_at = datetime.fromisoformat(r["run_at"])
            if run_at.tzinfo is None:
                run_at = run_at.replace(tzinfo=get_tz())
            if run_at <= now:
                await _send_reminder(bot, r["id"], r["chat_id"], r["text"], is_recurring=False, user_id=uid)
                await asyncio.sleep(0.04)
            else:
                schedule_reminder(bot, r["id"], r["chat_id"], r["text"], run_at, user_id=uid)

    scheduler.add_job(
        _run_hourly_briefings,
        trigger=CronTrigger(minute=0, timezone=get_tz()),
        args=[bot],
        id="hourly_proactive_briefings",
        replace_existing=True,
    )
