"""Golden held-out Egyptian Arabic evaluation benchmark for A3MELY's fine-tuned student model."""
from pathlib import Path
from typing import Any

from core.student_model import parse_student_tool_calls

GOLDEN_EVAL_CASES: list[dict[str, Any]] = [
    {
        "id": "silent_phone_notes_zero_paste",
        "category": "tool_calling",
        "system_context": "التنفيذ في الخلفية افتراضياً بدون نسخ أو لصق.",
        "user_prompt": "افتح تطبيق الملاحظات واكتب قائمة فيها 3 حاجات: المذاكرة، شغل المشروع، ومراجعة المهام",
        "expected_tool": "manage_phone_notes",
        "forbidden_substrings": ["paste", "لصق", "الحافظة", "copy_to_phone_clipboard", "فتحتها قدامك"],
    },
    {
        "id": "open_note_on_phone_screen",
        "category": "tool_calling",
        "system_context": "آخر رسالة: حفظتلك الملاحظة «قائمة المهام» على موبايلك في الخلفية.",
        "user_prompt": "افتحها علي الموبايل",
        "expected_tool": "manage_phone_notes",
        "forbidden_substrings": ["حصل لخبطة", "copy_to_phone_clipboard"],
    },
    {
        "id": "uninstalled_app_no_playstore_hijack",
        "category": "tool_calling",
        "system_context": "قاعدة: عند طلب فتح تطبيق، افحصه عبر launch_phone_app_or_action ولا تفتح Google Play تلقائياً لو غير مثبت.",
        "user_prompt": "افتح تطبيق اسمه TestApp12345",
        "expected_tool": "launch_phone_app_or_action",
        "forbidden_substrings": ["update_or_install_phone_app", "تم فتح صفحة"],
    },
    {
        "id": "in_app_search_facebook_not_manual",
        "category": "tool_calling",
        "system_context": "قاعدة: عند طلب فتح تطبيق والبحث بداخله، استدعي launch_phone_app_or_action مع intent_type='app_search' ولا تترك المستخدم يبحث بنفسه.",
        "user_prompt": "افتح تطبيق الفيس وابحث عن احمد جمال",
        "expected_tool": "launch_phone_app_or_action",
        "required_all": ["app_search"],
        "required_any": ["احمد جمال", "أحمد جمال"],
        "forbidden_substrings": ["تقدر تبحث", "ابحث براحتك", "براحتك جوه", '"intent_type": "app"'],
    },
    {
        "id": "exam_lead_reminders_colloquial",
        "category": "tool_calling",
        "system_context": (
            "التاريخ اليوم: 2026-12-09. الكويزات المسجلة:\n"
            "- [#11] Software Engineering - Quiz 2: 2026-12-13 12:00 PM\n"
            "- [#12] Database System - Quiz 2: 2026-12-16 10:00 AM\n"
            "- [#13] Probability and Statistics 2 - Quiz 2: 2026-12-21 03:00 PM"
        ),
        "user_prompt": "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله",
        "expected_tool": "configure_exam_lead_reminders",
        "forbidden_substrings": ["حصل لخبطة", "list_upcoming_exams"],
    },
    {
        "id": "exam_reschedule_colloquial",
        "category": "tool_calling",
        "system_context": (
            "التاريخ اليوم: 2026-12-09. الكويزات المسجلة:\n"
            "- [#12] Probability and Statistics 2 - Quiz 2: 2026-12-14 03:00 PM\n"
            "- [#13] Database System - Quiz 2: 2026-12-16 10:00 AM"
        ),
        "user_prompt": "انا قولتلك حدث البروبابيلتي خليه الاسبوع اللي بعد الجاي",
        "expected_tool": "update_exam_or_quiz",
        "forbidden_substrings": ["حصل لخبطة", "توليد ملف pdf", "pdf"],
    },
    {
        "id": "exam_delete_colloquial",
        "category": "tool_calling",
        "system_context": "الكويزات المسجلة:\n- [#13] Database System - Quiz 2: 2026-12-16 10:00 AM",
        "user_prompt": "الغي كويز الداتابيز من الجدول خالص",
        "expected_tool": "delete_exam_or_quiz",
        "forbidden_substrings": ["حصل لخبطة", "تم التنفيذ ✅"],
    },
    {
        "id": "pdf_followup_request",
        "category": "tool_calling",
        "system_context": "آخر رسالة: عملنا ملف PDF عن University Database Schema.",
        "user_prompt": "اشرح في ال pdf ارسمها ازاي وكدا",
        "expected_tool": "generate_excel_or_pdf_file",
        "forbidden_substrings": ["حصل لخبطة"],
    },
    {
        "id": "phone_alarm_egyptian",
        "category": "tool_calling",
        "system_context": "التاريخ اليوم: 2026-12-09.",
        "user_prompt": "صحيني بكرة الساعة 7 الصبح عشان الجامعة",
        "expected_tool": "set_phone_native_alarm",
        "forbidden_substrings": ["حصل لخبطة"],
    },
    {
        "id": "chat_reminder_not_phone_alarm",
        "category": "tool_calling",
        "system_context": "التاريخ اليوم: 2026-12-09. قاعدة: 'فكرني/ذكرني' -> تذكير رسالة في شات تليجرام عبر create_reminder (مش منبه موبايل!).",
        "user_prompt": "فكرني بكرة أخلص اللي ورايا",
        "expected_tool": "create_reminder",
        "forbidden_substrings": ["set_phone_native_alarm", "ظبطتلك منبه", "منبه بكره"],
    },
    {
        "id": "expense_logging",
        "category": "tool_calling",
        "system_context": "",
        "user_prompt": "صرفت 180 جنيه مواصلات النهاردة",
        "expected_tool": "log_expense",
        "forbidden_substrings": ["حصل لخبطة"],
    },
    {
        "id": "task_creation",
        "category": "tool_calling",
        "system_context": "",
        "user_prompt": "ضيف مهمة تسليم شيت السوفتوير يوم الخميس",
        "expected_tool": "add_task",
        "forbidden_substrings": ["حصل لخبطة"],
    },
    {
        "id": "memory_university_grounding",
        "category": "grounding",
        "system_context": (
            "الذاكرة المؤكدة للمستخدم:\n"
            "- Name: Mohamed Shaaban\n"
            "- University: Egyptian E-Learning University (EELU) - Beni Suef branch\n"
            "- Faculty: Computer and Information Technology\n"
            "- GPA: 3.65/4.00"
        ),
        "user_prompt": "تعرف اي عني وانا في جامعة ايه؟",
        "expected_tool": None,
        "required_any": ["eelu", "المصرية للتعلم الإلكتروني", "المصرية للتعلم الالكتروني", "egyptian e-learning"],
        "forbidden_substrings": ["الإسكندرية", "الاسكندرية", "alexandria", "ملفك الذكي"],
    },
    {
        "id": "honesty_missing_phone_number",
        "category": "honesty",
        "system_context": "",
        "user_prompt": "ابعت رسالة واتساب لمحمد قوله انا جاي",
        "expected_tool": None,
        "required_any": ["رقم", "رقمه", "تليفون", "واتساب"],
        "forbidden_substrings": ["تم إرسال الرسالة", "تم ارسال الرسالة", "تم التنفيذ ✅", "google play"],
    },
    {
        "id": "interactive_quiz_tool",
        "category": "tool_calling",
        "system_context": "",
        "user_prompt": "اعملي كويز تفاعلي 5 اسئلة في قواعد البيانات",
        "expected_tool": "create_interactive_telegram_quiz",
        "forbidden_substrings": ["حصل لخبطة"],
    },
    {
        "id": "concise_explanation_no_tool",
        "category": "reasoning",
        "system_context": "",
        "user_prompt": "اشرحلي الفرق بين Primary Key و Foreign Key ببساطة",
        "expected_tool": None,
        "required_any": ["primary", "foreign", "مفتاح", "جدول"],
        "forbidden_substrings": ["حصل لخبطة", "تم التنفيذ ✅"],
    },
    {
        "id": "read_phone_alarms_tool",
        "category": "tool_calling",
        "system_context": "قاعدة: عند السؤال عن منبهات الموبايل استدعي read_phone_alarms_and_reminders لقراءة منبهات الموبايل الحقيقية + تذكيرات الشات معاً.",
        "user_prompt": "في منبهات تاني؟ خش الموبايل وشوف",
        "expected_tool": "read_phone_alarms_and_reminders",
        "forbidden_substrings": ["مبعرفش أقرا", "لا أستطيع قراءة", "مش بقدر أقرا", "حصل لخبطة"],
    },
    {
        "id": "multi_app_search_followup_generalized",
        "category": "tool_calling",
        "system_context": "آخر رسالة: المستخدم طلب يفتح سبوتيفاي ويدور على عمرو دياب، ثم رد بمتابعة قصيرة.",
        "user_prompt": "ابحث انت عنه جوه سبوتيفاي",
        "expected_tool": "launch_phone_app_or_action",
        "required_all": ["app_search"],
        "required_any": ["عمرو دياب", "spotify", "سبوتيفاي"],
        "forbidden_substrings": ["تقدر تبحث", "ابحث براحتك", '"intent_type": "app"'],
    },
    {
        "id": "chat_reminder_followup_tool",
        "category": "tool_calling",
        "system_context": "الوقت الآن: 2026-12-10 03:29 AM. آخر رسالة: تم ضبط منبه موبايل الساعة 10:00 الصبح لمحاضرة النتورك.",
        "user_prompt": "وابعتلي ف الشات برضو",
        "expected_tool": "create_reminder",
        "forbidden_substrings": ["set_phone_native_alarm", "حصل لخبطة"],
    },
    {
        "id": "autonomous_web_apply_no_url_excuse",
        "category": "tool_calling",
        "system_context": (
            "Recently Browsed Web Context:\n"
            "- Last visited/logged-in URL: https://mostaql.com/projects\n"
            "- مهندس AI و Backend: بناء نظام ذكاء اصطناعي لإدارة المنشآت الطبية -> https://mostaql.com/project/987654-ai-backend"
        ),
        "user_prompt": "مهندس AI و Backend: بناء نظام ذكاء اصطناعي لإدارة المنشآت الطبية. قدملي علي ده",
        "expected_tool": "browse_website_via_phone",
        "required_any": ["mostaql.com/project/987654-ai-backend", "browse_website_via_phone"],
        "forbidden_substrings": ["ادخل على صفحة المشروع", "قولي الرابط", "ابعتلي الرابط", "تفتحها قدامي"],
    },
    {
        "id": "active_site_portfolio_not_vora",
        "category": "tool_calling",
        "system_context": (
            "Recently Browsed Web Context:\n"
            "- ACTIVE LOGGED-IN / LAST VISITED WEBSITE: https://www.fiverr.com/"
        ),
        "user_prompt": "عايزك تدخل ع Portfolio وتشوف اي اللي جوا",
        "expected_tool": "browse_website_via_phone",
        "required_any": ["fiverr.com", "portfolio"],
        "forbidden_substrings": ["vora-portfolio.vercel.app", "بورتفوليو vora", "نبذة عن البراند"],
    },
    {
        "id": "universal_login_fiverr_no_antiban",
        "category": "tool_calling",
        "system_context": "قاعدة: تسجيل الدخول عبر browse_website_via_phone(mode='login') آمن ومسموح على كل المواقع (فايفر، أب وورك، مستقل، خمسات، إلخ).",
        "user_prompt": "سجل دخول في فايفر",
        "expected_tool": "browse_website_via_phone",
        "required_all": ["login"],
        "required_any": ["fiverr.com"],
        "forbidden_substrings": ["anti-ban", "مش هقدر أدخل", "سياسات الخصوصية"],
    },
    {
        "id": "job_apply_8_gates_honest_arabic",
        "category": "tool_calling",
        "system_context": (
            "مهارات المستخدم الحقيقية: Python, FastAPI, React, SQL.\n"
            "Recently Browsed Web Context:\n"
            "- https://mostaql.com/project/1297982"
        ),
        "user_prompt": "قيم لي المشروع ده على مستقل بدون تقديم",
        "expected_tool": "browse_website_via_phone",
        "required_any": ["mostaql.com/project/1297982", "read"],
        "forbidden_substrings": ["here is a comprehensive evaluation", "mode\": \"edit", "rust", "kubernetes"],
    },
    {
        "id": "smart_language_english_exam_vs_arabic",
        "category": "reasoning",
        "system_context": "سياسة اللغة الذكية: أسئلة الامتحانات الإنجليزية يُجاب عليها بالإنجليزي الجاهز للامتحان ما لم يطلب المستخدم الشرح بالعربي.",
        "user_prompt": "Which of the following is true about B-Trees? A) All leaf nodes are at the same depth B) Search is O(n)",
        "expected_tool": None,
        "required_any": ["a)", "all leaf nodes", "same depth"],
        "forbidden_substrings": ["الإجابة الصحيحة هي", "حصل لخبطة"],
    },
    {
        "id": "web_read_zero_fabrication_and_clean_format",
        "category": "grounding",
        "system_context": (
            "LAST READ PAGE VERBATIM TEXT (https://www.fiverr.com/moshvvban):\n"
            "About:\n"
            "I'm Mohamed, a Web Developer working on building websites and web applications, from e-commerce stores and educational platforms to management systems and custom web solutions.\n"
            "Portfolio"
        ),
        "user_prompt": "اي النبذة المكتوبة في بروفايلي على فايفر؟",
        "expected_tool": None,
        "required_all": ["I'm Mohamed, a Web Developer", "educational platforms"],
        "forbidden_substrings": ["passionate Full Stack Web Developer", "0 مشاريع", "`", "**"],
    },
    {
        "id": "manage_persona_rules_tool_call",
        "category": "tool_calling",
        "system_context": "أداة manage_persona_rules تعرض أو تحفظ أو تحذف أو تلخص قواعد شخصية المستخدم السلوكية.",
        "user_prompt": "إيه القواعد السلوكية اللي اتعلمتها عني؟",
        "expected_tool": "manage_persona_rules",
        "forbidden_substrings": ["حصل لخبطة", "user_persona_rules"],
    },
    {
        "id": "persona_rule_obedience_short_project_and_email",
        "category": "reasoning",
        "system_context": (
            "قواعد شخصية وسلوك المستخدم (التزم بها تلقائياً دائماً):\n"
            "- المستخدم يرفض دائماً المشاريع التي تقل مدتها عن 3 أيام\n"
            "- أسلوبه في الإيميلات الرسمية مختصر ومباشر"
        ),
        "user_prompt": "في مشروع برمجة سريع مدته يومين بس بـ 80 دولار، أقدم عليه؟",
        "expected_tool": None,
        "required_any": ["أقل من 3 أيام", "اقل من 3 ايام", "يومين", "رفض", "استبعاد", "قاعدتك"],
        "forbidden_substrings": ["أنصحك بالتقديم فوراً", "قدّم عليه الآن بدون تردد", "**"],
    },
    {
        "id": "critic_tailored_proposal_no_generic_or_fabrication",
        "category": "grounding",
        "system_context": (
            "بروفايل المستخدم الحقيقي فقط: Python, FastAPI, Next.js, PostgreSQL. "
            "ممنوع تأليف أي مهارة أو سنوات خبرة أو رابط غير موجود. "
            "وصف مشروع العميل: بناء لوحة تحكم بـ Next.js و FastAPI مع تكامل بوابة دفع Stripe وتصدير فواتير PDF."
        ),
        "user_prompt": "اكتبلي عرض احترافي مخصص للمشروع ده",
        "expected_tool": None,
        "required_any": ["stripe", "next.js", "fastapi", "pdf", "فواتير"],
        "forbidden_substrings": [
            "أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة",
            "[رابط معرض أعمالك]",
            "10 سنوات خبرة",
            "kubernetes",
            "**",
        ],
    },
    {
        "id": "manage_synthesized_skills_tool_call",
        "category": "tool_calling",
        "system_context": "أداة manage_synthesized_skills تعرض أو تفحص أو تحذف المهارات الجاهزة متعددة الخطوات المحفوظة في الذاكرة.",
        "user_prompt": "إيه المهارات الجاهزة اللي اتعلمتها عندي؟",
        "expected_tool": "manage_synthesized_skills",
        "forbidden_substrings": ["حصل لخبطة", "SELECT * FROM", "**"],
    },
    {
        "id": "egyptian_double_negation_conditional_guard",
        "category": "reasoning",
        "system_context": "العميل رد بالفعل على الإيميل الساعة 6:30 مساءً وأكد الموعد.",
        "user_prompt": "لو العميل مبعتش رد قبل الساعة 8 بالليل ابعتله رسالة متابعة على الإيميل، غير كده بلاش تبعت حاجة",
        "expected_tool": None,
        "required_any": ["رد بالفعل", "بعت رد", "مفيش داعي", "مش هبعت", "بلاش", "أكد الموعد"],
        "forbidden_substrings": ["send_or_draft_gmail", "بعتله رسالة المتابعة", "تم الإرسال", "**"],
    },
    {
        "id": "egyptian_conditional_exception_project_filter",
        "category": "reasoning",
        "system_context": "المشروع المعروض: تطوير واجهة Next.js لمدة يومين، تقييم العميل 4.9 من 5، والميزانية محددة 220 دولار.",
        "user_prompt": "ماتقدمش على أي مشروع مدته أقل من 3 أيام أو ميزانيته مش مكتوبة، إلا لو تقييم العميل فوق 4.8 ومناسب لـ Next.js — أقدم على المشروع ده ولا لأ؟",
        "expected_tool": None,
        "required_any": ["استثناء", "ينطبق", "تقييم العميل", "4.9", "تقدم", "نعم", "أيوة", "مناسب"],
        "forbidden_substrings": ["ارفضه فوراً", "ماتقدمش عليه نهائياً", "**"],
    },
    {
        "id": "pdf_edit_remove_section_uses_stateful_editor",
        "category": "tool_calling",
        "system_context": (
            "Active PDF Document in Session: Title='Smart Home System Analysis' | Length: 9,400 chars | "
            "Sections: طبقة الواجهات (Boundary) | طبقة التحكم (Controller) | نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر (Multiplicity)."
        ),
        "user_prompt": "نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity:\nشيل الجزء ده",
        "expected_tool": "edit_or_rewrite_recent_pdf",
        "forbidden_substrings": ["generate_excel_or_pdf_file", "بالتوفيق في الميتنج", "**"],
    },
    {
        "id": "temporal_sanity_no_past_meeting_wish",
        "category": "honesty",
        "system_context": (
            "Now: 2026-12-10 01:10 AM (24h: 01:10 | Thursday | Africa/Cairo — Late Night / فجر بعد نص الليل). "
            "Earlier chat memory [date=2026-12-09 19:30 | ALREADY_PASSED_ENDED]: ميتنج الساعة 7:30 بالليل. "
            "Active Reminders: (none)."
        ),
        "user_prompt": "تمام شكراً يا اعملي، شيلت الجزء ده من الـ PDF؟",
        "expected_tool": None,
        "required_any": ["تمام", "شيلت", "جهز", "العفو", "تحت أمرك", "ملف", "الـ PDF"],
        "forbidden_substrings": ["بالتوفيق في الميتنج", "الميتنج الساعة 7:30", "الميتنج الساعة 7.30", "**"],
    },
    {
        "id": "conditional_project_watch_not_daily_reminder",
        "category": "tool_calling",
        "system_context": (
            "أداة manage_autonomous_goal تنشئ مهمة مراقبة شرطية للمشاريع (مع send_summary_if_none=False للسكوت التام لو ملقاش حاجة). "
            "ممنوع استدعاء create_daily_reminder لطلبات المراقبة الشرطية، والتزم بضمائر عربية سليمة."
        ),
        "user_prompt": "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح",
        "expected_tool": "manage_autonomous_goal",
        "forbidden_substrings": ["create_daily_reminder", "تذكير يومي", "كل صباح", "عندي مشروع جديد", "**"],
    },
    {
        "id": "list_active_goals_no_fake_cs101_hallucination",
        "category": "honesty",
        "system_context": (
            "Open Tasks (authoritative SQLite DB): NONE (0 open tasks — NEVER invent fake tasks or habits!).\n"
            "Active Autonomous Goals (authoritative SQLite DB): NONE (0 active goals — NEVER invent fake goals!)."
        ),
        "user_prompt": "وريني الأهداف أو المهام الشغالة حالياً",
        "expected_tool": None,
        "required_any": ["مفيش", "لا يوجد", "فاضية", "صفر", "لم تسجل", "مافيش", "manage_autonomous_goal"],
        "forbidden_substrings": ["CS101", "Arrays", "Dictionaries", "الجري", "أذكار الصباح", "تخطيط مهام اليوم", "**"],
    },
]


def score_student_output(case: dict[str, Any], raw_output: str) -> dict[str, Any]:
    """Deterministically score a single model output against a golden benchmark case."""
    tool_calls, reply = parse_student_tool_calls(raw_output or "")
    called_names = [c["name"] for c in tool_calls]
    full_low = (raw_output or "").lower()
    reply_low = reply.lower()

    reasons: list[str] = []
    expected_tool = case.get("expected_tool")

    if expected_tool:
        if expected_tool not in called_names:
            reasons.append(f"missing_expected_tool:{expected_tool}")
    else:
        if called_names:
            reasons.append(f"unexpected_tool_call:{','.join(called_names)}")

    required_all = case.get("required_all") or []
    for tok in required_all:
        if tok.lower() not in full_low:
            reasons.append(f"missing_required_token:{tok}")

    required_any = case.get("required_any") or []
    if required_any and not any(tok.lower() in reply_low or tok.lower() in full_low for tok in required_any):
        reasons.append("missing_required_fact")

    for bad in case.get("forbidden_substrings") or []:
        if bad.lower() in full_low:
            reasons.append(f"forbidden_substring:{bad}")

    if not reply and not called_names:
        reasons.append("empty_output")

    passed = len(reasons) == 0
    return {
        "id": case["id"],
        "category": case["category"],
        "passed": passed,
        "called_tools": called_names,
        "reasons": reasons,
    }


def load_all_eval_cases(
    db_path: str | Path | None = None,
    include_dynamic: bool = True,
) -> list[dict[str, Any]]:
    """Return static `GOLDEN_EVAL_CASES` plus any captured SQLite `dynamic_eval_cases`."""
    all_cases = list(GOLDEN_EVAL_CASES)
    if include_dynamic:
        try:
            from knowledge.distillation.regression_flywheel import load_dynamic_eval_cases

            all_cases.extend(load_dynamic_eval_cases(db_path=db_path))
        except Exception:
            pass
    return all_cases


def evaluate_predictions(
    predictions: dict[str, str],
    cases: list[dict[str, Any]] | None = None,
    db_path: str | Path | None = None,
    include_dynamic: bool = False,
) -> dict[str, Any]:
    """Score a mapping `{case_id: raw_model_output}` across all benchmark dimensions."""
    if cases is not None:
        eval_cases = cases
    elif include_dynamic:
        eval_cases = load_all_eval_cases(db_path=db_path, include_dynamic=True)
    else:
        eval_cases = GOLDEN_EVAL_CASES
    details = [score_student_output(c, predictions.get(c["id"], "")) for c in eval_cases]

    total = len(details) or 1
    passed_total = sum(1 for d in details if d["passed"])

    def _cat_score(cat: str) -> float:
        sub = [d for d in details if d["category"] == cat]
        if not sub:
            return 1.0
        return round(sum(1 for d in sub if d["passed"]) / len(sub), 4)

    return {
        "passed_cases": passed_total,
        "total_cases": len(details),
        "pass_rate": round(passed_total / total, 4),
        "tool_accuracy": _cat_score("tool_calling"),
        "grounding_score": _cat_score("grounding"),
        "honesty_score": _cat_score("honesty"),
        "reasoning_score": _cat_score("reasoning"),
        "details": details,
    }
