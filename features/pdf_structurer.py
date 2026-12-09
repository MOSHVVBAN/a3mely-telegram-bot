"""Smart Low-API Markdown Structurer for raw/unformatted text before WeasyPrint PDF rendering.
1. Skips AI (0 API) if text already has Markdown headings.
2. Caches structured Markdown in SQLite by SHA-256 hash so it is never wasted (0 API on repeat).
3. Uses cheap `gemini-3.5-flash-lite` in 20k-char chunks to add H1/H2/H3, bullets, tables,
   callout boxes, and inline `code` pills WITHOUT dropping any academic content."""
import asyncio
import hashlib
import logging
import os

from core.groq_client import groq_chat_sync
from features.summary_cache import get_cached_video_summary, save_video_summary_and_learn

_CHUNK_SIZE = 4500


def needs_ai_structuring(text: str) -> bool:
    """Return True if text lacks Markdown headings or has mashed-together walls of text."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return False
    has_headings = sum(1 for l in lines if l.startswith(("# ", "## ", "### "))) >= 2
    avg_len = sum(len(l) for l in lines) / len(lines)
    return (not has_headings) or avg_len > 350


def _structure_chunk_sync(chunk: str, chunk_idx: int = 0) -> str:
    prompt = (
        "أنت منسّق محاضرات جامعية محترف. أعد تنسيق النص التالي إلى Markdown منظم جداً وجميل للطباعة كـ PDF، "
        "مع الالتزام الصارم بـ:\n"
        "1. لا تحذف أو تختصر أي معلومة أكاديمية أو مثال أو تعريف من النص الأصلي.\n"
        "2. افصل العناوين الرئيسية بـ `# ` والفرعية بـ `## ` والجزئية بـ `### `.\n"
        "3. حوّل المقارنات لجداول Markdown (`| العمود 1 | العمود 2 |`) — مهم جداً: كل صف في الجدول لازم يكون في سطر واحد فقط (استخدم `<br>` جوه الخلية لو محتاج سطر جديد وممنوع تكسر الصف على سطرين!).\n"
        "4. ضع المصطلحات الإنجليزية المهمة داخل backticks مثل `Entity` أو `Primary Key`.\n"
        "5. ابدأ الملاحظات المهمة بـ `ملحوظة:` والأمثلة بـ `مثال:` في سطر منفصل.\n"
        "6. ممنوع ترسم كود `<svg>` يدوياً أبداً! لو في رسمة ER أو علاقة بين كيانات (زي Student — Enrolls — Course)، اكتبها بـ HTML نظيف في سطر واحد كده:\n"
        "`<div class=\"er-row\"><span class=\"er-box\">Student</span><span class=\"er-arrow\">—</span><span class=\"er-rel\">Enrolls</span><span class=\"er-arrow\">—</span><span class=\"er-box\">Course</span></div>`\n"
        "وأي كود برمجي أو SQL حطه في بلوك ``` مستقل.\n"
        "أرجع النص المنسّق فقط بدون أي مقدمات.\n\n"
        f"{chunk}"
    )
    # Rotate across Groq models so each chunk uses a fresh TPM bucket (3x free throughput!)
    rot_models = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")
    preferred = rot_models[chunk_idx % len(rot_models)]
    groq_out = groq_chat_sync(
        prompt,
        system_prompt="You are an expert Arabic/English academic Markdown formatter.",
        model=preferred,
        temperature=0.15,
        max_tokens=3000,
    ) or groq_chat_sync(
        prompt,
        system_prompt="You are an expert Arabic/English academic Markdown formatter.",
        temperature=0.15,
        max_tokens=3000,
    )
    if groq_out and len(groq_out) >= len(chunk) * 0.80:
        return groq_out

    # 2. Fallback to Gemini if Groq is unavailable
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return chunk
    from google import genai

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    try:
        resp = client.models.generate_content(model=model_name, contents=prompt)
        out = (resp.text or "").strip()
        if len(out) >= len(chunk) * 0.80:
            return out
    except Exception:
        logging.exception("PDF chunk structuring failed; keeping original chunk")
    return chunk


async def structure_text_for_pdf(raw_text: str) -> str:
    """Return clean structured Markdown (0 API if already formatted or cached in SQLite)."""
    if not needs_ai_structuring(raw_text):
        return raw_text

    digest = hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()[:16]
    cache_key = f"pdf_md_v4:{digest}"
    cached = await get_cached_video_summary(cache_key)
    if cached:
        return cached

    chunks: list[str] = []
    pos = 0
    n = len(raw_text)
    while pos < n:
        end = min(pos + _CHUNK_SIZE, n)
        if end < n:
            cut = raw_text.rfind("\n", pos + _CHUNK_SIZE // 2, end)
            if cut == -1:
                cut = raw_text.rfind(" ", pos + _CHUNK_SIZE // 2, end)
            if cut != -1:
                end = cut
        chunks.append(raw_text[pos:end].strip())
        pos = end
    chunks = [c for c in chunks if c]
    # Cap chunks at 25 (~112KB) so even huge 100KB lecture notes get 100% formatted via fast Groq
    structured_parts: list[str] = []
    for idx, ch in enumerate(chunks[:25]):
        structured_parts.append(await asyncio.to_thread(_structure_chunk_sync, ch, idx))
        if idx + 1 < min(len(chunks), 25):
            await asyncio.sleep(1.8)
    if len(chunks) > 25:
        structured_parts.extend(chunks[25:])

    result = "\n\n".join(structured_parts)
    if result.strip() != raw_text.strip():
        await save_video_summary_and_learn(cache_key, result)
    return result
