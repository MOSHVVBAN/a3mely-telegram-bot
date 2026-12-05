import asyncio
import io
import logging
import os
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from dotenv import load_dotenv

from agent import run_agent
from db import (
    add_reminder,
    cancel_reminder,
    clear_messages,
    complete_task,
    get_expenses_summary,
    get_memories,
    get_reminder_by_id,
    get_tasks,
    get_user_active_reminders,
    init_db,
    save_message,
    upsert_user,
)
from scheduler import (
    build_briefing_text,
    get_tz,
    load_pending_reminders,
    schedule_reminder,
    scheduler,
    unschedule_reminder,
)

load_dotenv()
logging.basicConfig(level=logging.INFO)

dp = Dispatcher()


def _main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 مهامي", callback_data="menu:tasks"),
                InlineKeyboardButton(text="⏰ تذكيراتي", callback_data="menu:reminders"),
            ],
            [
                InlineKeyboardButton(text="💸 مصاريفي", callback_data="menu:expenses"),
                InlineKeyboardButton(text="☀️ ملخص اليوم", callback_data="menu:briefing"),
            ],
        ]
    )


async def _render_tasks_view(user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    tasks = await get_tasks(user_id, include_done=False)
    if not tasks:
        return "📋 معندكش أي مهام مفتوحة دلوقتي! ابعتلي أي مهمة صوت أو كتابة وهسجلها.", None

    lines = [f"📋 مهامك المفتوحة ({len(tasks)}):\n"]
    buttons = []
    for t in tasks[:10]:
        due = f" — 📅 {t['due_date']}" if t["due_date"] else ""
        lines.append(f"• [{t['id']}] {t['title']}{due}")
        short_title = t["title"][:22] + ("…" if len(t["title"]) > 22 else "")
        buttons.append(
            [InlineKeyboardButton(text=f"✅ إنجاز: {short_title}", callback_data=f"task_done:{t['id']}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def _render_reminders_view(user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    reminders = await get_user_active_reminders(user_id)
    if not reminders:
        return "⏰ مفيش تذكيرات نشطة حالياً. قولي مثلاً: «فكرني بكرة الساعة 5 أكلم دكتور الأسنان».", None

    lines = [f"⏰ تذكيراتك النشطة ({len(reminders)}):\n"]
    buttons = []
    for r in reminders[:10]:
        if r["cron_expr"]:
            when = f"يومياً {r['cron_expr']}"
            icon = "🔁"
        else:
            when = r["run_at"][:16].replace("T", " ")
            icon = "⏰"
        lines.append(f"{icon} [{r['id']}] {r['text']} ({when})")
        short_txt = r["text"][:20] + ("…" if len(r["text"]) > 20 else "")
        buttons.append(
            [InlineKeyboardButton(text=f"❌ إلغاء: {short_txt}", callback_data=f"rem_cancel:{r['id']}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def _render_expenses_view(user_id: int) -> str:
    summary = await get_expenses_summary(user_id, days=30)
    if not summary["by_category"]:
        return "💸 مفيش مصاريف متسجلة آخر 30 يوم.\nقولي مثلاً: «صرفت 120 جنيه قهوة» أو ابعتلي صورة فاتورة!"

    lines = ["💸 ملخص مصاريفك (آخر 30 يوم):\n"]
    totals_by_curr: dict[str, float] = {}
    for row in summary["by_category"]:
        curr = row["currency"]
        totals_by_curr[curr] = totals_by_curr.get(curr, 0.0) + row["total"]
        lines.append(f"• {row['category']}: {row['total']:,.0f} {curr} ({row['count']} عملية)")

    grand = " | ".join(f"{amt:,.0f} {curr}" for curr, amt in totals_by_curr.items())
    lines.append(f"\n💰 الإجمالي: {grand}")
    return "\n".join(lines)


async def _download_telegram_file(bot: Bot, file_id: str) -> bytes:
    file_info = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(file_info.file_path, destination=buf)
    return buf.getvalue()


# --- Command Handlers ---

@dp.message(CommandStart())
async def handle_start(message: Message) -> None:
    user = message.from_user
    await upsert_user(user.id, message.chat.id, user.first_name or "")
    await message.answer(
        f"أهلاً يا {user.first_name or 'صديقي'}! 👋\n"
        "أنا A3MELY | اعملي — مساعدك الشخصي التنفيذي على تليجرام.\n\n"
        "بقدر أعملك إيه؟\n"
        "🎙️ ابعتلي ريكورد صوتي بأي طلب أو ميعاد أو مصروف وهنفذه فوراً\n"
        "📸 ابعتلي صورة فاتورة أو جدول مواعيد وهستخرج البيانات وأسجلها\n"
        "🧠 بفتكر معلوماتك وتفضيلاتك دايماً في ذاكرتي الدائمة\n"
        "📋 بنظم مهامك، مصاريفك، وتذكيراتك (لمرة واحدة أو يومية)\n"
        "🔗 ابعتلي أي لينك أدخل أقرأه وألخصهولك أو أجاوبك منه\n"
        "☀️ ببعتلك ملخص يومي الصبح بمهامك ومواعيدك لوحدي!",
        reply_markup=_main_menu_keyboard(),
    )


@dp.message(Command("briefing"))
async def handle_briefing_cmd(message: Message) -> None:
    await upsert_user(message.from_user.id, message.chat.id, message.from_user.first_name or "")
    text = await build_briefing_text(message.from_user.id, message.from_user.first_name or "")
    await message.answer(text, reply_markup=_main_menu_keyboard())


@dp.message(Command("tasks"))
async def handle_tasks_cmd(message: Message) -> None:
    text, kb = await _render_tasks_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("reminders"))
async def handle_reminders_cmd(message: Message) -> None:
    text, kb = await _render_reminders_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@dp.message(Command("expenses"))
async def handle_expenses_cmd(message: Message) -> None:
    text = await _render_expenses_view(message.from_user.id)
    await message.answer(text)


@dp.message(Command("memories"))
async def handle_memories_cmd(message: Message) -> None:
    memories = await get_memories(message.from_user.id)
    if not memories:
        await message.answer("🧠 لسه محفظتش معلومات دائمة عنك. كلمني عن شغلك أو اهتماماتك وهفتكرها دايماً!")
        return
    lines = ["🧠 الحاجات اللي فاكرها عنك:\n"]
    for m in memories:
        lines.append(f"• [{m['id']}] {m['fact']} ({m['category']})")
    await message.answer("\n".join(lines))


@dp.message(Command("clear"))
async def handle_clear_cmd(message: Message) -> None:
    await clear_messages(message.from_user.id)
    await message.answer("🧹 مسحت سجل الشات المؤقت، بس لسه فاكر ذاكرتك الدائمة ومهامك وتذكيراتك ومصاريفك!")


# --- Callback Query Handlers (Inline Buttons) ---

@dp.callback_query(F.data.startswith("menu:"))
async def handle_menu_callback(callback: CallbackQuery) -> None:
    action = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    if action == "tasks":
        text, kb = await _render_tasks_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "reminders":
        text, kb = await _render_reminders_view(uid)
        await callback.message.answer(text, reply_markup=kb)
    elif action == "expenses":
        text = await _render_expenses_view(uid)
        await callback.message.answer(text)
    elif action == "briefing":
        text = await build_briefing_text(uid, callback.from_user.first_name or "")
        await callback.message.answer(text)
    await callback.answer()


@dp.callback_query(F.data.startswith("task_done:"))
async def handle_task_done_callback(callback: CallbackQuery) -> None:
    task_id = int(callback.data.split(":", 1)[1])
    ok = await complete_task(callback.from_user.id, task_id)
    await callback.answer("عاش! تم إنجاز المهمة ✅" if ok else "المهمة خلصت بالفعل")
    text, kb = await _render_tasks_view(callback.from_user.id)
    await callback.message.edit_text(text, reply_markup=kb)


@dp.callback_query(F.data.startswith("rem_cancel:"))
async def handle_rem_cancel_callback(callback: CallbackQuery) -> None:
    rem_id = int(callback.data.split(":", 1)[1])
    ok = await cancel_reminder(callback.from_user.id, rem_id)
    if ok:
        unschedule_reminder(rem_id)
    await callback.answer("تم إلغاء التذكير ❌" if ok else "التذكير غير نشط")
    if callback.message.text and callback.message.text.startswith("⏰ تذكيراتك"):
        text, kb = await _render_reminders_view(callback.from_user.id)
        await callback.message.edit_text(text, reply_markup=kb)
    else:
        await callback.message.edit_reply_markup(reply_markup=None)


@dp.callback_query(F.data.startswith("rem_ack:"))
async def handle_rem_ack_callback(callback: CallbackQuery) -> None:
    await callback.answer("تمام! 👍")
    await callback.message.edit_text(f"{callback.message.text}\n\n✅ تم الاستلام", reply_markup=None)


@dp.callback_query(F.data.startswith("rem_snooze:"))
async def handle_rem_snooze_callback(callback: CallbackQuery, bot: Bot) -> None:
    _, rem_id_str, mins_str = callback.data.split(":")
    rem_id, mins = int(rem_id_str), int(mins_str)
    orig = await get_reminder_by_id(callback.from_user.id, rem_id)
    rem_text = orig["text"] if orig else callback.message.text.split("\n", 1)[-1]

    run_at = datetime.now(get_tz()) + timedelta(minutes=mins)
    new_id = await add_reminder(
        callback.from_user.id, callback.message.chat.id, rem_text, run_at.isoformat(), cron_expr=None
    )
    schedule_reminder(bot, new_id, callback.message.chat.id, rem_text, run_at)
    await callback.answer(f"هفكرك تاني كمان {mins} دقايق ⏰")
    await callback.message.edit_text(
        f"{callback.message.text}\n\n💤 اتأجل {mins} دقايق (للساعة {run_at.strftime('%H:%M')})",
        reply_markup=None,
    )


# --- Multimodal & Text Message Handlers ---

@dp.message(F.voice | F.audio)
async def handle_voice_or_audio(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")
    await bot.send_chat_action(chat_id=chat_id, action="typing")

    try:
        if message.voice:
            audio_bytes = await _download_telegram_file(bot, message.voice.file_id)
            mime_type = message.voice.mime_type or "audio/ogg"
        else:
            audio_bytes = await _download_telegram_file(bot, message.audio.file_id)
            mime_type = message.audio.mime_type or "audio/mpeg"

        caption = message.caption or ""
        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=audio_bytes, media_mime_type=mime_type
        )
        await save_message(user_id, "user", f"[رسالة صوتية] {caption}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error handling voice/audio")
        await message.answer(f"حصل خطأ أثناء سماع الرسالة الصوتية:\n{e}")


@dp.message(F.photo)
async def handle_photo(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")
    await bot.send_chat_action(chat_id=chat_id, action="typing")

    try:
        largest_photo = message.photo[-1]
        img_bytes = await _download_telegram_file(bot, largest_photo.file_id)
        caption = message.caption or ""
        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=img_bytes, media_mime_type="image/jpeg"
        )
        await save_message(user_id, "user", f"[صورة مرفقة] {caption}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error handling photo")
        await message.answer(f"حصل خطأ أثناء تحليل الصورة:\n{e}")


@dp.message(F.document)
async def handle_document(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    doc = message.document
    if doc.file_size and doc.file_size > 15 * 1024 * 1024:
        await message.answer("حجم الملف أكبر من 15 ميجا، ابعت ملف أصغر شوية 🙏")
        return

    mime = doc.mime_type or "application/pdf"
    supported_prefixes = ("application/pdf", "image/", "text/")
    if not mime.startswith(supported_prefixes):
        await message.answer(f"نوع الملف ({mime}) غير مدعوم حالياً. ابعت PDF أو صورة أو ملف نصي.")
        return

    await bot.send_chat_action(chat_id=chat_id, action="typing")
    try:
        doc_bytes = await _download_telegram_file(bot, doc.file_id)
        caption = message.caption or f"افحص الملف ده ({doc.file_name}) ولخص أهم اللي فيه أو نفذ المطلوب."
        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=doc_bytes, media_mime_type=mime
        )
        await save_message(user_id, "user", f"[ملف: {doc.file_name}] {message.caption or ''}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error handling document")
        await message.answer(f"حصل خطأ أثناء قراءة الملف:\n{e}")


@dp.message(F.text)
async def handle_text(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    user_text = message.text
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    await bot.send_chat_action(chat_id=chat_id, action="typing")
    try:
        reply = await run_agent(bot, user_id, chat_id, user_message=user_text)
        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error in handle_text")
        await message.answer(f"حصل خطأ أثناء المعالجة:\n{e}")


async def _register_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="القائمة الرئيسية والترحيب"),
        BotCommand(command="briefing", description="ملخص يومك (مهام + مواعيد + مصاريف)"),
        BotCommand(command="tasks", description="عرض وإدارة مهامك"),
        BotCommand(command="reminders", description="عرض وإلغاء التذكيرات"),
        BotCommand(command="expenses", description="تقرير مصاريفك"),
        BotCommand(command="memories", description="الحاجات اللي اعملي فاكرها عنك"),
        BotCommand(command="clear", description="مسح سجل المحادثة المؤقت"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    await init_db()
    scheduler.start()
    await load_pending_reminders(bot)
    await _register_commands(bot)
    logging.info("A3MELY | اعملي is online and polling...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
