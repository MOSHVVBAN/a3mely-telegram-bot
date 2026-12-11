import re

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_DIACRITICS_RE = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0640]")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
_PHONE_RE = re.compile(r"\b\d{8,15}\b")
_HANDLE_OR_ID_RE = re.compile(r"(?:@[A-Za-z0-9_]{3,}|#\d+\b)")

# Queries containing personal state, self-references, follow-ups, or live real-time info must NEVER go into shared KB
NON_CACHEABLE_MARKERS = {
    # Personal identity & profile queries
    "اسمي", "عني", "عن نفسي", "بياناتي", "ملفي", "ذاكرتي", "تعرف عني", "تعرف ايه عني", "تعرف اي عني",
    "انا مين", "جامعتي", "كليتي", "مشاريعي", "مهاراتي", "بورتفوليو", "حسابي", "ايميلي", "رقمي",
    # Personal tasks, quizzes, exams, reminders, expenses
    "مهامي", "تاسكاتي", "مصاريفي", "تذكيراتي", "منبهاتي", "امتحاناتي", "كويزاتي", "كويزات", "كويز",
    "الامتحانات", "الكويزات", "مواعيدي", "جدولي", "عاداتي", "ادويتي", "خزنتي",
    "فكرني", "ذكرني", "صرفت", "دفعت", "اشتريت", "سجل", "ضيف", "اضف", "احذف", "امسح",
    "عندي", "عليا", "علي", "ورايا", "شغلي", "ليا", "لي", "بتاعي", "بتاعتي", "معايا",
    "بعتلك", "باعتلك", "قولتلك", "قلتلك", "بعته", "بعتها", "ارسمها", "اشرحها", "مبعتش", "مابعتش",
    # Live / time-sensitive queries
    "النهارده", "اليوم", "دلوقتي", "حاليا", "بكره", "امبارح", "الاسبوع", "سعر", "اسعار", "اخبار", "الاخبار", "خبر", "احدث", "عاجل", "طقس",
    "درجه الحراره", "نتيجه ماتش", "متي مباراه", "الساعه كام", "تاريخ اليوم", "http", "www",
    "بيلعب", "انتقل", "انتقال", "نادي", "ماتش", "مباراه", "نتيجه", "الدوري", "بطوله", "رييس", "اصدار", "دولار", "ذهب", "دهب", "بيتكوين",
    # Files, PDFs, devices
    "فولدر", "مجلد", "ملف", "ملفات", "pdf", "excel", "لابتوب", "اللاب", "كمبيوتر", "موبايلي", "موبايل", "جوا",
    # English personal / live markers
    "my", "about me", "who am i", "my profile", "my university", "my quiz", "my quizzes", "my exam",
    "my exams", "remind", "today", "now", "tomorrow", "yesterday", "weather", "price", "news",
    "latest", "current", "currently", "breaking", "transfer", "match", "score", "release", "ceo", "president",
}

# Answers containing personal state references or user-specific facts must NEVER be shared across users
PERSONAL_ANSWER_LEAKS = (
    "سجلتلك", "ضفتلك", "مهامك", "مصروفك", "مصاريفك", "تذكيرك", "تذكيراتك",
    "ذاكرتي عنك", "حفظت في ذاكرتي", "قائمه مهامك", "اختصارك", "/pc", "/phone", "مربوط",
    "ملفك الذكي", "كويزاتك", "امتحاناتك", "جدولك", "مسجله ليك", "مسجل ليك", "انت طالب",
    "انت محمد", "من بني سويف", "جامعه الاسكندريه", "تم التنفيذ", "لخبطتني", "اسف",
)

# Regex catching Arabic first-person possessive/object cues & follow-up references
_PERSONAL_QUERY_RE = re.compile(
    r"(?:\b(?:عني|عليا|ورايا|عندي|معايا|بعتلك|باعتلك|قلتلك|قولتلك|مبعتش|مابعتش|ملفي|بياناتي|جامعتي|كليتي|كويزاتي|امتحاناتي|مواعيدي|جدولي)\b"
    r"|(?:\bتعرف\s+(?:ايه|اي|إيه|ماذا)\s+عني\b)"
    r"|(?:\b(?:ايه|اي|إيه)\s+ال(?:كويزات|امتحانات|مهام|تذكيرات|مواعيد)\b))",
    re.IGNORECASE,
)

STOPWORDS = {
    "من", "في", "علي", "على", "الي", "الى", "عن", "مع", "هو", "هي", "هم", "انا", "انت",
    "ده", "دي", "دول", "اللي", "ايه", "اي", "ما", "ماذا", "هل", "لو", "او", "و", "ف", "ب", "ل",
    "ازاي", "كيف", "ممكن", "عايز", "عاوز", "محتاج", "اعرف", "قولي", "قلي", "تقولي", "تقلي", "فهمني", "عرفني",
    "شرح", "اشرح", "اشرحلي", "يعني", "عشان", "علشان", "كدا", "كده", "طيب", "بص", "يا",
    "the", "is", "are", "in", "on", "to", "for", "of", "and", "or", "what", "how", "can", "you",
}


def normalize_text(text: str) -> str:
    """Normalize Arabic/English text for deterministic NLU & fast FTS matching."""
    if not text:
        return ""
    s = text.translate(_ARABIC_DIGITS).strip().lower()
    s = _DIACRITICS_RE.sub("", s)
    s = re.sub("[أإآ]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = _PUNCT_RE.sub(" ", s)
    return " ".join(s.split())


def light_stem_token(word: str) -> str:
    """Light Arabic prefix stemmer ('القهوه' -> 'قهوه', 'بالشغل' -> 'شغل') for higher recall."""
    if len(word) >= 5 and word.startswith(("وال", "بال", "كال", "فال")):
        return word[3:]
    if len(word) >= 4 and word.startswith("ال"):
        return word[2:]
    if len(word) >= 5 and word.startswith((" لل", "لل")):
        return word[2:]
    return word


def extract_meaningful_tokens(norm_text: str) -> set[str]:
    """Extract normalized, stemmed content tokens excluding stopwords."""
    tokens: set[str] = set()
    for w in norm_text.split():
        if len(w) < 2 or w in STOPWORDS:
            continue
        stemmed = light_stem_token(w)
        if len(stemmed) >= 2 and stemmed not in STOPWORDS:
            tokens.add(stemmed)
    return tokens


def is_personal_or_contextual_query(raw_text: str) -> bool:
    """Return True if the query refers to the user's personal state, memory, files, or prior chat context."""
    norm = normalize_text(raw_text)
    if not norm:
        return True
    if _PERSONAL_QUERY_RE.search(norm):
        return True
    words = set(norm.split())
    for marker in NON_CACHEABLE_MARKERS:
        if " " in marker:
            if marker in norm:
                return True
        elif marker in words:
            return True
    for w in words:
        if w.startswith(("فكرن", "ذكرن", "مهام", "مصاريف", "تذكيرات", "اسمي", "تاسك", "كويز", "امتحان", "بيانات", "مواعيد")):
            return True
    return False


def is_cacheable_general_query(raw_text: str) -> bool:
    """Verify query is a general knowledge/how-to/advice question safe for collective KB."""
    stripped = raw_text.strip()
    if len(stripped) < 8 or len(stripped) > 350:
        return False
    if is_personal_or_contextual_query(stripped):
        return False
    norm = normalize_text(stripped)
    return len(extract_meaningful_tokens(norm)) >= 2


def sanitize_and_validate_qa(
    raw_query: str, raw_answer: str, user_first_name: str = ""
) -> tuple[bool, str, int]:
    """Scrub personal names/PII from Gemini's answer and compute TTL in days.
    Returns (is_safe, clean_answer, ttl_days)."""
    if not is_cacheable_general_query(raw_query):
        return False, "", 0
    if not raw_answer or len(raw_answer.strip()) < 15 or len(raw_answer.strip()) > 3000:
        return False, "", 0

    cleaned = raw_answer.strip()

    # Strip user's first name if Gemini addressed them directly ("أهلاً يا أحمد، " / "يا أحمد ")
    if user_first_name and len(user_first_name.strip()) >= 2:
        fname = re.escape(user_first_name.strip())
        cleaned = re.sub(rf"(?:يا\s+{fname}\s*[،,!؟\-]*\s*)", "", cleaned, flags=re.IGNORECASE)
        if normalize_text(user_first_name) in normalize_text(cleaned).split():
            return False, "", 0

    # Block PII, handles, record IDs, or personal state leaks
    if _EMAIL_RE.search(cleaned) or _PHONE_RE.search(cleaned) or _HANDLE_OR_ID_RE.search(cleaned):
        return False, "", 0

    norm_ans = normalize_text(cleaned)
    for leak in PERSONAL_ANSWER_LEAKS:
        if leak in norm_ans:
            return False, "", 0

    # Shorter TTL (30d) if answer mentions specific years; 120d for evergreen knowledge
    ttl_days = 30 if re.search(r"\b202[4-9]\b", cleaned) else 120
    return True, cleaned.strip(), ttl_days
