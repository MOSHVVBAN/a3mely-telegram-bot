"""Owner-only Telegram commands to test, inspect, and direct A3MELY's self-training."""
import asyncio
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from core.groq_client import groq_chat_sync
from core.student_model import (
    LORA_REPO,
    VALID_ROUTING_MODES,
    ask_student_model,
    get_student_eval_summary,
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
    await init_training_traces_table()
    stats = await get_trace_stats()
    eval_stats = await get_student_eval_summary()
    dyn_stats = await get_dynamic_eval_stats()
    db = await get_db()
    recent_lines: list[str] = []
    async with db.execute(
        "SELECT source, system_hint, user_prompt FROM training_traces ORDER BY id DESC LIMIT 6"
    ) as cur:
        async for src, hint, prompt in cur:
            tag = hint.replace("topic:", "").strip() if hint.startswith("topic:") else src
            recent_lines.append(f"• [{tag[:25]}] {prompt[:65]}")

    mode_labels = {
        "off": "متوقف (API فقط)",
        "shadow": "مرحلة الظل Shadow (مراقبة وتقييم بالخلفية)",
        "hybrid": "هجين Hybrid (الموديل الخاص للمهام اليومية)",
        "primary": "اعتماد كامل Primary (الموديل الخاص أولاً)",
    }
    active_mode = eval_stats.get("mode", "off")
    readiness = (
        "✅ جاهز للتحويل لـ primary"
        if eval_stats.get("ready_for_primary")
        else ("🟢 جاهز للتشغيل الهجين hybrid" if eval_stats.get("ready_for_hybrid") else "🟡 جاري جمع تقييمات الظل")
    )

    summary = (
        "📊 حالة تدريب وتشغيل موديل A3MELY:\n\n"
        f"• وضع التشغيل الحالي (/student_mode): {active_mode} — {mode_labels.get(active_mode, active_mode)}\n"
        f"• تقييمات الظل والتشغيل: {eval_stats.get('total', 0)} عينة "
        f"(نجاح {round(eval_stats.get('pass_rate', 0) * 100)}٪ | دقة الأدوات {round(eval_stats.get('tool_match_rate', 0) * 100)}٪ | اللغة {round(eval_stats.get('lang_match_rate', 0) * 100)}٪)\n"
        f"• الجاهزية: {readiness}\n\n"
        f"• إجمالي أمثلة التدريب المسجلة: {stats.get('total', 0)}\n"
        f"• من تنفيذ الأدوات: {stats.get('gemini_tool', 0)}\n"
        f"• من المحادثات: {stats.get('gemini_chat', 0)}\n"
        f"• من التوليد السريع: {stats.get('groq', 0)}\n"
        f"• من التعلّم الذاتي والويب: {stats.get('synthetic_teacher', 0)}\n"
        f"• من تصحيحات الواقع التلقائية: {stats.get('regression_correction', 0)} (اختبارات جودة ديناميكية: {dyn_stats.get('dynamic_eval_cases', 0)})\n"
        f"• من توجيهاتك المباشرة (/train_on): {stats.get('owner_topic', 0)}\n\n"
        "📚 آخر الحاجات اللي اتعلمها:\n"
        + ("\n".join(recent_lines) if recent_lines else "• لسه مفيش أمثلة مسجلة.")
        + f"\n\n🔗 الموديل المتدرب: https://huggingface.co/{LORA_REPO}"
    )
    await message.answer(summary)


@train_admin_router.message(Command("student_mode"))
async def handle_student_mode(message: Message) -> None:
    if not await is_verified_owner_async(message.from_user.id, message.from_user.username):
        return
    arg = (message.text or "").partition(" ")[2].strip().lower()
    if not arg:
        ev = await get_student_eval_summary()
        await message.answer(
            "🧠 تحكم وضع الموديل الخاص (Qwen LoRA):\n\n"
            f"• الوضع الحالي: {ev.get('mode', 'off')}\n"
            f"• عدد التقييمات: {ev.get('total', 0)} | متوسط النتيجة: {round(ev.get('avg_score', 0) * 100)}٪\n"
            f"• دقة الأدوات: {round(ev.get('tool_match_rate', 0) * 100)}٪\n\n"
            "لتغيير الوضع ابعت:\n"
            "• /student_mode shadow — تشغيل وتقييم بالخلفية من غير تأثير عليك\n"
            "• /student_mode hybrid — يشيل المهام والتذكيرات والمحادثات اليومية\n"
            "• /student_mode primary — الاعتماد الأساسي عليه مع احتياطي أمان\n"
            "• /student_mode off — إيقاف مؤقت"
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
