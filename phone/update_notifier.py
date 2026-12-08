"""Safe, rate-limited background notifier for Android Companion APK updates.

Notifies all paired users running an older app_version (including devices whose
version hasn't been synced into SQLite yet), once per LATEST_APK_VERSION,
with conservative pacing, batch breathers, and Telegram FloodWait handling so
the bot never gets rate-limited, banned, or crashes.
"""
import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from phone.android_bridge import LATEST_APK_VERSION
from phone.firebase_relay import fetch_firebase_device_info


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
    """Background task: safely notify all paired users on older app versions once."""
    await asyncio.sleep(15)
    try:
        await init_update_notifier_table()
        db = await get_db()
        rows = await (
            await db.execute(
                """
                SELECT p.user_id, p.device_token, p.app_version
                FROM paired_devices p
                LEFT JOIN apk_update_notified n
                  ON n.user_id = p.user_id AND n.notified_version = ?
                WHERE p.device_token != ''
                  AND COALESCE(p.app_version, 0) < ?
                  AND n.user_id IS NULL
                """,
                (LATEST_APK_VERSION, LATEST_APK_VERSION),
            )
        ).fetchall()

        if not rows:
            return

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📥 تحميل التحديث الجديد الآن", callback_data="send_apk_update")]
            ]
        )
        text = (
            "✨ نزل تحديث جديد لتطبيق A3MELY | اعملي على الموبايل!\n"
            "التحديث فيه تحسينات مهمة في الأداء والأمان وتجربة الاستخدام.\n\n"
            "اضغط تحت لتحميله وتثبيته مباشرة فوق النسخة القديمة بدون إعادة ربط:"
        )

        sent = 0
        for row in rows:
            uid = int(row["user_id"])
            tok = str(row["device_token"] or "")
            cur_ver = int(row["app_version"] or 0)

            # Verify live device version from Firebase so unpaired rows are skipped
            # and users who already updated aren't bothered.
            if tok:
                fb_info = await fetch_firebase_device_info(tok)
                if not fb_info:
                    continue
                fb_ver = int(fb_info.get("ver") or 0)
                if fb_ver > cur_ver:
                    cur_ver = fb_ver
                    try:
                        await db.execute(
                            "UPDATE paired_devices SET app_version = ? WHERE user_id = ?",
                            (cur_ver, uid),
                        )
                        await db.commit()
                    except Exception:
                        pass
                if cur_ver >= LATEST_APK_VERSION:
                    continue

            try:
                await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                sent += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(float(exc.retry_after) + 1.0)
                try:
                    await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                    sent += 1
                except Exception:
                    logging.debug("Skipping APK update notification after retry for user %s", uid)
            except TelegramForbiddenError:
                logging.debug("User %s blocked the bot; skipping update notice", uid)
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

            # Safe pacing: 350ms between users + 2s breather every 20 users (never hits Telegram limits)
            await asyncio.sleep(0.35)
            if sent > 0 and sent % 20 == 0:
                await asyncio.sleep(2.0)

        if sent:
            logging.info("Notified %d paired users of new APK update", sent)
    except Exception:
        logging.exception("APK update notifier failed safely")
