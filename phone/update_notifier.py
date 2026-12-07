"""Safe, rate-limited background notifier for Android Companion APK updates.

Notifies only paired users running an older app_version, once per LATEST_APK_VERSION,
with 150ms pacing and full per-user error isolation so the bot never crashes or hits FloodWait.
"""
import asyncio
import logging

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from phone.android_bridge import LATEST_APK_VERSION


async def init_update_notifier_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS apk_update_notified (
            user_id INTEGER NOT NULL,
            notified_version INTEGER NOT NULL,
            notified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, notified_version)
        )
        """
    )
    await db.commit()


async def notify_users_of_new_apk_update(bot: Bot) -> None:
    """Background task: safely notify paired users on older app versions once."""
    await asyncio.sleep(10)
    try:
        await init_update_notifier_table()
        db = await get_db()
        rows = await (
            await db.execute(
                """
                SELECT p.user_id
                FROM paired_devices p
                LEFT JOIN apk_update_notified n
                  ON n.user_id = p.user_id AND n.notified_version = ?
                WHERE p.app_version > 0
                  AND p.app_version < ?
                  AND n.user_id IS NULL
                """,
                (LATEST_APK_VERSION, LATEST_APK_VERSION),
            )
        ).fetchall()

        if not rows:
            return

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📥 تحميل التحديث الجديد الآن", callback_data="send_apk")]
            ]
        )
        text = (
            "✨ نزل تحديث جديد لتطبيق A3MELY | اعملي على الموبايل!\n"
            "التحديث فيه تحسينات مهمة في سرعة وثبات الاتصال والأداء.\n\n"
            "اضغط تحت لتحميله وتثبيته مباشرة فوق النسخة القديمة بدون إعادة ربط:"
        )

        sent = 0
        for row in rows:
            uid = int(row["user_id"])
            try:
                await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                sent += 1
            except Exception:
                logging.debug("Skipping APK update notification for user %s", uid)
            try:
                await db.execute(
                    "INSERT OR IGNORE INTO apk_update_notified (user_id, notified_version) VALUES (?, ?)",
                    (uid, LATEST_APK_VERSION),
                )
                await db.commit()
            except Exception:
                pass
            await asyncio.sleep(0.15)

        if sent:
            logging.info("Notified %d paired users of new APK update", sent)
    except Exception:
        logging.exception("APK update notifier failed safely")
