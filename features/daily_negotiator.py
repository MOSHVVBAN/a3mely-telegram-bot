"""Proactive Daily Negotiator (إعادة جدولة اليوم بذكاء — $0 API).
Runs an evening check (21:30 Cairo time) for users with unfinished open tasks and sends
a 1-tap negotiation message: reschedule open tasks to tomorrow + optionally set an earlier
morning wake-up alarm on the phone!
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.cron import CronTrigger

from core.db import get_db, get_tasks
from core.scheduler import _safe_send_message, get_tz


async def build_evening_negotiator_payload(
    user_id: int, first_name: str = ""
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Build evening negotiation message + inline buttons if user has open tasks."""
    open_tasks = await get_tasks(user_id, include_done=False)
    if not open_tasks:
        return None

    count = len(open_tasks)
    preview = "\n".join(f"• {t['title']}" for t in open_tasks[:5])
    if count > 5:
        preview += f"\n• (+{count - 5} مهام أخرى)"

    greeting = f"مساء الخير يا {first_name}! 🌙" if first_name else "مساء الخير! 🌙"
    text = (
        f"{greeting}\n"
        f"لسه فاضل <b>{count}</b> مهام مفتوحة النهاردة:\n\n"
        f"{preview}\n\n"
        "تحب أرحّلهم لبكرة وأظبطلك منبه الصبح بدري نص ساعة عشان ننجزهم؟ 👇"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ رحّلهم لبكرة + منبه بدري نص ساعة",
                    callback_data="neg:reschedule_alarm",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📅 رحّلهم لبكرة بس",
                    callback_data="neg:reschedule_only",
                ),
                InlineKeyboardButton(
                    text="👌 هخلصهم دلوقتي",
                    callback_data="neg:keep_today",
                ),
            ],
        ]
    )
    return text, kb


async def reschedule_open_tasks_to_tomorrow(user_id: int) -> int:
    """Update all open tasks for the user to tomorrow's date."""
    tomorrow = (datetime.now(get_tz()) + timedelta(days=1)).strftime("%Y-%m-%d")
    db = await get_db()
    cur = await db.execute(
        "UPDATE tasks SET due_date = ? WHERE user_id = ? AND done = 0",
        (tomorrow, user_id),
    )
    await db.commit()
    return int(cur.rowcount or 0)


async def handle_negotiator_action(
    bot: Bot | None, user_id: int, chat_id: int, action: str
) -> str:
    """Execute the user's chosen evening negotiation action."""
    if action == "keep_today":
        return "💪 عاش يا بطل! كمّل وخلصهم النهاردة، ولو احتجت جلسة بومودورو قولي 🍅"

    moved = await reschedule_open_tasks_to_tomorrow(user_id)
    tomorrow_str = (datetime.now(get_tz()) + timedelta(days=1)).strftime("%Y-%m-%d")

    if action == "reschedule_only":
        return f"📅 تم ترحيل {moved} مهام إلى بكرة ({tomorrow_str}) بنجاح! تصبح على خير ✨"

    if action == "reschedule_alarm":
        # Read user's preferred morning briefing hour and set alarm 30 minutes earlier
        db = await get_db()
        row = await (
            await db.execute("SELECT briefing_hour FROM users WHERE user_id = ?", (user_id,))
        ).fetchone()
        base_hour = int(row["briefing_hour"]) if row and row["briefing_hour"] is not None else 8
        alarm_hour = (base_hour - 1) % 24
        alarm_min = 30

        from phone.smart_fallback import set_alarm_with_smart_fallback

        _, alarm_msg = await set_alarm_with_smart_fallback(
            bot=bot,
            user_id=user_id,
            chat_id=chat_id,
            tz=get_tz(),
            hour=alarm_hour,
            minute=alarm_min,
            message="صحيان بدري لإنجاز مهام اليوم",
            daily=False,
        )
        return (
            f"✅ تم ترحيل {moved} مهام إلى بكرة ({tomorrow_str})!\n"
            f"⏰ {alarm_msg}\n\nتصبح على خير وبداية قوية بكرة 🚀"
        )

    return "ℹ️ اختيار غير معروف."


async def _run_evening_negotiator(bot: Bot) -> None:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT user_id, chat_id, first_name FROM users WHERE briefing_enabled = 1"
        )
    ).fetchall()
    for u in rows:
        try:
            payload = await build_evening_negotiator_payload(
                int(u["user_id"]), str(u["first_name"] or "")
            )
            if not payload:
                continue
            text, kb = payload
            try:
                await bot.send_message(
                    chat_id=int(u["chat_id"]),
                    text=text,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            except Exception:
                await _safe_send_message(
                    bot,
                    chat_id=int(u["chat_id"]),
                    text=text.replace("<b>", "").replace("</b>", ""),
                    reply_markup=kb,
                    user_id=int(u["user_id"]),
                )
            await asyncio.sleep(0.05)
        except Exception:
            logging.debug("Daily negotiator skipped for user %s", u["user_id"], exc_info=True)


def register_daily_negotiator_job(scheduler, bot: Bot) -> None:
    """Register daily 21:30 Cairo evening check for unfinished tasks."""
    scheduler.add_job(
        _run_evening_negotiator,
        trigger=CronTrigger(hour=21, minute=30, timezone=get_tz()),
        args=[bot],
        id="proactive_daily_negotiator",
        replace_existing=True,
    )
