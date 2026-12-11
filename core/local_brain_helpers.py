"""Modular helper constants, Google/shortcut handlers, and core local NLU for `core.local_brain`."""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.alarm_parser import (
    format_remaining_duration_ar,
    parse_compound_reminders,
    parse_daily_reminder,
    parse_relative_minutes,
    parse_scheduled_alarm,
)
from core.calendar_ics import (
    build_gmail_keyboard,
    build_ics_file,
    build_meet_keyboard,
)
from core.db import (
    add_expense,
    add_reminder,
    add_task,
    get_user_shortcut,
    record_local_brain_hit,
    save_user_shortcut,
)
from core.google_workspace import build_google_oauth_url, create_google_calendar_or_meet_event
from core.scheduler import schedule_daily_reminder, schedule_reminder
from knowledge import match_learned_pattern
from phone.android_bridge import get_paired_device, send_command_to_phone
from phone.smart_fallback import set_alarm_with_smart_fallback

_EXPLICIT_PHONE_ALARM_CUES = (
    "منبه", "المنبه", "صحيني", "صحينى", "اصحى", "اصحي",
    "رن عليا", "برنه", "برنة", "alarm", "wake me", "wake up",
)


def _wants_phone_clock_alarm(norm: str) -> bool:
    return any(cue in norm for cue in _EXPLICIT_PHONE_ALARM_CUES)

_CAPABILITIES_REPLY = (
    "أقدر أساعدك في كل ده بضغطة أو رسالة سريعة 👇\n\n"
    "📱 الموبايل: منبهات، كشاف، قفل شاشة، كاميرا، وحماية ضد السرقة\n"
    "🎬 الفيديو: تحميل تيكتوك وريلز بدون علامة مائية + مونتاج وقص سكتات فوري\n"
    "📄 الشغل والدراسة: صانع CV بصيغة ATS، دمج صور PDF، بومودورو، وعادات (Streak)\n"
    "🕌 المركز الإسلامي: مواقيت الصلاة، أذكار الشات، سبحة، وأحاديث\n"
    "⚡ أدوات يومية: الطقس، QR فوري، خزنة ملاحظات، ودليل أرقام مصر\n\n"
    "اختار من تحت أو ابعتلي اللي عايزه فوراً 🚀"
)

_DEV_INFO_REPLY = (
    "المطور بتاعي هي شركة VORA 🚀\n"
    "🌐 البورتفوليو: https://vora-portfolio.vercel.app\n"
    "💬 للتواصل واتساب مباشرة: https://wa.me/201098290657"
)

_DEV_INFO_TRIGGERS = (
    "المطور بتاعك", "مطور البوت", "صاحب البوت", "اتواصل مع المطور",
    "رقم المطور", "بورتفوليو فورا", "بروتفوليو فورا", "بورتفوليو المطور",
    "بروتفوليو المطور", "بورتفوليو صاحب البوت", "لينك فورا", "موقع فورا",
)


def is_developer_info_request(norm: str) -> bool:
    """Return True only when user explicitly asks about VORA / the bot developer (never bare 'Portfolio')."""
    return not norm.startswith("انا ") and any(kw in norm for kw in _DEV_INFO_TRIGGERS)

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
    if sum(1 for root in action_roots if root in norm) >= 2:
        return True
    # Cross-domain multi-step requests (e.g. "شوفلي سعر الدولار واحفظهولي في نوتة على الموبايل")
    domain_groups = (
        ("سعر الدولار", "سعر الذهب", "سعر الدهب", "اسعار العملات", "سعر الصرف", "طقس", "الطقس", "درجه الحراره", "ابحث", "شوفلي", "اخبار"),
        ("نوته", "نوتة", "ملاحظه", "ملاحظات", "colornote", "خزنه", "احفظهولي", "احفظها", "احفظه في", "اكتبها في"),
        ("منبه", "صحيني", "فكرن", "ذكرن", "نبهن"),
        ("ابعت", "ارسل", "ايميل", "واتساب", "رساله"),
        ("حول pdf", "ملف pdf", "شيت اكسيل"),
    )
    has_connector = any(c in norm for c in (" و", " وبعدها ", " ثم ", " وبعدين ", " مع ", " and ", " then "))
    if has_connector:
        group_hits = sum(1 for grp in domain_groups if any(k in norm for k in grp))
        if group_hits >= 2:
            return True
    return False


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


async def try_google_shortcuts(
    user_id: int, norm: str, clean_raw: str, now: datetime, today_str: str
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Zero-API Google OAuth, Meet, and Gmail draft shortcuts."""
    if any(kw in norm for kw in ("اربطك ب جيميل", "اربطك بجيميل", "ربط جيميل", "ربط جوجل", "اربط جوجل", "طلب الربط", "لينك الربط")):
        await record_local_brain_hit(today_str)
        oauth_url = build_google_oauth_url(user_id)
        if oauth_url:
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
    return None


async def try_user_shortcuts_and_teaching(
    user_id: int, norm: str, today_str: str
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Execute saved personal shortcuts or learn a new shortcut rule."""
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
    return None


async def try_compound_local_reminders(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    norm: str,
    clean_raw: str,
    now: datetime,
    tz: ZoneInfo,
    today_str: str,
    is_question: bool,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Zero-API scheduler for natural conversational & compound multi-reminder prompts."""
    if is_question:
        return None
    items = parse_compound_reminders(norm, now)
    if not items:
        return None

    await record_local_brain_hit(today_str)
    summary_lines: list[str] = []
    ref_clock_now = now.replace(second=0, microsecond=0)

    for idx, item in enumerate(items, 1):
        label = item["label"]
        wants_alarm = bool(item.get("wants_alarm"))
        kind = item["kind"]

        if kind == "daily":
            hour = int(item["hour"])
            minute = int(item["minute"])
            run_at = item["run_at"]
            if wants_alarm:
                _, ph_msg = await set_alarm_with_smart_fallback(
                    bot=bot, user_id=user_id, chat_id=chat_id, tz=tz,
                    hour=hour, minute=minute, message=label, daily=True,
                )
                summary_lines.append(f"{idx}. {ph_msg}")
                continue
            cron_expr = f"{hour:02d}:{minute:02d}"
            rem_id = await add_reminder(user_id, chat_id, label, run_at.isoformat(), cron_expr=cron_expr)
            if bot is not None:
                schedule_daily_reminder(bot, rem_id, chat_id, label, hour, minute, user_id=user_id)
            summary_lines.append(f"{idx}. «{label}» — يومياً الساعة {run_at.strftime('%I:%M %p')} في الشات")
            continue

        run_at = item["run_at"]
        if wants_alarm:
            _, ph_msg = await set_alarm_with_smart_fallback(
                bot=bot, user_id=user_id, chat_id=chat_id, tz=tz,
                hour=run_at.hour, minute=run_at.minute, message=label, daily=False, run_at=run_at,
            )
            summary_lines.append(f"{idx}. {ph_msg}")
            continue

        rem_id = await add_reminder(user_id, chat_id, label, run_at.isoformat())
        if bot is not None:
            schedule_reminder(bot, rem_id, chat_id, label, run_at, user_id=user_id)

        if kind == "relative":
            rem_ar = format_remaining_duration_ar(int(item["minutes"]) * 60)
        else:
            rem_ar = format_remaining_duration_ar((run_at - ref_clock_now).total_seconds())
        date_tag = f" ({run_at.strftime('%Y-%m-%d')})" if run_at.date() != now.date() else ""
        summary_lines.append(
            f"{idx}. «{label}» — الساعة {run_at.strftime('%I:%M %p')}{date_tag} (بعد {rem_ar})"
        )

    if len(items) == 1:
        item0 = items[0]
        if item0.get("wants_alarm"):
            return summary_lines[0].split(". ", 1)[-1], None
        if item0["kind"] == "daily":
            return f"💬 تمام! هبعتلك تذكير يومي هنا في الشات الساعة {item0['run_at'].strftime('%I:%M %p')}: «{item0['label']}» ✅", None
        rem_ar0 = (
            format_remaining_duration_ar(int(item0["minutes"]) * 60)
            if item0["kind"] == "relative"
            else format_remaining_duration_ar((item0["run_at"] - ref_clock_now).total_seconds())
        )
        return (
            f"💬 تمام! هبعتلك رسالة هنا في الشات الساعة {item0['run_at'].strftime('%I:%M %p')} "
            f"(بعد {rem_ar0}) أفكرك بـ: «{item0['label']}» ✅"
        ), None

    header = "💬 تمام! سجلتلك التذكيرات في الشات وهبعتلك في مواعيدها:"
    if all(i.get("wants_alarm") for i in items):
        header = "⏰ تمام! ظبطتلك المنبهات دي:"
    return header + "\n" + "\n".join(summary_lines) + "\n✅", None


async def try_local_alarms_and_core_nlu(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    norm: str,
    clean_raw: str,
    now: datetime,
    tz: ZoneInfo,
    today_str: str,
    is_question: bool,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Handle direct view queries, local alarms with fallback, expense/task NLU, and learned patterns."""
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

    if not is_question:
        wants_alarm = _wants_phone_clock_alarm(norm)
        rel_rem = parse_relative_minutes(norm)
        if rel_rem and 1 <= rel_rem[0] <= 525_600 and rel_rem[1]:
            await record_local_brain_hit(today_str)
            run_at = now + timedelta(minutes=rel_rem[0])
            if wants_alarm:
                _, ph_msg = await set_alarm_with_smart_fallback(
                    bot=bot, user_id=user_id, chat_id=chat_id, tz=tz,
                    hour=run_at.hour, minute=run_at.minute, message=rel_rem[1], daily=False, run_at=run_at,
                )
                return ph_msg, None
            rem_id = await add_reminder(user_id, chat_id, rel_rem[1], run_at.isoformat())
            if bot is not None:
                schedule_reminder(bot, rem_id, chat_id, rel_rem[1], run_at, user_id=user_id)
            return f"💬 تمام! هبعتلك رسالة هنا في الشات الساعة {run_at.strftime('%I:%M %p')} أفكرك بـ: «{rel_rem[1]}» ✅", None

        daily_rem = parse_daily_reminder(norm)
        if daily_rem:
            await record_local_brain_hit(today_str)
            hour, minute, rem_text = daily_rem
            if wants_alarm:
                _, ph_msg = await set_alarm_with_smart_fallback(
                    bot=bot, user_id=user_id, chat_id=chat_id, tz=tz,
                    hour=hour, minute=minute, message=rem_text, daily=True,
                )
                return ph_msg, None
            next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if next_run <= now:
                next_run += timedelta(days=1)
            cron_expr = f"{hour:02d}:{minute:02d}"
            rem_id = await add_reminder(user_id, chat_id, rem_text, next_run.isoformat(), cron_expr=cron_expr)
            if bot is not None:
                schedule_daily_reminder(bot, rem_id, chat_id, rem_text, hour, minute, user_id=user_id)
            return f"💬 تمام! هبعتلك تذكير يومي هنا في الشات الساعة {next_run.strftime('%I:%M %p')}: «{rem_text}» ✅", None

        sched_alarm = parse_scheduled_alarm(norm, now)
        if sched_alarm:
            run_at, rem_text = sched_alarm
            if run_at > now:
                await record_local_brain_hit(today_str)
                if wants_alarm:
                    _, ph_msg = await set_alarm_with_smart_fallback(
                        bot=bot, user_id=user_id, chat_id=chat_id, tz=tz,
                        hour=run_at.hour, minute=run_at.minute, message=rem_text, daily=False, run_at=run_at,
                    )
                    return ph_msg, None
                rem_id = await add_reminder(user_id, chat_id, rem_text, run_at.isoformat())
                if bot is not None:
                    schedule_reminder(bot, rem_id, chat_id, rem_text, run_at, user_id=user_id)
                return f"💬 تمام! هبعتلك رسالة هنا في الشات يوم {run_at.strftime('%Y-%m-%d')} الساعة {run_at.strftime('%I:%M %p')} أفكرك بـ: «{rem_text}» ✅", None

    m_exp1 = (
        None
        if is_question
        else re.match(
            r"^(?:صرفت|دفعت|سجل مصروف)\s+(\d+(?:\.\d+)?)\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur)?\s*(?:علي|في|عشان|ل)?\s+(.+)$",
            norm,
        )
    )
    m_exp2 = (
        None
        if is_question
        else re.match(r"^اشتريت\s+(.+?)\s+ب\s*(\d+(?:\.\d+)?)\s*(?:جنيه|ج|egp|دولار|usd|ريال|sar|يورو|eur)?$", norm)
    )
    if m_exp1 or m_exp2:
        amount = float(m_exp1.group(1)) if m_exp1 else float(m_exp2.group(2))
        category = m_exp1.group(2).strip() if m_exp1 else m_exp2.group(1).strip()
        if amount > 0 and len(category) <= 40:
            curr = _parse_currency(norm)
            exp_id = await add_expense(user_id, amount, category, "", curr, today_str)
            await record_local_brain_hit(today_str)
            return f"💸 سجلت مصروف (#{exp_id}): {amount:g} {curr} — {category} ✅", None

    m_task = None if is_question else re.match(r"^(?:ضيف|اضف|سجل|اعمل)\s+(?:مهمه|تاسك)\s+(.+)$", norm)
    if m_task:
        parts = clean_raw.split(maxsplit=2)
        title = parts[2] if len(parts) >= 3 else m_task.group(1)
        task_id = await add_task(user_id, title, "")
        await record_local_brain_hit(today_str)
        return f"📋 ضفت لقائمة مهامك (#{task_id}): {title} ✅", None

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

    return None
