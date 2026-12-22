"""Context-Aware Smart Telegram Message Reactions (0 API, non-blocking).

Reacts to genuine conversational situations and tone instead of naive bare keyword
substring matching (so pasting an academic lecture containing "المشكلة الأساسية"
never triggers a sad crying reaction!)."""
from __future__ import annotations

import asyncio
import logging
import re

from aiogram import Bot
from aiogram.types import Message, ReactionTypeEmoji

# Phrases/markers that strongly indicate pasted study material, articles, or technical dumps
_ACADEMIC_OR_DOC_RE = re.compile(
    r"(?:"
    r"\b(?:pages?\s*\d|chapter\s*\d|lecture\s*\d|slide\s*\d|consider\s+the|suppose\s+we|"
    r"definition|theorem|algorithm|primary\s+key|foreign\s+key|aggregation|normalization|"
    r"entity|relationship|database|sql|select\s+\*|from\s+\w+|class\s+\w+|def\s+\w+|function\s+\w+)\b"
    r"|المشكلة\s+الأساسية|المشكله\s+الاساسيه|المثال\s+بتاعنا|علاقة\s+ثلاثية|التعريف\s*:|الخلاصة\s*:|```"
    r")",
    re.IGNORECASE,
)

# Short standalone greetings (only when message is brief and opens with a greeting)
_GREETING_RE = re.compile(
    r"^(?:السلام\s+عليكم(?:\s+ورحمة\s+الله)?|وعليكم\s+السلام|صباح\s+(?:الخير|الفل|النور)|"
    r"مساء\s+(?:الخير|الفل|النور)|(?:اهلا|أهلا|أهلاً|هلا|هاي|ازيك|إزيك|عامل\s+(?:ايه|إيه|اي|إي)|اخبارك|أخبارك|hello|hi|hey))(?:\s|[!؟?.,،]|$)",
    re.IGNORECASE,
)

# Personal hardship / real problem in situational first-person or device/life context
_PERSONAL_PROBLEM_RE = re.compile(
    r"(?:"
    r"(?:عندي|عندى|معايا|واجهتني|واجهتنى|حصلت|حصل|وقعت\s+في|وقعت\s+فى|مشكلتي|مشكلتى)\s+(?:مشكلة|مشكله|مصيبة|مصيبه|أزمة|ازمة|ازمه)"
    r"|(?:موبايلي|موبايلى|تليفوني|تليفونى|اللاب|الجهاز|النت|البرنامج|التطبيق|الكود)\s+(?:باظ|باظت|علق|وقف|عطل|اتكسر|مات)"
    r"|(?:باظ\s+مني|باظت\s+مني|خسرت\s+(?:كل|فلوس|الماتش|الامتحان)|اتنصب\s+عليا|اتسرقت|اتسرق\s+مني|مصدوم\s+جدا|مصدوم\s+أوي|مصدوم\s+اوي)"
    r"|\b(?:i\s+have\s+a\s+(?:big\s+)?problem|my\s+(?:phone|laptop|code)\s+(?:broke|crashed)|i\s+lost\s+everything)\b"
    r")",
    re.IGNORECASE,
)

# Personal emotional fatigue / sadness (must be personal state, not third-person textbook text)
_PERSONAL_DISTRESS_RE = re.compile(
    r"(?:^|[\s،,.!])(?:انا\s+|أنا\s+|حاسس\s+(?:اني|إني)\s+|بجد\s+|والله\s+)?(?:"
    r"تعبان(?:\s+جدا|\s+أوي|\s+اوي)?|زهقان|مضايق|متضايق|مخنوق|مرهق|زعلان|مكتئب|حزين|محبط"
    r"|i(?:'m|\s+am)\s+(?:tired|exhausted|sad|stressed|depressed|upset)"
    r")(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Praise / excitement (word-bounded so it never hits random substrings)
_PRAISE_RE = re.compile(
    r"(?:^|[\s،,.!])(?:عاش|جامد(?:\s+جدا|\s+أوي|\s+اوي)?|برافو|اسطوري|أسطوري|خرافي|تحفة|تحفه|"
    r"عظيم|فنان|مبهر|ممتاز|الله\s+ينور|شغل\s+عالي|awesome|amazing|brilliant|great\s+job)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Gratitude / affection
_GRATITUDE_RE = re.compile(
    r"(?:^|[\s،,.!])(?:شكرا|شكراً|تسلم(?:\s+ايدك|\s+إيدك)?|ربنا\s+يخليك|متشكر|ممنون|"
    r"الله\s+يسعدك|حبيبي|حبيبى|بحبك|واحشني|وحشتني|واحشنى|وحشتنى|thanks|thank\s+you|thx)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Genuine laughter
_LAUGH_RE = re.compile(
    r"(?:ههه+|😂|🤣|هموت\s+من\s+الضحك|مضحك\s+جدا|مضحك\s+اوي|\b(?:haha+|lmao|rofl)\b)",
    re.IGNORECASE,
)

# Islamic / gratitude / dua
_ISLAMIC_RE = re.compile(
    r"(?:الحمد\s+لله|ما\s+شاء\s+الله|جزاك\s+الله|سبحان\s+الله|استغفر\s+الله|ادعيلي|ادعيلى|ربنا\s+يكرمك)",
    re.IGNORECASE,
)

# Explicit short study / PDF / quiz request (NOT raw pasted lecture content)
_STUDY_REQUEST_RE = re.compile(
    r"(?:^|[\s،,.!])(?:اشرحلي|اشرحلى|لخصلي|لخصلى|اعملي\s+كويز|اعمل\s+كويز|اعملي\s+ملخص|"
    r"حطه\s+في\s+pdf|حطهم\s+في\s+pdf|اعمله\s+pdf|اعملهم\s+pdf|حوله\s+(?:لـ?\s*)?pdf|"
    r"عندي\s+امتحان|بذاكر|هبدأ\s+مذاكرة|هبدا\s+مذاكره)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Personal health / medication
_HEALTH_RE = re.compile(
    r"(?:^|[\s،,.!])(?:فكرني\s+(?:بالدواء|بالدوا|بالعلاج)|عندي\s+سخونية|مريض|اخدت\s+الدوا|ميعاد\s+الدوا)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Finance / expense tracking
_FINANCE_RE = re.compile(
    r"(?:^|[\s،,.!])(?:سعر\s+(?:الدهب|الذهب|الدولار)|دفعت\s+\d|صرفت\s+\d|قسم\s+الفاتورة|مصاريف(?:ي|ى)?)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Short confirmation / task / reminder commands
_CONFIRM_OR_TASK_RE = re.compile(
    r"(?:^|[\s،,.!])(?:ضيف\s+مهم[ةه]|فكرني|فكرنى|صحيني|صحينى|اظبط\s+منبه|"
    r"تمام|ماشي|ماشى|اوكي|أوكي|تم\s+يا|حاضر|ok|okay|done|got\s+it)(?=$|[\s،,.!؟?])",
    re.IGNORECASE,
)

# Short direct conversational question
_DIRECT_QUESTION_RE = re.compile(
    r"(?:^(?:ليه|ازاي|إزاي|امتى|إمتى|فين|ايه\s+الفرق|إيه\s+الفرق|why|how)\b|[؟?]\s*$)",
    re.IGNORECASE,
)


def is_pasted_or_informational_text(text: str) -> bool:
    """Return True when the text looks like pasted study notes, lectures, articles, or code."""
    s = (text or "").strip()
    if not s:
        return False
    if len(s) > 260:
        return True
    non_empty_lines = [ln for ln in s.splitlines() if ln.strip()]
    if len(non_empty_lines) >= 4:
        return True
    if "```" in s or "http://" in s or "https://" in s:
        return True
    if _ACADEMIC_OR_DOC_RE.search(s):
        return True
    return False


def pick_contextual_reaction_text(text: str) -> str | None:
    """Pick a natural Telegram reaction emoji based on conversational situation, NOT bare keywords.

    Returns None for pasted lectures, long dumps, code, or neutral text so reactions
    feel genuinely human and never misfire on academic vocabulary.
    """
    raw = (text or "").strip()
    if not raw:
        return None

    # Never react emotionally to pasted lectures, long messages, multi-line notes, or code dumps
    if is_pasted_or_informational_text(raw):
        return None

    t = raw.lower()
    length = len(t)

    # 1. Clear situational emotions & social warmth (short conversational messages only)
    if length <= 180 and _GRATITUDE_RE.search(t):
        return "❤️"
    if length <= 160 and _PRAISE_RE.search(t):
        return "🔥"
    if length <= 180 and _LAUGH_RE.search(t):
        return "😁"
    if length <= 200 and _ISLAMIC_RE.search(t):
        return "🙏"
    if length <= 200 and _PERSONAL_DISTRESS_RE.search(t):
        return "🤗"
    if length <= 200 and _PERSONAL_PROBLEM_RE.search(t):
        return "😢"
    if length <= 80 and _GREETING_RE.search(t):
        return "👋"

    # 2. Functional intent cues on concise direct requests
    if length <= 180 and _HEALTH_RE.search(t):
        return "❤️‍🔥"
    if length <= 180 and _FINANCE_RE.search(t):
        return "💰"
    if length <= 220 and _STUDY_REQUEST_RE.search(t):
        return "🤓"
    if length <= 140 and _CONFIRM_OR_TASK_RE.search(t):
        return "👍"
    if length <= 140 and _DIRECT_QUESTION_RE.search(t):
        return "🤔"

    return None


def _pick_reaction(message: Message, override_text: str | None = None) -> str | None:
    text = override_text if override_text is not None else (message.text or message.caption or "")
    if text and text.strip():
        return pick_contextual_reaction_text(text)
    if getattr(message, "photo", None):
        return "👀"
    if getattr(message, "video", None):
        return "🎬"
    if getattr(message, "document", None):
        return "⚡"
    if getattr(message, "voice", None) or getattr(message, "audio", None):
        return "👍"
    return None


_ALLOWED_REACTIONS: frozenset[str] = frozenset(
    {"❤️", "🔥", "😁", "🤗", "😢", "👏", "🙏", "🤔", "👍", "⚡", "👀", "🎉", "👋", "🤓", "💰"}
)


def _classify_reaction_groq_sync(text: str) -> tuple[bool, str | None]:
    """Ask fast Groq 8B to pick ONE genuinely context-appropriate reaction emoji or NONE.
    Returns `(ok, emoji)` where `ok=False` triggers the local fallback."""
    try:
        from core.groq_client import groq_chat_sync

        prompt = (
            "You pick a single natural chat reaction emoji for a user's message based on its TRUE emotional "
            "and conversational context (NOT bare keyword matching).\n"
            "Rules:\n"
            "- If the message is a dry command, URL, or pasted text that doesn't warrant a reaction, reply ONLY: NONE\n"
            "- Otherwise reply with EXACTLY ONE emoji from this list: ❤️ 🔥 😁 🤗 😢 👏 🙏 🤔 👍 ⚡ 👀 🎉 👋 🤓 💰\n"
            "- Examples:\n"
            "  'عامل اي' -> 👋\n"
            "  'واحشني' -> ❤️\n"
            "  'الحمد لله نجحت في الامتحان!' -> 🎉\n"
            "  'تسلم إيدك بجد وفرت عليا وقت' -> ❤️\n"
            "  'أنا تعبان ومضغوط أوي النهارده' -> 🤗\n"
            "  'ادخل الموقع ده وهات الجدول' -> NONE\n"
            "  'عاش شغل عالمي' -> 🔥\n"
            "  'المشكلة إن السيرفر بيديني 500 في الباك اند' -> 🤔\n"
            "Output ONLY the single emoji or NONE. Nothing else."
        )
        ans = groq_chat_sync(
            user_prompt=text[:300],
            system_prompt=prompt,
            model="llama-3.1-8b-instant",
            temperature=0.0,
            max_tokens=8,
            record_trace=False,
        )
        if ans is None:
            return False, None
        clean = ans.strip()
        if not clean or "NONE" in clean.upper():
            return True, None
        for em in _ALLOWED_REACTIONS:
            if em in clean:
                return True, em
        return True, None
    except Exception:
        return False, None


async def pick_smart_reaction_contextual_async(
    text: str,
    *,
    has_image: bool = False,
    has_file: bool = False,
    has_audio: bool = False,
) -> str | None:
    """Context-aware async reaction selector (Groq 8B intent/tone understanding with 2.2s cap).
    Never reacts to pasted lectures/code dumps; falls back cleanly if Groq is unavailable."""
    raw = (text or "").strip()
    if raw:
        if is_pasted_or_informational_text(raw):
            return None
        try:
            ok, res = await asyncio.wait_for(asyncio.to_thread(_classify_reaction_groq_sync, raw), timeout=2.2)
            if ok:
                return res
        except Exception:
            pass
        return pick_contextual_reaction_text(raw)
    if has_image:
        return "👀"
    if has_file:
        return "⚡"
    if has_audio:
        return "👍"
    return None


def trigger_smart_reaction(bot: Bot, message: Message, text_override: str | None = None) -> None:
    """Fire-and-forget context-aware reaction on the user's Telegram message."""
    text = text_override if text_override is not None else (message.text or message.caption or "")

    async def _react() -> None:
        try:
            emoji = await pick_smart_reaction_contextual_async(
                text,
                has_image=bool(getattr(message, "photo", None)),
                has_file=bool(getattr(message, "document", None)),
                has_audio=bool(getattr(message, "voice", None) or getattr(message, "audio", None)),
            )
            if not emoji:
                return
            await bot.set_message_reaction(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reaction=[ReactionTypeEmoji(emoji=emoji)],
                is_big=False,
            )
        except Exception:
            logging.debug("Reaction skipped for chat %s", message.chat.id)

    asyncio.create_task(_react())
