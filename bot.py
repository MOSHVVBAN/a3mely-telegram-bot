import asyncio
import io
import logging
import os
from datetime import datetime, timedelta
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from dotenv import load_dotenv

from agent import run_agent
from db import (
    add_reminder,
    cancel_reminder,
    clear_messages,
    close_db,
    complete_task,
    get_expenses_summary,
    get_memories,
    get_reminder_by_id,
    get_tasks,
    get_user_active_reminders,
    get_user_quota_status,
    init_db,
    save_message,
    set_user_plan,
    upsert_user,
)
from limiter import (
    authorize_ai_request,
    check_zero_token_reply,
    get_admin_ids,
    mark_inflight,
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

# Strict media size caps to protect RAM, bandwidth, and Gemini multimodal token bills
MAX_VOICE_BYTES = 2 * 1024 * 1024   # 2 MB (~2 minutes of voice)
MAX_DOC_BYTES = 5 * 1024 * 1024     # 5 MB max for images/PDFs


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
            [
                InlineKeyboardButton(text="📊 استهلاكي اليومي", callback_data="menu:usage"),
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


async def _render_usage_view(user_id: int) -> str:
    today_str = datetime.now(get_tz()).strftime("%Y-%m-%d")
    status = await get_user_quota_status(user_id, today_str)
    is_admin = user_id in get_admin_ids()
    if is_admin:
        return f"👑 حسابك Admin (بدون حدود استهلاك)\nطلباتك النهاردة: {status['ai_used']}"

    plan = status["plan"]
    ai_limit = int(os.getenv("PRO_DAILY_AI_LIMIT", "300") if plan == "pro" else os.getenv("FREE_DAILY_AI_LIMIT", "25"))
    media_limit = int(
        os.getenv("PRO_DAILY_MEDIA_LIMIT", "50") if plan == "pro" else os.getenv("FREE_DAILY_MEDIA_LIMIT", "5")
    )
    plan_label = "Pro ⭐" if plan == "pro" else "المجانية (Free)"
    return (
        f"📊 باقتك الحالية: {plan_label}\n\n"
        f"• الطلبات الذكية اليوم: {status['ai_used']} / {ai_limit}\n"
        f"• الصوت والصور اليوم: {status['media_used']} / {media_limit}\n"
        "• القوائم والأزرار (/tasks, /reminders, /expenses): مجانية بلا حدود ✅"
    )


async def _download_telegram_file(bot: Bot, file_id: str) -> bytes:
    file_info = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(file_info.file_path, destination=buf)
    return buf.getvalue()


# --- Zero-Token Command Handlers (Cost $0 even at 1,000,000 calls!) ---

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
        "📋 بنظم مهامك، مصاريفي، وتذكيراتك (لمرة واحدة أو يومية)\n"
        "🔗 ابعتلي أي لينك أدخل أقرأه وألخصهولك أو أجاوبك منه\n"
        "☀️ ببعتلك ملخص يومي الصبح بمهامك ومواعيدك لوحدي!",
        reply_markup=_main_menu_keyboard(),
    )


@dp.message(Command("briefing"))
async def handle_briefing_cmd(message: Message) -> None:
    await upsert_user(message.from_user.id, message.chat.id, message.from_user.first_name or "")
    text = await build_briefing_text(message.from_user.id, message.from_user.first_name or "")
    await message.answer(text or "مفيش مهام حالياً!", reply_markup=_main_menu_keyboard())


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


@dp.message(Command("usage"))
async def handle_usage_cmd(message: Message) -> None:
    await upsert_user(message.from_user.id, message.chat.id, message.from_user.first_name or "")
    text = await _render_usage_view(message.from_user.id)
    await message.answer(text)


@dp.message(Command("grant_pro"))
async def handle_grant_pro_cmd(message: Message) -> None:
    """Admin-only command: /grant_pro <telegram_user_id>"""
    if message.from_user.id not in get_admin_ids():
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("الاستخدام: /grant_pro <user_id>")
        return
    target_id = int(parts[1])
    ok = await set_user_plan(target_id, "pro")
    await message.answer(f"✅ تم ترقية المستخدم {target_id} لباقة Pro!" if ok else "المستخدم لسه مسجلش /start.")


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


# --- Callback Query Handlers (100% Zero-Token DB Operations) ---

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
        await callback.message.answer(text or "مفيش مهام حالياً!")
    elif action == "usage":
        text = await _render_usage_view(uid)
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


# --- Rate-Limited & Quota-Protected AI Handlers ---

@dp.message(F.voice | F.audio)
async def handle_voice_or_audio(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    media_obj = message.voice or message.audio
    if media_obj.file_size and media_obj.file_size > MAX_VOICE_BYTES:
        await message.answer("الرسالة الصوتية طويلة جداً (الحد الأقصى 2 ميجا / حوالي دقيقتين) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id, is_media=True)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        audio_bytes = await _download_telegram_file(bot, media_obj.file_id)
        mime_type = media_obj.mime_type or ("audio/ogg" if message.voice else "audio/mpeg")
        caption = message.caption or ""

        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=audio_bytes, media_mime_type=mime_type
        )
        await save_message(user_id, "user", f"[رسالة صوتية] {caption}".strip())
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error handling voice/audio")
        await message.answer(f"حصل خطأ مؤقت أثناء سماع الرسالة الصوتية، جرب تاني بعد ثواني.")
    finally:
        mark_inflight(user_id, False)


@dp.message(F.photo)
async def handle_photo(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    # Pick medium-high photo (~800px) if available instead of raw 4K to cut vision tokens & RAM!
    selected_photo = message.photo[-2] if len(message.photo) >= 2 else message.photo[-1]
    if selected_photo.file_size and selected_photo.file_size > MAX_DOC_BYTES:
        await message.answer("حجم الصورة كبير جداً (الحد الأقصى 5 ميجا) 🙏")
        return

    allowed, block_msg = await authorize_ai_request(user_id, is_media=True)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        img_bytes = await _download_telegram_file(bot, selected_photo.file_id)
        caption = message.caption or ""
        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=img_bytes, media_mime_type="image/jpeg"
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
    user_id = message.from_user.id
    chat_id = message.chat.id
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    doc = message.document
    if doc.file_size and doc.file_size > MAX_DOC_BYTES:
        await message.answer("حجم الملف أكبر من 5 ميجا، ابعت ملف أصغر شوية 🙏")
        return

    mime = doc.mime_type or "application/pdf"
    if not mime.startswith(("application/pdf", "image/", "text/")):
        await message.answer(f"نوع الملف ({mime}) غير مدعوم حالياً. ابعت PDF أو صورة أو ملف نصي.")
        return

    allowed, block_msg = await authorize_ai_request(user_id, is_media=True)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        doc_bytes = await _download_telegram_file(bot, doc.file_id)
        caption = message.caption or f"افحص الملف ده ({doc.file_name}) ولخص أهم اللي فيه أو نفذ المطلوب."
        reply = await run_agent(
            bot, user_id, chat_id, user_message=caption, media_bytes=doc_bytes, media_mime_type=mime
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
    user_id = message.from_user.id
    chat_id = message.chat.id
    user_text = message.text or ""
    await upsert_user(user_id, chat_id, message.from_user.first_name or "")

    # 1. Instant Zero-API-Token reply for trivial acknowledgments ("شكرا", "تمام", etc.)
    instant_reply = check_zero_token_reply(user_text)
    if instant_reply:
        await message.answer(instant_reply)
        return

    # 2. Check rate limits, in-flight lock, daily user quota, and global budget circuit breaker
    allowed, block_msg = await authorize_ai_request(user_id, is_media=False)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        reply = await run_agent(bot, user_id, chat_id, user_message=user_text)
        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception:
        logging.exception("Error in handle_text")
        await message.answer("⚠️ حصل ضغط مؤقت أثناء معالجة طلبك، جرب تبعته تاني بعد لحظة.")
    finally:
        mark_inflight(user_id, False)


async def _register_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="القائمة الرئيسية والترحيب"),
        BotCommand(command="briefing", description="ملخص يومك (مهام + مواعيد + مصاريف)"),
        BotCommand(command="tasks", description="عرض وإدارة مهامك"),
        BotCommand(command="reminders", description="عرض وإلغاء التذكيرات"),
        BotCommand(command="expenses", description="تقرير مصاريفك"),
        BotCommand(command="usage", description="استهلاكك اليومي وباقتك"),
        BotCommand(command="memories", description="الحاجات اللي اعملي فاكرها عنك"),
        BotCommand(command="clear", description="مسح سجل المحادثة المؤقت"),
    ]
    await bot.set_my_commands(commands)


async def _health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "A3MELY"})


async def main() -> None:
    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    await init_db()
    scheduler.start()
    await load_pending_reminders(bot)
    await _register_commands(bot)

    webhook_url = os.getenv("WEBHOOK_URL", "").strip().rstrip("/")
    try:
        if webhook_url:
            # High-scale Production Webhook Mode
            webhook_path = os.getenv("WEBHOOK_PATH", "/webhook")
            webhook_secret = os.getenv("WEBHOOK_SECRET", "change_me_in_production")
            port = int(os.getenv("PORT", "8080"))

            await bot.set_webhook(
                url=f"{webhook_url}{webhook_path}",
                secret_token=webhook_secret,
                drop_pending_updates=False,
            )
            app = web.Application()
            app.router.add_get("/health", _health_handler)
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
            # Local / Single-Node Polling Mode
            await bot.delete_webhook(drop_pending_updates=False)
            logging.info("A3MELY | اعملي running in POLLING mode...")
            await dp.start_polling(bot)
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
