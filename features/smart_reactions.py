"""Premium Smart Telegram Message Reactions (0 API, non-blocking).
Reacts naturally across everyday conversations, study, finance, media, and emotions
using official Telegram-supported reaction emojis."""
import asyncio
import logging
from aiogram import Bot
from aiogram.types import Message, ReactionTypeEmoji

_REACTION_RULES: list[tuple[tuple[str, ...], str]] = [
    (("عاش", "جامد", "برافو", "اسطوري", "خرافي", "تحفة", "عظيم", "فنان", "مبهر", "ممتاز"), "🔥"),
    (("شكرا", "شكراً", "تسلم", "ربنا يخليك", "متشكر", "ممنون", "الله يسعدك", "حبيبي", "بحبك"), "❤️"),
    (("هههه", "😂", "🤣", "مضحك", "يخربيت", "هموت"), "😁"),
    (("الحمد لله", "ما شاء الله", "جزاك الله", "ان شاء الله", "سبحان الله", "استغفر الله", "صلاة", "اذكار", "قرآن"), "🙏"),
    (("تعبان", "زهقان", "مضايق", "مخنوق", "مرهق", "زعلان", "مكتئب"), "🤗"),
    (("مشكلة", "مشكله", "مصيبة", "مصيبه", "باظ", "باظت", "عطل", "خسرت", "مصدوم"), "😢"),
    (("السلام عليكم", "صباح الخير", "مساء الخير", "اهلا", "أهلاً", "هاي", "hello", "hi"), "👋"),
    (("محاضرة", "محاضره", "امتحان", "مذاكرة", "مذاكره", "كويز", "كروت", "اشرح", "لخص", "pdf", "ملخص"), "🤓"),
    (("دهب", "ذهب", "دولار", "مصروف", "دفعت", "صرفت", "قسم", "فاتورة", "اشتراك", "فلوس"), "💰"),
    (("اكل", "أكل", "تلاجة", "تلاجه", "طبخ", "جوعان", "جعان", "مطعم"), "😍"),
    (("دواء", "دوا", "علاج", "برشام", "مريض", "سخن"), "❤️‍🔥"),
    (("فيديو", "يوتيوب", "مونتاج", "تيكتوك", "ريلز"), "🎬"),
    (("ضيف مهمة", "ضيف مهمه", "صحيني", "فكرني", "منبه", "تم", "تمام", "ماشي", "اوكي", "ok"), "👍"),
    (("ليه", "ازاي", "إزاي", "؟", "?"), "🤔"),
]


def _pick_reaction(message: Message) -> str | None:
    t = (message.text or message.caption or "").strip().lower()
    if t:
        for keywords, emoji in _REACTION_RULES:
            if any(kw in t for kw in keywords):
                return emoji
    if message.photo:
        return "👀"
    if message.video:
        return "🎬"
    if message.document:
        return "⚡"
    if message.voice or message.audio:
        return "👍"
    return None


def trigger_smart_reaction(bot: Bot, message: Message) -> None:
    """Fire-and-forget smart reaction on the user's message if it matches a natural cue."""
    emoji = _pick_reaction(message)
    if not emoji:
        return

    async def _react() -> None:
        try:
            await bot.set_message_reaction(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reaction=[ReactionTypeEmoji(emoji=emoji)],
                is_big=False,
            )
        except Exception:
            logging.debug("Reaction skipped for chat %s", message.chat.id)

    asyncio.create_task(_react())
