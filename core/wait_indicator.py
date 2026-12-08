"""Auto-deleting animated waiting indicator for slow requests (>2.5s).
Sends a large animated Telegram emoji (or custom WAIT_STICKER_ID if set in .env)
only when processing takes >2.5s, and deletes it cleanly once the real reply is ready."""
import asyncio
import os
import random
from contextlib import asynccontextmanager
from aiogram import Bot

_ANIMATED_WAIT_EMOJIS = ("⏳", "🧠", "⚡")


@asynccontextmanager
async def smart_wait_indicator(bot: Bot, chat_id: int, delay_sec: float = 2.5):
    sent_msg = None
    done_event = asyncio.Event()

    async def _show_after_delay() -> None:
        nonlocal sent_msg
        try:
            await asyncio.wait_for(done_event.wait(), timeout=delay_sec)
            return
        except asyncio.TimeoutError:
            pass
        try:
            sticker_id = os.getenv("WAIT_STICKER_ID", "").strip()
            if sticker_id:
                sent_msg = await bot.send_sticker(chat_id=chat_id, sticker=sticker_id)
            else:
                sent_msg = await bot.send_message(chat_id=chat_id, text=random.choice(_ANIMATED_WAIT_EMOJIS))
        except Exception:
            pass

    task = asyncio.create_task(_show_after_delay())
    try:
        yield
    finally:
        done_event.set()
        if not task.done():
            task.cancel()
        if sent_msg is not None:
            try:
                await bot.delete_message(chat_id=chat_id, message_id=sent_msg.message_id)
            except Exception:
                pass
