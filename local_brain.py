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
    get_exact_learned_answer,
    get_recent_learned_candidates,
    get_user_shortcut,
    increment_learned_hit,
    record_local_brain_hit,
    save_learned_answer,
    save_user_shortcut,
)
from scheduler import schedule_daily_reminder, schedule_reminder

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_DIACRITICS_RE = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0640]")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)

# Words indicating personal state or live real-time data -> NEVER serve/store in shared Q&A cache
_NON_CACHEABLE_MARKERS = {
    "اسمي", "مهامي", "تاسكاتي", "مصاريفي", "تذكيراتي", "فكرني", "ذكرني", "صرفت",
    "دفعت", "اشتريت", "سجل", "ضيف", "اضف", "احذف", "امسح", "عندي", "ورايا", "شغلي",
    "النهارده", "اليوم", "دلوقتي", "حاليا", "بكره", "امبارح", "سعر", "اخبار", "طقس",
    "درجه الحراره", "نتيجه ماتش", "متي مباراة", "http", "www",
    "my", "remind", "today", "now", "tomorrow", "yesterday", "weather", "price", "news",
}

_CONVERSATIONAL_FAST_REPLIES: dict[str, str] = {
    "السلام عليكم": "وعليكم السلام ورحمة الله وبركاته! أهلاً بيك، أقدر أساعدك في إيه النهاردة؟ 🙌",
    "سلام عليكم": "وعليكم السلام! منورني، قولي ننجز إيه النهاردة؟ 🚀",
    "صباح الخير": "صباح الفل والنشاط! ☀️ جاهز نرتب يومك أو نضيف مهام جديدة؟",
    "مساء الخير": "مساء النور! ✨ قولي لو حابب نراجع اللي وراك أو نسجل أي حاجة.",
    "اهلا": "أهلاً بيك! 👋 معاك اعملي | A3MELY، أساعدك بإيه؟",
    "هاي": "أهلاً! 👋 قولي محتاج تنجز إيه؟",
    "hello": "أهلاً بيك! 👋 إزاي أقدر أساعدك النهاردة؟",
    "hi": "أهلاً! 👋 قولي محتاج أعملك إيه؟",
    "عامل ايه": "الحمد لله تمام وجاهز للشغل! 💪 إنت عامل إيه؟ قولي وراك إيه نظبطه سوا.",
    "عامل اي": "الحمد لله زي الفل! 💪 إنت أخبارك إيه؟ جاهز لأي مهمة أو تذكير.",
    "اخبارك ايه": "كله تمام الحمد لله! 🚀 قولي محتاج نعمل إيه النهاردة؟",
    "انت مين": "أنا اعملي (A3MELY) 🤖 — مساعدك الشخصي الذكي على تليجرام! بنظم مهامك ومصاريفك وتذكيراتك، وبفهم الفويس والصور واللينكات.",
    "شكرا": "العفو يا بطل! تحت أمرك في أي وقت 🙌",
    "الف شكر": "العفو على إيه! موجود دايماً لو احتجت حاجة ✨",
    "تسلم": "حبيبي الله يسلمك! 🚀",
    "تسلم ايدك": "تسلملي! لو محتاج نرتب أي حاجة تانية قولي ✨",
    "تمام": "زي الفل! 👍 لو احتجت أي حاجة تانية ابعتلي.",
    "تمام شكرا": "العفو! يومك جميل ✨",
    "حبيبي": "حبيبي تسلم! 🙌 معاك في أي وقت.",
    "ok": "تمام! 👍",
    "thanks": "You're welcome! Anytime 🙌",
    "thank you": "Happy to help! 🚀",
}

_STOPWORDS = {
    "من", "في", "علي", "على", "الي", "الى", "عن", "مع", "هو", "هي", "انا", "انت",
    "ده", "دي", "اللي", "ايه", "اي", "ما", "هل", "لو", "او", "و", "ف", "ب", "ل",
    "ازاي", "كيف", "ممكن", "عايز", "اعرف", "قولي", "شرح", "اشرح", "يعني",
    "the", "is", "are", "in", "on", "to", "for", "of", "and", "or", "what", "how",
}


def normalize_text(text: str) -> str:
    """Normalize Arabic/English text for deterministic NLU & cache matching."""
    s = text.translate(_ARABIC_DIGITS).strip().lower()
    s = _DIACRITICS_RE.sub("", s)
    s = re.sub("[أإآ]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = _PUNCT_RE.sub(" ", s)
    return " ".join(s.split())


def _extract_meaningful_tokens(norm_text: str) -> set[str]:
    return {w for w in norm_text.split() if len(w) >= 2 and w not in _STOPWORDS}


def is_cacheable_general_query(raw_text: str) -> bool:
    """Check if a query is safe and appropriate for the shared self-learning Q&A cache."""
    if len(raw_text.strip()) < 8 or len(raw_text.strip()) > 300:
        return False
    norm = normalize_text(raw_text)
    words = set(norm.split())
    for marker in _NON_CACHEABLE_MARKERS:
        if " " in marker:
            if marker in norm:
                return False
        elif marker in words:
            return False
    # Check prefixes like مصاريفي / فكرني / سجلني
    for w in words:
        if w.startswith(("فكرن", "ذكرن", "مهام", "مصاريف", "تذكيرات", "اسمي")):
            return False
    return len(_extract_meaningful_tokens(norm)) >= 2


async def maybe_answer_from_learned_cache(raw_text: str, today_str: str) -> str | None:
    """Look up exact or high-similarity answer from the self-learned SQLite cache."""
    if not is_cacheable_general_query(raw_text):
        return None

    norm = normalize_text(raw_text)
    exact = await get_exact_learned_answer(norm)
    if exact:
        await record_local_brain_hit(today_str)
        return exact

    query_tokens = _extract_meaningful_tokens(norm)
    if len(query_tokens) < 3:
        return None

    candidates = await get_recent_learned_candidates(limit=300)
    best_score = 0.0
    best_row: dict | None = None

    for row in candidates:
        cand_tokens = set(row["tokens_str"].split())
        if not cand_tokens:
            continue
        inter = len(query_tokens & cand_tokens)
        if inter == 0:
            continue
        union = len(query_tokens | cand_tokens)
        jaccard = inter / union
        if jaccard > best_score:
            best_score = jaccard
            best_row = row

    if best_row and best_score >= 0.85:
        await increment_learned_hit(best_row["id"])
        await record_local_brain_hit(today_str)
        return best_row["answer"]
    return None


async def maybe_learn_qa(raw_query: str, answer: str) -> None:
    """Save a clean general Q&A pair into the self-learning cache for future zero-API hits."""
    if not is_cacheable_general_query(raw_query):
        return
    if not answer or len(answer) < 15 or len(answer) > 2500:
        return
    norm = normalize_text(raw_query)
    tokens = sorted(_extract_meaningful_tokens(norm))
    if len(tokens) < 2:
        return
    await save_learned_answer(norm, " ".join(tokens), answer)


def _has_compound_intents(norm: str) -> bool:
    """Detect multi-command sentences (e.g. 'سجل مهمة كذا وفكرني بكذا') so Gemini handles all parts."""
    action_roots = ("فكرن", "ذكرن", "صرفت", "دفعت", "اشتريت", "ضيف مهمه", "سجل مهمه", "اضف مهمه")
    hits = sum(1 for root in action_roots if root in norm)
    return hits >= 2


def _parse_currency(norm_fragment: str) -> str:
    if any(w in norm_fragment for w in ("دولار", "usd", "$")):
        return "USD"
    if any(w in norm_fragment for w in ("ريال", "sar")):
        return "SAR"
    if any(w in norm_fragment for w in ("يورو", "eur")):
        return "EUR"
    return "EGP"


def _parse_relative_minutes(norm: str) -> tuple[int, str] | None:
    """Parse Arabic/English relative reminder expressions into (minutes, reminder_text)."""
    # English: remind me in X min/hour(s) to Y
    m_en = re.match(
        r"^remind me in (\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)\s*(?:to\s+)?(.+)$",
        norm,
    )
    if m_en:
        val = int(m_en.group(1))
        unit = m_en.group(2)
        mins = val * 60 if unit.startswith(("hour", "hr")) else val
        return mins, m_en.group(3).strip()

    # Arabic prefix: (فكرني|ذكرني) (بعد|كمان) ...
    m_ar = re.match(r"^(?:يا اعملي\s+)?(?:فكرني|ذكرني)\s+(?:بعد|كمان)\s+(.+)$", norm)
    if not m_ar:
        return None
    rest = m_ar.group(1).strip()

    special_patterns = [
        (r"^دقيقه(?:\s+واحده)?\s+(.+)$", 1),
        (r"^دقيقتين\s+(.+)$", 2),
        (r"^ربع ساعه\s+(.+)$", 15),
        (r"^تلت ساعه\s+(.+)$", 20),
        (r"^ثلث ساعه\s+(.+)$", 20),
        (r"^(?:نص|نصف) ساعه\s+(.+)$", 30),
        (r"^ساعه الا ربع\s+(.+)$", 45),
        (r"^ساعه(?:\s+واحده)?\s+(.+)$", 60),
        (r"^ساعتين\s+(.+)$", 120),
        (r"^ساعه ونص\s+(.+)$", 90),
    ]
    for pat, mins in special_patterns:
        m_sp = re.match(pat, rest)
        if m_sp:
            txt = re.sub(r"^ب\s*", "", m_sp.group(1).strip())
            return mins, txt

    m_num = re.match(r"^(\d+)\s*(دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)\s+(.+)$", rest)
    if m_num:
        val = int(m_num.group(1))
        unit = m_num.group(2)
        mins = val * 60 if unit.startswith("س") else val
        txt = m_num.group(3).strip()
        return mins, txt

    return None


def _parse_daily_reminder(norm: str) -> tuple[int, int, str] | None:
    """Parse 'فكرني كل يوم الساعة 9 [ونص] [الصبح|بليل] بكذا' -> (hour, minute, text)."""
    m = re.match(
        r"^(?:فكرني|ذكرني)\s+كل يوم\s+الساعه\s+(\d{1,2})(?::(\d{1,2})|\s+ونص)?(?:\s+(الصبح|صباحا|العصر|المغرب|بليل|بالليل|مساء))?\s+(.+)$",
        norm,
    )
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else (30 if "ونص" in norm else 0)
    period = m.group(3) or ""
    txt = m.group(4).strip()

    if period in ("العصر", "المغرب", "بليل", "بالليل", "مساء") and hour < 12:
        hour += 12
    elif period in ("الصبح", "صباحا") and hour == 12:
        hour = 0

    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute, txt
    return None


async def try_local_brain(
    bot: Bot,
    user_id: int,
    chat_id: int,
    raw_text: str,
    tz: ZoneInfo,
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Attempt to understand and execute the user's message 100% locally ($0 API cost).
    Returns (reply_text, optional_keyboard) if handled locally, or None to fall back to Gemini."""
    clean_raw = raw_text.strip()
    if not clean_raw or "http://" in clean_raw or "https://" in clean_raw:
        return None

    norm = normalize_text(clean_raw)
    today_str = datetime.now(tz).strftime("%Y-%m-%d")

    # 1. Exact conversational / social fast-path
    if norm in _CONVERSATIONAL_FAST_REPLIES:
        await record_local_brain_hit(today_str)
        return _CONVERSATIONAL_FAST_REPLIES[norm], None

    # 2. Check user's learned personal shortcut!
    shortcut = await get_user_shortcut(user_id, norm)
    if shortcut:
        payload = json.loads(shortcut["action_payload"])
        if shortcut["action_type"] == "expense":
            exp_id = await add_expense(
                user_id, payload["amount"], payload["category"], payload.get("note", ""), payload["currency"], today_str
            )
            await record_local_brain_hit(today_str)
            return (
                f"⚡ نفذت اختصارك الذكي (#{exp_id}): سجلت {payload['amount']:g} {payload['currency']} ({payload['category']}) ✅",
                None,
            )
        if shortcut["action_type"] == "task":
            task_id = await add_task(user_id, payload["title"], "")
            await record_local_brain_hit(today_str)
            return f"⚡ نفذت اختصارك الذكي: ضفت مهمة [{task_id}] {payload['title']} ✅", None

    # 3. Teach a new personal shortcut: "لما اقولك X سجل مصروف 90 جنيه قهوة" / "لما اقولك X ضيف مهمة Y"
    m_teach_exp = re.match(
        r"^لما اقول(?:ك)?\s+(.+?)\s+سجل(?:\s+مصروف)?\s+(\d+(?:\.\d+)?)\s*(?:جنيه|ج|دولار|ريال)?\s+(.+)$",
        norm,
    )
    if m_teach_exp:
        trigger = m_teach_exp.group(1).strip()
        amount = float(m_teach_exp.group(2))
        curr = _parse_currency(norm)
        category = m_teach_exp.group(3).strip()
        await save_user_shortcut(
            user_id,
            trigger,
            "expense",
            json.dumps({"amount": amount, "currency": curr, "category": category}),
        )
        await record_local_brain_hit(today_str)
        return (
            f"🧠 اتعلمتها خلاص! من هنا ورايح أول ما تقولي «{trigger}» هسجل تلقائياً {amount:g} {curr} في ({category}) فوراً!",
            None,
        )

    m_teach_task = re.match(
        r"^لما اقول(?:ك)?\s+(.+?)\s+(?:ضيف|سجل|اعمل)\s+(?:مهمه|تاسك)\s+(.+)$",
        norm,
    )
    if m_teach_task:
        trigger = m_teach_task.group(1).strip()
        title = m_teach_task.group(2).strip()
        await save_user_shortcut(user_id, trigger, "task", json.dumps({"title": title}))
        await record_local_brain_hit(today_str)
        return f"🧠 اتعلمتها! أول ما تقولي «{trigger}» هضيف مهمة «{title}» فوراً!", None

    # Skip local single-intent parsers if message combines multiple actions
    if _has_compound_intents(norm):
        return None

    # 4. Natural View / Status Queries (Tasks, Reminders, Expenses, Briefing)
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

    # 5. Local Relative Reminder Execution
    rel_rem = _parse_relative_minutes(norm)
    if rel_rem:
        mins, rem_text = rel_rem
        if 1 <= mins <= 525_600 and rem_text:
            run_at = datetime.now(tz) + timedelta(minutes=mins)
            rem_id = await add_reminder(user_id, chat_id, rem_text, run_at.isoformat(), cron_expr=None)
            schedule_reminder(bot, rem_id, chat_id, rem_text, run_at)
            await record_local_brain_hit(today_str)
            return (
                f"⏰ تمام! ضبطت تذكير (#{rem_id}) على الساعة {run_at.strftime('%H:%M')}:\n«{rem_text}»",
                None,
            )

    # 6. Local Daily Recurring Reminder Execution
    daily_rem = _parse_daily_reminder(norm)
    if daily_rem:
        hour, minute, rem_text = daily_rem
        cron_str = f"{hour:02d}:{minute:02d}"
        rem_id = await add_reminder(user_id, chat_id, rem_text, cron_str, cron_expr=cron_str)
        schedule_daily_reminder(bot, rem_id, chat_id, rem_text, hour, minute)
        await record_local_brain_hit(today_str)
        return f"🔁 تمام! هفكرك كل يوم الساعة {cron_str} بـ:\n«{rem_text}»", None

    # 7. Local Expense Logging: "صرفت 150 جنيه قهوة" / "دفعت 50 مواصلات" / "اشتريت غدا ب 200 جنيه"
    m_exp1 = re.match(
        r"^(?:صرفت|دفعت|سجل مصروف)\s+(\d+(?:\.\d+)?)\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur)?\s*(?:علي|في|عشان|ل)?\s+(.+)$",
        norm,
    )
    m_exp2 = re.match(
        r"^اشتريت\s+(.+?)\s+ب\s*(\d+(?:\.\d+)?)\s*(?:جنيه|ج|egp|دولار|usd|ريال|sar|يورو|eur)?$",
        norm,
    )
    if m_exp1 or m_exp2:
        if m_exp1:
            amount = float(m_exp1.group(1))
            category = m_exp1.group(2).strip()
        else:
            category = m_exp2.group(1).strip()
            amount = float(m_exp2.group(2))
        if amount > 0 and len(category) <= 40:
            curr = _parse_currency(norm)
            exp_id = await add_expense(user_id, amount, category, "", curr, today_str)
            await record_local_brain_hit(today_str)
            return f"💸 سجلت مصروف (#{exp_id}): {amount:g} {curr} — {category} ✅", None

    # 8. Local Task Addition: "ضيف مهمة كذا" / "سجل تاسك كذا"
    m_task = re.match(r"^(?:ضيف|اضف|سجل|اعمل)\s+(?:مهمه|تاسك)\s+(.+)$", norm)
    if m_task:
        # Preserve user's original casing/spelling after the first two command words
        parts = clean_raw.split(maxsplit=2)
        title = parts[2] if len(parts) >= 3 else m_task.group(1)
        task_id = await add_task(user_id, title, "")
        await record_local_brain_hit(today_str)
        return f"📋 ضفت لقائمة مهامك (#{task_id}): {title} ✅", None

    # 9. Self-Learning Collective Knowledge Cache
    learned_ans = await maybe_answer_from_learned_cache(clean_raw, today_str)
    if learned_ans:
        return learned_ans, None

    return None
