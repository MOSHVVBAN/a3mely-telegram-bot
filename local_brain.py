import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from db import (
    add_expense,
    add_reminder,
    add_task,
    get_user_shortcut,
    record_local_brain_hit,
    save_user_shortcut,
)
from knowledge import (
    match_learned_pattern,
    normalize_text,
    observe_user_style,
    search_knowledge_base,
)
from scheduler import schedule_daily_reminder, schedule_reminder
from ui_views import kb_feedback_keyboard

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


def _parse_relative_minutes(norm: str) -> tuple[int, str] | None:
    m_en = re.match(
        r"^remind me in (\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)\s*(?:to\s+)?(.+)$",
        norm,
    )
    if m_en:
        val = int(m_en.group(1))
        mins = val * 60 if m_en.group(2).startswith(("hour", "hr")) else val
        return mins, m_en.group(3).strip()

    m_ar = re.match(r"^(?:يا اعملي\s+)?(?:فكرني|ذكرني)\s+(?:بعد|كمان)\s+(.+)$", norm)
    if not m_ar:
        return None
    rest = m_ar.group(1).strip()

    special_patterns = [
        (r"^دقيقه(?:\s+واحده)?\s+(.+)$", 1),
        (r"^دقيقتين\s+(.+)$", 2),
        (r"^ربع ساعه\s+(.+)$", 15),
        (r"^(?:تلت|ثلث) ساعه\s+(.+)$", 20),
        (r"^(?:نص|نصف) ساعه\s+(.+)$", 30),
        (r"^ساعه الا ربع\s+(.+)$", 45),
        (r"^ساعه(?:\s+واحده)?\s+(.+)$", 60),
        (r"^ساعتين\s+(.+)$", 120),
        (r"^ساعه ونص\s+(.+)$", 90),
    ]
    for pat, mins in special_patterns:
        m_sp = re.match(pat, rest)
        if m_sp:
            return mins, re.sub(r"^ب\s*", "", m_sp.group(1).strip())

    m_num = re.match(r"^(\d+)\s*(دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)\s+(.+)$", rest)
    if m_num:
        val = int(m_num.group(1))
        mins = val * 60 if m_num.group(2).startswith("س") else val
        return mins, m_num.group(3).strip()
    return None


def _parse_daily_reminder(norm: str) -> tuple[int, int, str] | None:
    m = re.match(
        r"^(?:فكرني|ذكرني)\s+كل يوم\s+الساعه\s+(\d{1,2})(?::(\d{1,2})|\s+ونص)?(?:\s+(الصبح|صباحا|العصر|المغرب|بليل|بالليل|مساء))?\s+(.+)$",
        norm,
    )
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else (30 if "ونص" in norm else 0)
    period = m.group(3) or ""
    if period in ("العصر", "المغرب", "بليل", "بالليل", "مساء") and hour < 12:
        hour += 12
    elif period in ("الصبح", "صباحا") and hour == 12:
        hour = 0
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute, m.group(4).strip()
    return None


async def try_local_brain(
    bot: Bot,
    user_id: int,
    chat_id: int,
    raw_text: str,
    tz: ZoneInfo,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Execute user request 100% locally ($0 API cost) via NLU, learned slang patterns, or FTS5 KB."""
    clean_raw = raw_text.strip()
    if not clean_raw or "http://" in clean_raw or "https://" in clean_raw:
        return None

    # Passively learn user's dialect, formality, and verbosity
    await observe_user_style(user_id, clean_raw)

    norm = normalize_text(clean_raw)
    today_str = datetime.now(tz).strftime("%Y-%m-%d")

    # 1. Social & conversational fast-path
    if norm in _CONVERSATIONAL_FAST_REPLIES:
        await record_local_brain_hit(today_str)
        return _CONVERSATIONAL_FAST_REPLIES[norm], None

    # 2. Personal learned shortcut execution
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

    # 3. Teach a new personal shortcut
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
    if norm in ("تذكيراتي", "وريني تذكيراتي", "التذكيرات", "عندي تذكيرات ايه"):
        await record_local_brain_hit(today_str)
        return "__VIEW_REMINDERS__", None
    if norm in ("مصاريفي", "وريني مصاريفي", "صرفت كام", "تقرير المصاريف", "مصاريف الشهر"):
        await record_local_brain_hit(today_str)
        return "__VIEW_EXPENSES__", None
    if norm in ("ايه اللي ورايا", "ايه اللي ورايا النهارده", "ملخص يومي", "ملخص اليوم", "ورايا ايه النهارده"):
        await record_local_brain_hit(today_str)
        return "__VIEW_BRIEFING__", None

    # 5. Relative & Daily Reminders
    rel_rem = _parse_relative_minutes(norm)
    if rel_rem and 1 <= rel_rem[0] <= 525_600 and rel_rem[1]:
        run_at = datetime.now(tz) + timedelta(minutes=rel_rem[0])
        rem_id = await add_reminder(user_id, chat_id, rel_rem[1], run_at.isoformat(), cron_expr=None)
        schedule_reminder(bot, rem_id, chat_id, rel_rem[1], run_at)
        await record_local_brain_hit(today_str)
        return f"⏰ تمام! ضبطت تذكير (#{rem_id}) على الساعة {run_at.strftime('%H:%M')}:\n«{rel_rem[1]}»", None

    daily_rem = _parse_daily_reminder(norm)
    if daily_rem:
        hour, minute, rem_text = daily_rem
        cron_str = f"{hour:02d}:{minute:02d}"
        rem_id = await add_reminder(user_id, chat_id, rem_text, cron_str, cron_expr=cron_str)
        schedule_daily_reminder(bot, rem_id, chat_id, rem_text, hour, minute)
        await record_local_brain_hit(today_str)
        return f"🔁 تمام! هفكرك كل يوم الساعة {cron_str} بـ:\n«{rem_text}»", None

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

    # 7. Auto-Learned Slang & Intent Patterns (distilled from Gemini + Users!)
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
