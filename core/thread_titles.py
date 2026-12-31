"""Strict thread title sanitizer & fast async AI smart-title generator for A3MELY Web App."""
from __future__ import annotations

import asyncio
import re

_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MD_SYNTAX_RE = re.compile(r"[*_`~#>]+")
_BULLET_PREFIX_RE = re.compile(r"^(?:[-•●▪▫*+]|\d+[.)])\s+")
_QUOTES_RE = re.compile(r"[\"'«»“”‘’]+")
_TRAILING_JUNK_RE = re.compile(r"[\s.,،:;!؟?\-_/*~`#(\[{\u200f\u200e]+$")
_LEADING_JUNK_RE = re.compile(r"^[\s.,،:;!\-_/*~`#)\]}\u200f\u200e]+")


def sanitize_thread_title(raw: str, max_len: int = 44) -> str:
    """Strip all Markdown, quotes, newlines & dangling symbols; cut cleanly on word boundaries."""
    text = str(raw or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = _MD_IMAGE_RE.sub(r"\1", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _MD_SYNTAX_RE.sub(" ", text)
    text = _QUOTES_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = _BULLET_PREFIX_RE.sub("", text).strip()
    text = _LEADING_JUNK_RE.sub("", text)
    text = _TRAILING_JUNK_RE.sub("", text)

    if len(text) > max_len:
        cut = text[: max_len + 1]
        sp = cut.rfind(" ")
        if sp >= max(8, max_len // 3):
            text = cut[:sp]
        else:
            text = text[:max_len]
        text = _TRAILING_JUNK_RE.sub("", text)

    return text.strip() or "محادثة جديدة"


def _build_title_prompt(user_msg: str, reply_text: str, attached_label: str) -> str:
    parts = []
    if attached_label:
        parts.append(f"الملفات المرفقة: {attached_label[:160]}")
    if user_msg:
        parts.append(f"رسالة المستخدم: {user_msg[:400]}")
    if reply_text:
        parts.append(f"ملخص الرد: {reply_text[:400]}")
    ctx = "\n".join(parts)
    return (
        "اكتب عنواناً قصيراً ومعبّراً لهذه المحادثة في 3 إلى 5 كلمات فقط، بنفس لغة المستخدم.\n"
        "قواعد صارمة:\n"
        "- ممنوع تماماً استخدام أي رموز Markdown (**, *, _, #, `, >) أو علامات تنصيص أو نقاط في الآخر.\n"
        "- اكتب العنوان مباشرة فقط بدون أي مقدمات أو شرح.\n\n"
        f"{ctx}"
    )


def _generate_title_sync(prompt: str) -> str:
    # 1. Fastest/cheapest Gemini flash-lite
    try:
        from core.api_key_pool import get_gemini_api_key, make_genai_client

        key = get_gemini_api_key("fast")
        if key:
            cli = make_genai_client(key)
            for model in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite-preview", "gemini-2.5-flash-lite"):
                try:
                    resp = cli.models.generate_content(model=model, contents=prompt)
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt:
                        return txt
                except Exception:
                    continue
    except Exception:
        pass

    # 2. Fast Groq fallback
    try:
        from core.groq_client import groq_chat_sync

        txt = groq_chat_sync(
            prompt,
            system_prompt="Return ONLY a clean 3-5 word conversation title without Markdown, quotes, or trailing punctuation.",
            temperature=0.2,
            max_tokens=40,
            record_trace=False,
        )
        if txt:
            return txt
    except Exception:
        pass
    return ""


async def generate_smart_thread_title(
    user_msg: str,
    reply_text: str = "",
    attached_label: str = "",
) -> str:
    """Generate a clean 3-5 word smart title on the fastest model, always sanitized."""
    clean_user = sanitize_thread_title(user_msg, max_len=120)
    if not clean_user and not attached_label:
        return ""
    prompt = _build_title_prompt(user_msg, reply_text, attached_label)
    try:
        raw = await asyncio.wait_for(asyncio.to_thread(_generate_title_sync, prompt), timeout=4.5)
        if raw:
            first_line = raw.strip().splitlines()[0]
            cleaned = sanitize_thread_title(first_line, max_len=44)
            if cleaned and cleaned != "محادثة جديدة":
                return cleaned
    except Exception:
        pass
    fallback_src = attached_label or user_msg
    return sanitize_thread_title(fallback_src, max_len=40)


__all__ = ["generate_smart_thread_title", "sanitize_thread_title"]
