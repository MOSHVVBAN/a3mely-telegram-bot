"""Dedicated aiogram Router for Habits, Pomodoro, and Phone Security inline callbacks.
Keeps `bot.py` small and modular."""
from datetime import datetime
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from phone.android_bridge import (
    LATEST_APK_VERSION,
    is_snap_confirmed,
    mark_snap_confirmed,
    send_command_to_phone,
    set_anti_theft_state,
)
from features.avatar_maker import send_avatar_photo
from features.bills_splitter import delete_subscription, render_subscriptions_view
from features.flashcards import handle_flashcard_action
from features.med_tracker import list_medications_view, mark_med_taken, stop_medication
from features.owner_bridge import is_verified_owner_async
from features.owner_panel import build_admin_stats_report, toggle_owner_busy
from features.smart_summarizer import (
    extract_youtube_url,
    summarize_pdf_bytes,
    summarize_text,
    summarize_youtube,
)
from voice.local_stt import transcribe_audio_bytes_local
from features.habits import (
    delete_habit,
    render_habit_packs_view,
    render_habits_view,
    seed_habit_pack,
    seed_starter_habits,
    toggle_habit_today,
)
from features.images_to_pdf import build_and_pop_pdf, cancel_pdf_session
from features.password_tools import generate_strong_password
from features.pdf_merger import build_and_pop_merged_pdf, cancel_pdf_merge
from features.rich_pdf_maker import build_and_pop_text_pdf, cancel_text_pdf_session
from features.video_montage import get_user_video, process_video_action
from features.azkar_cards import advance_azkar_deck, start_azkar_deck
from features.islamic_hub import (
    get_azkar_by_category,
    get_prayer_times,
    get_quran_surah,
    get_random_hadith,
    render_country_picker_kb,
    render_islamic_hub_view,
    set_azkar_interval,
    set_user_country,
    toggle_prayer_alerts,
    toggle_user_azkar,
    set_islamic_hub_hidden,
    update_and_render_tasbeeh,
)
from features.pomodoro import render_pomodoro_view, start_pomodoro_session, stop_pomodoro_session
from core.scheduler import get_tz
from handlers.ui_views import render_phone_hub_view

feature_router = Router()


@feature_router.message(Command("habits"))
async def handle_habits_cmd(message: Message) -> None:
    text, kb = await render_habits_view(message.from_user.id, get_tz())
    await message.answer(text, reply_markup=kb)


@feature_router.message(Command("pomodoro"))
async def handle_pomodoro_cmd(message: Message) -> None:
    text, kb = await render_pomodoro_view(message.from_user.id, get_tz())
    await message.answer(text, reply_markup=kb)


@feature_router.message(Command("islamic"))
async def handle_islamic_cmd(message: Message) -> None:
    text, kb = await render_islamic_hub_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@feature_router.callback_query(F.data.startswith("islamic:"))
async def handle_islamic_cb(callback: CallbackQuery, bot: Bot) -> None:
    act = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    if act == "prayer":
        await callback.answer("مواقيت الصلاة 🕌")
        await callback.message.answer(await get_prayer_times(user_id=uid))
    elif act == "pick_country":
        await callback.answer()
        try:
            await callback.message.edit_reply_markup(reply_markup=render_country_picker_kb())
        except Exception:
            pass
    elif act == "back":
        await callback.answer()
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act.startswith("country_"):
        code = act.split("_", 1)[1]
        label = await set_user_country(uid, callback.message.chat.id, code)
        await callback.answer(f"تم ضبط التوقيت على {label} ✅")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "azkar_morning":
        await callback.answer("أذكار الصباح ☀️")
        text, kb = await start_azkar_deck(uid, "الصباح", "أذكار الصباح")
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            await callback.message.answer(text, reply_markup=kb)
    elif act == "azkar_evening":
        await callback.answer("أذكار المساء 🌙")
        text, kb = await start_azkar_deck(uid, "المساء", "أذكار المساء")
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            await callback.message.answer(text, reply_markup=kb)
    elif act in ("azk_tap", "azk_skip"):
        try:
            await callback.answer("تقبل الله 📿" if act == "azk_tap" else "")
        except Exception:
            pass
        res = advance_azkar_deck(uid, skip=(act == "azk_skip"))
        if res:
            text, kb = res
            try:
                await callback.message.edit_text(text, reply_markup=kb)
            except Exception:
                pass
    elif act == "hadith":
        await callback.answer("حديث شريف 📖")
        await callback.message.answer(await get_random_hadith())
    elif act == "surah_114":
        await callback.answer("سورة الناس 📗")
        await callback.message.answer(await get_quran_surah(114))
    elif act in ("tasbeeh", "tasbeeh_inc", "tasbeeh_reset"):
        delta = 1 if act == "tasbeeh_inc" else 0
        reset = act == "tasbeeh_reset"
        # Answer callback IMMEDIATELY so button spinner never hangs on rapid taps
        try:
            await callback.answer("تقبل الله 📿" if delta else ("تم التصفير" if reset else ""))
        except Exception:
            pass
        text, kb = await update_and_render_tasbeeh(uid, callback.message.chat.id, delta=delta, reset=reset)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "hide_hub":
        await set_islamic_hub_hidden(uid, callback.message.chat.id, hidden=True)
        await callback.answer("تم إخفاء القسم الإسلامي وإيقاف تنبيهاته ✅")
        try:
            await callback.message.edit_text("✅ تم إخفاء القسم الإسلامي من قائمتك الرئيسية وإيقاف تنبيهاته.\n(لو حبيت ترجّعه في أي وقت ابعت /islamic)")
        except Exception:
            pass
    elif act == "toggle_prayer":
        on = await toggle_prayer_alerts(uid, callback.message.chat.id)
        await callback.answer("تم تفعيل تنبيه كل صلاة تلقائياً 🕌" if on else "تم إيقاف تنبيه الأذان 🔕")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "toggle_azkar":
        from core.scheduler import scheduler
        enabled = await toggle_user_azkar(uid, callback.message.chat.id)
        if enabled:
            await set_azkar_interval(scheduler, bot, uid, callback.message.chat.id, 30)
        await callback.answer("تم تفعيل أذكار الشات كل 30 دقيقة 🔔" if enabled else "تم إيقاف أذكار الشات 🔕")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass


@feature_router.callback_query(F.data == "habit_seed")
async def handle_habit_seed_cb(callback: CallbackQuery) -> None:
    await seed_starter_habits(callback.from_user.id)
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer("تم إضافة العادات الجاهزة! 🔥")
    await callback.message.edit_text(text, reply_markup=kb)


@feature_router.callback_query(F.data == "habit_packs_menu")
async def handle_habit_packs_menu_cb(callback: CallbackQuery) -> None:
    text, kb = render_habit_packs_view()
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=kb)


@feature_router.callback_query(F.data == "habit_back")
async def handle_habit_back_cb(callback: CallbackQuery) -> None:
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=kb)


@feature_router.callback_query(F.data.startswith("habit_pack:"))
async def handle_habit_pack_cb(callback: CallbackQuery) -> None:
    pack_key = callback.data.split(":", 1)[1]
    msg = await seed_habit_pack(callback.from_user.id, pack_key)
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer(msg)
    await callback.message.edit_text(text, reply_markup=kb)


@feature_router.callback_query(F.data.startswith("habit_del:"))
async def handle_habit_del_cb(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    deleted = await delete_habit(callback.from_user.id, int(id_str))
    await callback.answer("تم حذف العادة 🗑️" if deleted else "غير موجودة")
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass


@feature_router.callback_query(F.data.startswith("habit_toggle:"))
async def handle_habit_toggle_cb(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    tz = get_tz()
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    is_done, streak = await toggle_habit_today(callback.from_user.id, int(id_str), today_str)
    await callback.answer(f"عاش! السلسلة دلوقتي {streak} يوم 🔥" if is_done else "تم التراجع عن التسجيل")
    text, kb = await render_habits_view(callback.from_user.id, tz)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass



@feature_router.callback_query(F.data.startswith("pomo_start:"))
async def handle_pomo_start_cb(callback: CallbackQuery, bot: Bot) -> None:
    mins_str = callback.data.split(":", 1)[1]
    mins = int(mins_str) if mins_str.isdigit() else 25
    msg = await start_pomodoro_session(
        bot, callback.from_user.id, callback.message.chat.id, get_tz(), minutes=mins
    )
    await callback.answer(f"بدأت جلسة {mins} دقيقة 🍅")
    await callback.message.answer(msg)


@feature_router.callback_query(F.data == "pomo_stop")
async def handle_pomo_stop_cb(callback: CallbackQuery) -> None:
    msg = await stop_pomodoro_session(callback.from_user.id)
    await callback.answer("تم إيقاف الجلسة")
    await callback.message.answer(msg)


@feature_router.callback_query(F.data == "pomo_stats")
async def handle_pomo_stats_cb(callback: CallbackQuery) -> None:
    text, kb = await render_pomodoro_view(callback.from_user.id, get_tz())
    await callback.answer()
    await callback.message.answer(text, reply_markup=kb)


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

    # 1. YouTube URL in command arg or replied message
    yt_url = extract_youtube_url(arg) or (extract_youtube_url(reply_msg.text or reply_msg.caption or "") if reply_msg else None)
    if yt_url:
        wait = await message.answer("⏳ جاري قراءة وتلخيص فيديو اليوتيوب...")
        res = await summarize_youtube(yt_url)
        await wait.edit_text(res, parse_mode="HTML")
        return

    # 2. Replied PDF document
    if reply_msg and reply_msg.document and (reply_msg.document.file_name or "").lower().endswith(".pdf"):
        wait = await message.answer("⏳ جاري قراءة وتلخيص ملف الـ PDF...")
        buf = await bot.download(reply_msg.document)
        res = await summarize_pdf_bytes(buf.read(), reply_msg.document.file_name or "ملف PDF")
        await wait.edit_text(res, parse_mode="HTML")
        return

    # 3. Replied voice note or audio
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

    # 4. Replied text or inline text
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
