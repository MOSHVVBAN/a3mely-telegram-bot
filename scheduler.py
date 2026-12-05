from datetime import datetime
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from db import get_pending_reminders, mark_reminder_sent

scheduler = AsyncIOScheduler()


async def _send_reminder(bot: Bot, reminder_id: int, chat_id: int, text: str) -> None:
    """Send a scheduled reminder message and mark it as sent."""
    await bot.send_message(chat_id=chat_id, text=f"⏰ تذكير:\n{text}")
    await mark_reminder_sent(reminder_id)


def schedule_reminder(bot: Bot, reminder_id: int, chat_id: int, text: str, run_at: datetime) -> None:
    """Schedule a one-shot reminder job."""
    scheduler.add_job(
        _send_reminder,
        trigger="date",
        run_date=run_at,
        args=[bot, reminder_id, chat_id, text],
        id=f"reminder_{reminder_id}",
        replace_existing=True,
    )


async def load_pending_reminders(bot: Bot) -> None:
    """Restore unsent reminders from SQLite on startup."""
    pending = await get_pending_reminders()
    now = datetime.now().astimezone()
    for r in pending:
        run_at = datetime.fromisoformat(r["run_at"])
        if run_at.tzinfo is None:
            run_at = run_at.astimezone()
        if run_at <= now:
            await _send_reminder(bot, r["id"], r["chat_id"], r["text"])
        else:
            schedule_reminder(bot, r["id"], r["chat_id"], r["text"], run_at)
