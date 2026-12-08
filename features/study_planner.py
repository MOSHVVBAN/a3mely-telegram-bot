"""Smart Weighted Study Planner (صانع خطة المذاكرة الذكي).
Accounts for subject difficulty, heavy backlogs (التراكمات), chapter counts,
available days, and includes review & rest buffers."""
import asyncio
import logging
import os
import re

_PLANNER_RE = re.compile(
    r"(?:خطة\s+مذاكرة|خطه\s+مذاكره|جدول\s+مذاكرة|جدول\s+مذاكره|نظملي\s+مذاكرتي|رتبلي\s+مذاكرتي|اعملي\s+جدول\s+مذاكرة)\s*[:،,-]?\s*(.*)",
    re.IGNORECASE,
)


def _generate_study_plan_sync(details: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "⚠️ الخدمة غير متاحة مؤقتاً، جرب تاني بعد لحظة."
    from google import genai

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        "أنت خبير تخطيط دراسي ذكي اسمك 'اعملي'. صمّم خطة مذاكرة واقعية ومتوازنة جداً بناءً على كلام الطالب التالي:\n"
        f"{details}\n\n"
        "قواعد الخطة:\n"
        "1. وزّع الوقت بذكاء حسب حجم كل مادة والتراكمات وصعوبتها (المادة التقيلة أو اللي فيها تراكمات أكبر تاخد عدد ساعات وأيام أكتر وتتحط في أول اليوم وقت التركيز العالي).\n"
        "2. ادمج مادة تقيلة مع مادة خفيفة في نفس اليوم عشان الطالب ميتعبش.\n"
        "3. سيب وقت للمراجعة النهائية وحل امتحانات سابقة في آخر الخطة.\n"
        "4. اكتبها بالعربي بشكل منظم جداً بدون علامات ** أو ###، واستخدم:\n"
        "📅 اليوم 1:\n• ...\n\n"
        "وفي الآخر نصيحة سريعة واحدة للالتزام."
    )
    try:
        resp = client.models.generate_content(model=model_name, contents=prompt)
        out = (resp.text or "").replace("**", "").replace("###", "").strip()
        if out:
            return f"📅 خطة المذاكرة الذكية بتاعتك:\n\n{out}"
    except Exception:
        logging.exception("Study planner generation failed")
    return "⚠️ حصل ضغط مؤقت أثناء تجهيز خطة المذاكرة، جرب تاني بعد لحظة."


async def try_local_study_planner(norm: str, clean_raw: str) -> str | None:
    m = _PLANNER_RE.search(clean_raw.strip())
    if not m:
        return None
    details = m.group(1).strip()
    if len(details) < 10:
        return (
            "📅 عشان أعملك خطة مذاكرة مظبوطة بالمللي، ابعتلي:\n"
            "• أسماء المواد وحجم كل مادة أو التراكمات اللي فيها\n"
            "• فاضل كام يوم على الامتحانات\n"
            "• تقدر تذاكر كام ساعة في اليوم\n\n"
            "مثال: «خطة مذاكرة: عندي برمجة (تراكمات كتير) ورياضة (متوسطة) وحقوق (خفيفة)، فاضل 7 أيام وبذاكر 5 ساعات يومياً»"
        )
    return await asyncio.to_thread(_generate_study_plan_sync, details)
