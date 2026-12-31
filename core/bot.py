"""Core Telegram Bot entrypoint — slimmed & modularized with dedicated routers."""
import asyncio
import logging
import os
from datetime import datetime
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, Message
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from dotenv import load_dotenv

from core.agent import run_agent
from features.memory_migration import init_migrated_memory_table, try_buffer_memory_paste
from features.smart_profile import init_smart_profile_table, render_smart_profile_view
from phone.android_bridge import init_device_tables
from phone.android_tools import init_learned_apps_table
from phone.tools.app_cache import init_app_cache_table
from phone.tools.app_discovery import init_app_preferences_table
from phone.tools.app_picker_ui import init_pending_app_choices_table
from phone.update_notifier import init_update_notifier_table, notify_users_of_new_apk_update
from phone.firebase_media_sync import firebase_inbox_poll_loop
from pc.pc_bridge import init_pc_tables
from pc.pc_inbox_sync import pc_firebase_inbox_poll_loop
from pc.pc_ui import render_pc_hub_view
from handlers.bot_callbacks import callbacks_router
from handlers.billing_handlers import billing_router
from handlers.bot_feature_handlers import feature_router
from handlers.bot_media_handlers import handle_reply_shortcut, media_router
from knowledge.distillation.owner_train_commands import (
    handle_student_mode,
    handle_test_model,
    handle_train_on,
    handle_train_status,
)
from core.student_model import (
    enforce_student_training_only_if_paused,
    init_student_model_tables,
)
from core.web_session_memory import init_web_session_memory_tables
from core.db import clear_messages, close_db, get_memories, init_db, save_message, upsert_user
from core.google_workspace import exchange_google_code, init_google_tables, verify_oauth_state
from features.exam_coach import init_exams_table, register_exam_coach_job
from features.bills_splitter import init_bills_table, register_bills_reminder_job
from features.freelance_radar import init_freelance_radar_table, register_freelance_radar_job
from features.goal_agent import init_goal_agent_tables, register_goal_agent_job
from features.vision_macro_engine import init_vision_macro_tables
from features.vision_screen_agent import init_vision_screen_tables
from features.job_apply_engine import init_job_applications_table
from features.med_tracker import init_med_tracker_table, register_med_tracker_job
from features.owner_bridge import (
    escalate_to_owner,
    init_owner_bridge_tables,
    is_verified_owner_async,
    register_owner_if_matched,
    try_handle_owner_reply,
)
from features.owner_panel import build_admin_stats_report, toggle_owner_busy
from features.smart_reactions import trigger_smart_reaction
from features.summary_cache import (
    get_cached_video_summary,
    init_summary_cache_table,
    save_video_summary_and_learn,
)
from features.habits import init_habits_tables, render_habits_view
from features.images_to_pdf import start_pdf_session
from features.pdf_merger import start_pdf_merge
from features.rich_pdf_maker import (
    add_text_to_pdf_session,
    is_collecting_text_pdf,
    start_text_pdf_session,
)
from core.message_coalescer import coalesce_incoming_text, remember_long_user_text
from features.islamic_hub import (
    init_islamic_tables,
    is_islamic_hub_hidden,
    register_prayer_alert_job,
    render_islamic_hub_view,
    restore_azkar_interval_jobs,
)
from knowledge import init_knowledge_tables, seed_starter_knowledge
from knowledge.episodic_consolidation import (
    init_episodic_memory_tables,
    record_daily_episode,
    register_episodic_consolidation_job,
)
from knowledge.custom_personas import init_custom_personas_tables
from knowledge.feedback_trainer import init_feedback_trainer_table
from knowledge.semantic_memory_graph import init_semantic_memory_tables
from core.critic_loop import init_critic_loop_tables
from core.self_healing_dom import init_self_healing_dom_table
from core.skills import init_synthesized_skills_tables
from core.speculative_cache import init_speculative_cache_tables
from knowledge.distillation import (
    init_regression_flywheel_tables,
    init_training_traces_table,
    purge_low_quality_traces,
    register_auto_teacher_job,
)
from core.limiter import authorize_ai_request, mark_inflight
from core.local_brain import try_local_brain
from core.moderation import check_content_safety
from core.nag_alarm import acknowledge_all_chat_nags
from features.pomodoro import init_pomodoro_tables, render_pomodoro_view, restore_active_pomodoro_sessions
from features.price_watchdog import init_watchdog_table, list_watch_items, register_watchdog_job
from core.action_confirm import init_action_confirmations_table
from core.scheduler import build_briefing_text, get_tz, load_pending_reminders, scheduler
from core.security import check_user_flood
from core.session_store import init_user_sessions_table
from core.wait_indicator import smart_wait_indicator
from features.daily_negotiator import register_daily_negotiator_job
from features.web_workflows import init_web_workflows_table, register_web_workflows_job
from phone.context_triggers import init_context_triggers_table
from phone.smart_fallback import init_deferred_commands_table
from phone.smart_routines import init_routines_table, try_local_routine
from handlers.ui_views import (
    kb_feedback_keyboard,
    main_menu_keyboard,
    render_expenses_view,
    render_google_hub_view,
    render_phone_hub_view,
    render_reminders_view,
    render_stats_view,
    render_tasks_view,
)
from features.vault import init_vault_table

load_dotenv()
logging.basicConfig(level=logging.INFO)

dp = Dispatcher()
dp.include_router(feature_router)
dp.include_router(callbacks_router)
dp.include_router(billing_router)
dp.include_router(media_router)


async def _touch_user(message: Message) -> None:
    await upsert_user(
        message.from_user.id,
        message.chat.id,
        message.from_user.first_name or "",
        current_hour=datetime.now(get_tz()).hour,
    )
    await register_owner_if_matched(
        message.from_user.id, message.chat.id, message.from_user.username
    )


@dp.message(CommandStart())
async def handle_start(message: Message) -> None:
    await _touch_user(message)
    acknowledge_all_chat_nags(message.chat.id)
    user = message.from_user
    parts = (message.text or "").strip().split(maxsplit=1)
    if len(parts) == 2 and parts[1].startswith("weblink_"):
        from core.web_api import confirm_web_link_code

        code = parts[1].replace("weblink_", "", 1).strip()
        if confirm_web_link_code(code, user.id, user.first_name or ""):
            await message.answer(
                f"✅ تم ربط حسابك ({user.first_name or 'حسابك'}) بموقع <b>A3MELY</b> بنجاح!\n"
                "ارجع للموقع دلوقتي وهتلاقي كل مهامك ومراقباتك وذاكرتك متزامنة تلقائياً.",
                parse_mode="HTML",
            )
            return
        await message.answer("⚠️ رابط الربط منتهي الصلاحية — اضغط «ربط حساب تيليجرام» في الموقع من جديد.")
        return
    await message.answer(
        f"أهلاً يا {user.first_name or 'صديقي'}! 👋\n"
        "معاك <b>A3MELY | اعملي</b> ✨\n\n"
        "كلمني طبيعي بالكتابة أو الفويس، أو ابعتلي أي صورة أو ملف — وهنفذلك اللي محتاجه فوراً (مهام، تذكيرات، مذاكرة، بحث، أو تحكم في موبايلك والكمبيوتر).\n\n"
        "قولي نبدأ بإيه النهاردة؟ 🚀",
        parse_mode="HTML",
    )


@dp.message(Command("profile"))
async def handle_profile_cmd(message: Message) -> None:
    await _touch_user(message)
    text, kb = await render_smart_profile_view(message.from_user.id)
    await message.answer(text, reply_markup=kb if kb.inline_keyboard else None)


@dp.message(Command("briefing"))
async def handle_briefing_cmd(message: Message) -> None:
    await _touch_user(message)
    text = await build_briefing_text(message.from_user.id, message.from_user.first_name or "")
    await message.answer(text or "مفيش مهام حالياً!", reply_markup=main_menu_keyboard())


@dp.message(Command("makepdf"))
async def handle_makepdf_cmd(message: Message) -> None:
    await _touch_user(message)
    txt, kb = start_text_pdf_session(message.from_user.id)
    await message.answer(txt, reply_markup=kb)


@dp.message(Command("busy"))
async def handle_owner_busy_root_cmd(message: Message) -> None:
    await _touch_user(message)
    if not message.from_user or not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    now_busy = await toggle_owner_busy()
    if now_busy:
        await message.answer("🌙 تم تفعيل وضع مشغول (صامت) — الطلبات هتتسجل من غير ما أزعجك لحد ما ترجع.")
    else:
        await message.answer("🟢 تم تفعيل وضع متاح — أي طلب تحويل هيوصلك فوراً.")


@dp.message(Command("admin_stats"))
async def handle_admin_stats_root_cmd(message: Message) -> None:
    await _touch_user(message)
    if not message.from_user or not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    report = await build_admin_stats_report()
    await message.answer(report)


@dp.message(Command("test_model"))
async def handle_test_model_root_cmd(message: Message) -> None:
    await _touch_user(message)
    await handle_test_model(message)


@dp.message(Command("train_status"))
async def handle_train_status_root_cmd(message: Message) -> None:
    await _touch_user(message)
    await handle_train_status(message)


@dp.message(Command("train_on"))
async def handle_train_on_root_cmd(message: Message) -> None:
    await _touch_user(message)
    await handle_train_on(message)


@dp.message(Command("student_mode"))
async def handle_student_mode_root_cmd(message: Message) -> None:
    await _touch_user(message)
    await handle_student_mode(message)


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
    lines = ["🧠 الحاجات اللي فاكرها عنك:\n"] + [f"• [{m['id']}] {m['fact']} ({m['category']})" for m in memories]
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
    from phone.update_notifier import sync_phone_hub_chat_state

    base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
    text, kb = await render_phone_hub_view(message.from_user.id, base_url=base)
    sent = await message.answer(text, reply_markup=kb, parse_mode="HTML")
    await sync_phone_hub_chat_state(
        message.bot,
        message.from_user.id,
        message.chat.id,
        keep_message_id=sent.message_id if sent else None,
        is_app_up_to_date=("على أحدث إصدار" in text),
    )


@dp.message(Command("pc"))
async def handle_pc_cmd(message: Message) -> None:
    await _touch_user(message)
    text, kb = await render_pc_hub_view(message.from_user.id)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.message(Command("routines"))
async def handle_routines_cmd(message: Message) -> None:
    today_str = datetime.now(get_tz()).strftime("%Y-%m-%d")
    reply = await try_local_routine(message.from_user.id, "اوضاعي", "اوضاعي", today_str)
    await message.answer(reply or "")


@dp.message(Command("watches"))
async def handle_watches_cmd(message: Message) -> None:
    await message.answer(await list_watch_items(message.from_user.id))


@dp.message(Command("export"))
async def handle_export_cmd(message: Message) -> None:
    from features.doc_exporter import export_user_expenses_excel
    doc = await export_user_expenses_excel(message.from_user.id, 30)
    if not doc:
        await message.answer("💸 سجل مصاريفك الأول وبعدها ابعت /export هطلعلك شيت Excel كامل!")
        return
    await message.answer_document(doc, caption="📊 كشف مصاريفك آخر 30 يوم في شيت Excel بمعادلة الجمع!")


@dp.message(Command("clear"))
async def handle_clear_cmd(message: Message) -> None:
    await clear_messages(message.from_user.id)
    await message.answer("🧹 مسحت سجل الشات المؤقت، بس لسه فاكر ذاكرتك الدائمة ومهامك وتذكيراتك ومصاريفك!")


@dp.message(F.text)
async def handle_text(message: Message, bot: Bot) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    user_text = message.text or ""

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
    if await try_handle_owner_reply(bot, message):
        return
    from core.action_confirm import try_apply_pending_confirmation_edit

    if await try_apply_pending_confirmation_edit(bot, user_id, chat_id, user_text):
        return
    if is_collecting_text_pdf(user_id):
        txt, kb = add_text_to_pdf_session(user_id, user_text)
        await message.answer(txt, reply_markup=kb)
        return
    if await try_buffer_memory_paste(bot, chat_id, user_id, user_text):
        return

    async def _on_coalesced(primary_msg: Message, merged_text: str) -> None:
        await _process_text_message(primary_msg, bot, merged_text)

    if await coalesce_incoming_text(user_id, message, user_text, _on_coalesced):
        return

    await _process_text_message(message, bot, user_text)


async def _process_text_message(message: Message, bot: Bot, user_text: str) -> None:
    user_id, chat_id = message.from_user.id, message.chat.id
    trigger_smart_reaction(bot, message, text_override=user_text)

    # Preserve full verbatim pasted text (medium or long) for follow-up PDF export
    if len(user_text.strip()) >= 350:
        remember_long_user_text(user_id, user_text)
    elif message.reply_to_message:
        replied_raw = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
        if len(replied_raw) >= 250:
            remember_long_user_text(user_id, replied_raw)

    if await handle_reply_shortcut(message, bot):
        return

    local_result = await try_local_brain(bot, user_id, chat_id, user_text, get_tz())
    if local_result is not None:
        local_reply, local_kb = local_result
        if local_reply == "__QR_SENT__":
            return
        if local_reply == "__START_IMG_PDF__":
            txt, kb = start_pdf_session(user_id)
            await message.answer(txt, reply_markup=kb)
            return
        if local_reply == "__START_PDF_MERGE__":
            txt, kb = start_pdf_merge(user_id)
            await message.answer(txt, reply_markup=kb)
            return
        if local_reply == "__START_TEXT_PDF__":
            txt, kb = start_text_pdf_session(user_id)
            await message.answer(txt, reply_markup=kb)
            return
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
        if local_reply == "__VIEW_HABITS__":
            text, kb = await render_habits_view(user_id, get_tz())
            await message.answer(text, reply_markup=kb)
            return
        if local_reply == "__VIEW_POMODORO__":
            text, kb = await render_pomodoro_view(user_id, get_tz())
            await message.answer(text, reply_markup=kb)
            return
        if local_reply == "__VIEW_ISLAMIC__":
            text, kb = await render_islamic_hub_view(user_id)
            await message.answer(text, reply_markup=kb)
            return
        if local_reply in ("__EXPORT_EXPENSES_XLSX__", "__EXPORT_EXPENSES_PDF__"):
            from features.doc_exporter import export_user_expenses_excel, export_user_expenses_pdf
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
            from phone.update_notifier import sync_phone_hub_chat_state

            base = os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")
            text, kb = await render_phone_hub_view(user_id, base_url=base)
            if local_reply == "__NEED_PHONE_APP__":
                text = "📲 عشان أظبط المنبه على ساعة موبايلك مباشرة، حمّل تطبيق اعملي الخفيف الأول واربطه في ثواني:\n\n" + text
            sent = await message.answer(text, reply_markup=kb, parse_mode="HTML")
            await sync_phone_hub_chat_state(
                message.bot,
                user_id,
                message.chat.id,
                keep_message_id=sent.message_id if sent else None,
                is_app_up_to_date=("على أحدث إصدار" in text),
            )
            return

        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", local_reply)
        await record_daily_episode(user_id, "chat_user", user_text, tz=get_tz())
        pmode = "HTML" if "<code>" in local_reply else None
        await message.answer(local_reply, reply_markup=local_kb, parse_mode=pmode)
        return

    allowed, block_msg = await authorize_ai_request(user_id)
    if not allowed:
        await message.answer(block_msg)
        return

    mark_inflight(user_id, True)
    try:
        await bot.send_chat_action(chat_id=chat_id, action="typing")
        agent_input = user_text
        rep_media_bytes: bytes | None = None
        rep_media_mime: str | None = None
        doc_cache_key: str | None = None
        if message.reply_to_message:
            rep = message.reply_to_message
            rep_txt = (rep.text or rep.caption or "").strip()
            if rep.document and (not rep.document.file_size or rep.document.file_size <= 5 * 1024 * 1024):
                doc_cache_key = f"doc:{rep.document.file_unique_id}:{user_text.strip()[:40]}"
                cached_doc_ans = await get_cached_video_summary(doc_cache_key)
                if cached_doc_ans:
                    await message.answer(cached_doc_ans)
                    return
                import io
                buf = io.BytesIO()
                await bot.download(rep.document, destination=buf)
                rep_media_bytes = buf.getvalue()
                rep_media_mime = rep.document.mime_type or "application/pdf"
                if not rep_txt:
                    rep_txt = f"ملف: {rep.document.file_name or 'مستند'}"
            elif rep.photo:
                import io
                buf = io.BytesIO()
                await bot.download(rep.photo[-1], destination=buf)
                rep_media_bytes = buf.getvalue()
                rep_media_mime = "image/jpeg"
                if not rep_txt:
                    rep_txt = "صورة مرفقة"
            if rep_txt:
                agent_input = f"[المستخدم يعمل Reply على رسالة سابقة: «{rep_txt[:4000]}»]\nرد المستخدم: {user_text}"
        async with smart_wait_indicator(bot, chat_id, delay_sec=2.5):
            reply, cache_id = await run_agent(
                bot,
                user_id,
                chat_id,
                user_message=agent_input,
                user_first_name=message.from_user.first_name or "",
                media_bytes=rep_media_bytes,
                media_mime_type=rep_media_mime,
            )
        if doc_cache_key and reply.strip() and reply.strip() != "__SILENT__":
            await save_video_summary_and_learn(doc_cache_key, reply)
        await save_message(user_id, "user", user_text)
        if reply.strip() != "__SILENT__":
            await save_message(user_id, "model", reply)
            kb = kb_feedback_keyboard(cache_id) if cache_id else None
            await message.answer(reply, reply_markup=kb)
    except Exception:
        logging.exception("Error in handle_text")
        escalated = await escalate_to_owner(
            bot,
            user_id,
            chat_id,
            message.from_user.first_name or "",
            user_text,
            reason="ضغط مؤقت أو خطأ أثناء المعالجة",
        )
        if escalated:
            await message.answer("⏳ ثواني بس براجع طلبك بدقة وهرد عليك حالاً بأفضل إجابة!")
        else:
            await message.answer("⚠️ حصل ضغط مؤقت أثناء معالجة طلبك، جرب تبعته تاني بعد لحظة.")
    finally:
        mark_inflight(user_id, False)


async def _register_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="ابدأ المحادثة مع اعملي"),
        BotCommand(command="upgrade", description="الترقية إلى باقة A3MELY Pro"),
        BotCommand(command="phone", description="ربط والتحكم في الموبايل"),
        BotCommand(command="pc", description="ربط والتحكم في الكمبيوتر"),
    ]
    await bot.set_my_commands(commands)


async def _health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "A3MELY"})


async def _google_oauth_callback(request: web.Request) -> web.Response:
    code, state = request.query.get("code", ""), request.query.get("state", "")
    uid = verify_oauth_state(state)
    if not code or not uid:
        return web.Response(text="Invalid or expired OAuth state.", status=400)
    try:
        email = await exchange_google_code(uid, code)
        await request.app["bot"].send_message(
            chat_id=uid, text=f"✅ تم ربط حساب جوجل ({email}) بنجاح! 🚀"
        )
        return web.Response(text="Google Account Connected! You can return to Telegram.", status=200)
    except Exception:
        logging.exception("Google OAuth callback failed")
        return web.Response(text="Failed to exchange Google OAuth code.", status=500)


async def main() -> None:
    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    await init_db()
    await init_knowledge_tables()
    await init_feedback_trainer_table()
    await init_training_traces_table()
    await init_regression_flywheel_tables()
    await init_student_model_tables()
    await enforce_student_training_only_if_paused()
    await purge_low_quality_traces()
    await init_google_tables()
    await init_device_tables()
    await init_pc_tables()
    await init_smart_profile_table()
    await init_migrated_memory_table()
    await init_update_notifier_table()
    await init_watchdog_table()
    await init_learned_apps_table()
    await init_app_preferences_table()
    await init_app_cache_table()
    await init_pending_app_choices_table()
    await init_routines_table()
    await init_habits_tables()
    await init_pomodoro_tables()
    await init_islamic_tables()
    await init_vault_table()
    await init_exams_table()
    await init_bills_table()
    await init_freelance_radar_table()
    await init_job_applications_table()
    await init_med_tracker_table()
    await init_summary_cache_table()
    await init_owner_bridge_tables()
    await init_action_confirmations_table()
    await init_deferred_commands_table()
    await init_web_workflows_table()
    await init_context_triggers_table()
    await init_user_sessions_table()
    await init_web_session_memory_tables()
    await init_self_healing_dom_table()
    await init_critic_loop_tables()
    await init_synthesized_skills_tables()
    await init_speculative_cache_tables()
    await init_semantic_memory_tables()
    await init_episodic_memory_tables()
    await init_custom_personas_tables()
    await init_goal_agent_tables()
    await init_vision_screen_tables()
    await init_vision_macro_tables()
    await seed_starter_knowledge()
    scheduler.start()
    register_watchdog_job(scheduler, bot)
    await load_pending_reminders(bot)
    from features.pending_login_store import init_pending_secure_logins_table
    from features.browser_agent import resume_pending_secure_logins

    await init_pending_secure_logins_table()
    await resume_pending_secure_logins(bot)
    await restore_active_pomodoro_sessions(bot, get_tz())
    await restore_azkar_interval_jobs(scheduler, bot)
    register_prayer_alert_job(scheduler, bot)
    register_exam_coach_job(scheduler, bot)
    register_bills_reminder_job(scheduler, bot)
    register_freelance_radar_job(scheduler, bot)
    register_goal_agent_job(scheduler, bot)
    register_med_tracker_job(scheduler, bot)
    register_daily_negotiator_job(scheduler, bot)
    register_web_workflows_job(scheduler, bot)
    from features.proactive_web_monitor import register_proactive_monitors_job

    register_proactive_monitors_job(scheduler, bot)
    register_episodic_consolidation_job(scheduler, bot)
    register_auto_teacher_job(scheduler)
    await _register_commands(bot)
    asyncio.create_task(notify_users_of_new_apk_update(bot))
    asyncio.create_task(firebase_inbox_poll_loop(bot))
    asyncio.create_task(pc_firebase_inbox_poll_loop(bot))

    webhook_url = os.getenv("WEBHOOK_URL", "").strip().rstrip("/")
    try:
        if webhook_url:
            webhook_path = os.getenv("WEBHOOK_PATH", "/webhook")
            webhook_secret = os.getenv("WEBHOOK_SECRET", "change_me_in_production")
            port = int(os.getenv("PORT", "8080"))
            await bot.set_webhook(url=f"{webhook_url}{webhook_path}", secret_token=webhook_secret, drop_pending_updates=False)
            app = web.Application()
            app["bot"] = bot
            app.router.add_get("/health", _health_handler)
            app.router.add_get("/oauth/google/callback", _google_oauth_callback)
            SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=webhook_secret).register(app, path=webhook_path)
            setup_application(app, dp, bot=bot)
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, host="0.0.0.0", port=port).start()
            await asyncio.Event().wait()
        else:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot)
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
