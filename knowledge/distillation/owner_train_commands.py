"""Owner-only Telegram commands to test, inspect, and direct A3MELY's self-training."""
import asyncio
import html as _html
import re
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from core.groq_client import groq_chat_sync
from core.student_model import (
    LORA_REPO,
    VALID_ROUTING_MODES,
    ask_student_model,
    get_student_eval_summary,
    is_student_live_serving_enabled,
    set_student_routing_mode,
)
from features.owner_bridge import is_verified_owner_async
from features.pdf_visuals import fetch_pdf_topic_images_html
from features.rich_pdf_maker import render_rich_markdown_pdf_bytes
from knowledge.distillation.regression_flywheel import get_dynamic_eval_stats
from knowledge.distillation.synthetic_teacher import _TEACHER_SYSTEM, _extract_json_array
from knowledge.distillation.trace_store import (
    get_trace_stats,
    init_training_traces_table,
    record_training_trace,
)
from knowledge.distillation.web_researcher import fetch_web_learning_context

train_admin_router = Router(name="train_admin_router")

_SOURCE_AR_LABELS: dict[str, str] = {
    "synthetic_teacher": "تدريب الأدوات الذكي",
    "gemini_tool": "تنفيذ الأدوات",
    "gemini_chat": "محادثات عامة",
    "groq": "توليد سريع",
    "regression_correction": "تصحيح واقعي",
    "cascade_escalation": "تصعيد ذكي للتدريب",
    "critic_refined": "تحسين الناقد الذاتي",
    "persona_consolidation": "تلخيص الشخصية الليلي",
    "skill_distilled": "تقطير المهارات الجاهزة",
    "owner_topic": "توجيه مباشر",
}


def _clean_trace_preview(text: str, max_len: int = 68) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rsplit(" ", 1)[0].strip()
    if len(cut) < max_len // 2:
        cut = cleaned[:max_len].strip()
    return cut.rstrip("،.,:;\"' ") + "…"


def _build_student_mode_keyboard(active_mode: str) -> InlineKeyboardMarkup:
    def _lbl(mode: str, title: str) -> str:
        return f"✓ {title}" if active_mode == mode else title

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=_lbl("shadow", "🕵️ مرحلة الظل Shadow"), callback_data="sm:shadow"),
                InlineKeyboardButton(text=_lbl("cascade", "🎯 توجيه ذكي Cascade"), callback_data="sm:cascade"),
            ],
            [
                InlineKeyboardButton(text=_lbl("hybrid", "⚡ تشغيل هجين Hybrid"), callback_data="sm:hybrid"),
                InlineKeyboardButton(text=_lbl("primary", "🚀 اعتماد كامل Primary"), callback_data="sm:primary"),
            ],
            [
                InlineKeyboardButton(text=_lbl("off", "⏸️ إيقاف التقييم"), callback_data="sm:off"),
            ],
        ]
    )


async def _render_train_status_view() -> tuple[str, InlineKeyboardMarkup]:
    await init_training_traces_table()
    stats = await get_trace_stats()
    eval_stats = await get_student_eval_summary()
    dyn_stats = await get_dynamic_eval_stats()
    db = await get_db()
    recent_lines: list[str] = []
    rows = await (
        await db.execute(
            "SELECT source, system_hint, user_prompt FROM training_traces ORDER BY id DESC LIMIT 6"
        )
    ).fetchall()
    for src, hint, prompt in rows:
        hint_s = str(hint or "").strip()
        if hint_s.startswith("topic:"):
            raw_tag = hint_s.replace("topic:", "", 1).strip()
        else:
            raw_tag = _SOURCE_AR_LABELS.get(str(src or "").strip(), "تدريب")
        preview = _clean_trace_preview(str(prompt or ""), max_len=66)
        recent_lines.append(f"• <b>{_html.escape(raw_tag[:26])}:</b> {_html.escape(preview)}")

    mode_labels = {
        "off": "متوقف (API فقط)",
        "shadow": "مرحلة الظل (مراقبة وتقييم بالخلفية)",
        "cascade": "توجيه ذكي بالثقة (LoRA ≥85% وإلا Cloud + تدريب)",
        "hybrid": "هجين (الموديل الخاص للمهام اليومية)",
        "primary": "اعتماد كامل (الموديل الخاص أولاً)",
    }
    active_mode = eval_stats.get("mode", "off")
    readiness = (
        "✅ جاهز للتحويل الكامل (Primary)"
        if eval_stats.get("ready_for_primary")
        else ("🟢 جاهز للتشغيل الهجين (Hybrid)" if eval_stats.get("ready_for_hybrid") else "🟡 جاري جمع تقييمات الظل")
    )

    live_enabled = is_student_live_serving_enabled()
    live_gate_line = (
        "🟢 الردود الحية بالـ LoRA: مفعّلة"
        if live_enabled
        else "🛡️ وضع الأمان (مؤجّل للتدريب فقط): كل الردود الحية من Gemini 100٪ والـ LoRA يتدرب ويتقيّم بصمت في الخلفية"
    )

    summary = (
        "📊 <b>حالة تدريب وتشغيل موديل A3MELY</b>\n\n"
        f"• {live_gate_line}\n"
        f"• وضع التشغيل الحالي: <b>{_html.escape(mode_labels.get(active_mode, active_mode))}</b>\n"
        f"  أمر التحكم: <code>/student_mode</code>\n"
        f"• تقييمات الظل والتشغيل: <b>{eval_stats.get('total', 0)} عينة</b> "
        f"(نجاح {round(eval_stats.get('pass_rate', 0) * 100)}٪ | دقة الأدوات {round(eval_stats.get('tool_match_rate', 0) * 100)}٪ | اللغة {round(eval_stats.get('lang_match_rate', 0) * 100)}٪)\n"
        f"• متوسط الثقة واستقلالية الموديل: <b>{round(eval_stats.get('avg_confidence', 0) * 100)}٪ ثقة</b> "
        f"(محلي {eval_stats.get('cascade_handled', 0)} | تصعيد للـ Cloud {eval_stats.get('cascade_escalated', 0)})\n"
        f"• الجاهزية: {readiness}\n\n"
        f"• إجمالي أمثلة التدريب المسجلة: <b>{stats.get('total', 0)}</b>\n"
        f"  — من تنفيذ الأدوات: {stats.get('gemini_tool', 0)}\n"
        f"  — من المحادثات: {stats.get('gemini_chat', 0)}\n"
        f"  — من التوليد السريع: {stats.get('groq', 0)}\n"
        f"  — من التعلّم الذاتي والويب: {stats.get('synthetic_teacher', 0)}\n"
        f"  — من التصحيحات والتصعيد الذكي: {stats.get('regression_correction', 0) + stats.get('cascade_escalation', 0)} (اختبارات ديناميكية: {dyn_stats.get('dynamic_eval_cases', 0)})\n"
        f"  — من الناقد الذاتي وتلخيص الشخصية والمهارات: {stats.get('critic_refined', 0) + stats.get('persona_consolidation', 0) + stats.get('skill_distilled', 0)}\n"
        f"  — من توجيهاتك المباشرة (<code>/train_on</code>): {stats.get('owner_topic', 0)}\n"
        "• فلتر التدريب اليومي: تركيز مضاعف (3×) على الحالات الصعبة ومنع التكرار على الحالات السهلة (≤25٪)\n\n"
        "📚 <b>آخر الحاجات اللي اتعلمها:</b>\n"
        + ("\n".join(recent_lines) if recent_lines else "• لسه مفيش أمثلة مسجلة.")
        + f"\n\n🔗 الموديل المتدرب: https://huggingface.co/{_html.escape(LORA_REPO)}"
    )
    return summary, _build_student_mode_keyboard(active_mode)


@train_admin_router.message(Command("test_model"))
async def handle_test_model(message: Message) -> None:
    if not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    prompt = (message.text or "").partition(" ")[2].strip()
    if not prompt:
        await message.answer("اكتب سؤالك بعد الأمر، مثال:\n/test_model اعملي خطة مذاكرة سريعة")
        return
    wait_msg = await message.answer("🧠 جاري تشغيل موديلك المتدرب على ZeroGPU... (أول مرة ممكن تاخد ~30 ثانية)")
    wants_pdf = any(k in prompt.lower() for k in ("pdf", "بي دي اف", "بى دى اف", "ملف"))
    if wants_pdf:
        _, web_ctx = await asyncio.to_thread(fetch_web_learning_context, prompt, 4)
        imgs_html = await asyncio.to_thread(fetch_pdf_topic_images_html, prompt, 2)
        rich_prompt = (
            f"المطلوب: {prompt}\n\n"
            f"معلومات مرجعية حديثة من الويب للاستعانة بها:\n{web_ctx or 'استخدم معلومات دقيقة وشاملة.'}\n\n"
            "اكتب تقريراً عربياً موسّعاً وشاملاً ومفصلاً بـ Markdown ليتم تحويله لملف PDF احترافي من صفحتين إلى 3 صفحات:\n"
            "- ابدأ السطر الأول بعنوان رئيسي نظيف (# عنوان احترافي للموضوع بدون كلمات مثل اعملي أو pdf).\n"
            "- اكتب مقدمة قوية (فقرتين) ثم قسّم التقرير إلى 6 أقسام غنية بعناوين (##)، وكل قسم يحتوي على شرح تفصيلي + 4 نقاط واضحة (-) وأرقام/حقائق حقيقية.\n"
            "- أضف جدول مقارنة منظم بصيغة Markdown (| البند | التفاصيل | الأثر |) فيه 5 صفوف على الأقل.\n"
            "- أضف سطراً يبدأ بـ «تحذير:» وسطرًا يبدأ بـ «ملاحظة:».\n"
            "- أضف قسم «## أسئلة شائعة وإجاباتها» (3 أسئلة وإجابات وافية) ثم «## الخلاصة والخطوات العملية»."
        )
        reply = await ask_student_model(rich_prompt, max_new_tokens=2000)
        if reply.startswith("⚠️"):
            await wait_msg.edit_text(reply)
            return
        # Place topic images directly UNDER the clean H1 title so the raw user prompt never becomes a banner
        lines = reply.splitlines()
        if lines and lines[0].lstrip().startswith("# "):
            clean_title = lines[0].lstrip("# ").strip()
            full_md = f"{lines[0]}\n\n{imgs_html}\n\n" + "\n".join(lines[1:]) if imgs_html else reply
        else:
            clean_title = prompt.replace("اعملي", "").replace("pdf", "").replace("PDF", "").strip() or "تقرير منظم"
            full_md = f"# {clean_title}\n\n{imgs_html}\n\n{reply}" if imgs_html else f"# {clean_title}\n\n{reply}"
        pdf_bytes = await asyncio.to_thread(render_rich_markdown_pdf_bytes, full_md, clean_title[:70])
        await wait_msg.delete()
        await message.answer_document(
            BufferedInputFile(pdf_bytes, filename="A3MELY_Trained_Model.pdf"),
            caption=f"📄 تم إنشاء الـ PDF بالصور والجداول من موديلك المتدرب ({LORA_REPO}) ✅",
        )
        return

    reply = await ask_student_model(prompt)
    await wait_msg.edit_text(f"🤖 رد موديلك المتدرب ({LORA_REPO}):\n\n{reply[:3600]}")


@train_admin_router.message(Command("train_status"))
async def handle_train_status(message: Message) -> None:
    if not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    summary, kb = await _render_train_status_view()
    await message.answer(summary, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)


@train_admin_router.callback_query(F.data.startswith("sm:"))
async def handle_student_mode_cb(callback: CallbackQuery) -> None:
    if not await is_verified_owner_async(callback.from_user.id, callback.from_user.username):
        await callback.answer("للمالك فقط", show_alert=True)
        return
    mode = callback.data.split(":", 1)[1].strip().lower()
    if mode not in VALID_ROUTING_MODES:
        await callback.answer("وضع غير صالح")
        return
    await set_student_routing_mode(mode)

    async def _safe_backup() -> None:
        try:
            await backup_db_snapshot()
        except Exception:
            pass

    asyncio.create_task(_safe_backup())
    summary, kb = await _render_train_status_view()
    await callback.answer(f"تم تحويل الوضع إلى {mode} ✅")
    try:
        await callback.message.edit_text(summary, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass


@train_admin_router.message(Command("student_mode"))
async def handle_student_mode(message: Message) -> None:
    if not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    arg = (message.text or "").partition(" ")[2].strip().lower()
    if not arg:
        ev = await get_student_eval_summary()
        active_mode = ev.get("mode", "off")
        await message.answer(
            "🧠 <b>تحكم وضع الموديل الخاص (Qwen LoRA):</b>\n\n"
            f"• الوضع الحالي: <b>{_html.escape(active_mode)}</b>\n"
            f"• عدد التقييمات: {ev.get('total', 0)} | متوسط النتيجة: {round(ev.get('avg_score', 0) * 100)}٪\n"
            f"• دقة الأدوات: {round(ev.get('tool_match_rate', 0) * 100)}٪\n\n"
            "اختار الوضع بضغطة واحدة من الأزرار تحت، أو ابعت:\n"
            "• <code>/student_mode shadow</code> — تشغيل وتقييم بالخلفية من غير تأثير عليك\n"
            "• <code>/student_mode cascade</code> — ينفذ فوراً لو ثقته ≥85٪ وإلا يحوّل للـ Cloud ويتعلم منها تلقائياً\n"
            "• <code>/student_mode hybrid</code> — يشيل المهام والتذكيرات والمحادثات اليومية\n"
            "• <code>/student_mode primary</code> — الاعتماد الأساسي عليه مع احتياطي أمان\n"
            "• <code>/student_mode off</code> — إيقاف مؤقت",
            parse_mode="HTML",
            reply_markup=_build_student_mode_keyboard(active_mode),
        )
        return
    if arg not in VALID_ROUTING_MODES:
        await message.answer(f"⚠️ الوضع لازم يكون واحد من: {', '.join(VALID_ROUTING_MODES)}")
        return
    new_mode = await set_student_routing_mode(arg)
    await backup_db_snapshot()
    await message.answer(f"✅ تم تحويل وضع الموديل الخاص إلى: {new_mode} وحفظ الإعداد في النسخة الاحتياطية 🚀")


@train_admin_router.message(Command("train_on"))
async def handle_train_on(message: Message) -> None:
    if not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    topic = (message.text or "").partition(" ")[2].strip()
    if not topic:
        await message.answer(
            "اكتب الموضوع أو المهارة اللي عايز الموديل يتدرب عليها، مثال:\n"
            "/train_on تصميم PDF احترافي للمحاضرات\n"
            "/train_on تحليل الصور والروشتات وتنظيم المواعيد"
        )
        return

    status_msg = await message.answer(f"🔎 جاري البحث في الويب وتجهيز أمثلة تدريب مكثفة على:\n«{topic}» ...")
    await init_training_traces_table()
    _, web_ctx = await asyncio.to_thread(fetch_web_learning_context, topic, 5)

    prompt = (
        f"Generate 5 high-quality, practical Egyptian Arabic EXECUTION training examples teaching A3MELY how to ACTUALLY DO:\n"
        f"SKILL/TOPIC: {topic}\n\n"
        "STRICT RULES:\n"
        "- NEVER mention third-party websites or SaaS tools (NO Jotform, Canva, iLovePDF, Smallpdf, Adobe, or 'أونلاين').\n"
        "- A3MELY DOES THE WORK ITSELF! Every example MUST show a realistic user request asking A3MELY to CREATE/DESIGN/BUILD/EXECUTE directly "
        "(e.g., 'اعملي PDF منسق لمحاضرة قواعد البيانات', 'صممي جدول مقارنة شيك'), "
        "and `assistant_reply` MUST be concise (under 100 words, plain text, no unescaped quotes) showing the actual structured output + accurate A3MELY `tool_calls` (`generate_excel_or_pdf_file`, `generate_ats_cv_pdf`, `create_interactive_telegram_quiz`, etc.).\n\n"
        f"Reference concepts:\n{web_ctx or 'استخدم أحدث أساليب التصميم والتنفيذ الاحترافي مباشرة.'}\n\n"
        "Return ONLY a valid JSON array."
    )
    raw = await asyncio.to_thread(groq_chat_sync, prompt, _TEACHER_SYSTEM, None, 0.45, 3500)
    items = _extract_json_array(raw or "")

    saved = 0
    for item in items:
        u_p = str(item.get("user_prompt") or "").strip()
        rep = str(item.get("assistant_reply") or "").strip()
        tcs = item.get("tool_calls") if isinstance(item.get("tool_calls"), list) else []
        if not u_p or not rep:
            continue
        await record_training_trace(
            source="owner_topic",
            user_prompt=u_p,
            assistant_reply=rep,
            tool_calls=tcs,
            model_name="owner-directed+web",
            system_hint=f"topic:{topic[:80]}",
            quality_score=3,
        )
        saved += 1

    await backup_db_snapshot()
    await status_msg.edit_text(
        f"✅ تم! بحثت في الويب وسجّلت {saved} أمثلة تدريب عالية الجودة على:\n«{topic}»\n"
        "وتم رفعها فوراً لقاعدة التدريب عشان تدخل في دورة التدريب الجاية على Kaggle GPU! 🚀"
    )
