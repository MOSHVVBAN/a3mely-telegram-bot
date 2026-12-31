"""Gemini client management, fallback chains, response text extraction, and Telegram formatting."""
from __future__ import annotations

import asyncio
import os
import re
from google import genai

from core.agent_runtime.model_config import (
    build_gemini_generation_config,
    build_groq_fallback_system_prompt,
    compute_output_token_budget,
    is_gemini_4_model,
    response_was_token_starved,
)
from core.security import redact_sensitive_output

_genai_client: genai.Client | None = None
_ai_semaphore: asyncio.Semaphore | None = None

_EMPTY_EXECUTION_FALLBACK_MSG = (
    "⚠️ حصل تعثّر مؤقت ومقدرتش أنفّذ طلبك بالكامل — ابعتلي المطلوب تاني أو وضّحلي التفاصيل وهنفّذهولك فوراً 🙏"
)

_DEFAULT_GEMINI_FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemini-4-carbon",
)

_CASUAL_CHITCHAT_RE = re.compile(
    r"^(?:ازيك|إزيك|عامل\s+ايه|عامل\s+إيه|اخبارك|أخبارك|السلام\s+عليكم|اهلا|أهلا|مرحبا|"
    r"صباح\s+الخير|مساء\s+الخير|شكرا|شكراً|تسلم|تمام|ماشي|حاضر|اوك|أوك|باي|تصبح\s+على\s+خير|"
    r"hi|hello|hey|thanks|thank\s+you|ok|okay|bye|good\s+morning|good\s+night)[\s!?.؟،]*$",
    re.IGNORECASE,
)

_COMPLEX_REASONING_RE = re.compile(
    r"(?:برمج|كود|خط[ةه]|تحليل|مقارن[ةه]|تقرير|بحث|استراتيج|مشروع|ملخص|صمم|هندس|خوارزم|"
    r"اكتبلي|اشرحلي\s+بالتفصيل|حل\s+(?:المس[أا]ل[ةه]|الامتحان|الواجب|الكويز)|"
    r"بعدين|وبعدها|وكمان|اعمل\s+لي|ظبطلي|راجعلي|ادخل\s+على|افتحلي\s+الموقع|"
    r"\b(?:code|debug|refactor|architect|strategy|analyze|analyse|research|"
    r"compare|report|essay|algorithm|database|schema|deploy|plan|explain\s+in\s+detail)\b)",
    re.IGNORECASE,
)


def select_smart_model_for_turn(
    user_message: str,
    *,
    is_compound: bool = False,
    has_media: bool = False,
) -> str:
    """Balanced Smart Router (Efficiency + Full Capability):
    - Fast/low-quota `gemini-3.5-flash-lite` for casual chat, greetings, and quick single-intent Q&A.
    - Strong `gemini-4-hydrogen` for compound, longer (>160 chars), multi-step action, or deep reasoning turns.
    """
    if has_media:
        return os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")

    default_fast = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    if os.getenv("GEMINI_SMART_ROUTING", "1").strip().lower() in ("0", "false", "off"):
        return default_fast

    msg = (user_message or "").strip()
    if not msg:
        return default_fast
    if not is_compound and len(msg) <= 40 and _CASUAL_CHITCHAT_RE.match(msg):
        return default_fast

    if is_compound or len(msg) > 160 or _COMPLEX_REASONING_RE.search(msg):
        return os.getenv("GEMINI_COMPLEX_MODEL", "gemini-4-hydrogen")
    return default_fast


_QUOTA_COOLDOWN_UNTIL: dict[str, float] = {}


def mark_model_quota_exhausted(model_name: str, cooldown_sec: float = 300.0) -> None:
    """Temporarily deprioritize a 429-exhausted model so subsequent turns skip it in 0ms."""
    import time as _t

    if model_name:
        _QUOTA_COOLDOWN_UNTIL[model_name.strip()] = _t.time() + cooldown_sec


def get_agent_model_chain(primary_model: str) -> list[str]:
    """Return ordered, deduplicated Gemini models to try when primary hits 503/429 spikes."""
    import time as _t

    env_fallbacks = [
        m.strip()
        for m in (os.getenv("GEMINI_FALLBACK_MODELS", "") or "").split(",")
        if m.strip()
    ]
    raw_chain = [primary_model.strip(), *env_fallbacks, *_DEFAULT_GEMINI_FALLBACK_MODELS]
    deduped: list[str] = []
    for m in raw_chain:
        if m and m not in deduped:
            deduped.append(m)
    now = _t.time()
    healthy = [m for m in deduped if _QUOTA_COOLDOWN_UNTIL.get(m, 0.0) <= now]
    cooling = [m for m in deduped if _QUOTA_COOLDOWN_UNTIL.get(m, 0.0) > now]
    return healthy + cooling


def _is_transient_model_error(exc: Exception) -> bool:
    """Detect transient Gemini demand spikes / rate limits / gateway timeouts that warrant retry or failover."""
    s = str(exc).upper()
    return any(
        tok in s
        for tok in (
            "503",
            "429",
            "500",
            "504",
            "UNAVAILABLE",
            "OVERLOADED",
            "RESOURCE_EXHAUSTED",
            "HIGH DEMAND",
            "DEADLINE_EXCEEDED",
            "INTERNAL",
        )
    )


def _is_model_not_found_error(exc: Exception) -> bool:
    s = str(exc).upper()
    return "404" in s or "NOT_FOUND" in s or "NOT FOUND" in s


_HEAVY_TASK_HINTS = (
    "pdf", "بي دي اف", "بي دي إف", "diagram", "مخطط", "plantuml", "mermaid",
    "graphviz", "docx", "word", "excel", "xlsx", "تقرير", "ملخص شامل",
    "بحث عميق", "deep research", "محاضر", "شابتر", "chapter", "سلايد",
    "presentation", "cv", "سيرة ذاتية", "على الكمبيوتر", "على اللاب", "على الموبايل",
    "[محتوى الملف المرفق:", "[ملفات المحادثة", "drive.google.com", "drive.usercontent.google.com",
    "فيديو", "video",
)


def compute_adaptive_turn_timeout(
    user_text: str = "",
    *,
    has_media: bool = False,
    has_file: bool = False,
    is_long_doc: bool = False,
) -> float:
    """Return adaptive backend turn timeout: 90s for normal chat, 300s (5m) for heavy tasks."""
    low = (user_text or "").lower()
    if (
        has_media
        or has_file
        or is_long_doc
        or len(low) > 600
        or any(h in low for h in _HEAVY_TASK_HINTS)
    ):
        return 300.0
    return 90.0


_genai_clients_by_key: dict[str, genai.Client] = {}


def get_genai_client(model: str = "") -> genai.Client:
    from core.api_key_pool import get_gemini_api_key, make_genai_client

    key = get_gemini_api_key(model=model) or os.environ.get("GEMINI_API_KEY", "")
    cli = _genai_clients_by_key.get(key)
    if cli is None:
        cli = make_genai_client(key)
        _genai_clients_by_key[key] = cli
    return cli


def get_ai_semaphore() -> asyncio.Semaphore:
    global _ai_semaphore
    if _ai_semaphore is None:
        max_conc = int(os.getenv("MAX_CONCURRENT_AI_CALLS", "50"))
        _ai_semaphore = asyncio.Semaphore(max_conc)
    return _ai_semaphore


def _clean_telegram_text(text: str, *, preserve_markdown: bool = False) -> str:
    import re as _re

    raw = redact_sensitive_output((text or "").strip())
    if preserve_markdown:
        return _re.sub(r"\n{3,}", "\n\n", raw).strip()
    # Strip raw Markdown formatting that renders as ugly literal symbols in plain-text Telegram messages
    raw = raw.replace("**", "")
    raw = _re.sub(r"```[a-zA-Z0-9_-]*\n?", "", raw)
    raw = _re.sub(r"`([^`\n]{1,120})`", r"\1", raw)
    raw = _re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", raw)
    raw = _re.sub(r"\n{3,}", "\n\n", raw).strip()

    # Add invisible RTL mark (\u200f) to Arabic lines containing English so Telegram never flips bullets/colons
    out_lines: list[str] = []
    for line in raw.splitlines():
        s = line.rstrip()
        has_ar = any("\u0600" <= ch <= "\u06ff" for ch in s)
        has_en = any("a" <= ch.lower() <= "z" for ch in s)
        if has_ar and has_en and not s.startswith("\u200f"):
            s = "\u200f" + s
        out_lines.append(s)
    return "\n".join(out_lines)


def _extract_response_text(response) -> str:
    """Safely extract visible text from a Gemini response without crashing on thought/function parts."""
    if response is None:
        return ""
    try:
        txt = response.text
        if txt and str(txt).strip():
            return str(txt).strip()
    except Exception:
        pass
    try:
        candidates = getattr(response, "candidates", None) or []
        parts_out: list[str] = []
        for cand in candidates[:1]:
            content = getattr(cand, "content", None)
            for part in (getattr(content, "parts", None) or []):
                if getattr(part, "thought", False):
                    continue
                ptxt = getattr(part, "text", None)
                if ptxt and str(ptxt).strip():
                    parts_out.append(str(ptxt).strip())
        return "\n".join(parts_out).strip()
    except Exception:
        return ""


def resolve_agent_reply(raw_text: str, tool_calls: list[dict]) -> tuple[str, bool]:
    """Resolve final text safely without EVER faking 'تم التنفيذ ✅' when zero tools executed.
    Returns `(resolved_text, needs_retry)`."""
    cleaned = (raw_text or "").strip()
    if cleaned:
        return cleaned, False
    if not tool_calls:
        return "", True
    called_names = {str(c.get("name") or c.get("tool") or "") for c in tool_calls}
    if "generate_ats_cv_pdf" in called_names:
        return "__SILENT__", False
    if called_names & {"generate_excel_or_pdf_file", "edit_or_rewrite_recent_pdf", "generate_formal_letter_pdf", "create_qr_code"}:
        return "📄 جهّزتلك الملف وبعتّهولك فوق ✅\nقولي لو تحب أعدّل أو أضيف فيه أي حاجة!", False
    if "create_interactive_telegram_quiz" in called_names:
        return "🎯 بعتلك أسئلة الكويز فوق — اختار الإجابة الصح وشوف نتيجتك فوراً!", False
    return "✅ نفّذتلك المطلوب بنجاح — قولي لو تحب نكمّل أو نعدّل أي تفصيلة!", False


def _extract_stream_chunk_text(chunk) -> str:
    """Extract raw visible text from a streaming chunk WITHOUT stripping token whitespace."""
    if chunk is None:
        return ""
    try:
        candidates = getattr(chunk, "candidates", None) or []
        parts_out: list[str] = []
        for cand in candidates[:1]:
            content = getattr(cand, "content", None)
            for part in (getattr(content, "parts", None) or []):
                if getattr(part, "thought", False):
                    continue
                ptxt = getattr(part, "text", None)
                if ptxt:
                    parts_out.append(str(ptxt))
        if parts_out:
            return "".join(parts_out)
    except Exception:
        pass
    try:
        txt = getattr(chunk, "text", None)
        if txt:
            return str(txt)
    except Exception:
        pass
    return ""


async def send_chat_message_maybe_streaming(chat, message_parts: list, on_stream_chunk=None):
    """Send message to `chat`, streaming visible token deltas to `on_stream_chunk` when supported."""
    if on_stream_chunk is not None and hasattr(chat, "send_message_stream"):
        chunks: list[str] = []
        last_chunk = None
        try:
            stream_iter = await chat.send_message_stream(message_parts)
            async for chunk in stream_iter:
                last_chunk = chunk
                piece = _extract_stream_chunk_text(chunk)
                if piece:
                    chunks.append(piece)
                    try:
                        on_stream_chunk(piece)
                    except Exception:
                        pass
            return last_chunk, "".join(chunks).strip()
        except (AttributeError, TypeError, NotImplementedError):
            if chunks:
                return last_chunk, "".join(chunks).strip()
    resp = await chat.send_message(message_parts)
    return resp, _extract_response_text(resp)
