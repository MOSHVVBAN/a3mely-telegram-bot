"""Smart Reply & Tone Coach (صانع الردود الدبلوماسية) with Self-Learning FTS5 Cache.
Generates 3 ready-to-copy replies (diplomatic, firm, brief) and teaches the local brain
reusable reply templates so common situations are answered at 0 API in the future."""
import asyncio
import logging
import os
import re

from core.db import record_local_brain_hit
from knowledge import search_knowledge_base, store_knowledge_entry

_REPLY_RE = re.compile(
    r"^(?:رد\s+عليه|رد\s+عليها|أرد\s+عليه\s+إزاي|ارد\s+عليه\s+ازاي|أرد\s+اقوله\s+ايه|ارد\s+اقوله\s+ايه|صيغلي\s+رد|اكتبلي\s+رد|عايز\s+رد)\s*[:،,-]?\s*(.+)$",
    re.IGNORECASE,
)


def _generate_smart_replies_sync(situation: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "⚠️ الخدمة غير متاحة مؤقتاً، جرب تاني بعد لحظة."
    from google import genai

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        f"أنت خبير تواصل وكتابة ردود محترفة اسمك 'اعملي'. المستخدم محتاج رد مناسب للموقف ده:\n{situation}\n\n"
        "اكتبله 3 ردود جاهزة للنسخ فوراً باللغة العربية الطبيعية (بدون علامات ** أو مقدمات طويلة):\n"
        "1️⃣ رد دبلوماسي وشيك:\n...\n\n"
        "2️⃣ رد حازم ومحترم:\n...\n\n"
        "3️⃣ رد قصير ومباشر:\n..."
    )
    try:
        resp = client.models.generate_content(model=model_name, contents=prompt)
        out = (resp.text or "").replace("**", "").strip()
        if out:
            return f"💬 اختار الرد الأنسب وانسخه فوراً:\n\n{out}"
    except Exception:
        logging.exception("Smart reply coach generation failed")
    return "⚠️ حصل ضغط مؤقت أثناء صياغة الرد، جرب تاني بعد لحظة."


async def try_local_reply_coach(norm: str, clean_raw: str, today_str: str) -> str | None:
    """Self-learning Smart Reply Coach: local KB hit (0 API) -> model -> auto-learn."""
    m = _REPLY_RE.match(clean_raw.strip())
    if not m:
        return None
    situation = m.group(1).strip()
    if len(situation) < 5:
        return "💬 ابعتلي الموقف أو الرسالة وقولي (مثلاً: رد عليه بشياكة إني مش هقدر أحضر النهاردة) وهجهزلك 3 ردود جاهزة!"

    kb_query = f"صياغة رد مناسب على {situation}"
    cached = await search_knowledge_base(kb_query)
    if cached:
        await record_local_brain_hit(today_str)
        return cached[1]

    reply = await asyncio.to_thread(_generate_smart_replies_sync, situation)
    if reply.startswith("💬"):
        await store_knowledge_entry(kb_query, reply)
    return reply
