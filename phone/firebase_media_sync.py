"""Background Firebase Relay inbox watcher for remote Camera photos and Anti-Theft security alerts."""
import asyncio
import base64
import logging

from aiogram import Bot
from aiogram.types import BufferedInputFile

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from phone.firebase_relay import _fb_delete, _fb_get


async def _deliver_inbox_item(bot: Bot, user_id: int, item: dict) -> None:
    kind = str(item.get("type") or "photo")
    img_b64 = str(item.get("image_b64") or "")
    lat = float(item.get("lat") or 0.0)
    lon = float(item.get("lon") or 0.0)
    raw_img = b""
    if img_b64 and len(img_b64) < 6_000_000:
        try:
            raw_img = base64.b64decode(img_b64)
        except Exception:
            raw_img = b""

    if kind == "device_disconnected":
        db = await get_db()
        await db.execute("DELETE FROM paired_devices WHERE user_id = ?", (user_id,))
        await db.execute("DELETE FROM pairing_codes WHERE user_id = ?", (user_id,))
        await db.commit()
        asyncio.create_task(backup_db_snapshot())
        await bot.send_message(
            chat_id=user_id,
            text="🔓 تم فصل موبايلك ومسح كل الجلسات بنجاح.\nلو حبيت تربطه تاني في أي وقت ابعت /phone.",
        )
        return

    if kind == "web_login_done":
        url_str = str(item.get("url") or "")[:140]
        await bot.send_message(
            chat_id=user_id,
            text=f"✅ تم تسجيل دخولك بنجاح وحفظ الجلسة بأمان!\n🔗 {url_str}\n\nقولي دلوقتي عايزني أشوفلك أو أعملك إيه على الموقع في الخلفية! 🚀",
            disable_web_page_preview=True,
        )
        return

    if kind == "security_alert":
        reason = str(item.get("reason") or "تم رصد حركة أو محاولة فتح!")[:200]
        bat = int(item.get("battery_pct", -1))
        bat_str = f"\n🔋 البطارية: {bat}%" if bat >= 0 else ""
        caption = f"🚨 تنبيه أمان فوري (وضع ضد السرقة)!\n{reason}{bat_str}"
        if raw_img:
            await bot.send_photo(
                chat_id=user_id,
                photo=BufferedInputFile(raw_img, filename="security_alert.jpg"),
                caption=caption,
            )
        else:
            await bot.send_message(chat_id=user_id, text=caption)
    else:
        caption = str(item.get("caption") or "📸 صورة فورية من موبايلك")[:200]
        if raw_img:
            await bot.send_photo(
                chat_id=user_id,
                photo=BufferedInputFile(raw_img, filename="remote_snap.jpg"),
                caption=caption,
            )

    if lat != 0.0 or lon != 0.0:
        try:
            await bot.send_location(chat_id=user_id, latitude=lat, longitude=lon)
        except Exception:
            pass


async def _poll_single_device(bot: Bot, uid: int, tok: str, sem: asyncio.Semaphore) -> None:
    async with sem:
        inbox = await asyncio.to_thread(_fb_get, f"devices/{tok}/inbox")
        if not isinstance(inbox, dict):
            return
        for item_key, item_val in list(inbox.items()):
            await asyncio.to_thread(_fb_delete, f"devices/{tok}/inbox/{item_key}")
            if isinstance(item_val, dict):
                try:
                    await _deliver_inbox_item(bot, uid, item_val)
                except Exception:
                    logging.debug("Failed delivering inbox item %s for %s", item_key, uid, exc_info=True)


async def firebase_inbox_poll_loop(bot: Bot, interval_sec: int = 8) -> None:
    """Poll Firebase Relay inbox concurrently (bounded Semaphore) and forward photos/alerts to Telegram."""
    await asyncio.sleep(5)
    sem = asyncio.Semaphore(15)
    while True:
        try:
            db = await get_db()
            rows = await (
                await db.execute("SELECT user_id, device_token FROM paired_devices WHERE device_token != ''")
            ).fetchall()
            if rows:
                await asyncio.gather(
                    *(_poll_single_device(bot, int(r["user_id"]), str(r["device_token"]), sem) for r in rows),
                    return_exceptions=True,
                )
        except Exception:
            logging.debug("Firebase inbox sync tick error", exc_info=True)
        await asyncio.sleep(interval_sec)