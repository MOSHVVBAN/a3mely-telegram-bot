"""Zero-API Response Humanizer for `core/local_brain.py`.
Prevents static/robotic copy-paste feel by rotating natural Egyptian phrasings
for greetings and adding subtle, organic openers to local knowledge replies."""
import random

_GREETING_POOL: dict[str, list[str]] = {
    "السلام عليكم": [
        "وعليكم السلام ورحمة الله وبركاته! أهلاً بيك، أساعدك في إيه النهاردة؟",
        "وعليكم السلام! منور الدنيا، قولي محتاج ننجز إيه؟",
        "وعليكم السلام ورحمة الله! جاهز معاك، أمرني؟",
    ],
    "سلام عليكم": [
        "وعليكم السلام! منور، قولي نبدأ بإيه؟",
        "وعليكم السلام ورحمة الله! إيه الأخبار، أساعدك في إيه؟",
    ],
    "صباح الخير": [
        "صباح الفل والنشاط! ☀️ يومك سعيد، تحب نرتب إيه النهاردة؟",
        "صباح النور! ☀️ جاهز نبدأ اليوم صح، وراك إيه؟",
        "صباح الورد! ☀️ قولي لو حابب نراجع مهامك أو نسجل حاجة.",
    ],
    "مساء الخير": [
        "مساء النور! ✨ إيه الأخبار، أساعدك في حاجة دلوقتي؟",
        "مساء الفل! ✨ قولي لو حابب نرتب حاجة لبكرة أو ننجز مشوار.",
    ],
    "اهلا": [
        "أهلاً بيك! 👋 أساعدك بإيه؟",
        "أهلاً وسهلاً! 👋 قولي محتاج إيه النهاردة؟",
    ],
    "ازيك": [
        "الحمد لله تمام وزي الفل! إنت أخبارك إيه؟",
        "كله تمام الحمد لله! إنت عامل إيه، جاهز ننجز إيه؟",
        "الحمد لله بخير! طمّني عليك، محتاج أساعدك في إيه؟",
    ],
    "عامل ايه": [
        "الحمد لله تمام وزي الفل! إنت عامل إيه؟",
        "كله تمام الحمد لله! إنت أخبارك إيه النهاردة؟",
        "بخير الحمد لله! قولي وراك إيه نخلصه سوا.",
    ],
    "عامل اي": [
        "الحمد لله تمام! إنت أخبارك إيه؟",
        "زي الفل الحمد لله! قولي محتاج نعمل إيه؟",
    ],
    "اخبارك ايه": [
        "كله تمام الحمد لله! إنت أخبارك إيه؟",
        "الحمد لله تمام التمام! قولي أساعدك في إيه دلوقتي؟",
    ],
    "هاي": [
        "أهلاً! 👋 قولي محتاج إيه؟",
        "هلا بيك! 👋 أساعدك في إيه النهاردة؟",
    ],
    "hello": ["Hello! 👋 How can I help you today?", "Hey there! 👋 What are we working on?"],
    "hi": ["Hi! 👋 How can I help?", "Hey! 👋 What can I do for you?"],
}

_KB_NATURAL_INTROS = (
    "",
    "",
    "ببساطة:\n",
    "اتفضل:\n",
    "بص يا سيدي:\n",
)


def pick_natural_greeting(norm: str) -> str | None:
    pool = _GREETING_POOL.get(norm)
    return random.choice(pool) if pool else None


def humanize_kb_answer(answer: str) -> str:
    """Lightly vary cached knowledge answers so they never feel copy-pasted."""
    clean = (answer or "").strip()
    if not clean or clean.startswith(("🍳", "💬", "✨", "🪙", "💱", "🧾")):
        return clean
    intro = random.choice(_KB_NATURAL_INTROS)
    return f"{intro}{clean}" if intro and not clean.startswith(intro.strip()) else clean
