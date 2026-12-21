"""Unified Multi-Step Live Progress Tracker for A3MELY Agent.
Updates a single Telegram status message via `edit_text` as each tool executes,
eliminating the "bot is frozen" feeling on multi-step requests.
"""
from __future__ import annotations

import asyncio
import time
from aiogram import Bot

# Human-friendly Arabic progress labels per tool (never exposing internal tool names!)
_TOOL_PROGRESS_LABELS: dict[str, str] = {
    "web_search": "البحث على الإنترنت",
    "read_webpage": "قراءة محتوى الصفحة",
    "deep_research_web": "إجراء بحث عميق وقراءة المصادر الحية",
    "manage_custom_personas": "تفعيل وإدارة الشخصية المخصصة",
    "browse_website_via_phone": "فتح وتصفح الموقع من موبايلك",
    "browse_or_open_website_smart": "فتح وقراءة الموقع بذكاء",
    "secure_website_login_and_read": "تجهيز الدخول الآمن للموقع",
    "browse_website_securely": "التصفح الآمن للموقع",
    "browser_interact": "التفاعل المباشر مع الموقع",
    "manage_proactive_monitor": "إعداد المراقب الاستباقي في الخلفية",
    "inspect_pc_screen_copilot": "فحص شاشة الكمبيوتر",
    "compare_product_prices_egypt": "مقارنة الأسعار في المتاجر المصرية",
    "monitor_webpage_or_price": "تفعيل مراقبة السعر/الصفحة",
    "add_user_task": "إضافة المهمة لقائمتك",
    "list_user_tasks": "مراجعة قائمة مهامك",
    "complete_user_task": "تحديث حالة المهمة",
    "delete_user_task": "حذف المهمة",
    "log_expense": "تسجيل المصروف",
    "get_expense_report": "حساب تقرير المصاريف",
    "create_reminder": "ضبط التذكير",
    "create_daily_reminder": "ضبط التذكير اليومي",
    "set_phone_native_alarm": "ضبط منبه ساعة الموبايل",
    "set_phone_native_timer": "تشغيل مؤقت الموبايل",
    "control_phone_screen_or_hardware": "التحكم في إعدادات الموبايل",
    "launch_phone_app_or_action": "فتح التطبيق على الموبايل",
    "update_or_install_phone_app": "فتح التطبيق على المتجر",
    "copy_to_phone_clipboard": "النسخ لحافظة الموبايل",
    "configure_phone_shake_or_find_gps": "تحديد موقع/إعدادات الموبايل",
    "toggle_smart_secretary_mode": "تعديل وضع التركيز والسكرتير",
    "schedule_google_meet": "تجهيز اجتماع Google Meet",
    "send_or_draft_gmail": "تجهيز رسالة البريد الإلكتروني",
    "check_unread_gmail": "فحص رسائل Gmail الجديدة",
    "create_interactive_telegram_quiz": "تجهيز الاختبار التفاعلي",
    "generate_excel_or_pdf_file": "تجهيز الملف وتصديره",
    "edit_or_rewrite_recent_pdf": "تعديل وإعادة تجهيز ملف الـ PDF",
    "generate_ats_cv_pdf": "تصميم السيرة الذاتية PDF",
    "generate_formal_letter_pdf": "تجهيز الخطاب الرسمي",
    "save_exam_schedule": "حفظ جدول الامتحانات وتجهيز التنبيهات",
    "start_pomodoro_timer": "بدء جلسة التركيز (بومودورو)",
    "add_user_medication": "تسجيل الدواء وجدول الجرعات",
    "save_to_personal_vault": "الحفظ في الخزنة الشخصية",
    "manage_scheduled_web_workflow": "إعداد المتابعة اليومية للموقع",
    "evaluate_job_opportunity": "تقييم توافق المشروع والمخاطر والسعر",
    "list_applied_jobs": "مراجعة سجل تقديماتك السابقة",
    "manage_freelance_radar": "إدارة رادار الفريلانس والـ 8 بوابات",
    "manage_autonomous_goal": "تفعيل وإدارة وكيل المهام الخلفية",
    "analyze_mobile_screen_ui": "تحليل الشاشة والعناصر البصرية",
    "save_personal_memory": "حفظ المعلومة في ذاكرتك",
    "recall_semantic_memory": "البحث في ذاكرتك الدلالية والملفات السابقة",
}


class LiveProgressTracker:
    """Tracks multi-step tool execution and updates a single Telegram status message."""

    def __init__(self, bot: Bot | None, chat_id: int) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.steps: list[dict] = []
        self._msg_id: int | None = None
        self._last_edit_ts: float = 0.0
        self._lock = asyncio.Lock()

    def label_for(self, tool_name: str, args: dict | None = None) -> str:
        if tool_name == "browser_interact" and isinstance(args, dict):
            act = str(args.get("action") or "snapshot").strip().lower()
            tgt = str(args.get("target") or "").strip()[:36]
            if act == "open":
                return "🌐 بفتح الموقع في المتصفح السحابي..."
            if act == "click" and tgt:
                return f"👆 بضغط على «{tgt}»..."
            if act == "fill" and tgt:
                return f"✏️ بملأ خانة «{tgt}»..."
            if act == "submit":
                return "📤 ببعت النموذج وبستنى النتيجة..."
            if act == "screenshot":
                return "📸 بلتقط لقطة شاشة من الصفحة..."
            if act == "scroll":
                return "📜 بمرّر الصفحة لأسفل..."
            if act == "snapshot":
                return "🔍 بقرأ محتوى الصفحة الحالي..."
        if tool_name == "browse_or_open_website_smart" and isinstance(args, dict):
            ct = str(args.get("click_text") or "").strip()[:36]
            if ct:
                return f"🔍 بدخل على «{ct}» في الموقع..."
        return _TOOL_PROGRESS_LABELS.get(tool_name, "تنفيذ الخطوة المطلوبة")

    def render_text(self) -> str:
        if not self.steps:
            return "⏳ جاري العمل على طلبك..."
        total = len(self.steps)
        lines = ["⚡ <b>شغّال على طلبك دلوقتي:</b>"]
        for idx, st in enumerate(self.steps, start=1):
            icon = "✅" if st["done"] else "⏳"
            lines.append(f"{icon} {idx}/{total} {st['label']}")
        return "\n".join(lines)

    async def start_step(self, tool_name: str, args: dict | None = None) -> None:
        """Mark any prior active step as completed and start the next step live."""
        async with self._lock:
            for st in self.steps:
                st["done"] = True
            self.steps.append({"name": tool_name, "label": self.label_for(tool_name, args), "done": False})
            await self._flush(force=False)

    async def finish_all(self, delete_message: bool = True) -> None:
        """Mark all steps done and optionally delete the temporary progress message."""
        async with self._lock:
            for st in self.steps:
                st["done"] = True
            if self.bot is None or self._msg_id is None:
                return
            if delete_message:
                try:
                    await self.bot.delete_message(chat_id=self.chat_id, message_id=self._msg_id)
                except Exception:
                    pass
                self._msg_id = None
            else:
                await self._flush(force=True)

    async def _flush(self, force: bool = False) -> None:
        if self.bot is None or not self.steps:
            return
        now = time.monotonic()
        # Avoid Telegram flood limits on ultra-fast consecutive steps
        if not force and self._msg_id is not None and (now - self._last_edit_ts) < 0.8:
            return
        text = self.render_text()
        try:
            if self._msg_id is None:
                sent = await self.bot.send_message(
                    chat_id=self.chat_id, text=text, parse_mode="HTML"
                )
                self._msg_id = sent.message_id
            else:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._msg_id,
                    text=text,
                    parse_mode="HTML",
                )
            self._last_edit_ts = now
        except Exception:
            pass
