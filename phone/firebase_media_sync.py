"""Background Firebase Relay inbox watcher for remote Camera photos, Anti-Theft alerts,
Android Share-Sheet items, On-Device Voice Commands, and Smart Context Triggers."""
import asyncio
import base64
import logging

from aiogram import Bot
from aiogram.types import BufferedInputFile

from core.brain_backup import backup_db_snapshot
from core.db import get_db, save_message
from phone.firebase_relay import _fb_delete, _fb_get


async def _handle_shared_item(bot: Bot, user_id: int, item: dict, raw_img: bytes) -> None:
    """Handle content shared from any Android app via Share -> A3MELY (ACTION_SEND)."""
    action = str(item.get("action") or "agent").strip().lower()
    text = str(item.get("text") or "").strip()

    if action == "scan" and raw_img:
        from features.doc_scanner import scan_and_send_photo_bytes

        await scan_and_send_photo_bytes(bot, user_id, raw_img)
        return

    if action == "vault":
        from features.vault import save_vault_item

        title = str(item.get("title") or "مشاركة من الموبايل")[:50]
        res = await save_vault_item(user_id, title, text or "[صورة مشاركة]")
        await bot.send_message(chat_id=user_id, text=f"📲 {res}")
        return

    if action == "watch" and text:
        from features.price_watchdog import add_watch_item, add_watch_item_by_name

        if text.startswith("http://") or text.startswith("https://"):
            _, msg = await add_watch_item(user_id, user_id, text)
        else:
            _, msg = await add_watch_item_by_name(user_id, user_id, text)
        await bot.send_message(chat_id=user_id, text=f"📲 {msg}")
        return

    if action == "summarize" and text:
        from features.smart_summarizer import extract_youtube_url, summarize_text, summarize_youtube

        yt = extract_youtube_url(text)
        if yt:
            res = await summarize_youtube(yt)
            await bot.send_message(chat_id=user_id, text=res, parse_mode="HTML")
            return
        res = await summarize_text(text, title="المحتوى المُشارك")
        await bot.send_message(chat_id=user_id, text=res, parse_mode="HTML")
        return

    # Default: run through local_brain or full AI agent (supports text, links, and shared images!)
    await _run_text_or_media_command(bot, user_id, text, raw_img=raw_img, source_tag="📲 مشاركة من الموبايل")


async def _run_text_or_media_command(
    bot: Bot, user_id: int, text: str, raw_img: bytes = b"", source_tag: str = "🎙️ أمر صوتي من الموبايل"
) -> None:
    from core.agent import run_agent
    from core.local_brain import try_local_brain
    from core.moderation import check_content_safety
    from core.scheduler import get_tz

    clean = (text or "").strip()
    if clean:
        ok_safe, safe_msg = check_content_safety(user_id, clean)
        if not ok_safe:
            await bot.send_message(chat_id=user_id, text=safe_msg)
            return

    if clean and not raw_img:
        local_res = await try_local_brain(bot, user_id, user_id, clean, get_tz())
        if local_res is not None:
            local_reply, local_kb = local_res
            if not local_reply.startswith("__"):
                await save_message(user_id, "user", f"[{source_tag}] {clean}")
                await save_message(user_id, "model", local_reply)
                await bot.send_message(
                    chat_id=user_id,
                    text=f"{source_tag}: «{clean[:100]}»\n\n{local_reply}",
                    reply_markup=local_kb,
                )
                return

    reply, _ = await run_agent(
        bot,
        user_id,
        user_id,
        user_message=clean,
        media_bytes=raw_img if raw_img else None,
        media_mime_type="image/jpeg" if raw_img else None,
    )
    if clean:
        await save_message(user_id, "user", f"[{source_tag}] {clean}")
    if reply and reply.strip() != "__SILENT__":
        await save_message(user_id, "model", reply)
        header = f"{source_tag}: «{clean[:80]}»\n\n" if clean else f"{source_tag}:\n\n"
        await bot.send_message(chat_id=user_id, text=f"{header}{reply}")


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
        url_str = str(item.get("url") or "")[:200]
        if url_str:
            from core.web_session_memory import record_browsed_links

            record_browsed_links(user_id, url_str, [])
        done_txt = (
            f"✅ تم تسجيل دخولك بنجاح وحفظ الجلسة بأمان!\n"
            f"🔗 {url_str[:140]}\n\n"
            f"قولي دلوقتي عايزني أشوفلك أو أقدم لك على إيه في الخلفية! 🚀"
        )
        try:
            await save_message(user_id, "model", done_txt)
        except Exception:
            pass
        await bot.send_message(
            chat_id=user_id,
            text=done_txt,
            disable_web_page_preview=True,
        )
        return

    if kind == "web_hitl_done":
        from features.web_hitl_handoff import complete_hitl_task

        await complete_hitl_task(
            bot,
            user_id,
            task_id=str(item.get("task_id") or ""),
            resumed_url=str(item.get("url") or ""),
            extracted_text=str(item.get("extracted_text") or ""),
            source_device="phone",
        )
        return

    if kind == "shared_item":
        await _handle_shared_item(bot, user_id, item, raw_img)
        return

    if kind == "voice_command":
        voice_text = str(item.get("text") or "").strip()
        if voice_text:
            await _run_text_or_media_command(
                bot, user_id, voice_text, source_tag="🎙️ أمر صوتي فوري من الموبايل"
            )
        return

    if kind == "context_event":
        from phone.context_triggers import handle_phone_context_event

        ev_name = str(item.get("event") or "").strip()
        if ev_name:
            await handle_phone_context_event(bot, user_id, ev_name, meta=item)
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


async def firebase_inbox_poll_loop(bot: Bot, interval_sec: int = 8) -> None:
    """Poll Firebase Relay inbox for paired devices, forward items to Telegram, and flush deferred commands."""
    from phone.smart_fallback import flush_deferred_commands_for_user

    await asyncio.sleep(5)
    tick = 0
    while True:
        try:
            tick += 1
            db = await get_db()
            rows = await (
                await db.execute("SELECT user_id, device_token FROM paired_devices WHERE device_token != ''")
            ).fetchall()
            for row in rows:
                uid = int(row["user_id"])
                tok = str(row["device_token"])
                inbox = await asyncio.to_thread(_fb_get, f"devices/{tok}/inbox")
                if isinstance(inbox, dict):
                    for item_key, item_val in list(inbox.items()):
                        await asyncio.to_thread(_fb_delete, f"devices/{tok}/inbox/{item_key}")
                        if isinstance(item_val, dict):
                            try:
                                await _deliver_inbox_item(bot, uid, item_val)
                            except Exception:
                                logging.debug("Failed delivering inbox item %s for %s", item_key, uid, exc_info=True)
                # Periodically flush any deferred offline alarms once device comes back online
                if tick % 4 == 0:
                    try:
                        await flush_deferred_commands_for_user(bot, uid)
                    except Exception:
                        pass
        except Exception:
            logging.debug("Firebase inbox sync tick error", exc_info=True)
        await asyncio.sleep(interval_sec)
