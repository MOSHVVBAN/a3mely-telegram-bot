"""Smart Fridge Chef (شيف التلاجة الاقتصادي) with Self-Learning FTS5 Knowledge Cache.
Checks local learned recipes first (0 API); if new, generates 3 budget-friendly Egyptian
recipes and teaches the local brain so future requests with similar ingredients cost 0 API."""
import asyncio
import logging
import os
import re

from core.db import record_local_brain_hit
from knowledge import search_knowledge_base, store_knowledge_entry

_CHEF_RE = re.compile(
    r"(?:عندي\s+في\s+التلاجة|عندي\s+في\s+الثلاجة|عندي\s+ف\s+التلاجة|في\s+التلاجة|شيف\s+التلاجة|اعمل\s+اكل\s+ايه|أعمل\s+أكل\s+إيه|اطبخ\s+ايه|أطبخ\s+إيه|مكونات\s+الاكل)\s*[:،,-]?\s*(.+)",
    re.IGNORECASE,
)


def _generate_recipes_sync(ingredients: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "⚠️ الخدمة غير متاحة مؤقتاً، جرب تاني بعد لحظة."
    from google import genai

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        f"أنت شيف مصري شاطر واقتصادي اسمك 'اعملي'. المستخدم عنده المكونات دي في البيت:\n{ingredients}\n\n"
        "اقترح 3 أكلات سريعة ولذيذة واقتصادية بالمكونات دي فقط (مع بهارات البيت العادية).\n"
        "اكتبهم بالعربي بشكل منظم ومختصر بدون علامات **:\n"
        "1️⃣ اسم الأكلة — الوقت التقريبي\n"
        "• الطريقة: (سطرين واضحين)\n"
        "(وهكذا للـ 3 أكلات)"
    )
    try:
        resp = client.models.generate_content(model=model_name, contents=prompt)
        out = (resp.text or "").replace("**", "").strip()
        if out:
            return f"🍳 أفكار أكلات سريعة من اللي عندك:\n\n{out}"
    except Exception:
        logging.exception("Fridge chef generation failed")
    return "⚠️ حصل ضغط مؤقت أثناء تجهيز الوصفات، جرب تاني بعد لحظة."


async def try_local_fridge_chef(norm: str, clean_raw: str, today_str: str) -> str | None:
    """Self-learning Fridge Chef: local KB hit (0 API) -> model -> auto-learn."""
    m = _CHEF_RE.search(clean_raw)
    if not m:
        return None
    ingredients = m.group(1).strip()
    if len(ingredients) < 3:
        return "🍳 قولي إيه المكونات اللي عندك في التلاجة (مثلاً: عندي في التلاجة بيض وجبنة وطماطم ومكرونة) وهطلعلك 3 أكلات سريعة!"

    kb_query = f"وصفات أكل بمكونات {ingredients}"
    cached = await search_knowledge_base(kb_query)
    if cached:
        await record_local_brain_hit(today_str)
        return cached[1]

    reply = await asyncio.to_thread(_generate_recipes_sync, ingredients)
    if reply.startswith("🍳"):
        await store_knowledge_entry(kb_query, reply)
    return reply
