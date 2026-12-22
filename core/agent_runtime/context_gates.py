"""Precision relevance gates for modular prompt assembly and dynamic context injection.
Prevents prompt bloat and cross-topic distraction by injecting domain playbooks,
web sessions, active PDFs, and long profiles ONLY when relevant to the user's message.
"""
from __future__ import annotations

import re
from typing import Any

from core.tool_router import is_chat_proposal_draft_request
from core.tool_router_context import extract_domains_from_history, is_context_dependent_followup
from knowledge.text_utils import extract_meaningful_tokens, normalize_text

_PROMPT_DOMAIN_CUES: dict[str, tuple[str, ...]] = {
    "phone_hw": (
        "موبايل", "فون", "تليفون", "هاتف", "شاشه", "كشاف", "فلاش", "صامت", "هزاز",
        "تطبيق", "برنامج", "ابلكيشن", "لعبه", "بلاي", "واتس", "خرائط", "مابس", "يوتيوب",
        "اتصل", "رن علي", "انسخ", "حافظه", "هزه", "بطاريه", "شحن", "اقفل الشاشه", "قفل الشاشه",
        "تركيز", "سكرتير", "ملاحظه", "ملاحظات", "نوت", "نوته", "نوتس", "قائمه", "ليست",
        "فيسبوك", "انستجرام", "انستا", "تليجرام", "تيليجرام", "ماسنجر", "تيك توك", "تيكتوك",
        "سبوتيفاي", "انغامي", "اوبر", "كريم", "طلبات", "انستاباي", "كروم",
        "سكرين", "اسكرين", "زرار", "احداثيات", "واجهة", "ملفات", "ملفاتي", "التنزيلات", "داونلود",
        "رسايل", "رسائل", "اس ام اس", "sms", "جهات الاتصال", "ماكرو", "اضغط", "انقر", "اتمته", "ف الخلفيه", "في الخلفيه",
        "افتح ", "خش الموبايل", "شوف الموبايل", "ابحث انت", "دور انت",
        "phone", "app", "open ", "flash", "silent", "lock", "battery", "whatsapp", "telegram",
        "instagram", "tiktok", "spotify", "youtube", "maps", "note", "notes", "screenshot",
        "files", "downloads", "contacts", "macro", "automate",
    ),
    "alarms": (
        "منبه", "منبهات", "فكرن", "تفكرن", "ذكرن", "تذكرن", "نبهن", "تنبهن", "تذكير", "مؤقت", "تايمر",
        "صحيني", "اصحى", "اصحي", "ميعاد", "معاد", "موعد", "مواعيد", "ملخص الصبح",
        "في الشات", "ف الشات", "شوف المنبه", "alarm", "alarms", "timer", "remind", "wake", "briefing",
    ),
    "web": (
        "http://", "https://", "www.", "موقع", "لينك", "رابط", "مستقل", "خمسات", "فايفر",
        "كفيل", "نفذلي", "بحر", "فريلانسر", "اب وورك", "ابورك", "لينكدان", "لينكد", "وظف",
        "قدملي", "تقديم", "تقديمات", "تقديماتي", "قدمت", "بروبوزال", "ابعت عرض", "عرض احترافي",
        "فريلانس", "شغل", "جيج", "وظيفه", "وظائف", "مشروع", "مشاريع", "فرصه", "فرص",
        "سجل دخول", "تسجيل دخول", "تسجيل الدخول", "سجلني", "بورتفوليو", "بروتفوليو", "معرض الاعمال",
        "داشبورد", "لوحه التحكم", "لوحة التحكم", "ادمن", "اداره", "الاداره", "المنتجات", "الطلبات", "حسابي", "الاعدادات", "اضغط", "دوس", "ضيف منتج", "عدل السعر",
        "سكرين", "اسكرين", "سكرين شوت", "اسكرين شوت", "لقطة شاشة", "لقطه شاشه", "صور الموقع", "صور الصفحه", "صور الصفحة", "screenshot",
        "بروفايل", "بروفايلي", "النبذه", "النبذة", "رادار", "تلقائي", "راقبلي", "راقب ",
        "هدف", "اهداف", "الاهداف", "اهدافي", "لو ملقتش", "لو لقيت", "ملقتش", "ملقيتش",
        "ملخص السوق", "تقييم صاحبه", "كارت الموافق", "بحث عميق", "ابحث بعمق", "ابحث في جوجل", "ابحث علي جوجل", "دور علي جوجل",
        "اخبار", "خبر", "عاجل", "احدث", "ماتش", "مباراه", "نتيجه", "اجوان", "سعر", "اسعار", "امازون", "نون", "جوميا",
        "mostaql", "khamsat", "fiverr", "upwork", "wuzzuf", "freelancer", "kafiil", "nafezly",
        "linkedin", "portfolio", "dashboard", "proposal", "apply", "freelance", "radar", "watchdog", "search", "latest", "news",
    ),
    "study": (
        "امتحان", "امتحانات", "مذاكر", "اذاكر", "ذاكر", "محاضر", "جدول", "كويز", "كويزات", "كويزاتي",
        "ميدترم", "فاينل", "اختبار", "بومودورو", "عاده", "عادات", "ستريك", "طالب", "كليه", "جامعه",
        "اجل", "اتاجل", "تاجيل", "quiz", "quizzes", "exam", "exams", "midterm", "final", "pomodoro", "lecture",
    ),
    "documents": (
        "pdf", "excel", "xlsx", "cv", "resume", "سيره ذاتيه", "سي في", "اكسيل", "شيت",
        "ملف", "مستند", "خطاب رسمي", "qr", "كيو ار", "باركود", "تصدير",
        "شيل الجزء", "احذف الجزء", "امسح الجزء", "الجزء ده", "الفقره دي", "بطريقتي", "باسلوبي",
        "بالمصري", "بالعاميه", "عيد صياغ", "spreadsheet", "document", "rewrite", "remove section",
    ),
}

_INTERNAL_STATE_QUERY_CUES: tuple[str, ...] = (
    "اهداف", "الاهداف", "اهدافي", "هدف",
    "مهام", "المهام", "مهامي", "تاسك",
    "تذكير", "تذكيرات", "منبه", "منبهات",
    "عادات", "عاداتي", "مصاريف", "مصاريفي",
    "امتحان", "امتحانات", "جدولي", "رادار", "مراقبات",
    "goals", "tasks", "reminders", "alarms", "habits", "radar",
)

_EXPLICIT_WEB_REFERENCE_CUES: tuple[str, ...] = (
    "http://", "https://", "www.", ".com", ".net", ".org", ".io",
    "موقع", "صفحه", "صفحة", "رابط", "لينك", "بروفايل", "بورتفوليو", "النبذه", "النبذة",
    "مستقل", "خمسات", "فايفر", "ابوورك", "اب وورك", "وظف", "لينكد", "كفيل", "نفذلي",
    "جوا", "افتح", "ادخل", "اقرا", "اقرأ", "قدّم", "قدملي", "قدم على", "بروبوزال", "فورم",
    "لوحه التحكم", "لوحة التحكم", "ادمن", "اداره", "المنتجات", "الطلبات", "حسابي", "اضغط", "دوس", "عدل", "ضيف منتج",
    "سكرين", "اسكرين", "سكرين شوت", "اسكرين شوت", "لقطة شاشة", "لقطه شاشه", "صور الموقع", "صور الصفحه", "صور الصفحة", "screenshot",
    "mostaql", "khamsat", "fiverr", "upwork", "wuzzuf", "linkedin", "kafiil", "nafezly",
    "portfolio", "profile", "bio", "gigs", "orders", "messages", "dashboard", "admin", "panel", "products", "account", "settings", "page", "site", "link", "url", "apply",
)

_WEB_FOLLOWUP_NAV_CUES: tuple[str, ...] = (
    "اول واحد", "تاني واحد", "التاني", "الاول", "الثاني", "الثالث",
    "المشروع ده", "الوظيفه دي", "الصفحه دي", "اللينك ده", "اضغط", "سجل دخول",
    "سجلني", "تقديم علي ده", "قدم علي ده", "النتائج", "النتايج",
)

_ACTIVE_PDF_CUES: tuple[str, ...] = (
    "pdf", "ملف", "مستند", "شيل", "احذف", "امسح", "عدل", "تعديل", "اضف", "ضيف",
    "الجزء", "القسم", "الفقره", "بطريقتي", "باسلوبي", "بالمصري", "بالعاميه",
    "عيد صياغ", "صياغ", "ارسمها", "لخصه", "لخصها", "تاني", "rewrite", "remove", "section", "edit",
)

_PROFILE_RELEVANCE_CUES: tuple[str, ...] = (
    "عني", "عن نفسي", "انا مين", "تعرف", "بروفايل", "ملفي", "خبرات", "مهارات", "جامع", "كلي",
    "شغل", "وظيف", "مشروع", "مشاريع", "عرض", "بروبوزال", "ايميل", "بريد", "رد علي", "عميل",
    "بورتفوليو", "فورا", "سي في", "سيره ذاتيه", "cv", "resume", "profile", "portfolio",
    "email", "proposal", "cover letter", "freelance", "client", "vora", "linkedin", "github",
)

_CREATIVE_ESCALATION_CUES: tuple[str, ...] = (
    "فيديو", "مونتاج", "لوجو", "شعار", "تصميم", "صمم", "فوتوشوب", "خلفيه", "ارسم", "صوره",
    "design", "logo", "photoshop", "background", "video", "montage", "generate image",
)

_JOB_HISTORY_CUES: tuple[str, ...] = (
    "شغل", "وظيف", "مشروع", "مشاريع", "مستقل", "خمسات", "فايفر", "كفيل", "نفذلي", "بحر",
    "وظف", "فريلانسر", "اب وورك", "ابورك", "تقديم", "قدم", "عرض", "بروبوزال", "فريلانس",
    "mostaql", "upwork", "fiverr", "wuzzuf", "khamsat", "kafiil", "nafezly", "freelancer",
    "job", "apply", "freelance", "gig",
)

_SHORT_NUMBER_RE = re.compile(r"^\s*(?:رقم\s*)?[0-9٠-٩]{1,2}\s*$")


def _is_compound_request(text: str) -> bool:
    """Detect multi-step user requests that benefit from explicit plan-and-execute ordering."""
    t = (text or "").strip().lower()
    if len(t) < 25:
        return False
    action_cues = (
        "ابحث", "دور", "راقب", "قارن", "سجل", "ضيف", "اضف", "فكرني", "ذكرني",
        "منبه", "افتح", "اقفل", "ابعت", "ارسل", "احفظ", "لخص", "اعمل", "حول",
        "search", "watch", "compare", "add", "remind", "alarm", "send", "save",
    )
    hits = sum(1 for kw in action_cues if kw in t)
    has_connector = any(c in t for c in (" و", "،", ",", " وبعدها ", " ثم ", " وبعدين ", " and ", " then "))
    return hits >= 2 and has_connector


def _should_inject_web_session_context(user_query: str) -> bool:
    """Strict OPT-IN relevance gate for `web_session_memory`.
    Returns True ONLY when the user explicitly references a website/URL/section/browsing follow-up,
    preventing stale browsed pages (like Mostaql links) from poisoning unrelated chats or DB queries.
    """
    raw = (user_query or "").strip()
    if not raw:
        return False
    if is_chat_proposal_draft_request(raw):
        return False
    low = raw.lower()
    norm = normalize_text(raw)
    if any(k in low or normalize_text(k) in norm for k in _EXPLICIT_WEB_REFERENCE_CUES):
        return True
    if any(normalize_text(k) in norm or k in low for k in _INTERNAL_STATE_QUERY_CUES):
        return False
    if len(norm) <= 60 and any(normalize_text(k) in norm for k in _WEB_FOLLOWUP_NAV_CUES):
        return True
    if _SHORT_NUMBER_RE.match(raw):
        return True
    return False


def select_prompt_domains(
    user_query: str,
    *,
    has_image: bool = False,
    has_active_web: bool = False,
    has_active_pdf: bool = False,
    recent_history: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Select ONLY the precision domains whose prompt playbooks should be injected for this turn.
    Unlike `detect_tool_domains`, this NEVER falls back to dumping all domains on generic chat,
    while inheriting active domains on short follow-ups/picks (e.g. '2', 'ColorNote', 'لا خليها 8').
    """
    selected: set[str] = set()
    raw = (user_query or "").strip()
    norm = normalize_text(raw)
    low = raw.lower()

    if norm:
        for domain, kws in _PROMPT_DOMAIN_CUES.items():
            if any(normalize_text(kw) in norm or kw in low for kw in kws):
                selected.add(domain)

        if any(normalize_text(k) in norm or k in low for k in _CREATIVE_ESCALATION_CUES):
            selected.add("profile_meta")

        if "http://" in low or "https://" in low:
            selected.add("web")

    if recent_history and (not selected or is_context_dependent_followup(norm, raw)):
        if is_context_dependent_followup(norm, raw):
            inherited = extract_domains_from_history(
                recent_history,
                _PROMPT_DOMAIN_CUES,
                normalize_text,
                max_messages=4,
            )
            selected.update(inherited)

    if has_image:
        selected.update({"phone_hw", "documents"})
    if has_active_web and _should_inject_web_session_context(raw):
        selected.add("web")
    if has_active_pdf and should_inject_active_pdf_context(raw, selected):
        selected.add("documents")

    return selected


def should_inject_active_pdf_context(user_query: str, prompt_domains: set[str]) -> bool:
    """Inject Active PDF context ONLY when documents domain or PDF edit/follow-up cues match."""
    if "documents" in prompt_domains or "study" in prompt_domains:
        return True
    norm = normalize_text(user_query or "")
    low = (user_query or "").lower()
    if not norm:
        return False
    return any(normalize_text(k) in norm or k in low for k in _ACTIVE_PDF_CUES)


def should_inject_smart_profile(
    user_query: str,
    prompt_domains: set[str],
    *,
    has_image: bool = False,
) -> bool:
    """Inject Smart Profile & Migrated Memory when relevant to personal/work/study/image turns."""
    if has_image:
        return True
    if prompt_domains & {"web", "study", "documents", "profile_meta"}:
        return True
    norm = normalize_text(user_query or "")
    low = (user_query or "").lower()
    if not norm:
        return True
    return any(normalize_text(k) in norm or k in low for k in _PROFILE_RELEVANCE_CUES)


def should_inject_applied_jobs(user_query: str) -> bool:
    """Return True when the user query touches freelance/job applications."""
    q_low = (user_query or "").lower()
    return any(kw in q_low for kw in _JOB_HISTORY_CUES)


def select_relevant_user_facts(
    memories: list[dict[str, Any]],
    user_query: str,
    *,
    max_facts: int = 12,
) -> list[dict[str, Any]]:
    """Rank saved User Facts by lexical relevance to `user_query`, capping noise to `max_facts`."""
    if not memories:
        return []
    if len(memories) <= max_facts:
        return list(memories)

    q_tokens = extract_meaningful_tokens(normalize_text(user_query or ""))
    if not q_tokens:
        return list(memories[:max_facts])

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, mem in enumerate(memories):
        fact_tokens = extract_meaningful_tokens(normalize_text(str(mem.get("fact") or "")))
        overlap = len(q_tokens & fact_tokens)
        scored.append((overlap, -idx, mem))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:max_facts]]


__all__ = [
    "_EXPLICIT_WEB_REFERENCE_CUES",
    "_INTERNAL_STATE_QUERY_CUES",
    "_is_compound_request",
    "_should_inject_web_session_context",
    "select_prompt_domains",
    "select_relevant_user_facts",
    "should_inject_active_pdf_context",
    "should_inject_applied_jobs",
    "should_inject_smart_profile",
]
