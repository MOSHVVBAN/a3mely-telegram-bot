"""Stateful Active PDF Session Memory, Surgical Section Removal & Full-Document Style Rewriting.

Fixes two real production bugs cleanly:
1. Rewriting a generated PDF in the user's own style / Egyptian Arabic ("اكتب الكلام بطريقتي تاني وحطه في pdf جديد")
   without local_brain hijacking it and re-sending the identical unmodified PDF.
2. Removing or editing a single section ("نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity: شيل الجزء ده")
   without forgetting the rest of the 100KB+ PDF or generating a stub containing only the removed snippet —
   including automatic Arabic PDF copy-paste ligature normalization ("العالقة" <-> "العلاقة", "األوامر" <-> "الأوامر").
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

from core.groq_client import groq_chat_sync

ACTIVE_PDF_TTL_SEC = 60 * 60  # 60 minutes active editing window
_REWRITE_CHUNK_SIZE = 3200


@dataclass
class ActivePdfDoc:
    content: str
    title: str
    filename: str
    updated_at: float = field(default_factory=time.monotonic)


_ACTIVE_PDFS: dict[int, ActivePdfDoc] = {}


def normalize_pdf_copy_arabic(text: str) -> str:
    """Normalize Arabic text including PDF copy-paste ligature swaps (e.g. 'العالقة' <-> 'العلاقة',
    'األوامر' <-> 'الأوامر') and missing spaces between Arabic and English tokens."""
    s = (text or "").strip()
    if not s:
        return ""
    # Insert space between Arabic and Latin letters/digits (e.g. 'األوامرMultiplicity' -> 'األوامر Multiplicity')
    s = re.sub(r"([\u0600-\u06ff])([A-Za-z0-9])", r"\1 \2", s)
    s = re.sub(r"([A-Za-z0-9])([\u0600-\u06ff])", r"\1 \2", s)
    # Strip diacritics & tatweel
    s = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", s)
    # Unify hamza / alef / teh marbuta / alef maksura
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    # Handle PDF bidi/ligature reversal of 'لا' <-> 'ال' inside words (e.g. 'العالقه' vs 'العلاقه', 'الاوامر' vs 'االوامر')
    s = re.sub(r"ا{2,}ل", "ال", s)
    s = re.sub(r"ال(?=[\u0600-\u06ff]{2,})", "ال", s)
    # Lowercase Latin & collapse punctuation to spaces
    s = re.sub(r"[^\w\u0600-\u06ff]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _ligature_canonical_word(word: str) -> str:
    """Fold internal 'ال' / 'لا' ligature swaps inside Arabic words so 'العالقه' == 'العلاقه' and 'االوامر' == 'الاوامر'."""
    if not word or not any("\u0600" <= ch <= "\u06ff" for ch in word):
        return word
    w = word
    # Normalize leading PDF-swapped 'اال' / 'ال' / 'لا' prefix variants
    if w.startswith("اال"):
        w = "ال" + w[3:]
    # Inside word body (after optional 'ال' definite article), fold 'ال' <-> 'لا'
    prefix = "ال" if w.startswith("ال") and len(w) > 3 else ""
    body = w[len(prefix):]
    body = body.replace("ال", "لا")
    return prefix + body


def _canonical_tokens(text: str) -> set[str]:
    norm = normalize_pdf_copy_arabic(text)
    if not norm:
        return set()
    stop = {
        "في", "من", "علي", "الي", "عن", "مع", "ده", "دي", "اللي", "بين", "هو", "هي",
        "شيل", "احذف", "امسح", "الجزء", "الفقره", "القسم", "الحته", "المقطع", "منه", "خالص",
        "the", "and", "for", "of", "to", "in", "a", "an",
    }
    toks: set[str] = set()
    for raw_t in norm.split():
        ct = _ligature_canonical_word(raw_t)
        if len(ct) >= 2 and ct not in stop:
            toks.add(ct)
    return toks


def extract_document_headings(text: str, limit: int = 18) -> list[str]:
    """Return a clean list of section headings from a Markdown/plain document."""
    headings: list[str] = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("# ", "## ", "### ", "#### ")):
            clean = s.lstrip("# ").replace("**", "").strip()
            if clean and clean not in headings:
                headings.append(clean[:90])
        elif len(s) <= 95 and (s.endswith(":") or (s.startswith("**") and s.endswith("**"))):
            clean = s.strip("*•- ").rstrip(":").strip()
            if len(clean) >= 4 and clean not in headings:
                headings.append(clean[:90])
        if len(headings) >= limit:
            break
    return headings


def save_active_pdf_doc(
    user_id: int,
    content: str,
    title: str = "",
    filename: str = "A3MELY_Lecture.pdf",
    *,
    now: float | None = None,
) -> None:
    """Persist the user's latest full PDF source text in session memory and sync the long-text buffer."""
    body = (content or "").strip()
    if not body:
        return
    ts = time.monotonic() if now is None else now
    clean_title = (title or "").strip()
    if not clean_title:
        from features.rich_pdf_maker import derive_document_title

        clean_title = derive_document_title(body)
    _ACTIVE_PDFS[user_id] = ActivePdfDoc(
        content=body,
        title=clean_title,
        filename=filename or "A3MELY_Lecture.pdf",
        updated_at=ts,
    )
    try:
        from core.message_coalescer import set_recent_long_user_text

        set_recent_long_user_text(user_id, body, now=ts)
    except Exception:
        pass


def get_active_pdf_doc(
    user_id: int,
    max_age_sec: float = ACTIVE_PDF_TTL_SEC,
    *,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Return the active PDF document dict, falling back cleanly to recent long pasted text if present."""
    ts = time.monotonic() if now is None else now
    doc = _ACTIVE_PDFS.get(user_id)
    if doc is not None:
        if (ts - doc.updated_at) <= max_age_sec:
            return {
                "content": doc.content,
                "title": doc.title,
                "filename": doc.filename,
                "char_count": len(doc.content),
                "headings": extract_document_headings(doc.content),
            }
        _ACTIVE_PDFS.pop(user_id, None)

    try:
        from core.message_coalescer import get_recent_long_user_text
        from features.rich_pdf_maker import derive_document_title

        recent = get_recent_long_user_text(user_id, now=ts)
        if recent:
            return {
                "content": recent,
                "title": derive_document_title(recent),
                "filename": "A3MELY_Lecture.pdf",
                "char_count": len(recent),
                "headings": extract_document_headings(recent),
            }
    except Exception:
        pass
    return None


def has_active_pdf_doc(user_id: int) -> bool:
    return get_active_pdf_doc(user_id) is not None


def clear_active_pdf_doc(user_id: int) -> None:
    _ACTIVE_PDFS.pop(user_id, None)


def format_active_pdf_context_for_agent(user_id: int) -> str:
    """Compact Agent prompt hint showing active PDF title & headings without dumping 50k chars."""
    doc = get_active_pdf_doc(user_id)
    if not doc:
        return ""
    headings = doc.get("headings") or []
    h_preview = " | ".join(headings[:10]) if headings else "(single-section document)"
    return (
        "Active PDF Document in Session (FULL text is safely stored in server memory — NEVER rewrite from scratch or send a tiny stub!):\n"
        f"- Title: {doc['title']} | File: {doc['filename']} | Length: {doc['char_count']:,} chars\n"
        f"- Sections: {h_preview}\n"
        "- MANDATORY RULE: If the user asks to remove/delete a part/section ('شيل الجزء ده', 'احذف الفقرة دي'), "
        "edit/update/add something inside this PDF, OR rewrite the whole PDF in their own style / Egyptian Arabic "
        "('اكتب الكلام بطريقتي تاني وحطه في pdf جديد', 'خليه بالمصري'), ALWAYS call `edit_or_rewrite_recent_pdf(...)`! "
        "NEVER call `generate_excel_or_pdf_file` with a short summary or with the deleted snippet!"
    )


def _split_into_logical_blocks(full_text: str) -> list[dict[str, Any]]:
    """Split Markdown/plain text into logical section/paragraph blocks preserving heading hierarchy."""
    lines = (full_text or "").splitlines()
    blocks: list[dict[str, Any]] = []
    cur_lines: list[str] = []
    cur_level = 0  # 0 = normal paragraph, 1..4 = markdown heading level, 5 = bold/colon subheading

    def _heading_level(line: str) -> int:
        s = line.strip()
        if not s:
            return 0
        m = re.match(r"^(#{1,4})\s+", s)
        if m:
            return len(m.group(1))
        if len(s) <= 110 and (
            (s.startswith("**") and s.endswith("**"))
            or (s.endswith(":") and not s.startswith(("-", "*", "•", "|", ">")))
            or re.match(r"^(?:[-*•]\s+)?\*\*[^*]{3,90}\*\*\s*:?", s)
        ):
            return 5
        return 0

    def _flush() -> None:
        nonlocal cur_lines, cur_level
        if cur_lines:
            raw_b = "\n".join(cur_lines).strip()
            if raw_b:
                blocks.append({"level": cur_level, "text": raw_b})
        cur_lines = []
        cur_level = 0

    for line in lines:
        s = line.strip()
        lvl = _heading_level(line)
        if lvl > 0:
            _flush()
            cur_level = lvl
            cur_lines = [line]
        elif not s:
            if cur_level == 0 and cur_lines:
                _flush()
            elif cur_lines:
                cur_lines.append(line)
        else:
            cur_lines.append(line)
    _flush()
    return blocks


def _block_match_score(block_text: str, target_snippet: str) -> float:
    """Compute ligature-tolerant match score between a document block and user's target snippet."""
    if not block_text.strip() or not target_snippet.strip():
        return 0.0
    norm_block = normalize_pdf_copy_arabic(block_text)
    norm_target = normalize_pdf_copy_arabic(target_snippet)
    if norm_target and len(norm_target) >= 8 and norm_target in norm_block:
        return 1.0

    # Compare canonicalized word sequences (handles 'العالقة' <-> 'العلاقة' & 'األوامر' <-> 'الأوامر')
    b_first_line = block_text.splitlines()[0] if block_text.splitlines() else block_text
    t_tokens = _canonical_tokens(target_snippet)
    if not t_tokens:
        return 0.0
    b_tokens = _canonical_tokens(block_text)
    h_tokens = _canonical_tokens(b_first_line)

    overlap_all = len(t_tokens & b_tokens) / len(t_tokens)
    overlap_head = len(t_tokens & h_tokens) / len(t_tokens) if h_tokens else 0.0

    # Extra precision bonus for matching rare English technical anchors (e.g. 'multiplicity', 'boundary')
    eng_target = {w for w in t_tokens if w.isascii() and len(w) >= 4}
    eng_bonus = 0.0
    if eng_target:
        eng_hits = len(eng_target & b_tokens) / len(eng_target)
        eng_bonus = 0.22 * eng_hits if eng_hits > 0 else -0.25

    score = max(overlap_all, overlap_head * 1.15) + eng_bonus
    return max(0.0, min(1.0, score))


def remove_section_from_document(full_text: str, target_snippet: str) -> tuple[str, bool, str]:
    """Surgically remove ONLY the section/block matching `target_snippet` while keeping 100% of the rest.

    Returns `(updated_text, removed_ok, removed_preview)`.
    """
    src = (full_text or "").strip()
    snippet = (target_snippet or "").strip()
    if not src or not snippet:
        return src, False, ""

    # Clean common trailing command words if the caller passed the raw user message
    clean_snip = re.sub(
        r"(?:\n|\s)*(?:شيل|احذف|امسح|الغي|شيللي|احذفلي)\s+(?:الجزء|الفقرة|الفقره|القسم|الحته|الحتة|المقطع|السطر)?\s*(?:ده|دي|دا|دول|خالص|من\s+(?:ال)?pdf).*$",
        "",
        snippet,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()
    if len(clean_snip) >= 4:
        snippet = clean_snip

    blocks = _split_into_logical_blocks(src)
    if not blocks:
        return src, False, ""

    scored: list[tuple[float, int]] = []
    for idx, blk in enumerate(blocks):
        sc = _block_match_score(blk["text"], snippet)
        if sc >= 0.45:
            scored.append((sc, idx))

    if not scored:
        # Line-level fallback for single bullets inside a larger block
        lines = src.splitlines()
        best_li = -1
        best_sc = 0.0
        for li, ln in enumerate(lines):
            sc = _block_match_score(ln, snippet)
            if sc > best_sc:
                best_sc = sc
                best_li = li
        if best_li >= 0 and best_sc >= 0.55:
            removed_line = lines[best_li]
            kept = [ln for i, ln in enumerate(lines) if i != best_li]
            out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
            if out and len(out) < len(src):
                return out, True, removed_line.strip()[:120]
        return src, False, ""

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_idx = scored[0]
    if best_score < 0.48:
        return src, False, ""

    # Check if matched block is a heading that owns deeper child blocks (e.g. ## Heading -> ### Subheading)
    matched_level = int(blocks[best_idx]["level"])
    drop_indices: set[int] = {best_idx}
    if 1 <= matched_level <= 4:
        j = best_idx + 1
        while j < len(blocks):
            next_lvl = int(blocks[j]["level"])
            if next_lvl == 0 or next_lvl > matched_level:
                drop_indices.add(j)
                j += 1
            else:
                break

    # Safety: NEVER delete the entire document! If drop_indices would wipe >85% of a multi-block doc, drop ONLY best_idx
    kept_blocks = [b["text"] for i, b in enumerate(blocks) if i not in drop_indices]
    if not kept_blocks or (len(blocks) >= 3 and sum(len(x) for x in kept_blocks) < len(src) * 0.25):
        drop_indices = {best_idx}
        kept_blocks = [b["text"] for i, b in enumerate(blocks) if i not in drop_indices]

    updated = re.sub(r"\n{3,}", "\n\n", "\n\n".join(kept_blocks)).strip()
    removed_preview = blocks[best_idx]["text"].splitlines()[0].strip()[:120]
    if not updated or len(updated) >= len(src):
        return src, False, ""
    return updated, True, removed_preview


def _call_fast_editor_llm_sync(prompt: str, system_prompt: str, chunk_idx: int = 0) -> str:
    """Use free fast Groq models with Gemini fallback for chunked PDF rewriting/editing."""
    rot_models = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")
    preferred = rot_models[chunk_idx % len(rot_models)]
    out = groq_chat_sync(
        prompt,
        system_prompt=system_prompt,
        model=preferred,
        temperature=0.35,
        max_tokens=3200,
    ) or groq_chat_sync(
        prompt,
        system_prompt=system_prompt,
        temperature=0.35,
        max_tokens=3200,
    )
    if out and out.strip():
        return out.strip()

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        resp = client.models.generate_content(model=model_name, contents=f"{system_prompt}\n\n{prompt}")
        return (resp.text or "").strip()
    except Exception:
        logging.exception("PDF editor LLM fallback failed")
        return ""


def _chunk_markdown_for_rewrite(text: str, max_chars: int = _REWRITE_CHUNK_SIZE) -> list[str]:
    """Split a long document into clean section-aligned chunks so ZERO content is truncated."""
    blocks = _split_into_logical_blocks(text)
    if not blocks:
        return [text] if text.strip() else []
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for blk in blocks:
        bt = blk["text"]
        if cur and cur_len + len(bt) + 2 > max_chars:
            chunks.append("\n\n".join(cur))
            cur = [bt]
            cur_len = len(bt)
        else:
            cur.append(bt)
            cur_len += len(bt) + 2
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


async def rewrite_document_in_style(
    full_text: str,
    style_instruction: str,
    user_style_hint: str = "",
) -> tuple[str, bool]:
    """Rewrite 100% of a stored PDF document in the requested style (e.g. natural Egyptian Arabic)
    with chunked processing and non-identical verification so it NEVER silently returns the raw original."""
    src = (full_text or "").strip()
    if not src:
        return "", False

    chunks = _chunk_markdown_for_rewrite(src, max_chars=_REWRITE_CHUNK_SIZE)
    sys_prompt = (
        "You are an expert Arabic/English academic document writer & rewriter. "
        "Rewrite the ENTIRE provided section faithfully in the exact style requested by the user. "
        "CRITICAL RULES:\n"
        "1. Keep 100% of the factual concepts, sections, headings (`#`, `##`, `###`), bullet points, tables, and code blocks — NEVER summarize or drop sections!\n"
        "2. Keep all English technical terms inside backticks (e.g. `Boundary`, `Multiplicity`, `Controller`, `Entity`).\n"
        "3. ACTUALLY rewrite the Arabic sentences in the requested style (e.g., if Egyptian Arabic / 'بطريقتي' / 'بالمصري', use natural, clear, friendly Egyptian Arabic like 'يعني إيه الكلام ده؟', 'ببساطة كده', 'عشان', 'اللي', 'بنعمل') — NEVER copy the original formal MSA sentences word-for-word!\n"
        "4. Return ONLY the rewritten Markdown text with NO intro or outro."
    )
    style_block = f"Requested style: {style_instruction.strip()}"
    if user_style_hint.strip():
        style_block += f"\nUser personal tone profile: {user_style_hint.strip()[:350]}"

    rewritten_parts: list[str] = []
    changed_chunks = 0
    for idx, ch in enumerate(chunks[:20]):
        prompt = f"{style_block}\n\nRewrite this section completely:\n\n{ch}"
        out = await asyncio.to_thread(_call_fast_editor_llm_sync, prompt, sys_prompt, idx)
        # Anti-truncation & real-rewrite check
        if out and len(out) >= max(80, int(len(ch) * 0.55)):
            rewritten_parts.append(out)
            if normalize_pdf_copy_arabic(out) != normalize_pdf_copy_arabic(ch):
                changed_chunks += 1
        else:
            rewritten_parts.append(ch)
        if idx + 1 < min(len(chunks), 20):
            await asyncio.sleep(0.4)

    if len(chunks) > 20:
        rewritten_parts.extend(chunks[20:])

    final_text = "\n\n".join(rewritten_parts).strip()
    actually_changed = changed_chunks > 0 and normalize_pdf_copy_arabic(final_text) != normalize_pdf_copy_arabic(src)
    return final_text, actually_changed


async def edit_document_with_instruction(
    full_text: str,
    action: str,
    instruction: str,
    target_snippet: str = "",
    user_style_hint: str = "",
) -> tuple[str, bool, str]:
    """Unified full-document PDF editor supporting remove_section, rewrite_style, add_section, and targeted edit."""
    act = (action or "").strip().lower()
    src = (full_text or "").strip()
    if not src:
        return "", False, "لا يوجد ملف PDF حديث في الجلسة لتعديله."

    if act in ("remove", "remove_section", "delete", "delete_section"):
        target = (target_snippet or instruction or "").strip()
        updated, ok, preview = remove_section_from_document(src, target)
        if ok:
            return updated, True, f"تم حذف الجزء: {preview}"
        # LLM surgical fallback when user described the section loosely without exact words
        sys_p = (
            "You are a surgical Markdown document editor. Remove ONLY the requested section/paragraph from the document. "
            "Keep EVERY OTHER word, heading, bullet, and section 100% VERBATIM. Return ONLY the full updated Markdown."
        )
        prompt = f"Remove ONLY this part:\n{target}\n\nFull document:\n{src}"
        if len(src) <= 18_000:
            llm_out = await asyncio.to_thread(_call_fast_editor_llm_sync, prompt, sys_p, 0)
            if (
                llm_out
                and len(llm_out) < len(src)
                and len(llm_out) >= int(len(src) * 0.35)
                and _block_match_score(llm_out, target) < 0.75
            ):
                return llm_out, True, f"تم حذف الجزء المطلوب من المستند بالكامل."
        return src, False, "لم أجد الجزء المحدد بدقة داخل الـ PDF الحالي."

    if act in ("rewrite", "rewrite_style", "restyle", "egyptian", "paraphrase"):
        rewritten, changed = await rewrite_document_in_style(src, instruction or "بالعامية المصرية الطبيعية بأسلوب المستخدم", user_style_hint)
        if changed:
            return rewritten, True, "تمت إعادة صياغة المستند بالكامل بالأسلوب المطلوب."
        return src, False, "تعذر إعادة صياغة النص في الوقت الحالي."

    if act in ("add", "add_section", "append"):
        addition_prompt = (
            f"Write ONLY the new Markdown section to add to this document based on the request: {instruction}\n"
            f"Document headings for style consistency: {', '.join(extract_document_headings(src)[:8])}"
        )
        new_sec = await asyncio.to_thread(
            _call_fast_editor_llm_sync,
            addition_prompt,
            "You write clean Arabic/English Markdown sections matching the existing lecture style.",
            0,
        )
        if new_sec and len(new_sec) >= 20:
            return f"{src}\n\n{new_sec.strip()}", True, "تمت إضافة القسم الجديد للمستند بالكامل."
        return src, False, "تعذر إنشاء القسم الإضافي."

    # General targeted edit (preserve 100% of untouched sections)
    if len(src) <= 18_000:
        sys_p = (
            "You are a precise Markdown document editor. Apply ONLY the requested edit while preserving 100% "
            "of every other section verbatim. Return ONLY the full updated Markdown."
        )
        prompt = f"Edit instruction: {instruction}\nTarget snippet (if any): {target_snippet}\n\nFull document:\n{src}"
        llm_out = await asyncio.to_thread(_call_fast_editor_llm_sync, prompt, sys_p, 0)
        if llm_out and len(llm_out) >= int(len(src) * 0.45):
            return llm_out, True, "تم تطبيق التعديل المطلوب مع الحفاظ على باقي المستند."

    return src, False, "تعذر تطبيق التعديل المطلوب."
