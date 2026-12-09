"""Smart APK Update Notifier & Telegram Chat Auto-Cleaner for A3MELY (v40.0).

Features:
1. Tracks every APK update notice & APK document message sent to each user's Telegram chat (`apk_chat_messages`).
2. Automatically deletes old APK files and old update notices from the user's chat whenever a newer version is pushed,
   when a new APK is downloaded, OR once the user's device finishes updating to the latest version!
3. Uses `get_effective_latest_apk_version()` so users are NEVER nagged for a version whose APK binary isn't built yet.
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from phone.android_bridge import get_available_apk_info, get_effective_latest_apk_version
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
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS apk_chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            msg_type TEXT NOT NULL,
            apk_version INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_apk_chat_msgs_user ON apk_chat_messages(user_id, msg_type)"
    )
    await db.commit()


async def record_apk_chat_message(
    user_id: int,
    chat_id: int,
    message_id: int,
    msg_type: str,
    apk_version: int = 0,
) -> None:
    """Remember an APK file or update-notice message so it can be auto-deleted on future updates."""
    if not message_id:
        return
    await init_update_notifier_table()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO apk_chat_messages (user_id, chat_id, message_id, msg_type, apk_version, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, chat_id, int(message_id), msg_type, int(apk_version), int(time.time())),
    )
    await db.commit()


async def cleanup_old_apk_chat_messages(
    bot: Bot | None,
    user_id: int,
    *,
    keep_message_id: int | None = None,
    max_version_exclusive: int | None = None,
    msg_types: tuple[str, ...] = ("update_notice", "apk_file"),
) -> int:
    """Delete previous APK documents and/or update notices from the user's Telegram chat."""
    await init_update_notifier_table()
    db = await get_db()
    placeholders = ",".join("?" for _ in msg_types)
    params: list = [user_id, *msg_types]
    where_extra = ""
    if max_version_exclusive is not None:
        where_extra += " AND apk_version < ?"
        params.append(int(max_version_exclusive))
    if keep_message_id is not None:
        where_extra += " AND message_id != ?"
        params.append(int(keep_message_id))

    rows = await (
        await db.execute(
            f"""
            SELECT id, chat_id, message_id
            FROM apk_chat_messages
            WHERE user_id = ? AND msg_type IN ({placeholders}){where_extra}
            ORDER BY id ASC
            """,
            tuple(params),
        )
    ).fetchall()
    if not rows:
        return 0

    deleted = 0
    ids_to_prune: list[int] = []
    for r in rows:
        ids_to_prune.append(int(r["id"]))
        if bot is not None:
            try:
                await bot.delete_message(chat_id=int(r["chat_id"]), message_id=int(r["message_id"]))
                deleted += 1
            except Exception:
                # Message may already be deleted or >48h old in Telegram; still prune DB row
                pass

    id_placeholders = ",".join("?" for _ in ids_to_prune)
    await db.execute(f"DELETE FROM apk_chat_messages WHERE id IN ({id_placeholders})", tuple(ids_to_prune))
    await db.commit()
    return deleted


async def sync_phone_hub_chat_state(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    *,
    keep_message_id: int | None,
    is_app_up_to_date: bool = False,
    app_version: int = 0,
) -> int:
    """Zero-overhead event-driven chat hygiene for /phone cards & installed APK files.
    Runs ONLY when the user opens/refreshes /phone (zero polling, zero background timers):
    - Silently deletes older duplicate /phone cards so only the latest live card stays in chat.
    - When the phone is already on the latest version, also deletes unneeded APK files & update notices.
    """
    types_to_clean: tuple[str, ...] = (
        ("phone_hub", "update_notice", "apk_file")
        if is_app_up_to_date
        else ("phone_hub",)
    )
    deleted = await cleanup_old_apk_chat_messages(
        bot,
        user_id,
        keep_message_id=keep_message_id,
        msg_types=types_to_clean,
    )
    if keep_message_id:
        await init_update_notifier_table()
        db = await get_db()
        existing = await (
            await db.execute(
                "SELECT 1 FROM apk_chat_messages WHERE user_id = ? AND message_id = ? AND msg_type = 'phone_hub'",
                (user_id, int(keep_message_id)),
            )
        ).fetchone()
        if not existing:
            await record_apk_chat_message(user_id, chat_id, int(keep_message_id), "phone_hub", int(app_version))
    return deleted


async def notify_users_of_new_apk_update(bot: Bot) -> None:
    """Background task: clean stale APK notices/files and notify paired users on older versions once."""
    await asyncio.sleep(15)
    try:
        await init_update_notifier_table()
        apk_info = get_available_apk_info()
        if not apk_info["is_valid_binary"]:
            logging.info("Skipping APK update notifications — APK binary not yet built on disk.")
            return

        effective_latest = get_effective_latest_apk_version()
        db = await get_db()
        rows = await (
            await db.execute(
                """
                SELECT p.user_id, p.device_token, p.app_version, n.notified_version
                FROM paired_devices p
                LEFT JOIN apk_update_notified n
                  ON n.user_id = p.user_id AND n.notified_version = ?
                WHERE p.device_token != ''
                """,
                (effective_latest,),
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
            "التحديث فيه تحسينات مهمة في الأداء والتحكم الذكي في التطبيقات وتجربة الاستخدام.\n\n"
            "اضغط تحت لتحميله وتثبيته مباشرة فوق النسخة الحالية بدون إعادة ربط:"
        )

        sent = 0
        for row in rows:
            uid = int(row["user_id"])
            tok = str(row["device_token"] or "")
            cur_ver = int(row["app_version"] or 0)
            already_notified = row["notified_version"] is not None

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

                # If user already updated to latest -> auto-clean stale update notices & unneeded APK files!
                if cur_ver >= effective_latest:
                    await cleanup_old_apk_chat_messages(
                        bot,
                        uid,
                        msg_types=("update_notice", "apk_file"),
                    )
                    continue

            if already_notified or cur_ver >= effective_latest:
                continue

            # Clean all old APK notices and old APK documents from this user's chat BEFORE sending the new notice
            await cleanup_old_apk_chat_messages(
                bot,
                uid,
                msg_types=("update_notice", "apk_file"),
            )

            sent_msg = None
            try:
                sent_msg = await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                sent += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(float(exc.retry_after) + 1.0)
                try:
                    sent_msg = await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                    sent += 1
                except Exception:
                    logging.debug("Skipping APK update notification after retry for user %s", uid)
            except TelegramForbiddenError:
                logging.debug("User %s blocked the bot; skipping update notice", uid)
            except Exception:
                logging.debug("Skipping APK update notification for user %s", uid)

            if sent_msg is not None:
                await record_apk_chat_message(uid, uid, sent_msg.message_id, "update_notice", effective_latest)

            try:
                await db.execute(
                    "INSERT OR IGNORE INTO apk_update_notified (user_id, notified_version) VALUES (?, ?)",
                    (uid, effective_latest),
                )
                await db.commit()
            except Exception:
                pass

            await asyncio.sleep(0.35)
            if sent > 0 and sent % 20 == 0:
                await asyncio.sleep(2.0)

        if sent:
            logging.info("Notified %d paired users of new APK update (v%d)", sent, effective_latest)
    except Exception:
        logging.exception("APK update notifier failed safely")
