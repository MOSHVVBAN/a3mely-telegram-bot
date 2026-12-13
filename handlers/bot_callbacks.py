"""Modular Callback Query Router extracted from `bot.py` to keep every module small and clean."""
import html
import os
from datetime import datetime, timedelta
from pathlib import Path
from aiogram import Bot, F, Router
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from core.calendar_ics import build_ics_file
from core.db import add_reminder, cancel_reminder, complete_task, get_reminder_by_id
from features.habits import render_habits_view
from features.islamic_hub import render_islamic_hub_view
from features.smart_profile import clear_smart_profile, render_smart_profile_view
from knowledge import vote_knowledge_entry
from core.nag_alarm import acknowledge_nag
from features.pomodoro import render_pomodoro_view
from core.scheduler import build_briefing_text, get_tz, schedule_reminder, unschedule_reminder
from handlers.ui_views import (
    render_expenses_view,
    render_google_hub_view,
    render_phone_hub_view,
    render_reminders_view,
    render_tasks_view,
)

callbacks_router = Router()


@callbacks_router.callback_query(F.data.startswith("menu:"))
async def handle_menu_callback(callback: CallbackQuery) -> None:
    action = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    if action == "tasks":
        text, kb = await render_tasks_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "reminders":
        text, kb = await render_reminders_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "expenses":
        await callback.message.answer(await render_expenses_view(uid))
    elif action == "briefing":
        from core.scheduler import build_briefing_keyboard

        text = await build_briefing_text(uid, callback.from_user.first_name or "")
        kb = await build_briefing_keyboard(uid) if text else None
        await callback.message.answer(text or "مفيش مهام حالياً!", reply_markup=kb)
    elif action == "google":
        text, kb = await render_google_hub_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "phone":
        from phone.update_notifier import sync_phone_hub_chat_state

        base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
        text, kb = await render_phone_hub_view(uid, base_url=base)
        cur_txt = (callback.message.text or "") if callback.message else ""
        kept_id = None
        if callback.message and "ربط والتحكم في الهاتف" in cur_txt:
            try:
                await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
                kept_id = callback.message.message_id
            except Exception:
                sent = await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
                kept_id = sent.message_id if sent else None
        else:
            sent = await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
            kept_id = sent.message_id if sent else None
        await sync_phone_hub_chat_state(
            callback.bot,
            uid,
            callback.message.chat.id if callback.message else uid,
            keep_message_id=kept_id,
            is_app_up_to_date=("على أحدث إصدار" in text),
        )
    elif action == "phone_code":
        from phone.update_notifier import sync_phone_hub_chat_state

        base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
        text, kb = await render_phone_hub_view(uid, base_url=base, generate_code=True)
        kept_id = None
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
            kept_id = callback.message.message_id
        except Exception:
            sent = await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
            kept_id = sent.message_id if sent else None
        await sync_phone_hub_chat_state(
            callback.bot,
            uid,
            callback.message.chat.id if callback.message else uid,
            keep_message_id=kept_id,
            is_app_up_to_date=("على أحدث إصدار" in text),
        )
    elif action == "habits":
        text, kb = await render_habits_view(uid, get_tz())
        await callback.message.answer(text, reply_markup=kb)
    elif action == "pomodoro":
        text, kb = await render_pomodoro_view(uid, get_tz())
        await callback.message.answer(text, reply_markup=kb)
    elif action == "islamic":
        text, kb = await render_islamic_hub_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "pc":
        from pc.pc_ui import render_pc_hub_view

        text, kb = await render_pc_hub_view(uid)
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    elif action == "profile":
        text, kb = await render_smart_profile_view(uid)
        await callback.message.answer(text, reply_markup=kb if kb.inline_keyboard else None)
    await callback.answer()


@callbacks_router.callback_query(F.data == "profile:clear")
async def handle_profile_clear_cb(callback: CallbackQuery) -> None:
    await clear_smart_profile(callback.from_user.id)
    await callback.answer("تم مسح ملفي الذكي ✅")
    try:
        await callback.message.edit_text("🗑️ تم مسح بيانات «ملفي الذكي» وذاكرتك بالكامل بنجاح.\nتقدر تضيفها أو تستوردها تاني في أي وقت من `/profile`.", reply_markup=None)
    except Exception:
        pass


@callbacks_router.callback_query(F.data == "profile:import_start")
async def handle_profile_import_start_cb(callback: CallbackQuery) -> None:
    from features.memory_migration import set_awaiting_memory_import
    from features.memory_prompt_template import A3MELY_MEMORY_EXTRACTION_PROMPT

    uid = callback.from_user.id
    set_awaiting_memory_import(uid, True)
    await callback.answer("جهزتلك نص استخراج الذاكرة 📥")

    guide = (
        "📥 <b>نقل ذاكرتك الشخصية لـ A3MELY | اعملي</b>\n\n"
        "عشان ما تبدأش من الصفر، جهزتلك رسالة جاهزة تخلي المساعد اللي كنت بتستخدمه قبل كده (زي ChatGPT أو غيره) يجمعلك كل اللي يعرفه عنك بدقة ومن غير ما يمسّ أي باسوردات أو بيانات حساسة:\n\n"
        "1️⃣ افتح الملف النصي اللي تحت (أو اضغط الزرار لعرضه هنا في الشات) وانسخ الكلام اللي جواه.\n"
        "2️⃣ ابعته للمساعد التاني واستنى يطلعلك ملف ذاكرتك.\n"
        "3️⃣ انسخ النتيجة اللي هتطلعلك وابعتهالي هنا زي ما هي (رسالة أو ملف) — وهحفظها في ملفك الذكي فوراً!\n\n"
        "🛡️ <i>بياناتك خاصة بيك 100% ومبتتشاركش مع أي حد، وتقدر تمسحها في أي لحظة بضغطة واحدة.</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📋 عرض النص للنسخ المباشر من الشات", callback_data="profile:prompt_chat")]
        ]
    )
    await callback.message.answer(guide, parse_mode="HTML", reply_markup=kb)
    prompt_bytes = A3MELY_MEMORY_EXTRACTION_PROMPT.encode("utf-8")
    await callback.message.answer_document(
        document=BufferedInputFile(prompt_bytes, filename="A3MELY-Memory-Prompt.txt"),
        caption="📄 افتح الملف ده وانسخ النص كله وابعته لمساعدك التاني، وبعدها ابعتلي رده هنا!",
    )


@callbacks_router.callback_query(F.data == "profile:prompt_chat")
async def handle_profile_prompt_chat_cb(callback: CallbackQuery) -> None:
    from features.memory_migration import set_awaiting_memory_import
    from features.memory_prompt_template import split_prompt_for_telegram

    set_awaiting_memory_import(callback.from_user.id, True)
    await callback.answer("اتفضل النص جاهز للنسخ 📋")
    part1, part2 = split_prompt_for_telegram()
    await callback.message.answer(
        f"📋 <b>الجزء 1 من 2</b> (اضغط على المربع للنسخ، وادمج معاه الجزء 2 قبل الإرسال):\n<pre>{html.escape(part1)}</pre>",
        parse_mode="HTML",
    )
    await callback.message.answer(
        f"📋 <b>الجزء 2 من 2</b>:\n<pre>{html.escape(part2)}</pre>",
        parse_mode="HTML",
    )


@callbacks_router.callback_query(F.data.in_({"send_apk", "send_apk_update"}))
async def handle_send_apk_callback(callback: CallbackQuery) -> None:
    from phone.android_bridge import (
        LATEST_APK_VERSION,
        get_available_apk_info,
        get_effective_latest_apk_version,
        get_paired_device,
    )
    from phone.update_notifier import cleanup_old_apk_chat_messages, record_apk_chat_message

    uid = callback.from_user.id
    msg_text = (callback.message.text or "") if callback.message else ""
    is_update_notice = callback.data == "send_apk_update" or "نزل تحديث جديد" in msg_text
    effective_latest = get_effective_latest_apk_version()

    dev = await get_paired_device(uid)
    user_ver = int(dev.get("app_version") or 0) if dev else 0
    if dev and user_ver >= LATEST_APK_VERSION:
        await cleanup_old_apk_chat_messages(callback.bot, uid, msg_types=("update_notice", "apk_file"))
        if is_update_notice and callback.message:
            try:
                await callback.message.delete()
            except Exception:
                pass
        elif callback.message and "ربط والتحكم في الهاتف" in msg_text:
            try:
                base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
                new_text, new_kb = await render_phone_hub_view(uid, base_url=base)
                await callback.message.edit_text(new_text, reply_markup=new_kb, parse_mode="HTML")
            except Exception:
                pass
        await callback.answer("✅ تطبيقك محدّث بالفعل على أحدث نسخة!", show_alert=True)
        return

    apk_info = get_available_apk_info()
    apk_file = apk_info["path"]
    actual_apk_ver = int(apk_info.get("actual_version") or 0)
    if not apk_info["exists"] or not apk_info["is_valid_binary"]:
        await callback.answer("⏳ جاري تجهيز وبناء النسخة الجديدة من التطبيق، جرب بعد دقيقة!", show_alert=True)
        return
    if dev and actual_apk_ver > 0 and actual_apk_ver <= user_ver:
        await callback.answer("⏳ جاري تجهيز وبناء النسخة الجديدة من التطبيق حالياً، جرب بعد دقيقة!", show_alert=True)
        return

    await callback.answer("جاري إرسال أحدث نسخة من التطبيق 📲")

    # Automatically remove ALL previous APK files & old update notices from this user's chat!
    await cleanup_old_apk_chat_messages(callback.bot, uid, msg_types=("update_notice", "apk_file"))
    if is_update_notice and callback.message:
        try:
            await callback.message.delete()
        except Exception:
            pass

    caption = (
        "📲 ثبت التحديث الجديد فوق النسخة الحالية مباشرة بدون إعادة ربط!"
        if is_update_notice
        else "📲 ثبت تطبيق A3MELY على موبايلك الأندرويد، افتحه واكتب كود الربط المكون من 6 أرقام!"
    )
    sent_doc = await callback.bot.send_document(
        chat_id=callback.message.chat.id if callback.message else uid,
        document=FSInputFile(apk_file, filename="A3MELY-Companion.apk"),
        caption=caption,
    )
    if sent_doc:
        await record_apk_chat_message(
            uid,
            sent_doc.chat.id,
            sent_doc.message_id,
            "apk_file",
            effective_latest,
        )


@callbacks_router.callback_query(F.data.startswith("ics_dl:"))
async def handle_ics_download_callback(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    rem = await get_reminder_by_id(callback.from_user.id, int(id_str))
    if not rem or rem.get("cron_expr"):
        await callback.answer("الموعد غير متاح")
        return
    run_at = datetime.fromisoformat(rem["run_at"])
    if run_at.tzinfo is None:
        run_at = run_at.replace(tzinfo=get_tz())
    await callback.message.answer_document(
        document=build_ics_file(rem["id"], rem["text"], run_at),
        caption="📅 اضغط على الملف لتسجيله في تقويم موبايلك برنة المنبه الرسمية!",
    )
    await callback.answer("تم إرسال ملف التقويم 📅")


@callbacks_router.callback_query(F.data.startswith("kb_vote:"))
async def handle_kb_vote_callback(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit():
        await callback.answer("طلب غير صالح")
        return
    msg = await vote_knowledge_entry(int(parts[1]), callback.from_user.id, is_upvote=(parts[2] == "up"))
    await callback.answer(msg, show_alert=False)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@callbacks_router.callback_query(F.data.startswith("task_done:"))
async def handle_task_done_callback(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    ok = await complete_task(callback.from_user.id, int(id_str))
    await callback.answer("عاش! تم إنجاز المهمة ✅" if ok else "المهمة خلصت بالفعل")
    text, kb = await render_tasks_view(callback.from_user.id)
    await callback.message.edit_text(text, reply_markup=kb)


@callbacks_router.callback_query(F.data.startswith("rem_cancel:"))
async def handle_rem_cancel_callback(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    rem_id = int(id_str)
    ok = await cancel_reminder(callback.from_user.id, rem_id)
    if ok:
        unschedule_reminder(rem_id)
    await callback.answer("تم إلغاء التذكير ❌" if ok else "التذكير غير نشط")
    if callback.message.text and callback.message.text.startswith("⏰ تذكيراتك"):
        text, kb = await render_reminders_view(callback.from_user.id)
        await callback.message.edit_text(text, reply_markup=kb)
    else:
        await callback.message.edit_reply_markup(reply_markup=None)


@callbacks_router.callback_query(F.data.startswith("rem_ack:"))
async def handle_rem_ack_callback(callback: CallbackQuery) -> None:
    from core.nag_alarm import is_wakeup_alarm_text

    id_str = callback.data.split(":", 1)[1]
    is_wakeup = False
    if id_str.isdigit():
        rem_id = int(id_str)
        acknowledge_nag(rem_id)
        orig = await get_reminder_by_id(callback.from_user.id, rem_id)
        if orig:
            is_wakeup = is_wakeup_alarm_text(orig.get("text", ""))
    if is_wakeup:
        await callback.answer("صحيت يا بطل! وقفت رن المنبه 👍")
        footer = "✅ تم الاستلام وإيقاف المنبه"
    else:
        await callback.answer("تمام ✅ تم استلام التذكير")
        footer = "✅ تم الاستلام"
    await callback.message.edit_text(f"{callback.message.text}\n\n{footer}", reply_markup=None)


@callbacks_router.callback_query(F.data.startswith("rem_snooze:"))
async def handle_rem_snooze_callback(callback: CallbackQuery, bot: Bot) -> None:
    from core.nag_alarm import is_wakeup_alarm_text

    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("طلب غير صالح")
        return
    rem_id, mins = int(parts[1]), min(max(int(parts[2]), 1), 1440)
    acknowledge_nag(rem_id)
    orig = await get_reminder_by_id(callback.from_user.id, rem_id)
    rem_text = orig["text"] if orig else callback.message.text.split("\n", 1)[-1]
    is_wakeup = is_wakeup_alarm_text(rem_text)
    run_at = datetime.now(get_tz()) + timedelta(minutes=mins)
    new_id = await add_reminder(
        callback.from_user.id, callback.message.chat.id, rem_text, run_at.isoformat(), cron_expr=None
    )
    schedule_reminder(bot, new_id, callback.message.chat.id, rem_text, run_at, user_id=callback.from_user.id)
    await callback.answer(f"هفكرك تاني كمان {mins} دقايق ⏳")
    icon = "💤 غفوة" if is_wakeup else "⏳ اتأجل"
    await callback.message.edit_text(
        f"{callback.message.text}\n\n{icon} {mins} دقايق (للساعة {run_at.strftime('%H:%M')})",
        reply_markup=None,
    )


@callbacks_router.callback_query(F.data.startswith("act_ok:"))
async def handle_action_confirm_ok(callback: CallbackQuery, bot: Bot) -> None:
    from core.action_confirm import execute_confirmed_action

    token = callback.data.split(":", 1)[1]
    await callback.answer("جاري التنفيذ... ⚡")
    try:
        await callback.message.edit_text("⏳ جاري تنفيذ الأمر المؤكّد...", reply_markup=None)
    except Exception:
        pass
    _, result_msg = await execute_confirmed_action(bot, callback.from_user.id, token)
    try:
        await callback.message.edit_text(
            result_msg,
            parse_mode="HTML",
            reply_markup=None,
            disable_web_page_preview=True,
        )
    except Exception:
        try:
            await callback.message.answer(result_msg, parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            await callback.message.answer(result_msg, disable_web_page_preview=True)


@callbacks_router.callback_query(F.data.startswith("act_no:"))
async def handle_action_confirm_cancel(callback: CallbackQuery) -> None:
    from core.action_confirm import cancel_confirmed_action

    token = callback.data.split(":", 1)[1]
    msg = await cancel_confirmed_action(callback.from_user.id, token)
    await callback.answer("تم الإلغاء ❌")
    try:
        await callback.message.edit_text(msg, reply_markup=None)
    except Exception:
        pass


@callbacks_router.callback_query(F.data.startswith("act_ed:"))
async def handle_action_confirm_edit_menu(callback: CallbackQuery) -> None:
    from core.action_confirm import (
        build_edit_fields_keyboard,
        get_editable_fields,
        get_pending_confirmation,
    )

    token = callback.data.split(":", 1)[1]
    item = await get_pending_confirmation(token, callback.from_user.id)
    if not item or item["status"] != "pending":
        await callback.answer("⚠️ هذا الطلب لم يعد متاحاً للتعديل.", show_alert=True)
        return
    fields = get_editable_fields(item["action_type"], item["payload"])
    if not fields:
        await callback.answer("⚠️ لا توجد خانات قابلة للتعديل في هذا الطلب.", show_alert=True)
        return
    await callback.answer("اختر الخانة اللي تحب تعدّلها ✏️")
    kb = build_edit_fields_keyboard(token, fields)
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        await callback.message.answer("✏️ اختر الخانة اللي عايز تعدّلها:", reply_markup=kb)


@callbacks_router.callback_query(F.data.startswith("act_eb:"))
async def handle_action_confirm_edit_back(callback: CallbackQuery) -> None:
    from core.action_confirm import (
        build_confirmation_keyboard,
        clear_confirmation_edit_session,
        get_pending_confirmation,
    )

    token = callback.data.split(":", 1)[1]
    clear_confirmation_edit_session(callback.from_user.id)
    item = await get_pending_confirmation(token, callback.from_user.id)
    if not item or item["status"] != "pending":
        await callback.answer("⚠️ الطلب انتهت صلاحيته.", show_alert=True)
        return
    await callback.answer("رجعت لبطاقة التأكيد ↩️")
    try:
        await callback.message.edit_reply_markup(
            reply_markup=build_confirmation_keyboard(token, item["action_type"])
        )
    except Exception:
        pass


@callbacks_router.callback_query(F.data.startswith("act_ef:"))
async def handle_action_confirm_edit_field(callback: CallbackQuery) -> None:
    from core.action_confirm import (
        get_editable_fields,
        get_pending_confirmation,
        start_confirmation_edit_session,
    )

    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("طلب غير صالح")
        return
    token, field_key = parts[1], parts[2]
    uid = callback.from_user.id
    item = await get_pending_confirmation(token, uid)
    if not item or item["status"] != "pending":
        await callback.answer("⚠️ هذا الطلب لم يعد متاحاً للتعديل.", show_alert=True)
        return
    fields = get_editable_fields(item["action_type"], item["payload"])
    chosen = next((f for f in fields if f["key"] == field_key), None)
    if not chosen:
        await callback.answer("⚠️ الخانة غير موجودة.", show_alert=True)
        return

    card_chat_id = callback.message.chat.id if callback.message else uid
    card_msg_id = callback.message.message_id if callback.message else 0
    start_confirmation_edit_session(
        user_id=uid,
        token=token,
        field_key=field_key,
        field_label=chosen["label"],
        card_chat_id=card_chat_id,
        card_message_id=card_msg_id,
    )
    await callback.answer(f"ابعت التعديل لـ {chosen['label']} ✏️")

    cur_val = str(chosen["value"] or "").strip()
    safe_lbl = html.escape(chosen["label"])
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ إلغاء التعديل", callback_data=f"act_ec:{token}")]]
    )
    if len(cur_val) > 65 or "\n" in cur_val:
        copy_val = html.escape(cur_val[:3400])
        prompt_txt = (
            f"✏️ <b>تعديل «{safe_lbl}»</b>\n"
            "ابعت النص الجديد هنا في الشات فوراً (تقدر تضغط على النص الحالي تحت عشان تنسخه وتعدّل عليه وتبعته):\n\n"
            f"<pre>{copy_val}</pre>"
        )
    else:
        prompt_txt = (
            f"✏️ <b>تعديل «{safe_lbl}»</b>\n"
            f"القيمة الحالية: <code>{html.escape(cur_val)}</code>\n\n"
            "ابعت القيمة الجديدة هنا في الشات دلوقتي:"
        )
    await callback.message.answer(prompt_txt, parse_mode="HTML", reply_markup=cancel_kb)


@callbacks_router.callback_query(F.data.startswith("act_ec:"))
async def handle_action_confirm_edit_cancel(callback: CallbackQuery) -> None:
    from core.action_confirm import clear_confirmation_edit_session

    clear_confirmation_edit_session(callback.from_user.id)
    await callback.answer("تم إلغاء التعديل ↩️")
    try:
        await callback.message.edit_text("↩️ تم إلغاء التعديل وبطاقة التأكيد الأصلية لسه جاهزة فوق.", reply_markup=None)
    except Exception:
        pass


@callbacks_router.callback_query(F.data.startswith("neg:"))
async def handle_daily_negotiator_cb(callback: CallbackQuery, bot: Bot) -> None:
    from features.daily_negotiator import handle_negotiator_action

    action = callback.data.split(":", 1)[1]
    await callback.answer("تمام! ⚡")
    msg = await handle_negotiator_action(
        bot, callback.from_user.id, callback.message.chat.id, action
    )
    try:
        await callback.message.edit_text(msg, reply_markup=None)
    except Exception:
        await callback.message.answer(msg)


@callbacks_router.callback_query(F.data.startswith("disamb:"))
async def handle_disambiguation_cb(callback: CallbackQuery) -> None:
    from core.calendar_ics import build_gmail_keyboard
    from phone.android_bridge import send_command_to_phone

    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("طلب غير صالح")
        return
    kind, value = parts[1], parts[2]
    uid = callback.from_user.id
    if kind == "wa":
        await callback.answer("جاري فتح واتساب 💬")
        _, msg = await send_command_to_phone(uid, "intent_action", {"type": "whatsapp", "target": value, "text": ""})
        await callback.message.edit_text(f"💬 {msg}", reply_markup=None)
    elif kind == "open":
        await callback.answer("جاري فتح التطبيق 📱")
        _, msg = await send_command_to_phone(uid, "open_app", {"package": value, "label": value})
        await callback.message.edit_text(f"📱 {msg}", reply_markup=None)
    elif kind == "gmail":
        await callback.answer("جهزتلك Gmail 📧")
        await callback.message.edit_text(
            f"📧 اضغط تحت لفتح مسودة Gmail مباشرة إلى {value}:",
            reply_markup=build_gmail_keyboard(to=value),
        )


@callbacks_router.callback_query(F.data.startswith("vis:"))
async def handle_vision_action_cb(callback: CallbackQuery) -> None:
    from features.vision_screen_agent import handle_vision_callback_action

    res_msg = await handle_vision_callback_action(callback.from_user.id, callback.data or "")
    await callback.answer(res_msg[:180], show_alert=res_msg.startswith("⚠️"))
    if callback.message:
        try:
            await callback.message.answer(res_msg)
        except Exception:
            pass


@callbacks_router.callback_query(F.data.startswith("apick:"))
async def handle_app_picker_cb(callback: CallbackQuery) -> None:
    from phone.tools.app_picker_ui import handle_app_picker_callback

    ok, res_msg = await handle_app_picker_callback(callback.from_user.id, callback.data or "")
    await callback.answer("تم الاختيار والتنفيذ ✅" if ok else res_msg[:180], show_alert=not ok)
    if callback.message:
        try:
            await callback.message.edit_text(res_msg, reply_markup=None)
        except Exception:
            try:
                await callback.message.answer(res_msg)
            except Exception:
                pass


@callbacks_router.callback_query(F.data.startswith("pc:"))
async def handle_pc_action_cb(callback: CallbackQuery, bot: Bot) -> None:
    from pc.pc_ui import handle_pc_callback

    await handle_pc_callback(callback, bot)


@callbacks_router.callback_query(F.data.startswith("hitl_done:"))
async def handle_hitl_done_cb(callback: CallbackQuery, bot: Bot) -> None:
    from features.web_hitl_handoff import complete_hitl_task

    task_id = (callback.data or "").split(":", 1)[1].strip()
    await callback.answer("⚙️ جاري استكمال خطوتك بالجلسة المحفوظة...")
    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await complete_hitl_task(bot, callback.from_user.id, task_id=task_id)





