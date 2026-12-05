from db import get_db
from knowledge.fts_store import store_knowledge_entry
from knowledge.intent_miner import invalidate_pattern_cache

# Pre-seeded Egyptian/Arabic slang patterns so the bot understands diverse phrasing from Day 1
STARTER_PATTERNS = [
    ("exp_amt:طار مني", r"^طار مني\s+(\d+(?:\.\d+)?)(?:\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur))?(?:\s+(?:علي|في|عشان|ل|ب))?\s+(.+)$", "expense", "amount_first"),
    ("exp_amt:اتسحب مني", r"^اتسحب مني\s+(\d+(?:\.\d+)?)(?:\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur))?(?:\s+(?:علي|في|عشان|ل|ب))?\s+(.+)$", "expense", "amount_first"),
    ("exp_amt:دبست في", r"^دبست في\s+(\d+(?:\.\d+)?)(?:\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur))?(?:\s+(?:علي|في|عشان|ل|ب))?\s+(.+)$", "expense", "amount_first"),
    ("exp_amt:جبت ب", r"^جبت ب\s*(\d+(?:\.\d+)?)(?:\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur))?\s+(.+)$", "expense", "amount_first"),
    ("task:زود علي الليسته", r"^زود علي الليسته\s+(.+)$", "task", ""),
    ("task:حطلي تاسك", r"^حطلي تاسك\s+(.+)$", "task", ""),
    ("task:حط مهمه", r"^حط مهمه\s+(.+)$", "task", ""),
    ("task:عندي تاسك", r"^عندي تاسك\s+(.+)$", "task", ""),
    ("view_expenses:فلوسي راحت فين", r"^فلوسي راحت فين$", "view_expenses", ""),
    ("view_tasks:ورايا تاسكات ايه", r"^ورايا تاسكات ايه$", "view_tasks", ""),
]

# Pre-seeded high-value general productivity & bot help Q&As ($0 API cost)
STARTER_QA = [
    (
        "بتعرف تعمل ايه قدراتك ايه ازاي استخدم البوت",
        "أنا اعملي (A3MELY) 🤖 مساعدك الذكي الشامل! بقدر أساعدك في:\n"
        "• تسجيل المهام والتذكيرات بالكتابة أو الفويس 🎙️\n"
        "• متابعة مصاريفك اليومية أو قراءة صور الفواتير 📸\n"
        "• حفظ اختصاراتك الخاصة وعاداتك 🧠\n"
        "• تلخيص أي لينك أو الإجابة على أسئلتك في أي مجال 🔗",
    ),
    (
        "ازاي انظم وقتي ويومي بطريقه فعاله",
        "أفضل 4 خطوات عملية لتنظيم يومك بدون تشتت:\n"
        "• حدد أهم 3 مهام بس الصبح (قاعدة 3-3-3) وابدأ بأصعب واحدة.\n"
        "• اشتغل بنظام Pomodoro (25 دقيقة تركيز + 5 دقايق راحة).\n"
        "• سجل أي فكرة أو مشوار فوراً هنا في المهام عشان متشغلش دماغك بيها.\n"
        "• اقفل إشعارات السوشيال ميديا وقت الشغل العميق.",
    ),
    (
        "ازاي اوفر فلوسي واتحكم في المصاريف الشهريه",
        "عشان تتحكم في مصاريفك بذكاء:\n"
        "• طبق قاعدة 50/30/20 (50% أساسيات، 30% رفاهيات، 20% ادخار).\n"
        "• سجل كل مصروف أول بأول هنا (قولي مثلاً: صرفت 80 جنيه قهوة) عشان تشوف الفلوس بتتسرب فين.\n"
        "• استنى 24 ساعة قبل شراء أي حاجة مش ضرورية لتجنب الشراء العاطفي.",
    ),
]


async def seed_starter_knowledge() -> None:
    """Idempotently populate starter slang patterns and foundational Q&As."""
    db = await get_db()
    for tkey, rgx, itype, order in STARTER_PATTERNS:
        await db.execute(
            """
            INSERT OR IGNORE INTO learned_patterns (template_key, regex_pattern, intent_type, slot_order, confidence)
            VALUES (?, ?, ?, ?, 5)
            """,
            (tkey, rgx, itype, order),
        )
    await db.commit()
    invalidate_pattern_cache()

    cur = await (await db.execute("SELECT COUNT(*) as c FROM kb_entries")).fetchone()
    if cur and cur["c"] < len(STARTER_QA):
        for q, a in STARTER_QA:
            await store_knowledge_entry(q, a)
