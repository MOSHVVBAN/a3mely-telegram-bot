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
""".strip()


def build_photo_workflow_prompt(caption: str = "") -> str:
    """Build a structured visual instruction combining user caption with workflow pipelines."""
    clean_cap = (caption or "").strip()
    if clean_cap:
        return (
            f"{clean_cap}\n\n"
            "[توجيه داخلي: لو الصورة روشتة أو جدول امتحانات/محاضرات أو فاتورة أو كارت بيانات، "
            "نفّذ خطوات الـ Photo-to-Workflow المناسبة مباشرة باستخدام الأدوات المتاحة ثم قدّم ملخصاً واضحاً بما تم تنفيذه.]"
        )
    return (
        "حلل الصورة دي بدقة ونفّذ خطة الـ Photo-to-Workflow المناسبة فوراً:\n"
        "• لو روشتة دواء: سجل الأدوية في متابع الأدوية + اضبط منبهات الموبايل + احفظ ملخص الروشتة في الخزنة.\n"
        "• لو جدول امتحانات/محاضرات: احفظه في جدول الامتحانات + اضبط منبه قبل أقرب موعد بساعة.\n"
        "• لو فاتورة: اقرأ الأصناف والإجمالي (ولو فاتورة خروج اقسمها بوضوح واعرض تسجيل نصيبك في المصاريف، ولو فاتورة شخصية سجلها).\n"
        "• لو كارت/إعلان: استخرج الأرقام والعنوان وانسخ المهم لحافظة الموبايل."
    )
