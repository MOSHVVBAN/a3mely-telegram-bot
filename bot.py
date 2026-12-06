import asyncio
import io
import logging
import os
from datetime import datetime, timedelta
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from pathlib import Path
from aiogram.types import BotCommand, CallbackQuery, FSInputFile, Message
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from dotenv import load_dotenv

from agent import run_agent
from android_bridge import init_device_tables, send_command_to_phone
from android_tools import init_learned_apps_table
from calendar_ics import build_ics_file
from db import (
    add_reminder,
    cancel_reminder,
    clear_messages,
    close_db,
    complete_task,
    get_memories,
    get_reminder_by_id,
    init_db,
    save_message,
    upsert_user,
)
from google_workspace import exchange_google_code, init_google_tables, verify_oauth_state
from knowledge import init_knowledge_tables, seed_starter_knowledge, vote_knowledge_entry
from limiter import authorize_ai_request, mark_inflight
from local_brain import try_local_brain
from moderation import check_content_safety
from nag_alarm import acknowledge_all_chat_nags, acknowledge_nag
from pc_bridge import get_paired_pc, init_pc_tables
from price_watchdog import init_watchdog_table, list_watch_items, register_watchdog_job
from security import check_user_flood
from smart_routines import init_routines_table, try_local_routine
from scheduler import (
    build_briefing_text,
    get_tz,
    load_pending_reminders,
    schedule_reminder,
    scheduler,
    unschedule_reminder,
)
from ui_views import (
    kb_feedback_keyboard,
    main_menu_keyboard,
    render_expenses_view,
    render_google_hub_view,
    render_phone_hub_view,
    render_reminders_view,
    render_stats_view,
    render_tasks_view,
)

load_dotenv()
logging.basicConfig(level=logging.INFO)

dp = Dispatcher()

MAX_VOICE_BYTES = 2 * 1024 * 1024   # 2 MB
MAX_DOC_BYTES = 5 * 1024 * 1024     # 5 MB


async def _download_telegram_file(bot: Bot, file_id: str) -> bytes:
    file_info = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(file_info.file_path, destination=buf)
    return buf.getvalue()


async def _touch_user(message: Message) -> None:
    now_hour = datetime.now(get_tz()).hour
    await upsert_user(
        message.from_user.id,
        message.chat.id,
        message.from_user.first_name or "",
        current_hour=now_hour,
    )


# --- Command Handlers ---

@dp.message(CommandStart())
async def handle_start(message: Message) -> None:
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return
    user = message.from_user
    await message.answer(
        f"أهلاً يا {user.first_name or 'صديقي'}! 👋\n"
        "أنا A3MELY | اعملي — مساعدك الشخصي الذكي على تليجرام (مجاني بالكامل ✨).\n\n"
        "بقدر أعملك إيه؟\n"
        "🎙️ ابعت ريكورد صوتي أو كتابة بأي ميعاد أو مهمة أو مصروف وهنفذه فوراً\n"
        "📸 ابعت صورة فاتورة أو جدول مواعيد وهستخرج البيانات وأسجلها\n"
        "🧠 بتعلم طريقتك وعاداتك تلقائياً، وببني ذاكرة ذكية سريعة\n"
        "🔗 ابعت أي لينك أدخل أقرأه وألخصهولك\n"
        "☀️ ببعتلك ملخص يومي الصبح على حسب وقت صحيانك!",
        reply_markup=main_menu_keyboard(),
    )


@dp.message(Command("briefing"))
async def handle_briefing_cmd(message: Message) -> None:
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return
    text = await build_briefing_text(message.from_user.id, message.from_user.first_name or "")
    await message.answer(text or "مفيش مهام حالياً!", reply_markup=main_menu_keyboard())


@dp.message(Command("tasks"))
async def handle_tasks_cmd(message: Message) -> None:
    text, kb = await render_tasks_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("reminders"))
async def handle_reminders_cmd(message: Message) -> None:
    text, kb = await render_reminders_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("expenses"))
async def handle_expenses_cmd(message: Message) -> None:
    await message.answer(await render_expenses_view(message.from_user.id))


@dp.message(Command("memories"))
async def handle_memories_cmd(message: Message) -> None:
    memories = await get_memories(message.from_user.id)
    if not memories:
        await message.answer("🧠 لسه محفظتش معلومات دائمة عنك. كلمني عن شغلك أو اهتماماتك وهفتكرها دايماً!")
        return
    lines = ["🧠 الحاجات اللي فاكرها عنك:\n"] + [
        f"• [{m['id']}] {m['fact']} ({m['category']})" for m in memories
    ]
    await message.answer("\n".join(lines))


@dp.message(Command("stats"))
async def handle_stats_cmd(message: Message) -> None:
    today_str = datetime.now(get_tz()).strftime("%Y-%m-%d")
    await message.answer(await render_stats_view(today_str))


@dp.message(Command("google"))
async def handle_google_cmd(message: Message) -> None:
    text, kb = await render_google_hub_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("phone"))
async def handle_phone_cmd(message: Message) -> None:
    base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
    text, kb = await render_phone_hub_view(message.from_user.id, base_url=base)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("routines"))
async def handle_routines_cmd(message: Message) -> None:
    today_str = datetime.now(get_tz()).strftime("%Y-%m-%d")
    reply = await try_local_routine(message.from_user.id, "اوضاعي", "اوضاعي", today_str)
    await message.answer(reply or "")


@dp.message(Command("watches"))
async def handle_watches_cmd(message: Message) -> None:
    await message.answer(await list_watch_items(message.from_user.id))


@dp.message(Command("pc"))
async def handle_pc_cmd(message: Message) -> None:
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from android_bridge import create_pairing_code
    uid = message.from_user.id
    code = await create_pairing_code(uid)
    pc = await get_paired_pc(uid)
    base = (os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "") or "https://moshvvban-a3mely-bot.hf.space").rstrip("/")
    pc_url = f"{base}/pc"
    status = f"🟢 مربوط: {pc['pc_name']} ({pc['shared_folder']})" if pc else "⚪ اللابتوب غير مربوط حالياً"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💻 فتح رابط ربط اللابتوب المباشر (من المتصفح)", url=pc_url)],
        ]
    )
    await message.answer(
        f"💻 جسر ملفات الشغل للابتوب (بدون أوامر أو جدار حماية!):\n{status}\n\n"
        f"🔑 كود الربط السريع: `{code}`\n\n"
        "1️⃣ افتح الزرار تحت من متصفح اللابتوب (Chrome أو Edge).\n"
        "2️⃣ اكتب الكود واختَر الفولدر أو البارتيشن (مثلاً `E:\\`) من نافذة ويندوز.\n"
        "3️⃣ بعدها اطلب أي ملف في الشات: «وريني ملفات اللابتوب» أو «هاتلي ملف كذا من اللابتوب»!",
        reply_markup=kb,
    )


@dp.message(Command("export"))
async def handle_export_cmd(message: Message) -> None:
    from doc_exporter import export_user_expenses_excel
    doc = await export_user_expenses_excel(message.from_user.id, 30)
    if not doc:
        await message.answer("💸 سجل مصاريفك الأول (أو فعل محاسب InstaPay) وبعدها ابعت /export هطلعلك شيت Excel كامل!")
        return
    await message.answer_document(doc, caption="📊 كشف مصاريفك آخر 30 يوم في شيت Excel بمعادلة الجمع!")


@dp.message(Command("clear"))
async def handle_clear_cmd(message: Message) -> None:
    await clear_messages(message.from_user.id)
    await message.answer("🧹 مسحت سجل الشات المؤقت، بس لسه فاكر ذاكرتك الدائمة ومهامك وتذكيراتك ومصاريفك!")


# --- Callback Query Handlers ---

@dp.callback_query(F.data.startswith("menu:"))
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
        text = await build_briefing_text(uid, callback.from_user.first_name or "")
        await callback.message.answer(text or "مفيش مهام حالياً!")
    elif action == "google":
        text, kb = await render_google_hub_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "phone":
        base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
        text, kb = await render_phone_hub_view(uid, base_url=base)
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data == "send_apk")
async def handle_send_apk_callback(callback: CallbackQuery) -> None:
    apk_file = Path(__file__).parent / "static" / "a3mely-companion.apk"
    if not apk_file.exists():
        await callback.answer("جاري تجهيز ملف التطبيق...", show_alert=True)
        return
    await callback.answer("جاري إرسال التطبيق 📲")
    await callback.message.answer_document(
        document=FSInputFile(apk_file, filename="A3MELY-Companion.apk"),
        caption="📲 ثبت تطبيق A3MELY على موبايلك الأندرويد، افتحه واكتب كود الربط المكون من 6 أرقام!",
    )


@dp.callback_query(F.data.startswith("ics_dl:"))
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


@dp.callback_query(F.data.startswith("kb_vote:"))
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


@dp.callback_query(F.data.startswith("task_done:"))
async def handle_task_done_callback(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    task_id = int(id_str)
    ok = await complete_task(callback.from_user.id, task_id)
    await callback.answer("عاش! تم إنجاز المهمة ✅" if ok else "المهمة خلصت بالفعل")
    text, kb = await render_tasks_view(callback.from_user.id)
    await callback.message.edit_text(text, reply_markup=kb)


@dp.callback_query(F.data.startswith("rem_cancel:"))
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


@dp.callback_query(F.data.startswith("rem_ack:"))
async def handle_rem_ack_callback(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if id_str.isdigit():
        acknowledge_nag(int(id_str))
    await callback.answer("صحيت يا بطل! وقفت رن المنبه 👍")
    await callback.message.edit_text(f"{callback.message.text}\n\n✅ تم الاستلام وإيقاف التكرار", reply_markup=None)


@dp.callback_query(F.data.startswith("rem_snooze:"))
async def handle_rem_snooze_callback(callback: CallbackQuery, bot: Bot) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("طلب غير صالح")
        return
    rem_id, mins = int(parts[1]), min(max(int(parts[2]), 1), 1440)
    acknowledge_nag(rem_id)
    orig = await get_reminder_by_id(callback.from_user.id, rem_id)
    rem_text = orig["text"] if orig else callback.message.text.split("\n", 1)[-1]

    run_at = datetime.now(get_tz()) + timedelta(minutes=mins)
    new_id = await add_reminder(
        callback.from_user.id, callback.message.chat.id, rem_text, run_at.isoformat(), cron_expr=None
    )
    schedule_reminder(bot, new_id, callback.message.chat.id, rem_text, run_at, user_id=callback.from_user.id)
    await callback.answer(f"هفكرك تاني كمان {mins} دقايق ⏰")
    await callback.message.edit_text(
        f"{callback.message.text}\n\n💤 اتأجل {mins} دقايق (للساعة {run_at.strftime('%H:%M')})",
        reply_markup=None,
    )


# --- Multimodal & Hybrid Local-First Handlers ---

@dp.message(F.voice | F.audio)
async def handle_voice_or_audio(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return

    media_obj = message.voice or message.audio
    if media_obj.file_size and media_obj.file_size > MAX_VOICE_BYTES:
        await message.answer("الرسالة الصوتية طويلة جداً (الحد الأقصى 2 ميجا / حوالي دقيقتين) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        audio_bytes = await _download_telegram_file(bot, media_obj.file_id)
        mime_type = media_obj.mime_type or ("audio/ogg" if message.voice else "audio/mpeg")
        caption = message.caption or ""

        reply, _ = await run_agent(
            bot,
            user_id,
            chat_id,
            user_message=caption,
            user_first_name=message.from_user.first_name or "",
            media_bytes=audio_bytes,
            media_mime_type=mime_type,
        )
        await save_message(user_id, "user", f"[رسالة صوتية] {caption}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception:
        logging.exception("Error handling voice/audio")
        await message.answer("حصل خطأ مؤقت أثناء سماع الرسالة الصوتية، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@dp.message(F.photo)
async def handle_photo(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return

    selected_photo = message.photo[-2] if len(message.photo) >= 2 else message.photo[-1]
    if selected_photo.file_size and selected_photo.file_size > MAX_DOC_BYTES:
        await message.answer("حجم الصورة كبير جداً (الحد الأقصى 5 ميجا) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        img_bytes = await _download_telegram_file(bot, selected_photo.file_id)
        caption = message.caption or ""
        reply, _ = await run_agent(
            bot,
            user_id,
            chat_id,
            user_message=caption,
            user_first_name=message.from_user.first_name or "",
            media_bytes=img_bytes,
            media_mime_type="image/jpeg",
        )
        await save_message(user_id, "user", f"[صورة مرفقة] {caption}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception:
        logging.exception("Error handling photo")
        await message.answer("حصل خطأ مؤقت أثناء تحليل الصورة، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@dp.message(F.document)
async def handle_document(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    is_safe, safety_msg = check_content_safety(user_id, message.caption or "")
    if not is_safe:
        await message.answer(safety_msg)
        return
    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return

    doc = message.document
    if doc.file_size and doc.file_size > MAX_DOC_BYTES:
        await message.answer("حجم الملف أكبر من 5 ميجا، ابعت ملف أصغر شوية 🙏")
        return

    mime = doc.mime_type or "application/pdf"
    if not mime.startswith(("application/pdf", "image/", "text/")):
        await message.answer(f"نوع الملف ({mime}) غير مدعوم حالياً. ابعت PDF أو صورة أو ملف نصي.")
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        doc_bytes = await _download_telegram_file(bot, doc.file_id)
        caption = message.caption or f"افحص الملف ده ({doc.file_name}) ولخص أهم اللي فيه أو نفذ المطلوب."
        reply, _ = await run_agent(
            bot,
            user_id,
            chat_id,
            user_message=caption,
            user_first_name=message.from_user.first_name or "",
            media_bytes=doc_bytes,
            media_mime_type=mime,
        )
        await save_message(user_id, "user", f"[ملف: {doc.file_name}] {message.caption or ''}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception:
        logging.exception("Error handling document")
        await message.answer("حصل خطأ مؤقت أثناء قراءة الملف، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@dp.message(F.text)
async def handle_text(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    user_text = message.text or ""

    # 0. Anti-Flood + Local Content Safety & Security Shield (blocks before DB or Google API!)
    flood_ok, flood_msg = check_user_flood(user_id)
    if not flood_ok:
        await message.answer(flood_msg)
        return
    is_safe, safety_msg = check_content_safety(user_id, user_text)
    if not is_safe:
        await message.answer(safety_msg)
        return

    await _touch_user(message)
    acknowledge_all_chat_nags(chat_id)

    # Reply-to-Clipboard shortcut: reply "انسخ" / "انسخ في الموبايل" to any chat message!
    if message.reply_to_message and message.text:
        norm_short = message.text.strip()
        if norm_short in ("انسخ", "انسخ ده", "انسخ في الموبايل", "انسخ للموبايل", "copy"):
            target_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
            if target_txt:
                _, msg = await send_command_to_phone(user_id, "clipboard", {"text": target_txt})
                await message.answer(f"📋 {msg}")
                return

    # 1. Try Hybrid Local Brain FIRST ($0 API cost, < 2ms: NLU, learned slang patterns, & FTS5 KB!)
    local_result = await try_local_brain(bot, user_id, chat_id, user_text, get_tz())
    if local_result is not None:
        local_reply, local_kb = local_result
        if local_reply == "__VIEW_TASKS__":
            text, kb = await render_tasks_view(user_id)
            await message.answer(text, reply_markup=kb)
            return
        if local_reply == "__VIEW_REMINDERS__":
            text, kb = await render_reminders_view(user_id)
            await message.answer(text, reply_markup=kb)
            return
        if local_reply == "__VIEW_EXPENSES__":
            await message.answer(await render_expenses_view(user_id))
            return
        if local_reply == "__VIEW_BRIEFING__":
            text = await build_briefing_text(user_id, message.from_user.first_name or "")
            await message.answer(text or "مفيش مهام حالياً!", reply_markup=main_menu_keyboard())
            return
        if local_reply in ("__EXPORT_EXPENSES_XLSX__", "__EXPORT_EXPENSES_PDF__"):
            from doc_exporter import export_user_expenses_excel, export_user_expenses_pdf
            doc = (
                await export_user_expenses_excel(user_id, 30)
                if local_reply == "__EXPORT_EXPENSES_XLSX__"
                else await export_user_expenses_pdf(user_id, 30)
            )
            if not doc:
                await message.answer("💸 مفيش مصاريف متسجلة آخر 30 يوم عشان أصدرها في ملف.")
            else:
                await message.answer_document(doc, caption="📊 اتفضل كشف مصاريفك جاهز ومنسق!")
            return

        if local_reply in ("__VIEW_PHONE__", "__NEED_PHONE_APP__"):
            base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
            text, kb = await render_phone_hub_view(user_id, base_url=base)
            if local_reply == "__NEED_PHONE_APP__":
                text = "📲 عشان أظبط المنبه على ساعة موبايلك مباشرة، حمّل تطبيق اعملي الخفيف الأول واربطه في ثواني:\n\n" + text
            await message.answer(text, reply_markup=kb)
            return

        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", local_reply)
        await message.answer(local_reply, reply_markup=local_kb)
        return

    # 2. Fallback to Gemini AI (distills new general answers & user slang patterns into DB!)
    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        reply, cache_id = await run_agent(
            bot,
            user_id,
            chat_id,
            user_message=user_text,
            user_first_name=message.from_user.first_name or "",
        )
        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", reply)
        kb = kb_feedback_keyboard(cache_id) if cache_id else None
        await message.answer(reply, reply_markup=kb)
    except Exception:
        logging.exception("Error in handle_text")
        await message.answer("⚠️ حصل ضغط مؤقت أثناء معالجة طلبك، جرب تبعته تاني بعد لحظة.")
    finally:
        mark_inflight(user_id, False)


async def _register_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="القائمة الرئيسية والترحيب"),
        BotCommand(command="phone", description="ربط والتحكم المباشر في موبايلك الأندرويد"),
        BotCommand(command="pc", description="ربط مجلد شغلك على اللابتوب وسحب الملفات"),
        BotCommand(command="watches", description="مراقبة الأسعار والروابط التلقائية"),
        BotCommand(command="routines", description="الأوضاع المركبة الذكية للموبايل"),
        BotCommand(command="briefing", description="ملخص يومك (مهام + مواعيد + مصاريف)"),
        BotCommand(command="tasks", description="عرض وإدارة مهامك"),
        BotCommand(command="reminders", description="عرض وإلغاء التذكيرات"),
        BotCommand(command="expenses", description="تقرير مصاريفك"),
        BotCommand(command="export", description="تصدير مصاريفك في شيت Excel رسمي"),
        BotCommand(command="google", description="ربط وخدمات جوجل (Meet / Gmail / Calendar)"),
        BotCommand(command="memories", description="الحاجات اللي اعملي فاكرها عنك"),
        BotCommand(command="stats", description="إحصائيات العقل المحلي وتوفير الـ API"),
        BotCommand(command="clear", description="مسح سجل المحادثة المؤقت"),
    ]
    await bot.set_my_commands(commands)


async def _health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "A3MELY"})


async def _google_oauth_callback(request: web.Request) -> web.Response:
    code = request.query.get("code", "")
    state = request.query.get("state", "")
    uid = verify_oauth_state(state)
    if not code or not uid:
        return web.Response(text="Invalid or expired OAuth state.", status=400)
    try:
        email = await exchange_google_code(uid, code)
        bot_inst: Bot = request.app["bot"]
        await bot_inst.send_message(
            chat_id=uid,
            text=f"✅ تم ربط حساب جوجل ({email}) بنجاح! دلوقتي مواعيدك و Google Meet و Gmail مربوطين تلقائياً 🚀",
        )
        return web.Response(text="Google Account Connected! You can return to Telegram.", status=200)
    except Exception:
        logging.exception("Google OAuth callback failed")
        return web.Response(text="Failed to exchange Google OAuth code.", status=500)


async def main() -> None:
    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    await init_db()
    await init_knowledge_tables()
    await init_google_tables()
    await init_device_tables()
    await init_pc_tables()
    await init_watchdog_table()
    await init_learned_apps_table()
    await init_routines_table()
    await seed_starter_knowledge()
    scheduler.start()
    register_watchdog_job(scheduler, bot)
    await load_pending_reminders(bot)
    await _register_commands(bot)

    webhook_url = os.getenv("WEBHOOK_URL", "").strip().rstrip("/")
    try:
        if webhook_url:
            webhook_path = os.getenv("WEBHOOK_PATH", "/webhook")
            webhook_secret = os.getenv("WEBHOOK_SECRET", "change_me_in_production")
            port = int(os.getenv("PORT", "8080"))

            await bot.set_webhook(
                url=f"{webhook_url}{webhook_path}",
                secret_token=webhook_secret,
                drop_pending_updates=False,
            )
            app = web.Application()
            app["bot"] = bot
            app.router.add_get("/health", _health_handler)
            app.router.add_get("/oauth/google/callback", _google_oauth_callback)
            SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=webhook_secret).register(
                app, path=webhook_path
            )
            setup_application(app, dp, bot=bot)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, host="0.0.0.0", port=port)
            logging.info("A3MELY running in WEBHOOK mode on port %s", port)
            await site.start()
            await asyncio.Event().wait()
        else:
            await bot.delete_webhook(drop_pending_updates=False)
            logging.info("A3MELY | اعملي running in POLLING mode...")
            await dp.start_polling(bot)
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
