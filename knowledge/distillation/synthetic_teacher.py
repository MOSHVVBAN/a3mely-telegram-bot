"""Synthetic Teacher: uses Groq + Web Research to generate Egyptian A3MELY training traces."""
import asyncio
import json
import logging
import random
import re

from core.groq_client import groq_chat_sync
from knowledge.distillation.trace_store import init_training_traces_table, record_training_trace
from knowledge.distillation.web_researcher import fetch_web_learning_context

TOOL_CURRICULUM = (
    "generate_excel_or_pdf_file (عمل ملف PDF منسق لمحاضرة أو ملخص أو شيت Excel)",
    "create_interactive_telegram_quiz (عمل كويز تفاعلي على تليجرام من محاضرة أو موضوع)",
    "set_phone_native_alarm (ضبط منبه على الموبايل لوقت محدد)",
    "control_phone_screen_or_hardware (تشغيل الكشاف، صامت، قفل الشاشة focus_lock للتركيز)",
    "generate_ats_cv_pdf (عمل سيرة ذاتية ATS احترافية PDF)",
    "compare_product_prices_egypt (مقارنة أسعار منتج في مصر)",
    "save_exam_schedule (حفظ جدول امتحانات وتذكير الطالب قبل كل امتحان)",
    "add_task & log_expense (تسجيل مهمة أو مصروف يومي بدقة)",
    "launch_phone_app_or_action (الفرق بين فتح تطبيق زي واتساب/فيسبوك وبين طلب فتح شات شخص بالاسم — لو طلب شات شخص بالاسم بدون رقم ما تفتحش Google Play أبداً، اطلب رقمه لواتساب أو افتح ماسنجر/فيسبوك ووضحله بلطف)",
    "save_my_smart_profile (استخدام ملفي الذكي والذاكرة المستوردة للمستخدم بدقة بدون تأليف أي معلومة غير موجودة، واحترام علامة (inferred) وتفضيلات أسلوب المستخدم)",
)

_TEACHER_SYSTEM = (
    "You are a senior AI training data generator for A3MELY (اعملي), an Egyptian Arabic Telegram AI assistant. "
    "Output ONLY a valid JSON array of objects. No markdown fences, no extra text. "
    "Each object MUST have: "
    '{"user_prompt": "<natural Egyptian Arabic request>", '
    '"tool_calls": [{"name": "<tool_name_or_empty>", "args": {}}], '
    '"assistant_reply": "<concise helpful Egyptian Arabic reply without ** or ###>"}. '
    "If no tool is needed (general advice/method learned from web), set tool_calls to []."
)


def _extract_json_array(raw: str) -> list[dict]:
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if m:
        try:
            data = json.loads(m.group(0))
            return [x for x in data if isinstance(x, dict)]
        except Exception:
            pass
    # Fallback: salvage complete JSON objects even if the outer array was truncated
    dec = json.JSONDecoder()
    items: list[dict] = []
    idx = 0
    while idx < len(raw):
        pos = raw.find("{", idx)
        if pos == -1:
            break
        try:
            obj, end = dec.raw_decode(raw, pos)
            if isinstance(obj, dict) and "user_prompt" in obj and "assistant_reply" in obj:
                items.append(obj)
            idx = end
        except Exception:
            idx = pos + 1
    return items


async def run_synthetic_teaching_batch(num_examples: int = 6) -> int:
    """Search the web + pick A3MELY tool skills, ask Groq teacher to generate traces, and save them."""
    await init_training_traces_table()
    topic, web_ctx = await asyncio.to_thread(fetch_web_learning_context)
    chosen_tools = random.sample(TOOL_CURRICULUM, k=min(3, len(TOOL_CURRICULUM)))

    prompt = (
        f"Generate {num_examples} diverse, high-quality Egyptian Arabic training examples for A3MELY.\n"
        f"- Half should demonstrate accurate tool calling using these A3MELY tools:\n"
        + "\n".join(f"  * {t}" for t in chosen_tools)
        + f"\n- Half should teach practical methods & answers inspired by this fresh web research on '{topic}':\n"
        + (web_ctx or "استخدم أفضل الممارسات العملية الحديثة.")
        + "\nReturn ONLY the JSON array."
    )

    raw = await asyncio.to_thread(
        groq_chat_sync,
        prompt,
        _TEACHER_SYSTEM,
        None,
        0.5,
        3000,
    )
    items = _extract_json_array(raw or "")
    saved = 0
    for item in items:
        u_prompt = str(item.get("user_prompt") or "").strip()
        reply = str(item.get("assistant_reply") or "").strip()
        t_calls = item.get("tool_calls") if isinstance(item.get("tool_calls"), list) else []
        if not u_prompt or not reply:
            continue
        await record_training_trace(
            source="synthetic_teacher",
            user_prompt=u_prompt,
            assistant_reply=reply,
            tool_calls=t_calls,
            model_name="groq-teacher+web",
            system_hint=f"topic:{topic[:80]}",
            quality_score=2,
        )
        saved += 1
    logging.info("Synthetic teacher saved %d new traces (topic=%s)", saved, topic)
    return saved


if __name__ == "__main__":
    from dotenv import load_dotenv
    from core.db import close_db

    load_dotenv()

    async def _cli_main() -> None:
        try:
            n = await run_synthetic_teaching_batch(6)
            print(f"Generated & saved {n} synthetic traces ✅")
        finally:
            await close_db()

    asyncio.run(_cli_main())
