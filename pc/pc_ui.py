"""Telegram `/pc` Control Hub UI, QR/6-digit pairing, callbacks, and Instant Drop trigger helper."""
from __future__ import annotations

import base64
import html
import io
import time
from typing import Any

from aiogram import Bot
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from pc.pc_bridge import (
    LATEST_PC_AGENT_VERSION,
    build_pc_qr_payload,
    create_pc_pairing_code,
    get_available_pc_exe_info,
    get_paired_pc,
    get_pc_copilot_session,
    push_instant_drop_to_pc,
    send_command_to_pc,
    set_pc_preferences,
)
from phone.android_bridge import send_command_to_phone

_INSTANT_DROP_CUES = (
    "ابعته للاب", "ابعتها للاب", "ابعته للكمبيوتر", "ابعتها للكمبيوتر",
    "نزله على اللاب", "نزلها على اللاب", "نزله علي اللاب", "نزلها علي اللاب",
    "نزله على الكمبيوتر", "نزله علي الكمبيوتر", "على اللاب", "علي اللاب",
    "للكمبيوتر", "لل pc", "لـ pc", "drop to pc", "send to pc", "to pc",
)


def is_instant_drop_to_pc_caption(caption: str) -> bool:
    low = (caption or "").strip().lower()
    if not low:
        return False
    return any(c in low for c in _INSTANT_DROP_CUES)


async def maybe_auto_drop_media_to_pc(
    user_id: int,
    *,
    filename: str,
    raw_bytes: bytes,
    caption: str = "",
) -> tuple[bool, str]:
    """Drop media to PC immediately if explicitly requested in caption OR if user enabled auto-drop."""
    explicit = is_instant_drop_to_pc_caption(caption)
    dev = await get_paired_pc(user_id)
    if not dev:
        if explicit:
            return True, "💻 الكمبيوتر مش مربوط حالياً — اربطه الأول من /pc عشان أبعثلك الملفات عليه فوراً."
        return False, ""

    if explicit:
        _, msg = await push_instant_drop_to_pc(user_id, filename=filename, raw_bytes=raw_bytes)
        return True, msg

    if dev.get("instant_drop_auto") and dev.get("online") and len(raw_bytes) <= 4_000_000:
        await push_instant_drop_to_pc(user_id, filename=filename, raw_bytes=raw_bytes)
    return False, ""


async def render_pc_hub_view(
    user_id: int, generate_code: bool = False
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the `/pc` Telegram Control Hub with 6-digit pairing, QR, download, and instant controls."""
    dev = await get_paired_pc(user_id)
    is_connected = bool(dev and int(dev.get("last_seen") or 0) > 0)
    code = await create_pc_pairing_code(user_id, force_new=generate_code) if (generate_code or not is_connected) else ""
    exe_info = get_available_pc_exe_info()

    if is_connected:
        state_icon = "🟢 متصل الآن" if dev["online"] else "🟡 مربوط (في الخلفية)"
        win = f"\n🪟 النافذة الحالية: {html.escape(dev['active_window'][:70])}" if dev.get("active_window") else ""
        ws = f"\n📂 مساحة العمل الآمنة: <code>{html.escape(dev['workspace_dir'][:90])}</code>" if dev.get("workspace_dir") else ""
        cw_lbl = "مفعّل 🟢" if dev.get("clipboard_watch") else "متوقف ⚪"
        drop_lbl = "مفعّل 🟢" if dev.get("instant_drop_auto") else "يدوي ⚪"
        foc_lbl = "نشط 🎯" if dev.get("focus_active") else "متوقف"
        code_line = f"\n🔑 كود إعادة الربط: <code>{code}</code>" if code else ""
        text = (
            "💻 <b>مركز التحكم في الكمبيوتر (A3MELY PC Agent)</b>\n\n"
            f"🖥️ الجهاز: <b>{html.escape(dev['device_name'])}</b> ({state_icon}){win}{ws}\n"
            f"📋 مراقب الحافظة: {cw_lbl} | 📥 النقل التلقائي: {drop_lbl}\n"
            f"🎯 وضع التركيز الموحد: {foc_lbl}{code_line}\n\n"
            "⚡ اضغط <b>Alt + Space</b> على الكمبيوتر في أي وقت لتحليل الشاشة وحل الأخطاء أو ترجمة المحاضرة فوراً!\n"
            "🛡️ أمان كامل: يعمل بصلاحيات المستخدم العادية فقط بدون أي Keyloggers أو Injections."
        )
    else:
        text = (
            "💻 <b>ربط الكمبيوتر (A3MELY Windows Tray Agent)</b>\n\n"
            "برنامج خفيف جداً يشتغل في الـ System Tray (أقل من 15 ميجا) بصلاحيات عادية آمنة 100%:\n"
            "• <b>Alt + Space</b>: قراءة الشاشة وحل أخطاء الكود أو ترجمة PDF أو تجهيز ردود العملاء.\n"
            "• <b>بحث ذكي في فولدر واحد آمن</b> تحدده بنفسك.\n"
            "• <b>وضع تركيز موحد</b> للكمبيوتر والموبايل + تحكم عن بُعد ونقل ملفات فوري.\n\n"
            f"🔑 <b>كود الربط السريع (صالح 10 دقائق):</b> <code>{code}</code>\n\n"
            "1️⃣ حمّل وشغّل <code>A3MELY-PC-Agent.exe</code> من الزرار تحت.\n"
            "2️⃣ اكتب الكود المكون من 6 أرقام أو امسح/الصق كود الـ QR."
        )

    dl_label = (
        f"📥 تحميل A3MELY PC Agent v{exe_info['version_name']} (.exe)"
        if exe_info["is_valid_binary"]
        else "📥 تحميل / تعليمات تشغيل PC Agent"
    )
    rows: list[list[InlineKeyboardButton]] = [[InlineKeyboardButton(text=dl_label, callback_data="pc:download")]]

    if is_connected:
        rows.append(
            [
                InlineKeyboardButton(text="👁️ شوف وحلل الشاشة", callback_data="pc:copilot"),
                InlineKeyboardButton(text="📸 لقطة سريعة", callback_data="pc:snap"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text="🔓 إيقاف التركيز" if dev.get("focus_active") else "🎯 تركيز موحد (30د)",
                    callback_data="pc:focus_off" if dev.get("focus_active") else "pc:focus_on",
                ),
                InlineKeyboardButton(text="🔒 قفل الشاشة", callback_data="pc:lock"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text="📋 إيقاف الحافظة" if dev.get("clipboard_watch") else "📋 تفعيل مراقب الحافظة",
                    callback_data="pc:clip_toggle",
                ),
                InlineKeyboardButton(
                    text="📥 نقل تلقائي: ON" if dev.get("instant_drop_auto") else "📥 نقل تلقائي: OFF",
                    callback_data="pc:drop_toggle",
                ),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(text="🔑 كود / QR إعادة ربط", callback_data="pc:qr"),
                InlineKeyboardButton(text="🔄 تحديث", callback_data="pc:refresh"),
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(text="📱 إظهار QR Code للربط", callback_data="pc:qr"),
                InlineKeyboardButton(text="🔄 تحديث الحالة", callback_data="pc:refresh"),
            ]
        )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def handle_pc_callback(callback: CallbackQuery, bot: Bot) -> None:
    """Handle all `pc:*` inline keyboard actions cleanly."""
    uid = callback.from_user.id
    chat_id = callback.message.chat.id if callback.message else uid
    data = (callback.data or "").strip()
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "refresh":
        text, kb = await render_pc_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer("تم التحديث 🔄")
        return

    if action == "qr":
        code = await create_pc_pairing_code(uid)
        uri = build_pc_qr_payload(code)
        await callback.answer("جهزتلك كود الربط والـ QR 📱")
        try:
            import qrcode

            img = qrcode.make(uri)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            await bot.send_photo(
                chat_id=chat_id,
                photo=BufferedInputFile(buf.getvalue(), filename="a3mely-pc-pair-qr.png"),
                caption=(
                    f"💻 <b>كود ربط الكمبيوتر:</b> <code>{code}</code>\n"
                    f"🔗 أو الصق النص ده داخل البرنامج:\n<code>{uri}</code>"
                ),
                parse_mode="HTML",
            )
        except Exception:
            await bot.send_message(
                chat_id=chat_id,
                text=f"💻 كود ربط الكمبيوتر: <code>{code}</code>\n🔗 رابط الربط: <code>{uri}</code>",
                parse_mode="HTML",
            )
        return

    if action == "download":
        exe_info = get_available_pc_exe_info()
        if exe_info["exists"] and exe_info["is_valid_binary"]:
            await callback.answer("جاري إرسال تطبيق الكمبيوتر 💻")
            await bot.send_document(
                chat_id=chat_id,
                document=FSInputFile(exe_info["path"], filename="A3MELY-PC-Agent.exe"),
                caption=(
                    f"💻 <b>A3MELY PC Agent v{exe_info['version_name']}</b>\n"
                    "شغّل الملف مباشرة (بدون تثبيت)، هيظهر في الـ System Tray واكتب كود الربط المكون من 6 أرقام!"
                ),
                parse_mode="HTML",
            )
        else:
            await callback.answer("الملف قيد التجهيز على GitHub Actions ⏳", show_alert=True)
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    "⏳ ملف <code>A3MELY-PC-Agent.exe</code> بيتبني تلقائياً عبر GitHub Actions (Windows).\n"
                    "لو مستعجل تقدر تشغله مباشرة من فولدر <code>pc-agent/</code> بالأمر:\n"
                    "<code>pip install -r pc-agent/requirements.txt &amp;&amp; python pc-agent/main.py</code>"
                ),
                parse_mode="HTML",
            )
        return

    if action == "lock":
        await callback.answer("جاري قفل شاشة الكمبيوتر 🔒")
        _, msg, _ = await send_command_to_pc(uid, "lock", {}, timeout_sec=15.0)
        await bot.send_message(chat_id=chat_id, text=f"🔒 {msg}")
        return

    if action in ("focus_on", "focus_off"):
        mode = "on" if action == "focus_on" else "off"
        await callback.answer("جاري ضبط وضع التركيز الموحد 🎯")
        _, msg_pc, _ = await send_command_to_pc(uid, "focus_mode", {"mode": mode, "minutes": 30}, timeout_sec=18.0)
        if mode == "on":
            await set_pc_preferences(uid, focus_until=int(time.time()) + 1800)
        else:
            await set_pc_preferences(uid, focus_until=0)
        # Also mirror to Android phone if paired
        from phone.android_bridge import get_paired_device

        ph = await get_paired_device(uid)
        ph_line = ""
        if ph and int(ph.get("last_seen") or 0) > 0:
            _, msg_ph = await send_command_to_phone(
                uid, "focus_lock" if mode == "on" else "focus_unlock", {"minutes": 30} if mode == "on" else {}
            )
            ph_line = f"\n📱 الموبايل: {msg_ph}"
        await bot.send_message(chat_id=chat_id, text=f"🎯 وضع التركيز الموحد:\n💻 الكمبيوتر: {msg_pc}{ph_line}")
        return

    if action == "clip_toggle":
        dev = await get_paired_pc(uid)
        new_state = not bool(dev and dev.get("clipboard_watch"))
        ok, msg, _ = await send_command_to_pc(uid, "clipboard_watch", {"enabled": new_state}, timeout_sec=15.0)
        if ok:
            await set_pc_preferences(uid, clipboard_watch=new_state)
        await callback.answer(msg[:180], show_alert=not ok)
        text, kb = await render_pc_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
        return

    if action == "drop_toggle":
        dev = await get_paired_pc(uid)
        new_state = not bool(dev and dev.get("instant_drop_auto"))
        await set_pc_preferences(uid, instant_drop_auto=new_state)
        await callback.answer("تم تفعيل النقل التلقائي للكمبيوتر 📥" if new_state else "تم تحويل النقل للكمبيوتر لوضع يدوي ⚪")
        text, kb = await render_pc_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
        return

    if action in ("snap", "copilot"):
        await callback.answer("جاري التقاط شاشة الكمبيوتر... 👁️")
        ok, msg, payload = await send_command_to_pc(uid, "capture_screen", {"quality": 72, "max_width": 1600}, timeout_sec=25.0)
        if not ok or not payload.get("image_b64"):
            await bot.send_message(chat_id=chat_id, text=msg)
            return
        raw_img = base64.b64decode(str(payload["image_b64"]))
        win = str(payload.get("window_title") or "")
        if action == "snap":
            await bot.send_photo(
                chat_id=chat_id,
                photo=BufferedInputFile(raw_img, filename="pc_snap.jpg"),
                caption=f"📸 لقطة شاشة الكمبيوتر ({win[:80]})" if win else "📸 لقطة شاشة الكمبيوتر",
            )
            return
        from pc.pc_inbox_sync import run_pc_screen_copilot

        await run_pc_screen_copilot(bot, uid, raw_img, window_title=win, auto_copy_to_pc=True, show_pc_popup=True)
        return

    if action in ("cop_pc", "cop_ph") and len(parts) >= 3 and parts[2].isdigit():
        sess = await get_pc_copilot_session(uid, int(parts[2]))
        if not sess or not sess.get("suggested_text"):
            await callback.answer("⚠️ الجلسة انتهت أو النص غير متاح.", show_alert=True)
            return
        txt = str(sess["suggested_text"])
        if action == "cop_pc":
            ok, msg, _ = await send_command_to_pc(uid, "clipboard_set", {"text": txt}, timeout_sec=12.0)
            await callback.answer("📋 تم النسخ للكمبيوتر ✅" if ok else msg[:180], show_alert=not ok)
        else:
            ok, msg = await send_command_to_phone(uid, "clipboard", {"text": txt}, timeout_sec=12.0)
            await callback.answer("📋 تم النسخ للموبايل ✅" if ok else msg[:180], show_alert=not ok)
        return

    if action == "clip" and len(parts) >= 4 and parts[3].isdigit():
        sub_act = parts[2]
        sess = await get_pc_copilot_session(uid, int(parts[3]))
        if not sess or not sess.get("raw_content"):
            await callback.answer("⚠️ النص المنسوخ غير متاح.", show_alert=True)
            return
        raw_txt = str(sess["raw_content"])
        await callback.answer("جاري المعالجة... ⚡")
        if sub_act == "summarize":
            from features.smart_summarizer import summarize_text

            res = await summarize_text(raw_txt, title=sess.get("window_title") or "الحافظة")
            await bot.send_message(chat_id=chat_id, text=res, parse_mode="HTML")
        elif sub_act == "translate":
            from features.translator import translate_text

            res = await translate_text(raw_txt)
            await send_command_to_pc(uid, "clipboard_set", {"text": res[:3000]}, timeout_sec=10.0)
            await bot.send_message(chat_id=chat_id, text=f"🌐 الترجمة (تم نسخها لحافظة الكمبيوتر أيضاً):\n\n{res}")
        elif sub_act == "note":
            from features.vault import save_vault_item

            title = (sess.get("window_title") or "ملاحظة من حافظة الكمبيوتر")[:50]
            res = await save_vault_item(uid, title, raw_txt)
            await bot.send_message(chat_id=chat_id, text=f"📌 {res}")
        return

    await callback.answer()
