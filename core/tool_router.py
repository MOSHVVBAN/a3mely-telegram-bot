"""Lightweight zero-API Dynamic Tool Router for A3MELY.
Selects only the relevant subset of tools (typically 6-14 instead of 35+)
based on the user's message intent, reducing Gemini token usage and latency
while improving tool-calling accuracy.
"""
from __future__ import annotations

import re
from typing import Callable, Iterable

# Tool name -> domain group mapping
TOOL_DOMAINS: dict[str, set[str]] = {
    "core": {
        "save_personal_memory",
        "remove_personal_memory",
        "learn_personal_shortcut",
        "add_user_task",
        "list_user_tasks",
        "complete_user_task",
        "delete_user_task",
        "manage_phone_notes",
        "find_installed_phone_apps",
        "recall_semantic_memory",
        "manage_persona_rules",
        "manage_custom_personas",
        "manage_synthesized_skills",
        "web_search",
        "browser_interact",
        "manage_proactive_monitor",
    },
    "finance": {
        "log_expense",
        "get_expense_report",
        "compare_product_prices_egypt",
        "monitor_webpage_or_price",
        "deep_research_web",
    },
    "alarms": {
        "create_reminder",
        "create_daily_reminder",
        "list_active_reminders",
        "cancel_user_reminder",
        "configure_daily_briefing",
        "configure_exam_lead_reminders",
        "set_phone_native_alarm",
        "dismiss_phone_native_alarm",
        "set_phone_native_timer",
        "read_phone_alarms_and_reminders",
        "manage_pc_alarms_and_timers",
    },
    "phone_hw": {
        "update_or_install_phone_app",
        "find_installed_phone_apps",
        "control_phone_screen_or_hardware",
        "launch_phone_app_or_action",
        "copy_to_phone_clipboard",
        "configure_phone_shake_or_find_gps",
        "toggle_smart_secretary_mode",
        "set_phone_native_alarm",
        "dismiss_phone_native_alarm",
        "set_phone_native_timer",
        "read_phone_alarms_and_reminders",
        "manage_phone_notes",
        "analyze_mobile_screen_ui",
        "execute_mobile_ui_macro",
        "manage_phone_local_files",
        "manage_phone_sms_and_contacts",
        "manage_phone_background_tasks",
        "control_phone_media_brightness_and_calendar",
        "control_phone_screen_ui",
        "manage_autonomous_goal",
        "find_installed_pc_apps",
        "launch_or_close_pc_app",
        "manage_pc_alarms_and_timers",
        "control_pc_media_notes_and_study",
    },
    "phone_security": {
        "take_remote_phone_photo",
        "toggle_phone_anti_theft",
        "control_phone_screen_or_hardware",
        "configure_phone_shake_or_find_gps",
    },
    "pc_control": {
        "inspect_pc_screen_copilot",
        "search_or_fetch_pc_workspace_files",
        "control_pc_session_and_power",
        "activate_unified_focus_mode",
        "send_instant_drop_to_pc",
        "find_installed_pc_apps",
        "launch_or_close_pc_app",
        "browse_or_open_website_smart",
        "manage_pc_alarms_and_timers",
        "control_pc_media_notes_and_study",
    },
    "google": {
        "schedule_google_meet",
        "send_or_draft_gmail",
        "check_unread_gmail",
    },
    "web": {
        "web_search",
        "read_webpage",
        "deep_research_web",
        "browse_website_via_phone",
        "browse_or_open_website_smart",
        "evaluate_job_opportunity",
        "list_applied_jobs",
        "monitor_webpage_or_price",
        "compare_product_prices_egypt",
        "manage_scheduled_web_workflow",
        "browse_website_securely",
        "secure_website_login_and_read",
        "browser_interact",
        "manage_proactive_monitor",
        "manage_freelance_radar",
        "manage_autonomous_goal",
    },
    "study": {
        "create_interactive_telegram_quiz",
        "save_exam_schedule",
        "update_exam_or_quiz",
        "delete_exam_or_quiz",
        "configure_exam_lead_reminders",
        "list_upcoming_exams",
        "submit_web_form_and_read",
        "start_pomodoro_timer",
        "stop_pomodoro_timer",
        "manage_user_habits",
        "add_user_habit",
        "activate_unified_focus_mode",
        "control_pc_media_notes_and_study",
        "manage_pc_alarms_and_timers",
    },
    "documents": {
        "generate_excel_or_pdf_file",
        "edit_or_rewrite_recent_pdf",
        "generate_ats_cv_pdf",
        "generate_formal_letter_pdf",
        "create_qr_code",
        "find_installed_phone_apps",
        "find_installed_pc_apps",
    },
    "health_vault": {
        "add_user_medication",
        "save_to_personal_vault",
        "manage_phone_notes",
        "find_installed_phone_apps",
        "set_phone_native_alarm",
        "manage_pc_alarms_and_timers",
        "control_pc_media_notes_and_study",
    },
    "islamic": {
        "get_islamic_prayer_times",
        "get_islamic_azkar",
        "get_islamic_hadith",
        "get_quran_surah_text",
        "configure_islamic_chat_azkar",
    },
    "profile_meta": {
        "save_my_smart_profile",
        "get_smart_profile_summary",
        "manage_persona_rules",
        "manage_custom_personas",
        "manage_synthesized_skills",
        "escalate_request_to_team",
    },
}

# Keyword triggers per domain (Arabic normalized + English lowercase)
_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "finance": (
        "مصروف", "مصاريف", "صرفت", "دفعت", "اشتريت", "سعر", "اسعار", "ارخص",
        "فاتور", "حساب", "ميزاني", "فلوس", "جنيه", "دولار", "ريال", "شراء",
        "راقب", "عروض", "امازون", "نون", "جوميا", "بي تك", "تحت", "اقل من", "نزل عن", "expense", "price", "budget", "buy",
    ),
    "alarms": (
        "منبه", "منبهات", "فكرن", "تفكرن", "ذكرن", "تذكرن", "نبهن", "تنبهن", "تذكير", "مؤقت", "تايمر", "اصح", "صحي",
        "ميعاد", "معاد", "موعد", "مواعيد", "الساعه", "ساعه", "دقيقه", "بكره", "يومين", "ايام", "قبل كل", "يوميا", "ملخص الصبح",
        "كويز", "كويزات", "امتحان", "امتحانات", "عليا", "ورايا", "حدث", "عدل", "اجل", "اتاجل", "الغي", "امسح", "احذف", "اقفل المنبه", "اقفل كل المنبهات",
        "في الشات", "ف الشات", "ابعتلي", "ابعتهولي", "برضو", "هيشتغل", "شوف المنبه",
        "alarm", "alarms", "timer", "remind", "notify", "wake", "briefing", "deadline", "schedule", "reschedule", "postpone", "before", "dismiss",
    ),
    "phone_hw": (
        "موبايل", "فون", "تليفون", "هاتف", "شاشه", "كشاف", "فلاش", "صامت",
        "هزاز", "صوت", "تطبيق", "برنامج", "ابلكيشن", "لعبه", "بلاي", "واتس", "خرائط",
        "مابس", "يوتيوب", "اتصل", "رن", "انسخ", "حافظه", "هزه", "بطاريه",
        "شحن", "اقفل", "افتح", "قفل", "تركيز", "سكرتير", "انطق", "قول",
        "ملاحظه", "ملاحظات", "نوت", "نوته", "نوتس", "قائمه", "ليست", "اكتب", "دون",
        "شات", "محادثه", "فيس", "فيسبوك", "انستا", "انستجرام", "تليجرام", "تيليجرام",
        "ماسنجر", "تيك توك", "تيكتوك", "سبوتيفاي", "انغامي", "امازون", "نون", "جوميا",
        "اوبر", "كريم", "طلبات", "انستاباي", "سناب", "تويتر", "لينكد", "ديسكورد", "كروم",
        "منبه", "منبهات", "الساعه", "خش الموبايل", "شوف الموبايل", "ابحث انت", "دور انت",
        "سكرين", "اسكرين", "زرار", "احداثيات", "واجهة", "الشاشه",
        "ملفات", "ملفاتي", "التنزيلات", "داونلود", "مستندات", "ابعت الملف", "شارك الملف",
        "رسايل", "رسائل", "اس ام اس", "sms", "جهات الاتصال", "الارقام", "رقم ", "ابعت رساله",
        "ماكرو", "اضغط", "انقر", "اتمته", "أتمتة", "في الخلفيه", "ف الخلفيه", "مهمه خلفيه", "نفذ لوحدك",
        "phone", "app", "open", "flash", "silent", "lock", "unlock", "battery", "whatsapp",
        "telegram", "facebook", "instagram", "tiktok", "spotify", "youtube", "maps", "alarm",
        "clock", "note", "notes", "notepad", "keep", "list", "screenshot", "screen", "button",
        "files", "downloads", "documents", "contacts", "macro", "tap", "type", "swipe", "background", "automate",
    ),
    "phone_security": (
        "كاميرا", "صورني", "سيلفي", "سرقه", "حمايه", "امان", "لوكيشن", "مكان موبايلي",
        "موقع موبايلي", "ضاع", "مسروق", "camera", "selfie", "photo", "anti", "theft", "gps", "locate",
    ),
    "pc_control": (
        "لاب", "اللاب", "لابتوب", "اللابتوب", "كمبيوتر", "الكمبيوتر", "بي سي", "ويندوز",
        "شاشه اللاب", "شاشه الكمبيوتر", "ملفات اللاب", "ملفات الكمبيوتر", "ملفات شغلي",
        "اقفل اللاب", "قفل اللاب", "اطفي اللاب", "سليب", "شات داون", "وضع التركيز", "وضع المذاكره",
        "مراقب الحافظه", "حافظه اللاب", "نزله علي اللاب", "ابعته للاب", "لللاب", "للكمبيوتر",
        "برامج اللاب", "برامج الكمبيوتر", "تطبيقات اللاب", "تطبيقات الكمبيوتر", "النوافذ المفتوحه",
        "اعلي الصوت", "وطي الصوت", "اكتم الصوت", "وقف الفيديو", "شغل الاغنيه",
        "ايرور", "في اس كود", "vscode", "vs code", "فوتوشوب", "بريمير", "ستيم", "باي تشارم",
        "laptop", "pc", "windows", "desktop", "shutdown", "sleep", "lock screen",
        "focus mode", "workspace", "instant drop", "clipboard", "volume", "mute",
    ),
    "google": (
        "جيميل", "ايميل", "بريد", "رسائل", "جوجل ميت", "ميت", "اجتماع", "ميتنج",
        "تقويم", "كالندر", "gmail", "email", "mail", "meet", "calendar", "meeting",
    ),
    "web": (
        "http://", "https://", "www.", "موقع", "لينك", "رابط", "ابحث", "بحث", "دور",
        "مستقل", "خمسات", "فايفر", "كفيل", "نفذلي", "بحر", "فريلانسر", "اب وورك", "ابورك", "لينكدان", "لينكد", "قدم", "قدملي", "تقديم", "تقديمات", "تقديماتي", "قدمت",
        "بروبوزال", "عرض", "ابعت عرض", "فريلانس", "شغل", "جيج",
        "وظيفه", "وظائف", "مشروع", "مشاريع", "خدمه", "خدمات", "فرصه", "فرص", "وظف", "ووظف", "وظفني",
        "سجل دخول", "تسجيل دخول", "تسجيل الدخول", "سجلني", "دخول", "خروج", "بوابه", "صفحه", "مقال", "اخبار", "خبر", "جوجل", "شوفلي", "تابع", "راقب",
        "بورتفوليو", "بروتفوليو", "معرض الاعمال", "معرض", "داشبورد", "لوحه التحكم", "لوحة التحكم", "الاداره", "اداره", "ادمن", "المنتجات", "منتجات", "ادخل علي", "خش علي", "اضغط علي", "حسابي", "بروفايل", "بروفايلي", "الرسايل", "الطلبات", "ارباحي", "جوا", "اللي جوا",
        "سكرين", "اسكرين", "سكرين شوت", "اسكرين شوت", "لقطه شاشه", "صور الموقع", "صور الصفحه", "screenshot",
        "نبذه", "النبذه", "وصف", "الوصف", "مكتوب", "مكتوبه", "المكتوب", "المكتوبه", "مهارات", "مهاراتي", "اقرا",
        "جدول يومي", "كل يوم ادخل", "رادار", "تلقائي", "من غير ما ترجعلي", "بدون ما ترجعلي", "ميرجعليش", "اول ما يتوفر", "اول ما ينزل", "فرص قويه",
        "هدف", "اهداف", "الاهداف", "اهدافي", "مهام", "المهام", "مهامي", "راقبلي", "لو ملقتش", "لو لقيت", "ملقتش", "ملقيتش",
        "ملخص السوق", "تقييم صاحبه", "كارت الموافق", "بحث عميق", "ابحث بعمق", "قارن", "مقارنه", "دراسه", "تحليل السوق", "اسعار السوق", "احدث", "مصادر",
        "عاجل", "الجديد", "التطورات", "بيلعب فين", "انتقل", "انتقال", "نادي", "ماتش", "مباراه", "نتيجه", "الدوري", "بطوله", "رييس", "اصدار", "دولار", "ذهب", "دهب", "بيتكوين", "طقس",
        "search", "web", "site", "url", "login", "sign in", "logout", "captcha", "cloudflare", "كابتشا", "التحقق", "تحقق امني", "admin", "panel", "products", "catalog", "store", "deep research", "research", "compare", "comparison", "market", "article", "latest", "summary", "news", "breaking", "current", "transfer", "match", "score", "release", "ceo", "president", "weather",
        "portfolio", "dashboard", "orders", "inbox", "messages", "earnings", "seller", "about", "bio", "description", "skills", "projects",
        "mostaql", "khamsat", "fiverr", "upwork", "wuzzuf", "freelancer", "kafiil", "nafezly", "bahr", "indeed", "bayt", "linkedin", "apply", "applied", "proposal", "job", "gig", "gigs", "autopilot", "goals",
    ),
    "study": (
        "امتحان", "امتحانات", "مذاكر", "اذاكر", "ذاكر", "محاضر", "جدول", "كويز", "كويزات", "كويزاتي",
        "ميدترم", "فاينل", "اختبار", "اسئله", "مواعيد", "عليا", "ورايا",
        "حدث", "تحديث", "عدل", "تعديل", "اجل", "اتاجل", "تاجيل", "خليه", "الاسبوع", "الغي", "امسح",
        "بروبابيلتي", "احتمالات", "احصاء", "داتابيز", "قواعد البيانات", "سوفتوير", "برمجيات", "شبكات",
        "بومودورو", "عاده", "عادات", "ستريك", "طالب", "كليه", "جامعه", "ماده", "تخصص",
        "quiz", "quizzes", "exam", "exams", "midterm", "final", "study", "pomodoro", "habit", "streak", "lecture",
        "probability", "statistics", "database", "software", "reschedule", "postpone",
    ),
    "documents": (
        "pdf", "excel", "xlsx", "cv", "resume", "سيره ذاتيه", "سي في", "اكسيل",
        "شيت", "ملف", "تقرير", "خطاب", "ورقه", "مستند", "qr", "كيو ار", "باركود",
        "تصدير", "صمم", "ارسم", "ارسمها", "رسم", "مخطط",
        "شيل الجزء", "احذف الجزء", "امسح الجزء", "الجزء ده", "الفقره دي", "بطريقتي", "باسلوبي", "بالمصري", "بالعاميه", "عيد صياغ",
        "letter", "report", "spreadsheet", "document", "schema", "diagram", "erd", "draw", "guide", "rewrite", "remove section",
    ),
    "health_vault": (
        "دوا", "دواء", "ادويه", "روشت", "جرع", "حبوب", "مضاد", "علاج", "طبيب",
        "دكتور", "صيدلي", "خزن", "احفظ", "محفظه", "ملاحظه", "ملاحظات", "نوت", "نوته", "نوتس", "قائمه", "ليست", "اكتب", "دون",
        "medicine", "pill", "prescription", "vault", "note", "notes", "notepad", "list",
    ),
    "islamic": (
        "صلاه", "الصلاه", "اذان", "مواقيت", "اذكار", "ذكر", "حديث", "قران", "سوره",
        "فجر", "ظهر", "عصر", "مغرب", "عشاء", "سبحه", "تسبيح", "prayer", "quran", "azkar", "hadith",
    ),
    "profile_meta": (
        "فيديو", "لوجو", "تصميم", "صمم", "فوتوشوب", "خلفيه", "ارسم", "صوره",
        "ملفي", "بروفايل", "شخصي", "عن نفسي", "عني", "بياناتي", "معلوماتي", "جامعتي", "كليتي",
        "انا مين", "تعرف", "بحب", "شغال", "بشتغل",
        "قواعدي", "قواعد شخصيتي", "اسلوبي", "تفضيلاتي", "عادات", "ذاكرتي", "لخص يومي", "احلام البوت",
        "شخصيه", "الشخصيه", "شخصيات", "برسونالتي", "وضع", "مود", "فعل شخصيه", "مستشار", "مدرب", "باحث", "مهندس برمجيات", "الوضع العادي",
        "design", "logo", "photoshop", "background", "profile", "video", "about me", "who am i", "university",
        "persona", "personas", "custom gpt", "mode", "rules", "preferences", "consolidate",
    ),
}

_FOLLOWUP_CUES = (
    "مبعتش", "مابعتش", "مرسلتش", "منفذتش", "بعتلك", "باعتلك",
    "ارسمها", "اشرحها", "ابعتها", "اعملها", "تاني", "مره تانيه", "نفسه", "نفسها",
    "برضو", "كمان", "ابعتلي", "ابحث انت", "دور انت", "شوفه", "شوفها", "في الشات", "ف الشات",
)


def _normalize_for_routing(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    s = re.sub(r"[\u064b-\u065f\u0670]", "", s)
    return s


def detect_tool_domains(
    user_message: str,
    has_media: bool = False,
    recent_history: Iterable[dict] | None = None,
) -> set[str]:
    """Return the minimal relevant set of tool domains for the given user request,
    inheriting active domain(s) from `recent_history` on follow-ups & corrections."""
    from core.tool_router_context import (
        extract_domains_from_history,
        is_context_dependent_followup,
        is_pure_chitchat_or_knowledge_question,
    )

    selected: set[str] = {"core", "profile_meta"}
    if has_media:
        # Vision / audio / document requests often chain alarms, expenses, study, health, vault, and documents
        selected.update({"alarms", "finance", "study", "documents", "health_vault", "phone_hw"})

    norm = _normalize_for_routing(user_message)
    if not norm:
        return selected | {"web", "alarms", "phone_hw"}

    matched_any = False
    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if any(kw in norm for kw in keywords):
            selected.add(domain)
            matched_any = True

    # Conditional project/opportunity monitoring + time cues (e.g. "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي، غير كده فكرني بكره الصبح")
    # MUST activate BOTH `web` (manage_autonomous_goal + manage_freelance_radar) AND `alarms` so the LLM chooses conditional monitoring, not a blind daily alarm!
    _proj_cues = ("مشاريع", "مشروع", "شغل", "فريلانس", "فرص", "فرصه", "وظيفه", "وظائف", "لقيت", "ملقتش", "ملقيتش", "مراقب", "راقب")
    _cond_time_cues = ("لو ", "اذا", "ملقتش", "ملقيتش", "غير كده", "الا لو", "بلاش", "بكره", "النهارده", "فكرني")
    if any(p in norm for p in _proj_cues) and any(c in norm for c in _cond_time_cues):
        selected.update({"web", "alarms"})
        matched_any = True

    # Context-Aware History Inheritance: follow-ups, corrections, and pronouns inherit EXACT active domains
    is_followup = is_context_dependent_followup(norm, user_message)
    inherited_from_history: set[str] = set()
    if recent_history and (is_followup or not matched_any):
        inherited_from_history = extract_domains_from_history(
            recent_history, _DOMAIN_KEYWORDS, _normalize_for_routing
        )
        if inherited_from_history:
            selected.update(inherited_from_history)
            matched_any = True

    # Legacy/no-history follow-up safety net when explicit follow-up cues appear without history context
    if not inherited_from_history and any(cue in norm for cue in _FOLLOWUP_CUES):
        selected.update({"documents", "alarms", "study", "phone_hw", "web"})
        matched_any = True

    # If still no domain matched: keep pure conceptual/chit-chat LEAN (`core` already has web_search + memory + tasks),
    # otherwise include a compact general action set so ambiguous prompts can still execute tools.
    if not matched_any:
        if is_pure_chitchat_or_knowledge_question(norm):
            selected = {"core"}
        else:
            selected.update({"web", "alarms", "phone_hw", "documents"})

    # URLs always activate web + finance watchdog
    if "http://" in norm or "https://" in norm:
        selected.update({"web", "finance"})

    return selected


_CHAT_DRAFT_CUES: tuple[str, ...] = (
    "اكتبلي عرض",
    "اكتب عرض",
    "صيغلي عرض",
    "صيغ عرض",
    "جهزلي عرض",
    "جهز عرض",
    "اكتبلي بروبوزال",
    "اكتب بروبوزال",
    "صيغلي بروبوزال",
    "اكتبلي رساله تقديم",
    "اكتب رساله تقديم",
    "اكتبلي خطاب تقديم",
    "اكتبلي كفر ليتر",
    "write a proposal",
    "draft a proposal",
    "write a cover letter",
    "draft a cover letter",
)

_LIVE_SITE_ACTION_CUES: tuple[str, ...] = (
    "http://",
    "https://",
    "www.",
    "افتح الموقع",
    "افتح مستقل",
    "ادخل مستقل",
    "ادخل علي مستقل",
    "افتح خمسات",
    "ادخل خمسات",
    "افتح ابوورك",
    "افتح فايفر",
    "من الموبايل",
    "على الموبايل",
    "علي الموبايل",
    "ابعته علي",
    "ارفعه علي",
    "قدملي علي مستقل",
    "قدملي علي خمسات",
    "قدملي علي ابوورك",
    "قدملي علي فايفر",
    "قدملي علي الموقع",
    "كارت الموافق",
    "بطاقه التاكيد",
    "اضغط تقديم",
    "open website",
    "submit on",
)


def is_chat_proposal_draft_request(user_message: str) -> bool:
    """Return True when the user asks to WRITE/DRAFT a proposal in chat without giving a URL
    or asking to open/submit on a live website via the phone browser."""
    raw = (user_message or "").strip()
    if not raw:
        return False
    norm = _normalize_for_routing(raw)
    low = raw.lower()
    if not any(c in norm or c in low for c in _CHAT_DRAFT_CUES):
        return False
    if any(c in norm or c in low for c in _LIVE_SITE_ACTION_CUES):
        return False
    return True


def filter_tools_for_message(
    all_tools: Iterable[Callable],
    user_message: str = "",
    has_media: bool = False,
    extra_domains: Iterable[str] | None = None,
    recent_history: Iterable[dict] | None = None,
) -> list[Callable]:
    """Filter full tool list down to only relevant domains (fallback to all if message is empty)."""
    tools_list = list(all_tools)
    if not user_message.strip() and not has_media:
        return tools_list

    domains = detect_tool_domains(user_message, has_media=has_media, recent_history=recent_history)
    if extra_domains:
        domains.update(extra_domains)
    allowed_names: set[str] = set()
    known_names: set[str] = set()
    for d_name, names in TOOL_DOMAINS.items():
        known_names.update(names)
        if d_name in domains:
            allowed_names.update(names)

    # Pure chat proposal drafting (e.g. "اكتبلي عرض احترافي أقدمه على مشروع...") MUST write directly in chat
    # and NEVER open the user's phone browser or phone apps!
    if is_chat_proposal_draft_request(user_message):
        allowed_names.difference_update({
            "browse_website_via_phone",
            "browse_or_open_website_smart",
            "launch_phone_app_or_action",
            "manage_phone_notes",
        })

    # Always keep any newly registered unknown tools so nothing is ever silently dropped
    filtered = [
        fn
        for fn in tools_list
        if getattr(fn, "__name__", "") in allowed_names
        or getattr(fn, "__name__", "") not in known_names
    ]
    return filtered or tools_list
