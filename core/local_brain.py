"""Zero-API Local Brain orchestrator. Delegates static/Google/shortcut/alarm NLU to `core.local_brain_helpers`."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from core.db import record_local_brain_hit
from core.disambiguation import try_smart_disambiguation
from core.humanizer import pick_natural_greeting
from core.intent_guard import (
    has_conditional_or_negation_intent,
    is_conversational_followup_or_correction,
    is_conversational_question,
    requires_ai_reasoning,
)
from core.local_brain_helpers import (
    _CAPABILITIES_REPLY,
    _CONVERSATIONAL_FAST_REPLIES,
    _DEV_INFO_REPLY,
    _attach_calendar_sync,
    _has_compound_intents,
    _parse_currency,
    is_developer_info_request,
    try_compound_local_reminders,
    try_google_shortcuts,
    try_local_alarms_and_core_nlu,
    try_user_shortcuts_and_teaching,
)
from features.avatar_maker import try_local_avatar_command
from features.bills_splitter import try_local_bills_command
from features.doc_scanner import try_local_doc_scan
from features.egypt_directory import try_local_egypt_directory
from features.exam_coach import try_local_exam_command
from features.file_compressor import try_local_compress_command
from features.flashcards import try_local_flashcards_command
from features.format_converter import try_local_convert_last_photo
from features.freelance_radar import try_local_freelance_radar
from features.goal_agent import try_local_goal_agent_command
from features.fridge_chef import try_local_fridge_chef
from features.gold_currency import try_local_gold_currency
from features.habits import try_local_habit_command
from features.image_ocr import try_local_ocr_command
from features.images_to_pdf import try_local_pdf_command
from features.islamic_hub import try_local_islamic_command
from features.med_tracker import try_local_med_command
from features.password_tools import try_local_password_command
from features.pdf_merger import try_local_pdf_merge_cmd
from features.pomodoro import try_local_pomodoro_command
from features.price_hunter import try_local_price_hunt
from features.price_watchdog import try_local_watchdog_command
from features.qr_maker import try_local_qr_command
from features.reply_coach import try_local_reply_coach
from features.rich_pdf_maker import (
    build_full_lecture_pdf_file,
    convert_text_bytes_to_pdf_file,
    get_user_text_doc,
)
from core.message_coalescer import (
    get_recent_long_user_text,
    is_pdf_export_request,
    remember_long_user_text,
    strip_pdf_command_wrapper,
)
from features.smart_summarizer import extract_youtube_url, summarize_youtube
from features.study_planner import try_local_study_planner
from features.translator import try_local_translate_command
from features.vault import try_local_vault_command
from features.video_downloader import try_local_video_download
from features.video_montage import try_local_video_trim
from features.weather_service import try_local_weather_command
from features.web_workflows import try_local_web_workflow_command
from handlers.ui_views import kb_feedback_keyboard, main_menu_keyboard
from knowledge import normalize_text, observe_user_style, search_knowledge_base
from knowledge.feedback_trainer import try_local_feedback_command
from phone.android_tools import try_local_android_command
from phone.context_triggers import try_local_context_trigger_command
from phone.security_camera_tools import try_local_security_camera_command
from phone.smart_routines import try_local_routine

__all__ = [
    "_CAPABILITIES_REPLY",
    "_CONVERSATIONAL_FAST_REPLIES",
    "_DEV_INFO_REPLY",
    "_attach_calendar_sync",
    "_has_compound_intents",
    "_parse_currency",
    "try_local_brain",
]


async def try_local_brain(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    raw_text: str,
    tz: ZoneInfo,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Execute user request 100% locally ($0 API cost) via NLU, alarms, Google shortcuts, or FTS5 KB."""
    clean_raw = raw_text.strip()
    if not clean_raw:
        return None

    await observe_user_style(user_id, clean_raw)

    norm = normalize_text(clean_raw)
    now = datetime.now(tz)
    today_str = now.strftime("%Y-%m-%d")

    # 0. Self-Learning Reward & Penalty Trainer ($0 API)
    fb_reply = await try_local_feedback_command(user_id, norm, clean_raw)
    if fb_reply is not None:
        await record_local_brain_hit(today_str)
        return fb_reply, None

    # 0. Smart YouTube Summarizer (runs BEFORE video downloader & URL guard)
    if any(kw in norm for kw in ("لخص", "ملخص", "تلخيص", "summarize")):
        yt_url = extract_youtube_url(clean_raw)
        if yt_url:
            await record_local_brain_hit(today_str)
            if bot:
                try:
                    await bot.send_chat_action(chat_id=chat_id, action="typing")
                except Exception:
                    pass
            return await summarize_youtube(yt_url), None

    # 0a. URL-capable & single-intent local tools ($0 API) — NEVER hijack compound multi-step requests!
    _is_compound_msg = _has_compound_intents(norm)
    if not _is_compound_msg:
        from core.reminder_cancel import try_local_reminder_cancel_command

        rem_cancel_res = await try_local_reminder_cancel_command(user_id, chat_id, norm, clean_raw)
        if rem_cancel_res is not None:
            await record_local_brain_hit(today_str)
            return rem_cancel_res, None
        for fn_call in (
            try_local_video_download(bot, user_id, chat_id, clean_raw, today_str),
            try_local_qr_command(bot, chat_id, norm, clean_raw, today_str),
            try_local_vault_command(user_id, norm, clean_raw, today_str),
            try_local_web_workflow_command(user_id, chat_id, norm, clean_raw, today_str),
            try_local_watchdog_command(user_id, chat_id, norm, clean_raw, today_str),
            try_local_price_hunt(norm, clean_raw, today_str),
        ):
            res = await fn_call
            if res is not None:
                return res, None

    if any(k in norm for k in ("شيت اكسيل", "ملف اكسيل", "excel", "xlsx")) and any(w in norm for w in ("مصاريف", "كشف حساب", "تقرير")):
        await record_local_brain_hit(today_str)
        return "__EXPORT_EXPENSES_XLSX__", None

    if "pdf" in norm and any(w in norm for w in ("مصاريف", "كشف حساب")):
        await record_local_brain_hit(today_str)
        return "__EXPORT_EXPENSES_PDF__", None

    if "http://" in clean_raw or "https://" in clean_raw:
        return None

    # 1. Social, identity & developer fast-path
    dyn_greet = pick_natural_greeting(norm)
    if dyn_greet:
        await record_local_brain_hit(today_str)
        return dyn_greet, None
    if norm in _CONVERSATIONAL_FAST_REPLIES:
        await record_local_brain_hit(today_str)
        return _CONVERSATIONAL_FAST_REPLIES[norm], None

    if any(kw in norm for kw in ("تقدر تعمل ايه", "تقدر تعمل اي", "بتعمل ايه", "بتعمل اي", "امكانياتك", "ايه خدماتك", "خدماتك ايه", "what can you do")):
        await record_local_brain_hit(today_str)
        return _CAPABILITIES_REPLY, main_menu_keyboard()

    if is_developer_info_request(norm):
        await record_local_brain_hit(today_str)
        return _DEV_INFO_REPLY, None

    # 1b. Modular feature routers ($0 API)
    _is_question = is_conversational_question(clean_raw, norm)
    _is_followup_or_fix = is_conversational_followup_or_correction(clean_raw, norm)
    _needs_ai = requires_ai_reasoning(clean_raw, norm) or _is_followup_or_fix

    if not _is_question and not _needs_ai:
        habit_reply = await try_local_habit_command(user_id, norm, clean_raw, today_str)
        if habit_reply is not None:
            return habit_reply, None
        pomo_reply = await try_local_pomodoro_command(bot, user_id, chat_id, norm, tz, today_str)
        if pomo_reply is not None:
            return pomo_reply, None

    for fn_call in (
        try_local_pdf_command(user_id, norm, today_str),
        try_local_pdf_merge_cmd(norm, today_str),
    ):
        res = await fn_call
        if res is not None:
            return res, None

    if is_pdf_export_request(clean_raw):
        from features.pdf_editor import save_active_pdf_doc

        body_in_msg = strip_pdf_command_wrapper(clean_raw)
        if bot is not None and len(body_in_msg) >= 250:
            await record_local_brain_hit(today_str)
            remember_long_user_text(user_id, body_in_msg)
            pdf_doc, doc_title = await build_full_lecture_pdf_file(
                body_in_msg,
                filename="A3MELY_Lecture.pdf",
                allow_ai_structuring=True,
            )
            save_active_pdf_doc(user_id, body_in_msg, title=doc_title, filename="A3MELY_Lecture.pdf")
            await bot.send_document(
                chat_id=chat_id,
                document=pdf_doc,
                caption=f"📄 {doc_title}\nتم تحويل المحتوى بالكامل لـ PDF منظم بنجاح ✅✨",
            )
            return "__QR_SENT__", None

        recent_long = get_recent_long_user_text(user_id)
        if bot is not None and recent_long:
            await record_local_brain_hit(today_str)
            pdf_doc, doc_title = await build_full_lecture_pdf_file(
                recent_long,
                filename="A3MELY_Lecture.pdf",
                allow_ai_structuring=True,
            )
            save_active_pdf_doc(user_id, recent_long, title=doc_title, filename="A3MELY_Lecture.pdf")
            await bot.send_document(
                chat_id=chat_id,
                document=pdf_doc,
                caption=f"📄 {doc_title}\nتم تجميع وتحويل المحتوى بالكامل لـ PDF منظم بنجاح ✅✨",
            )
            return "__QR_SENT__", None

        last_doc = get_user_text_doc(user_id)
        if bot is not None and last_doc:
            import io
            await record_local_brain_hit(today_str)
            file_id, fname = last_doc
            buf = io.BytesIO()
            await bot.download(file_id, destination=buf)
            raw_bytes = buf.getvalue()
            pdf_doc = await convert_text_bytes_to_pdf_file(raw_bytes, fname)
            save_active_pdf_doc(user_id, raw_bytes.decode("utf-8", errors="ignore"), filename=fname)
            await bot.send_document(chat_id=chat_id, document=pdf_doc, caption="📄 تم تحويل الملف بالكامل لـ PDF منظم بنجاح ✅✨")
            return "__QR_SENT__", None

    if any(k in norm for k in ("اعمل pdf من الكلام", "حول الكلام ل pdf", "حول النص ل pdf", "جهز pdf", "جمع الكلام pdf", "عايز اعمل pdf")):
        await record_local_brain_hit(today_str)
        return "__START_TEXT_PDF__", None

    if not _needs_ai and not _is_compound_msg:
        pw_reply = await try_local_password_command(norm, clean_raw, today_str)
        if pw_reply is not None:
            return pw_reply

        for fn_call in (
            try_local_translate_command(norm, clean_raw, today_str),
            try_local_avatar_command(bot, chat_id, norm, clean_raw, today_str),
            try_local_video_trim(bot, user_id, chat_id, norm, today_str),
            try_local_convert_last_photo(bot, user_id, chat_id, norm, today_str),
            try_local_doc_scan(bot, user_id, chat_id, norm, today_str),
            try_local_compress_command(bot, user_id, chat_id, norm, today_str),
            try_local_med_command(user_id, chat_id, norm, clean_raw, tz, today_str),
            try_local_gold_currency(norm, clean_raw, today_str),
            try_local_fridge_chef(norm, clean_raw, today_str),
            try_local_reply_coach(norm, clean_raw, today_str),
            try_local_flashcards_command(bot, user_id, chat_id, norm, clean_raw),
            try_local_ocr_command(bot, user_id, chat_id, norm),
            try_local_study_planner(norm, clean_raw),
            try_local_islamic_command(bot, user_id, chat_id, norm, tz, today_str),
            try_local_weather_command(user_id, norm, today_str),
            try_local_egypt_directory(norm, today_str),
            try_local_exam_command(user_id, norm, tz, today_str),
            try_local_freelance_radar(bot, user_id, chat_id, norm, clean_raw, today_str),
            try_local_goal_agent_command(user_id, chat_id, norm, clean_raw, today_str),
        ):
            res = await fn_call
            if res is not None:
                return res, None

        bills_reply = await try_local_bills_command(user_id, chat_id, clean_raw)
        if bills_reply is not None:
            await record_local_brain_hit(today_str)
            return bills_reply, None

    if not _is_question:
        ctx_trig_reply = await try_local_context_trigger_command(user_id, norm, clean_raw, today_str)
        if ctx_trig_reply is not None:
            return ctx_trig_reply, None

    if not _is_question and not _needs_ai:
        for fn_call in (
            try_local_security_camera_command(user_id, norm, today_str),
            try_local_routine(user_id, norm, clean_raw, today_str),
        ):
            res = await fn_call
            if res is not None:
                return res, None

        if norm in ("اربط موبايلي", "ربط الموبايل", "تحكم في الموبايل", "تطبيق الموبايل"):
            await record_local_brain_hit(today_str)
            return "__VIEW_PHONE__", None

        if bot is not None:
            _login_cues = (
                "سجل دخول", "تسجيل دخول", "تسجيل الدخول", "سجلني دخول", "سجلني في", "سجلني ف",
                "ادخل علي حسابي", "ادخل على حسابي", "ادخل حسابي", "login to", "sign in to", "log in to",
            )
            _compound_login = ("وبعدها", "وبعدين", "ثم", "وانشئ", "واعمل", "وقدم", "ودور", "وابحث", "وهل", "ازاي", "كيف")
            if any(k in norm for k in _login_cues) and not any(c in norm for c in _compound_login):
                from features.browser_agent import (
                    build_secure_login_portal_message,
                    start_background_secure_login_consumer,
                )
                from phone.tools.apps_and_sites import resolve_website_login_url

                target_site_raw = re.sub(
                    r"^(?:عايزك\s+)?(?:تدخل\s+|ادخل\s+|افتح\s+|افتحلي\s+|اعمل\s+|اعملنا\s+)?(?:تسجيل\s+(?:ال)?دخول|سجل\s+دخول|سجلني\s+دخول|سجلني|ادخل\s+(?:علي|على|ع)?\s*حسابي|login|log\s+in|sign\s+in)\s*(?:في|ف|علي|على|ع|ب|ل|لـ|to|into|on)?\s*",
                    "",
                    clean_raw.strip(),
                    flags=re.IGNORECASE,
                ).strip()
                resolved_login = resolve_website_login_url(target_site_raw or clean_raw)
                if resolved_login:
                    site_label, login_url = resolved_login
                    # If user already has saved cookies or encrypted credentials for this site, let the AI agent auto-login!
                    try:
                        from features.login_diagnostics import _root_host, get_web_session_cookies
                        from features.web_cookie_store import load_encrypted_credentials

                        if get_web_session_cookies(user_id, login_url) or load_encrypted_credentials(
                            user_id, _root_host(login_url)
                        ):
                            return None
                    except Exception:
                        pass
                    await record_local_brain_hit(today_str)
                    sid, _, portal_text, portal_kb = build_secure_login_portal_message(user_id, site_label, ttl_sec=300)
                    start_background_secure_login_consumer(bot, user_id, chat_id, sid, site_label, login_url)
                    return portal_text, portal_kb

        android_reply = await try_local_android_command(user_id, norm, clean_raw, today_str)
        if android_reply is not None:
            return android_reply, None

        disamb_res = await try_smart_disambiguation(user_id, norm, clean_raw)
        if disamb_res is not None:
            await record_local_brain_hit(today_str)
            return disamb_res

    # 2. Google shortcuts & 3. User shortcuts
    if not _needs_ai:
        g_res = await try_google_shortcuts(user_id, norm, clean_raw, now, today_str)
        if g_res is not None:
            return g_res

    sc_res = await try_user_shortcuts_and_teaching(user_id, norm, today_str)
    if sc_res is not None:
        return sc_res

    # Zero-Failure Compound & Conversational Timed Reminders ($0 API, immune to 503 spikes)
    # Guarded against conditional/negation/batch-rule prompts (e.g. "لو ملقتش مشاريع... بلاش تبعتلي")
    if not has_conditional_or_negation_intent(norm) and not _is_followup_or_fix:
        compound_rem_res = await try_compound_local_reminders(
            bot, user_id, chat_id, norm, clean_raw, now, tz, today_str, _is_question
        )
        if compound_rem_res is not None:
            return compound_rem_res

    if _has_compound_intents(norm):
        return None

    # 4-7. Views, simple direct alarms, expenses/tasks NLU, and auto-learned patterns
    # Skip when _needs_ai is True so conditional/cross-entity/nuanced prompts go straight to the full AI Agent!
    if not _needs_ai:
        nlu_res = await try_local_alarms_and_core_nlu(
            bot, user_id, chat_id, norm, clean_raw, now, tz, today_str, _is_question
        )
        if nlu_res is not None:
            return nlu_res

        # 8. FTS5 Self-Learning Knowledge Base Lookup (skip for contextual action follow-ups!)
        from phone.intent_filters import is_contextual_action_followup

        if not is_contextual_action_followup(norm):
            kb_hit = await search_knowledge_base(clean_raw)
            if kb_hit:
                cache_id, answer = kb_hit
                await record_local_brain_hit(today_str)
                return answer, kb_feedback_keyboard(cache_id)

    return None
