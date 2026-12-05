import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from alarm_parser import (
    parse_daily_reminder,
    parse_relative_minutes,
    parse_scheduled_alarm,
)
from android_bridge import get_paired_device, send_command_to_phone
from android_tools import try_local_android_command
from calendar_ics import (
    build_alarm_created_keyboard,
    build_gmail_keyboard,
    build_ics_file,
    build_meet_keyboard,
)
from db import (
    add_expense,
    add_reminder,
    add_task,
    get_user_shortcut,
    record_local_brain_hit,
    save_user_shortcut,
)
from google_workspace import build_google_oauth_url, create_google_calendar_or_meet_event
from knowledge import (
    match_learned_pattern,
    normalize_text,
    observe_user_style,
    search_knowledge_base,
)
from scheduler import schedule_daily_reminder, schedule_reminder
from pc_bridge import try_local_pc_command
from price_hunter import try_local_price_hunt
from price_watchdog import try_local_watchdog_command
from smart_routines import try_local_routine
from ui_views import kb_feedback_keyboard

_DEV_INFO_REPLY = (
    "المطور بتاعي هو VORA 🚀\n"
    "تقدر تتواصل معاه مباشرة من هنا: 01098290657 📞"
)

_CONVERSATIONAL_FAST_REPLIES: dict[str, str] = {
    "السلام عليكم": "وعليكم السلام ورحمة الله وبركاته! أهلاً بيك، أقدر أساعدك في إيه النهاردة؟ 🙌",
    "سلام عليكم": "وعليكم السلام! منورني، قولي ننجز إيه النهاردة؟ 🚀",
    "صباح الخير": "صباح الفل والنشاط! ☀️ جاهز نرتب يومك أو نضيف مهام جديدة؟",
    "مساء الخير": "مساء النور! ✨ قولي لو حابب نراجع اللي وراك أو نسجل أي حاجة.",
    "اهلا": "أهلاً بيك! 👋 معاك اعملي | A3MELY، أساعدك بإيه؟",
    "ازيك": "الحمد لله تمام وجاهز للشغل! 💪 إنت عامل إيه؟",
    "هاي": "أهلاً! 👋 قولي محتاج تنجز إيه؟",
    "hello": "Hello! 👋 Ready to organize your tasks, reminders, or expenses!",
    "hi": "Hi there! 👋 How can I help you today?",
    "عامل ايه": "الحمد لله تمام وجاهز للشغل! 💪 إنت عامل إيه؟ قولي وراك إيه نظبطه سوا.",
    "عامل اي": "الحمد لله زي الفل! 💪 إنت أخبارك إيه؟ جاهز لأي مهمة أو تذكير.",
    "اخبارك ايه": "كله تمام الحمد لله! 🚀 قولي محتاج نعمل إيه النهاردة؟",
    "انت مين": "أنا اعملي (A3MELY) 🤖 — مساعدك الشخصي الذكي على تليجرام! بنظم مهامك ومصاريفك وتذكيراتك، وبتعلم منك كل يوم.",
    "اسمك ايه": "اسمي اعملي (A3MELY) 🤖 — مساعدك الشخصي الذكي!",
    "اسمك اي": "اسمي اعملي (A3MELY) 🤖 — مساعدك الشخصي الذكي!",
    "مين المطور بتاعك": _DEV_INFO_REPLY,
    "مين مطورك": _DEV_INFO_REPLY,
    "مين اللي عملك": _DEV_INFO_REPLY,
    "مين برمجك": _DEV_INFO_REPLY,
    "رقم المطور": _DEV_INFO_REPLY,
    "التواصل مع المطور": _DEV_INFO_REPLY,
    "اتواصل مع المطور ازاي": _DEV_INFO_REPLY,
    "who is your developer": _DEV_INFO_REPLY,
    "who made you": _DEV_INFO_REPLY,
    "شكرا": "العفو يا بطل! تحت أمرك في أي وقت 🙌",
    "الف شكر": "العفو على إيه! موجود دايماً لو احتجت حاجة ✨",
    "تسلم": "حبيبي الله يسلمك! 🚀",
    "تسلم ايدك": "تسلملي! لو محتاج نرتب أي حاجة تانية قولي ✨",
    "تمام": "زي الفل! 👍 لو احتجت أي حاجة تانية ابعتلي.",
    "تمام شكرا": "العفو! يومك جميل ✨",
    "حبيبي": "حبيبي تسلم! 🙌 معاك في أي وقت.",
    "عاش": "حبيبي تسلم! مكملين 💪🚀",
    "ok": "Got it! 👍",
    "thanks": "You're welcome! Anytime 🙌",
    "thank you": "Happy to help! 🚀",
}


def _has_compound_intents(norm: str) -> bool:
    action_roots = ("فكرن", "ذكرن", "صرفت", "دفعت", "اشتريت", "ضيف مهمه", "سجل مهمه", "اضف مهمه")
    return sum(1 for root in action_roots if root in norm) >= 2


def _parse_currency(norm_fragment: str) -> str:
    if any(w in norm_fragment for w in ("دولار", "usd", "$")):
        return "USD"
    if any(w in norm_fragment for w in ("ريال", "sar")):
        return "SAR"
    if any(w in norm_fragment for w in ("يورو", "eur")):
        return "EUR"
    return "EGP"


async def _attach_calendar_sync(
    bot: Bot | None, user_id: int, chat_id: int, rem_id: int, rem_text: str, run_at: datetime
) -> str:
    """Push directly to Android Native Clock if phone is paired, sync Google Calendar, or send .ics fallback."""
    notes: list[str] = []
    paired = await get_paired_device(user_id)
    if paired:
        ok_ph, ph_msg = await send_command_to_phone(
            user_id,
            "set_alarm",
            {"hour": run_at.hour, "minute": run_at.minute, "message": rem_text},
            timeout_sec=8.0,
        )
        if ok_ph:
            notes.append(f"📱 {ph_msg}")

    g_ev = await create_google_calendar_or_meet_event(user_id, rem_text, run_at, with_meet=False)
    if g_ev and g_ev.get("htmlLink"):
        notes.append("✅ اتسجل تلقائياً في تقويم جوجل بتاعك!")

    if bot is not None and not paired:
        try:
            ics_doc = build_ics_file(rem_id, rem_text, run_at)
            await bot.send_document(
                chat_id=chat_id,
                document=ics_doc,
                caption="📅 اضغط ضغطة واحدة على الملف ده عشان يرن برنة المنبه الرسمية بتاعة موبايلك!",
            )
        except Exception:
            pass
    return ("\n" + "\n".join(notes)) if notes else ""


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

    # 0. Web/Price Watchdog & PC Workspace Bridge ($0 API — runs even when URLs are present!)
    watch_reply = await try_local_watchdog_command(user_id, chat_id, norm, clean_raw, today_str)
    if watch_reply is not None:
        return watch_reply, None

    pc_reply = await try_local_pc_command(user_id, norm, clean_raw, today_str)
    if pc_reply is not None:
        return pc_reply, None

    # 0b. Smart Egypt Price Hunter & Instant Expense Excel/PDF Export ($0 API!)
    hunt_reply = await try_local_price_hunt(norm, clean_raw, today_str)
    if hunt_reply is not None:
        return hunt_reply, None

    if any(k in norm for k in ("شيت اكسيل", "ملف اكسيل", "excel", "xlsx")) and any(w in norm for w in ("مصاريف", "كشف حساب", "تقرير")):
        await record_local_brain_hit(today_str)
        return "__EXPORT_EXPENSES_XLSX__", None

    if "pdf" in norm and any(w in norm for w in ("مصاريف", "كشف حساب")):
        await record_local_brain_hit(today_str)
        return "__EXPORT_EXPENSES_PDF__", None

    if "http://" in clean_raw or "https://" in clean_raw:
        return None

    # 1. Social, identity & developer fast-path
    if norm in _CONVERSATIONAL_FAST_REPLIES:
        await record_local_brain_hit(today_str)
        return _CONVERSATIONAL_FAST_REPLIES[norm], None

    if any(kw in norm for kw in ("المطور بتاعك", "مطور البوت", "صاحب البوت", "اتواصل مع المطور", "رقم المطور")):
        await record_local_brain_hit(today_str)
        return _DEV_INFO_REPLY, None

    # 1b. Smart Multi-Step Phone Routines + Direct Android Control ($0 API)
    routine_reply = await try_local_routine(user_id, norm, clean_raw, today_str)
    if routine_reply is not None:
        return routine_reply, None

    if norm in ("اربط موبايلي", "ربط الموبايل", "تحكم في الموبايل", "تطبيق الموبايل"):
        await record_local_brain_hit(today_str)
        return "__VIEW_PHONE__", None

    android_reply = await try_local_android_command(user_id, norm, clean_raw, today_str)
    if android_reply is not None:
        return android_reply, None

    # 2. Local Zero-API Google Meet, Gmail & OAuth Link Requests
    if any(kw in norm for kw in ("اربطك ب جيميل", "اربطك بجيميل", "ربط جيميل", "ربط جوجل", "اربط جوجل", "طلب الربط", "لينك الربط")):
        await record_local_brain_hit(today_str)
        oauth_url = build_google_oauth_url(user_id)
        if oauth_url:
            from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
            return (
                "🔗 اضغط على الزرار تحت لربط حساب Google (Gmail + Calendar + Meet) بأمان:",
                InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 ربط حساب Google الآن", url=oauth_url)]]),
            )
        return (
            "⚙️ الربط التلقائي الكامل بحساب جوجل (OAuth2) لسه مش متفعل على السيرفر الحالي (محتاج `GOOGLE_CLIENT_ID` و`WEBHOOK_URL` في `.env`).\n\n"
            "✅ لكن تقدر تستخدم **الوضع الفوري مجاناً** دلوقتي بضغطة واحدة (فتح Gmail / Google Meet / Calendar + ملفات `.ics` للمنبهات):",
            build_gmail_keyboard(),
        )

    if any(kw in norm for kw in ("جوجل ميت", "لينك ميت", "اجتماع ميت", "غرفه ميت", "google meet")):
        await record_local_brain_hit(today_str)
        g_meet = await create_google_calendar_or_meet_event(
            user_id, "اجتماع Google Meet", now + timedelta(minutes=5), duration_minutes=45, with_meet=True
        )
        if g_meet and g_meet.get("hangoutLink"):
            return f"📹 جهزتلك غرفة Google Meet رسمية فوراً:\n{g_meet['hangoutLink']}", None
        return (
            "📹 جاهز! اضغط تحت لفتح غرفة Google Meet جديدة فوراً أو جدولتها في تقويم جوجل:",
            build_meet_keyboard("اجتماع Google Meet", now + timedelta(minutes=15)),
        )

    m_gmail_verb = re.match(r"^(?:ابعت|ارسل|اكتب)\s+(?:ايميل|بريد|جيميل)\b", norm)
    if m_gmail_verb or norm in ("جيميل", "افتح جيميل", "عايز ابعت ايميل", "gmail"):
        await record_local_brain_hit(today_str)
        m_email_raw = re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", clean_raw)
        to_addr = m_email_raw.group(0) if m_email_raw else ""
        m_subj = re.search(r"بعنوان\s+(.+)$", clean_raw)
        subj = m_subj.group(1).strip() if m_subj else ""
        return "📧 جهزتلك مسودة الإيميل على Gmail بضغطة واحدة:", build_gmail_keyboard(to=to_addr, subject=subj)

    # 3. Personal learned shortcut execution & teaching
    shortcut = await get_user_shortcut(user_id, norm)
    if shortcut:
        payload = json.loads(shortcut["action_payload"])
        if shortcut["action_type"] == "expense":
            exp_id = await add_expense(
                user_id, payload["amount"], payload["category"], payload.get("note", ""), payload["currency"], today_str
            )
            await record_local_brain_hit(today_str)
            return f"⚡ نفذت اختصارك الذكي (#{exp_id}): سجلت {payload['amount']:g} {payload['currency']} ({payload['category']}) ✅", None
        if shortcut["action_type"] == "task":
            task_id = await add_task(user_id, payload["title"], "")
            await record_local_brain_hit(today_str)
            return f"⚡ نفذت اختصارك الذكي: ضفت مهمة [{task_id}] {payload['title']} ✅", None

    m_teach_exp = re.match(
        r"^لما اقول(?:ك)?\s+(.+?)\s+سجل(?:\s+مصروف)?\s+(\d+(?:\.\d+)?)\s*(?:جنيه|ج|دولار|ريال)?\s+(.+)$",
        norm,
    )
    if m_teach_exp:
        trigger, amount, category = m_teach_exp.group(1).strip(), float(m_teach_exp.group(2)), m_teach_exp.group(3).strip()
        curr = _parse_currency(norm)
        await save_user_shortcut(user_id, trigger, "expense", json.dumps({"amount": amount, "currency": curr, "category": category}))
        await record_local_brain_hit(today_str)
        return f"🧠 اتعلمتها خلاص! أول ما تقولي «{trigger}» هسجل تلقائياً {amount:g} {curr} في ({category}) فوراً!", None

    m_teach_task = re.match(r"^لما اقول(?:ك)?\s+(.+?)\s+(?:ضيف|سجل|اعمل)\s+(?:مهمه|تاسك)\s+(.+)$", norm)
    if m_teach_task:
        trigger, title = m_teach_task.group(1).strip(), m_teach_task.group(2).strip()
        await save_user_shortcut(user_id, trigger, "task", json.dumps({"title": title}))
        await record_local_brain_hit(today_str)
        return f"🧠 اتعلمتها! أول ما تقولي «{trigger}» هضيف مهمة «{title}» فوراً!", None

    if _has_compound_intents(norm):
        return None

    # 4. Direct View Queries
    if norm in ("مهامي", "وريني مهامي", "ايه المهام اللي عليا", "التاسكات", "عندي مهام ايه"):
        await record_local_brain_hit(today_str)
        return "__VIEW_TASKS__", None
    if norm in ("تذكيراتي", "وريني تذكيراتي", "التذكيرات", "المنبهات", "منبهاتي", "عندي تذكيرات ايه"):
        await record_local_brain_hit(today_str)
        return "__VIEW_REMINDERS__", None
    if norm in ("مصاريفي", "وريني مصاريفي", "صرفت كام", "تقرير المصاريف", "مصاريف الشهر"):
        await record_local_brain_hit(today_str)
        return "__VIEW_EXPENSES__", None
    if norm in ("ايه اللي ورايا", "ايه اللي ورايا النهارده", "ملخص يومي", "ملخص اليوم", "ورايا ايه النهارده"):
        await record_local_brain_hit(today_str)
        return "__VIEW_BRIEFING__", None

    # 5. Direct Phone-Only Alarms (NO chat alarm, NO .ics — straight to phone Clock!)
    rel_rem = parse_relative_minutes(norm)
    if rel_rem and 1 <= rel_rem[0] <= 525_600 and rel_rem[1]:
        await record_local_brain_hit(today_str)
        if not await get_paired_device(user_id):
            return "__NEED_PHONE_APP__", None
        run_at = now + timedelta(minutes=rel_rem[0])
        _, ph_msg = await send_command_to_phone(
            user_id,
            "set_alarm",
            {"hour": run_at.hour, "minute": run_at.minute, "message": rel_rem[1]},
        )
        return ph_msg, None

    daily_rem = parse_daily_reminder(norm)
    if daily_rem:
        await record_local_brain_hit(today_str)
        if not await get_paired_device(user_id):
            return "__NEED_PHONE_APP__", None
        hour, minute, rem_text = daily_rem
        _, ph_msg = await send_command_to_phone(
            user_id,
            "set_alarm",
            {"hour": hour, "minute": minute, "message": rem_text, "daily": True},
        )
        return ph_msg, None

    sched_alarm = parse_scheduled_alarm(norm, now)
    if sched_alarm:
        run_at, rem_text = sched_alarm
        if run_at > now:
            await record_local_brain_hit(today_str)
            if not await get_paired_device(user_id):
                return "__NEED_PHONE_APP__", None
            _, ph_msg = await send_command_to_phone(
                user_id,
                "set_alarm",
                {"hour": run_at.hour, "minute": run_at.minute, "message": rem_text},
            )
            return ph_msg, None

    # 6. Core Expense & Task NLU
    m_exp1 = re.match(
        r"^(?:صرفت|دفعت|سجل مصروف)\s+(\d+(?:\.\d+)?)\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur)?\s*(?:علي|في|عشان|ل)?\s+(.+)$",
        norm,
    )
    m_exp2 = re.match(r"^اشتريت\s+(.+?)\s+ب\s*(\d+(?:\.\d+)?)\s*(?:جنيه|ج|egp|دولار|usd|ريال|sar|يورو|eur)?$", norm)
    if m_exp1 or m_exp2:
        amount = float(m_exp1.group(1)) if m_exp1 else float(m_exp2.group(2))
        category = m_exp1.group(2).strip() if m_exp1 else m_exp2.group(1).strip()
        if amount > 0 and len(category) <= 40:
            curr = _parse_currency(norm)
            exp_id = await add_expense(user_id, amount, category, "", curr, today_str)
            await record_local_brain_hit(today_str)
            return f"💸 سجلت مصروف (#{exp_id}): {amount:g} {curr} — {category} ✅", None

    m_task = re.match(r"^(?:ضيف|اضف|سجل|اعمل)\s+(?:مهمه|تاسك)\s+(.+)$", norm)
    if m_task:
        parts = clean_raw.split(maxsplit=2)
        title = parts[2] if len(parts) >= 3 else m_task.group(1)
        task_id = await add_task(user_id, title, "")
        await record_local_brain_hit(today_str)
        return f"📋 ضفت لقائمة مهامك (#{task_id}): {title} ✅", None

    # 7. Auto-Learned Slang & Intent Patterns
    learned_intent = await match_learned_pattern(norm)
    if learned_intent:
        itype = learned_intent["intent_type"]
        await record_local_brain_hit(today_str)
        if itype == "view_tasks":
            return "__VIEW_TASKS__", None
        if itype == "view_expenses":
            return "__VIEW_EXPENSES__", None
        if itype == "view_reminders":
            return "__VIEW_REMINDERS__", None
        if itype == "task":
            tid = await add_task(user_id, learned_intent["title"], "")
            return f"📋 ضفت لقائمة مهامك (#{tid}): {learned_intent['title']} ✅", None
        if itype == "expense":
            curr = _parse_currency(norm)
            eid = await add_expense(user_id, learned_intent["amount"], learned_intent["category"], "", curr, today_str)
            return f"💸 سجلت مصروف (#{eid}): {learned_intent['amount']:g} {curr} — {learned_intent['category']} ✅", None

    # 8. Massive FTS5 Self-Learning Knowledge Base Lookup
    kb_hit = await search_knowledge_base(clean_raw)
    if kb_hit:
        cache_id, answer = kb_hit
        await record_local_brain_hit(today_str)
        return answer, kb_feedback_keyboard(cache_id)

    return None
