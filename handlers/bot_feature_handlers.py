"""Dedicated aiogram Router for Phone Security, Media/PDF, Bills, Meds, Flashcards, and Summarizer callbacks.
Includes `islamic_habit_router` so `core/bot.py` registers all feature handlers cleanly."""
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from features.avatar_maker import send_avatar_photo
from features.bills_splitter import delete_subscription, render_subscriptions_view
from features.flashcards import handle_flashcard_action
from features.images_to_pdf import build_and_pop_pdf, cancel_pdf_session
from features.med_tracker import list_medications_view, mark_med_taken, stop_medication
from features.owner_bridge import is_verified_owner_async
from features.owner_panel import build_admin_stats_report, toggle_owner_busy
from features.password_tools import generate_strong_password
from features.pdf_merger import build_and_pop_merged_pdf, cancel_pdf_merge
from features.rich_pdf_maker import build_and_pop_text_pdf, cancel_text_pdf_session
from features.smart_summarizer import (
    extract_youtube_url,
    summarize_pdf_bytes,
    summarize_text,
    summarize_youtube,
)
from features.video_montage import get_user_video, process_video_action
from handlers.islamic_habit_handlers import (
    handle_habit_back_cb,
    handle_habit_del_cb,
    handle_habit_pack_cb,
    handle_habit_packs_menu_cb,
    handle_habit_seed_cb,
    handle_habit_toggle_cb,
    handle_habits_cmd,
    handle_islamic_cb,
    handle_islamic_cmd,
    handle_pomo_start_cb,
    handle_pomo_stats_cb,
    handle_pomo_stop_cb,
    handle_pomodoro_cmd,
    islamic_habit_router,
)
from handlers.ui_views import render_phone_hub_view
from phone.android_bridge import (
    is_snap_confirmed,
    mark_snap_confirmed,
    send_command_to_phone,
    set_anti_theft_state,
)
from voice.local_stt import transcribe_audio_bytes_local

feature_router = Router()
feature_router.include_router(islamic_habit_router)


@feature_router.callback_query(F.data == "apk_up_to_date")
async def handle_apk_up_to_date_cb(callback: CallbackQuery) -> None:
    await callback.answer("✅ تطبيقك على أحدث إصدار بالفعل!", show_alert=True)


@feature_router.callback_query(F.data.startswith("sec_action:"))
async def handle_security_action_cb(callback: CallbackQuery) -> None:
    act = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    if act == "snap_front":
        if await is_snap_confirmed(uid):
            await callback.answer("جاري التقاط الصورة... 📸")
            ok, msg = await send_command_to_phone(uid, "take_photo", {"camera": "front"}, timeout_sec=22.0)
            if not ok:
                await callback.message.answer(f"📸 {msg}")
            return
        await callback.answer()
        confirm_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ تأكيد التصوير", callback_data="sec_action:snap_front_confirm"),
                    InlineKeyboardButton(text="❌ إلغاء", callback_data="sec_action:snap_cancel"),
                ]
            ]
        )
        await callback.message.answer(
            "📸 <b>تأكيد سيلفي الأمان</b>\n\n"
            "لحماية خصوصيتك: بالضغط على <b>«تأكيد التصوير»</b> سيتم التقاط صورة بالكاميرا الأمامية "
            "لموبايلك المرتبط في الخلفية وإرسالها لك هنا فقط (حتى لو الشاشة مقفولة).\n"
            "<i>التأكيد ده بيظهر أول مرة بس.</i>",
            parse_mode="HTML",
            reply_markup=confirm_kb,
        )
    elif act == "snap_front_confirm":
        await mark_snap_confirmed(uid)
        try:
            await callback.message.edit_text("📸 جاري التقاط سيلفي الأمان...", reply_markup=None)
        except Exception:
            pass
        await callback.answer("جاري التقاط الصورة... 📸")
        ok, msg = await send_command_to_phone(uid, "take_photo", {"camera": "front"}, timeout_sec=22.0)
        if ok:
            try:
                await callback.message.delete()
            except Exception:
                pass
        else:
            try:
                await callback.message.edit_text(f"📸 {msg}", reply_markup=None)
            except Exception:
                await callback.message.answer(f"📸 {msg}")
    elif act == "snap_cancel":
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.answer("تم الإلغاء")
    elif act == "snap_back":
        await callback.answer("جاري التقاط الصورة... 📸")
        ok, msg = await send_command_to_phone(uid, "take_photo", {"camera": "back"}, timeout_sec=22.0)
        if not ok:
            await callback.message.answer(f"📸 {msg}")
    elif act == "antitheft_on":
        await callback.answer("جاري تفعيل وضع الأمان ضد السرقة 🛡️")
        ok, msg = await send_command_to_phone(uid, "anti_theft", {"enable": True})
        if ok:
            await set_anti_theft_state(uid, True)
            _, kb = await render_phone_hub_view(uid, generate_code=False)
            try:
                await callback.message.edit_reply_markup(reply_markup=kb)
            except Exception:
                pass
        await callback.message.answer(f"🛡️ {msg}")
    elif act == "antitheft_off":
        await callback.answer("جاري إيقاف وضع الأمان")
        ok, msg = await send_command_to_phone(uid, "anti_theft", {"enable": False})
        if ok:
            await set_anti_theft_state(uid, False)
            _, kb = await render_phone_hub_view(uid, generate_code=False)
            try:
                await callback.message.edit_reply_markup(reply_markup=kb)
            except Exception:
                pass
        await callback.message.answer(f"🔓 {msg}")


@feature_router.callback_query(F.data == "pdf_build")
async def handle_pdf_build_cb(callback: CallbackQuery) -> None:
    await callback.answer("جاري تجميع الصور في ملف PDF... 📄")
    doc = await build_and_pop_pdf(callback.from_user.id)
    if not doc:
        await callback.message.answer("مفيش صور متجمعة حالياً. ابعت «حول صور ل pdf» للبدء.")
        return
    await callback.message.answer_document(doc, caption="📄 ملف الـ PDF بتاعك جاهز ومجمع كل الصور بنجاح ✅")


@feature_router.callback_query(F.data == "pdf_cancel")
async def handle_pdf_cancel_cb(callback: CallbackQuery) -> None:
    cancel_pdf_session(callback.from_user.id)
    await callback.answer("تم إلغاء تجميع الصور")
    try:
        await callback.message.edit_text("❌ تم إلغاء وضع تحويل الصور لـ PDF.", reply_markup=None)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("vm:"))
async def handle_video_montage_cb(callback: CallbackQuery, bot: Bot) -> None:
    act = callback.data.split(":", 1)[1]
    fid = get_user_video(callback.from_user.id)
    if not fid:
        await callback.answer("ابعت الفيديو الأول! 🎬", show_alert=True)
        return
    await callback.answer("جاري المونتاج... 🎬")
    status_msg = await callback.message.answer("⏳ جاري تنفيذ التعديل على الفيديو، ثواني ويبقى جاهز...")
    res = await process_video_action(bot, callback.message.chat.id, fid, act)
    try:
        await status_msg.delete()
    except Exception:
        pass
    if res != "__VM_DONE__":
        await callback.message.answer(res)


@feature_router.callback_query(F.data == "pdfm_build")
async def handle_pdf_merge_build_cb(callback: CallbackQuery) -> None:
    await callback.answer("جاري دمج ملفات PDF... 📚")
    doc = await build_and_pop_merged_pdf(callback.from_user.id)
    if not doc:
        await callback.message.answer("ابعت ملفين PDF على الأقل عشان أدمجهم.")
        return
    await callback.message.answer_document(doc, caption="📚 تم دمج ملفات الـ PDF في ملف واحد بنجاح ✅")


@feature_router.callback_query(F.data == "pdfm_cancel")
async def handle_pdf_merge_cancel_cb(callback: CallbackQuery) -> None:
    cancel_pdf_merge(callback.from_user.id)
    await callback.answer("تم إلغاء دمج الـ PDF")
    try:
        await callback.message.edit_text("❌ تم إلغاء وضع دمج ملفات PDF.", reply_markup=None)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("pw_gen:"))
async def handle_pw_gen_cb(callback: CallbackQuery) -> None:
    len_s = callback.data.split(":", 1)[1]
    length = int(len_s) if len_s.isdigit() else 16
    pw = generate_strong_password(length)
    await callback.answer("تم توليد باسورد جديد 🔐")
    try:
        await callback.message.edit_text(
            f"🔐 باسورد قوي ({len(pw)} حرف) — اضغط عليه لنسخه فوراً:\n\n<code>{pw}</code>",
            reply_markup=callback.message.reply_markup,
            parse_mode="HTML",
        )
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("av:"))
async def handle_avatar_style_cb(callback: CallbackQuery, bot: Bot) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer()
        return
    style, seed = parts[1], parts[2]
    await callback.answer("جاري تغيير الستايل 🎨")
    await send_avatar_photo(bot, callback.message.chat.id, seed, style=style)


@feature_router.message(Command("bills"))
async def handle_bills_cmd(message: Message) -> None:
    text, kb = await render_subscriptions_view(message.from_user.id)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@feature_router.message(Command("busy"))
async def handle_owner_busy_cmd(message: Message) -> None:
    if not message.from_user or not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    now_busy = await toggle_owner_busy()
    if now_busy:
        await message.answer("🌙 تم تفعيل وضع مشغول (صامت) — الطلبات هتتسجل من غير ما أزعجك لحد ما ترجع.")
    else:
        await message.answer("🟢 تم تفعيل وضع متاح — أي طلب تحويل هيوصلك فوراً.")


@feature_router.message(Command("admin_stats"))
async def handle_admin_stats_cmd(message: Message) -> None:
    if not message.from_user or not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    report = await build_admin_stats_report()
    await message.answer(report)


@feature_router.callback_query(F.data.startswith("bill_del:"))
async def handle_bill_del_cb(callback: CallbackQuery) -> None:
    sub_id_s = callback.data.split(":", 1)[1]
    if sub_id_s.isdigit():
        await delete_subscription(callback.from_user.id, int(sub_id_s))
    await callback.answer("تم حذف الاشتراك 🗑️")
    text, kb = await render_subscriptions_view(callback.from_user.id)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("med_taken:"))
async def handle_med_taken_cb(callback: CallbackQuery) -> None:
    mid = callback.data.split(":", 1)[1]
    msg = await mark_med_taken(callback.from_user.id, int(mid)) if mid.isdigit() else "طلب غير صالح"
    await callback.answer("تم تسجيل الجرعة ✅")
    try:
        await callback.message.edit_text(msg, reply_markup=None)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("med_stop:"))
async def handle_med_stop_cb(callback: CallbackQuery) -> None:
    mid = callback.data.split(":", 1)[1]
    if mid.isdigit():
        await stop_medication(callback.from_user.id, int(mid))
    await callback.answer("تم إيقاف تذكير الدواء 🛑")
    txt, kb = await list_medications_view(callback.from_user.id)
    try:
        await callback.message.edit_text(txt, reply_markup=kb)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("fc:"))
async def handle_flashcards_cb(callback: CallbackQuery) -> None:
    act = callback.data.split(":", 1)[1]
    txt, kb = handle_flashcard_action(callback.from_user.id, act)
    await callback.answer()
    try:
        await callback.message.edit_text(txt, reply_markup=kb)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("fr_prop:"))
async def handle_freelance_proposal_cb(callback: CallbackQuery) -> None:
    from features.freelance_radar import generate_proposal_for_project_id

    pid = callback.data.split(":", 1)[1]
    await callback.answer("جاري تقييم المشروع وتجهيز العرض... ✍️")
    res = await generate_proposal_for_project_id(pid, user_id=callback.from_user.id)
    await callback.message.answer(res)


@feature_router.callback_query(F.data.startswith("fr_apply:"))
async def handle_freelance_apply_cb(callback: CallbackQuery, bot: Bot) -> None:
    from features.freelance_radar import open_one_tap_apply_card

    pid = callback.data.split(":", 1)[1]
    await callback.answer("جاري فحص الـ 8 بوابات وتجهيز بطاقة التقديم... 🚀")
    status = await open_one_tap_apply_card(bot, callback.from_user.id, callback.message.chat.id, pid)
    if status and status.startswith(("⚠️", "🛑")):
        await callback.message.answer(status)


@feature_router.callback_query(F.data == "txtpdf:build")
async def handle_txtpdf_build_cb(callback: CallbackQuery) -> None:
    await callback.answer("جاري تصميم وتنسيق ملف الـ PDF... 📄✨")
    doc = await build_and_pop_text_pdf(callback.from_user.id)
    if not doc:
        await callback.message.answer("ابعت الكلام الأول عشان أعملهولك PDF!")
        return
    await callback.message.answer_document(doc, caption="📄 تم تجهيز ملف الـ PDF المنظم بنجاح ✅✨")


@feature_router.callback_query(F.data == "txtpdf:cancel")
async def handle_txtpdf_cancel_cb(callback: CallbackQuery) -> None:
    cancel_text_pdf_session(callback.from_user.id)
    await callback.answer("تم الإلغاء")
    try:
        await callback.message.edit_text("❌ تم إلغاء وضع تجميع الـ PDF.", reply_markup=None)
    except Exception:
        pass


@feature_router.message(Command("summarize"))
async def handle_summarize_cmd(message: Message, bot: Bot) -> None:
    raw = (message.text or "").split(maxsplit=1)
    arg = raw[1].strip() if len(raw) > 1 else ""
    reply_msg = message.reply_to_message

    yt_url = extract_youtube_url(arg) or (extract_youtube_url(reply_msg.text or reply_msg.caption or "") if reply_msg else None)
    if yt_url:
        wait = await message.answer("⏳ جاري قراءة وتلخيص فيديو اليوتيوب...")
        res = await summarize_youtube(yt_url)
        await wait.edit_text(res, parse_mode="HTML")
        return

    if reply_msg and reply_msg.document and (reply_msg.document.file_name or "").lower().endswith(".pdf"):
        wait = await message.answer("⏳ جاري قراءة وتلخيص ملف الـ PDF...")
        buf = await bot.download(reply_msg.document)
        res = await summarize_pdf_bytes(buf.read(), reply_msg.document.file_name or "ملف PDF")
        await wait.edit_text(res, parse_mode="HTML")
        return

    if reply_msg and (reply_msg.voice or reply_msg.audio):
        wait = await message.answer("⏳ جاري تفريغ وتلخيص الريكورد...")
        media = reply_msg.voice or reply_msg.audio
        buf = await bot.download(media)
        transcript = await transcribe_audio_bytes_local(buf.read())
        if not transcript:
            await wait.edit_text("⚠️ مقدرتش أفرّغ الصوت من الريكورد ده، جرب ريكورد أوضح.")
            return
        res = await summarize_text(transcript, title="الريكورد الصوتي")
        await wait.edit_text(res, parse_mode="HTML")
        return

    target_text = arg or (reply_msg.text or reply_msg.caption or "" if reply_msg else "")
    if target_text:
        wait = await message.answer("⏳ جاري التلخيص...")
        res = await summarize_text(target_text, title="النص")
        await wait.edit_text(res, parse_mode="HTML")
        return

    await message.answer(
        "📝 <b>الملخص الذكي:</b>\n\n"
        "استخدمه بأي طريقة من دول:\n"
        "• ابعت <code>/summarize رابط_يوتيوب</code>\n"
        "• اعمل Reply على ملف PDF أو ريكورد طويل أو رسالة طويلة واكتب <code>/summarize</code>",
        parse_mode="HTML",
    )


__all__ = [
    "feature_router",
    "islamic_habit_router",
    "handle_habits_cmd",
    "handle_pomodoro_cmd",
    "handle_islamic_cmd",
    "handle_islamic_cb",
    "handle_habit_seed_cb",
    "handle_habit_packs_menu_cb",
    "handle_habit_back_cb",
    "handle_habit_pack_cb",
    "handle_habit_del_cb",
    "handle_habit_toggle_cb",
    "handle_pomo_start_cb",
    "handle_pomo_stop_cb",
    "handle_pomo_stats_cb",
]
