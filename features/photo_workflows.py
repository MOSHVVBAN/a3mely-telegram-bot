"""Structured Photo-to-Workflow Visual Pipelines for A3MELY.
Guides the multimodal agent to automatically execute structured multi-tool chains
based on the visual content of uploaded photos (Prescriptions, Exam/Class Schedules,
Receipts/Group Bills, Business Cards).
"""
from __future__ import annotations

PHOTO_WORKFLOW_PIPELINE_PROMPT = """
STRUCTURED PHOTO-TO-WORKFLOW PIPELINES (Execute automatically when matching image is detected):
1. Medical Prescription / Medicine Box (روشتة طبية / علبة دواء):
   - Extract each medicine name, dosage, and interval (e.g. every 8h/12h/24h).
   - Call `add_user_medication` for each medicine.
   - Call `set_phone_native_alarm` for the first upcoming dose (or daily times if specified).
   - Call `save_to_personal_vault` with title "روشتة" + date containing the extracted medicines & doctor notes.
   - Summarize clearly in Arabic what was registered & alarmed.

2. Exam / Lecture / Work Schedule (جدول امتحانات أو محاضرات):
   - Extract all subjects/events, dates, and times.
   - If it is an exam schedule, call `save_exam_schedule` immediately.
   - Call `set_phone_native_alarm` set 1 hour before the next upcoming exam/lecture.
   - If the user has Google Calendar connected or asks to sync, offer or create the event via `schedule_google_meet` / tasks via `add_user_task`.

3. Receipt / Restaurant Group Bill (فاتورة خروج أو مشتريات):
   - Read every line item, subtotal, tax/service, and total accurately.
   - If the user mentions splitting with friends (e.g. "قسمها على X" or names), calculate each person's exact share cleanly (do NOT call `log_expense` unless they ask to log their share, then offer in 1 line to log their share).
   - If it is a personal receipt and the user asks to log it (or sends a plain solo receipt), call `log_expense` with the exact total and category.

4. Business Card / Flyer / Phone Number / Address:
   - Extract name, phone, email, and address cleanly.
   - Call `save_to_personal_vault` if helpful, and offer 1-tap dialing/maps or copy the phone number via `copy_to_phone_clipboard`.

5. Mobile App / Website Screenshot & Client Chat Screen (Vision-Guided UI & Screen Reasoning):
   - When the image is a screenshot of ANY mobile app, website UI, error dialog, settings screen, dashboard, or a WhatsApp/Telegram/Fiverr/Mostaql/Upwork chat:
   - Call `analyze_mobile_screen_ui(user_goal=<user caption or goal>)` to extract interactive visual elements with normalized screen coordinates (`0..1000`), concrete step-by-step navigation/resolution steps, AND (for client work conversations) ready-to-send replies strictly grounded in the user's real Smart Profile, past projects, and personal communication style (plus 1-tap phone clipboard/open-app buttons)!
   - NEVER fabricate skills, fake experience, or unverified portfolio items when drafting client replies from a chat screenshot.
""".strip()


def build_photo_workflow_prompt(caption: str = "") -> str:
    """Build a structured visual instruction combining user caption with workflow pipelines."""
    clean_cap = (caption or "").strip()
    if clean_cap:
        return (
            f"{clean_cap}\n\n"
            "[توجيه داخلي: لو الصورة روشتة أو جدول امتحانات/محاضرات أو فاتورة أو كارت بيانات، "
            "نفّذ خطوات الـ Photo-to-Workflow المناسبة مباشرة. ولو الصورة سكرين شوت لتطبيق موبايل أو موقع أو شاشة خطأ أو محادثة شغل مع عميل (مثل واتساب/مستقل/فايفر)، "
            "استخدم `analyze_mobile_screen_ui` لتحليل العناصر البصرية وإحداثياتها وخطوات الحل أو صياغة الرد الأنسب بأسلوب المستخدم ومشاريعه الحقيقية مع أزرار النسخ السريع للموبايل.]"
        )
    return (
        "حلل الصورة دي بدقة ونفّذ خطة الـ Photo-to-Workflow أو الرؤية البصرية المناسبة فوراً:\n"
        "• لو سكرين شوت لتطبيق/موقع/شاشة خطأ أو محادثة عميل (واتساب/تليجرام/فايفر/مستقل): استدعِ `analyze_mobile_screen_ui` لتحليل العناصر التفاعلية وإحداثياتها على الشاشة وتقديم خطوات الحل أو أفضل ردود جاهزة بأسلوبك ومبنية على مشاريعك الحقيقية.\n"
        "• لو روشتة دواء: سجل الأدوية في متابع الأدوية + اضبط منبهات الموبايل + احفظ ملخص الروشتة في الخزنة.\n"
        "• لو جدول امتحانات/محاضرات: احفظه في جدول الامتحانات + اضبط منبه قبل أقرب موعد بساعة.\n"
        "• لو فاتورة: اقرأ الأصناف والإجمالي (ولو فاتورة خروج اقسمها بوضوح واعرض تسجيل نصيبك في المصاريف، ولو فاتورة شخصية سجلها).\n"
        "• لو كارت/إعلان: استخرج الأرقام والعنوان وانسخ المهم لحافظة الموبايل."
    )
