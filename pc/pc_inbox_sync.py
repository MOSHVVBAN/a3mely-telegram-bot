"""Background Firebase Relay inbox watcher for A3MELY Windows PC Companion.

Handles PC-initiated events arriving on `a3mely_relay/pc_<user_id>/inbox`:
- `screen_copilot`: Triggered by `Alt + Space` on Windows -> runs `vision_screen_agent`,
  auto-copies the best fix/translation/reply to PC clipboard, shows a lightweight PC pop-up,
  and sends the structured result + 1-tap buttons to Telegram.
- `clipboard_clip`: Optional Smart Clipboard Watcher -> sends 1-tap Summarize / Translate /
  Save-Note buttons to Telegram (or runs auto-action immediately).
- `instant_drop_file`: Cross-Device Instant Drop (PC -> Telegram/Mobile).
- `pc_disconnected`: Cleanly unpairs the PC from SQLite.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from pc.crypto import decrypt_payload
from pc.firebase_relay import delete_pc_inbox_item, fetch_pc_inbox
from pc.pc_bridge import (
    init_pc_tables,
    save_pc_copilot_session,
    send_command_to_pc,
    unpair_pc,
)


def _extract_best_copilot_copy_text(analysis: dict[str, Any]) -> str:
    """Pick the most useful ready-to-paste snippet (suggested reply, fix step, or summary)."""
    replies = analysis.get("suggested_replies") or []
    if replies and isinstance(replies[0], dict):
        txt = str(replies[0].get("text") or "").strip()
        if txt:
            return txt
    steps = analysis.get("resolution_steps") or []
    if steps:
        return "\n".join(str(s).strip() for s in steps[:4] if str(s).strip())
    return str(analysis.get("context_summary") or "").strip()


def _build_pc_copilot_goal(window_title: str, custom_goal: str = "") -> str:
    if custom_goal.strip():
        return custom_goal.strip()
    wt = (window_title or "").lower()
    if any(k in wt for k in ("visual studio", "vscode", "pycharm", "terminal", "powershell", "cmd", "error", "code")):
        return (
            f"شاشة برمجة على ويندوز ({window_title}). لو فيه Error أو Warning اشرح سببه باختصار "
            "وهات الحل أو الكود الصحيح الجاهز للنسخ فوراً."
        )
    if any(k in wt for k in ("pdf", "adobe", "edge", "lecture", "slides", "powerpoint", "word")):
        return (
            f"مستند أو محاضرة على ويندوز ({window_title}). لخّص وترجم أهم النقاط للعربية بوضوح "
            "وهات خلاصة جاهزة للنسخ."
        )
    if any(k in wt for k in ("whatsapp", "telegram", "upwork", "fiverr", "mostaql", "mail", "gmail", "outlook")):
        return (
            f"محادثة أو إيميل على ويندوز ({window_title}). افهم المطلوب وجهّز أفضل رد احترافي "
            "بأسلوبي الحقيقي جاهز للنسخ والإرسال فوراً."
        )
    return (
        f"شاشة كمبيوتر ويندوز النشطة ({window_title or 'Desktop'}). "
        "لو فيها Error برمجي هات الحل، لو فيها محاضرة/مقال إنجليزي ترجمه ولخصه، ولو فيها شات عميل جهّز أفضل رد جاهز للنسخ."
    )


async def run_pc_screen_copilot(
    bot: Bot | None,
    user_id: int,
    img_bytes: bytes,
    *,
    window_title: str = "",
    custom_goal: str = "",
    auto_copy_to_pc: bool = True,
    show_pc_popup: bool = True,
    send_to_telegram: bool = True,
) -> dict[str, Any]:
    """Run Gemini Vision Screen Co-Pilot on a Windows screenshot and sync result to PC + Telegram."""
    from features.vision_screen_agent import (
        analyze_screen_image,
        format_vision_analysis_report,
        remember_last_screen_image,
    )

    remember_last_screen_image(user_id, img_bytes, "image/jpeg")
    goal = _build_pc_copilot_goal(window_title, custom_goal)
    analysis = await analyze_screen_image(
        user_id=user_id,
        image_bytes=img_bytes,
        mime_type="image/jpeg",
        user_goal=goal,
    )
    copy_text = _extract_best_copilot_copy_text(analysis)
    report = format_vision_analysis_report(analysis)
    header = f"💻 <b>مساعد شاشة الكمبيوتر</b> ({window_title[:70]})\n\n" if window_title else "💻 <b>مساعد شاشة الكمبيوتر</b>\n\n"

    sid = await save_pc_copilot_session(
        user_id,
        source_type="screen",
        window_title=window_title,
        summary=str(analysis.get("context_summary") or "")[:1200],
        suggested_text=copy_text[:2400],
        raw_content=str(analysis.get("extracted_text") or "")[:2000],
    )

    copied_note = ""
    if auto_copy_to_pc and copy_text:
        ok_copy, _, _ = await send_command_to_pc(
            user_id,
            "copilot_popup" if show_pc_popup else "clipboard_set",
            {
                "title": f"A3MELY Co-Pilot — {analysis.get('app_name') or 'PC'}",
                "summary": str(analysis.get("context_summary") or copy_text)[:600],
                "copy_text": copy_text[:2400],
                "auto_copy": True,
            },
            timeout_sec=10.0,
        )
        if ok_copy:
            copied_note = "\n\n📋 تم نسخ الحل/الرد تلقائياً لحافظة الكمبيوتر — اعمل Ctrl+V فوراً!"
    elif show_pc_popup:
        await send_command_to_pc(
            user_id,
            "copilot_popup",
            {
                "title": f"A3MELY Co-Pilot — {analysis.get('app_name') or 'PC'}",
                "summary": str(analysis.get("context_summary") or "")[:600],
                "copy_text": copy_text[:2400],
                "auto_copy": False,
            },
            timeout_sec=10.0,
        )

    if send_to_telegram and bot is not None:
        rows = []
        if copy_text:
            rows.append(
                [
                    InlineKeyboardButton(text="📋 انسخ للكمبيوتر", callback_data=f"pc:cop_pc:{sid}"),
                    InlineKeyboardButton(text="📱 انسخ للموبايل", callback_data=f"pc:cop_ph:{sid}"),
                ]
            )
        kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        try:
            await bot.send_message(
                chat_id=user_id,
                text=f"{header}{report}{copied_note}"[:4000],
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception:
            await bot.send_message(
                chat_id=user_id,
                text=f"💻 مساعد شاشة الكمبيوتر\n\n{report}{copied_note}"[:4000],
                reply_markup=kb,
            )

    return {
        "session_id": sid,
        "analysis": analysis,
        "copy_text": copy_text,
        "report": report + copied_note,
    }


async def _handle_clipboard_clip(bot: Bot, user_id: int, item: dict[str, Any]) -> None:
    clip_text = str(item.get("text") or "").strip()
    if not clip_text:
        return
    win_title = str(item.get("window_title") or "").strip()[:80]
    clip_kind = str(item.get("clip_kind") or "text").strip().lower()
    sid = await save_pc_copilot_session(
        user_id,
        source_type="clipboard",
        window_title=win_title,
        summary=clip_text[:300],
        suggested_text=clip_text[:2400],
        raw_content=clip_text[:4000],
    )
    preview = clip_text[:280] + ("…" if len(clip_text) > 280 else "")
    kind_icon = "🔗 لينك" if clip_kind == "url" else ("💻 كود" if clip_kind == "code" else "📋 نص")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📝 لخّص", callback_data=f"pc:clip:summarize:{sid}"),
                InlineKeyboardButton(text="🌐 ترجم", callback_data=f"pc:clip:translate:{sid}"),
            ],
            [
                InlineKeyboardButton(text="📌 احفظ في نوتة", callback_data=f"pc:clip:note:{sid}"),
                InlineKeyboardButton(text="📱 انسخ للموبايل", callback_data=f"pc:cop_ph:{sid}"),
            ],
        ]
    )
    src = f" من ({win_title})" if win_title else ""
    await bot.send_message(
        chat_id=user_id,
        text=f"✨ مراقب الحافظة الذكي — نسخت {kind_icon}{src}:\n\n«{preview}»\n\nاختار أعملك إيه فيه فوراً 👇",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


async def _handle_instant_drop_from_pc(bot: Bot, user_id: int, item: dict[str, Any]) -> None:
    filename = str(item.get("filename") or "file_from_pc.bin").strip()[:120]
    caption = str(item.get("caption") or f"📤 ملف فوري من الكمبيوتر: {filename}")[:400]
    file_b64 = str(item.get("file_b64") or "")
    url_str = str(item.get("url") or "").strip()
    text_str = str(item.get("text") or "").strip()

    if file_b64 and len(file_b64) < 6_000_000:
        try:
            raw = base64.b64decode(file_b64)
        except Exception:
            raw = b""
        if raw:
            low = filename.lower()
            if low.endswith((".jpg", ".jpeg", ".png", ".webp")):
                await bot.send_photo(
                    chat_id=user_id,
                    photo=BufferedInputFile(raw, filename=filename),
                    caption=caption,
                )
            else:
                await bot.send_document(
                    chat_id=user_id,
                    document=BufferedInputFile(raw, filename=filename),
                    caption=caption,
                )
            return
    if url_str or text_str:
        await bot.send_message(
            chat_id=user_id,
            text=f"📤 إرسال فوري من الكمبيوتر:\n\n{url_str or text_str}"[:4000],
            disable_web_page_preview=False,
        )


async def deliver_pc_inbox_item(bot: Bot, user_id: int, item: dict[str, Any]) -> None:
    """Process a single decrypted PC inbox event."""
    kind = str(item.get("type") or "").strip().lower()
    if kind == "pc_paired":
        dev_name = str(item.get("device_name") or "الكمبيوتر").strip()[:60]
        ws_dir = str(item.get("workspace_dir") or "").strip()[:260]
        db = await get_db()
        await db.execute(
            "UPDATE paired_pcs SET device_name=?, workspace_dir=?, last_seen=? WHERE user_id=?",
            (dev_name, ws_dir, int(item.get("ts") or 0) or int(__import__("time").time()), int(user_id)),
        )
        await db.commit()
        await bot.send_message(
            chat_id=user_id,
            text=f"💻 تم ربط جهازك ({dev_name}) بنجاح! دلوقتي تقدر تتحكم فيه من هنا أو تضغط Alt + Space على الكمبيوتر في أي وقت 🚀",
        )
        return

    if kind == "pc_disconnected":
        await unpair_pc(user_id)
        await bot.send_message(
            chat_id=user_id,
            text="🔓 تم فصل جهاز الكمبيوتر ومسح جلسة الربط بنجاح.\nتقدر تربطه تاني في أي وقت من /pc.",
        )
        return

    if kind == "screen_copilot":
        img_b64 = str(item.get("image_b64") or "")
        if not img_b64 or len(img_b64) > 6_000_000:
            return
        try:
            raw_img = base64.b64decode(img_b64)
        except Exception:
            return
        await run_pc_screen_copilot(
            bot,
            user_id,
            raw_img,
            window_title=str(item.get("window_title") or ""),
            custom_goal=str(item.get("prompt") or ""),
            auto_copy_to_pc=bool(item.get("auto_copy", True)),
            show_pc_popup=True,
            send_to_telegram=True,
        )
        return

    if kind == "clipboard_clip":
        await _handle_clipboard_clip(bot, user_id, item)
        return

    if kind == "instant_drop_file":
        await _handle_instant_drop_from_pc(bot, user_id, item)
        return

    if kind == "pc_quick_cmd":
        txt = str(item.get("text") or "").strip()[:600]
        if txt:
            from core.agent import run_agent
            from core.web_bot_adapter import WebBotAdapter

            asyncio.create_task(run_agent(bot=WebBotAdapter(), user_id=user_id, chat_id=user_id, user_message=txt))
        return

    if kind == "pc_alarm_fired":
        al_kind = str(item.get("kind") or "alarm").strip().lower()
        lbl = str(item.get("label") or "منبه اعملي").strip()[:120]
        t_str = str(item.get("time_str") or "").strip()[:20]
        dev_name = str(item.get("device_name") or "الكمبيوتر").strip()[:60]
        icon = "🎓" if al_kind == "study" else ("⏱️" if al_kind == "timer" else "⏰")
        header = (
            "انتهت جلسة المذاكرة"
            if al_kind == "study"
            else ("انتهى المؤقت" if al_kind == "timer" else "منبه الكمبيوتر شغال الآن")
        )
        time_part = f" ({t_str})" if t_str else ""
        await bot.send_message(
            chat_id=user_id,
            text=f"{icon} <b>{header}</b> على {dev_name}{time_part}\n📌 {lbl}",
            parse_mode="HTML",
        )
        return

    if kind == "pc_hitl_done":
        from features.web_hitl_handoff import complete_hitl_task

        await complete_hitl_task(
            bot,
            user_id,
            task_id=str(item.get("task_id") or ""),
            resumed_url=str(item.get("url") or ""),
            source_device="pc",
        )
        return

    if kind == "screenshot_snap":
        img_b64 = str(item.get("image_b64") or "")
        if img_b64 and len(img_b64) < 6_000_000:
            raw = base64.b64decode(img_b64)
            win = str(item.get("window_title") or "").strip()
            cap = f"📸 لقطة سريعة من شاشة الكمبيوتر ({win[:80]})" if win else "📸 لقطة سريعة من شاشة الكمبيوتر"
            await bot.send_photo(
                chat_id=user_id,
                photo=BufferedInputFile(raw, filename="pc_screen.jpg"),
                caption=cap,
            )


async def pc_firebase_inbox_poll_loop(bot: Bot, interval_sec: int = 5) -> None:
    """Poll Firebase `a3mely_relay/pc_<user_id>/inbox` for all paired PCs."""
    await asyncio.sleep(6)
    await init_pc_tables()
    while True:
        try:
            db = await get_db()
            rows = await (
                await db.execute(
                    "SELECT user_id, device_token, session_secret FROM paired_pcs WHERE device_token != ''"
                )
            ).fetchall()
            for row in rows:
                uid = int(row["user_id"])
                from pc.pc_update_notifier import maybe_notify_pc_update

                await maybe_notify_pc_update(bot, uid)
                tok = str(row["device_token"])
                secret = str(row["session_secret"] or "")
                inbox = await fetch_pc_inbox(tok)
                if not isinstance(inbox, dict):
                    continue
                for item_key, raw_val in list(inbox.items()):
                    await delete_pc_inbox_item(tok, item_key)
                    item = decrypt_payload(raw_val, secret)
                    if not isinstance(item, dict):
                        continue
                    item_tok = str(item.get("device_token") or "")
                    if item_tok and item_tok != tok:
                        continue
                    try:
                        await deliver_pc_inbox_item(bot, uid, item)
                    except Exception:
                        logging.debug("Failed delivering PC inbox item %s for %s", item_key, uid, exc_info=True)
        except Exception:
            logging.debug("PC Firebase inbox poll tick error", exc_info=True)
        await asyncio.sleep(interval_sec)
