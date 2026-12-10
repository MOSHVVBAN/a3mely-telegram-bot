"""Zero-Overhead Multi-Part Telegram Message Coalescer & Recent Long-Paste Buffer.

Solves two real-world Telegram limitations without adding any delay to normal messages:
1. Telegram automatically splits pasted text > 4,096 chars into multiple rapid messages.
   When a long chunk arrives (>= 1,200 chars), we briefly debounce (~1.8s, reset per chunk)
   and stitch all consecutive chunks into ONE unified message so the bot reacts and replies
   ONCE instead of replying separately to every split fragment.
2. Stores the user's full verbatim pasted document (up to 150k chars, 20-min TTL) in RAM
   so follow-up commands like "حط الكلام ده في pdf" or "اعملهم pdf" always have 100% of
   the original lecture with zero truncation.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

# Default thresholds (configurable in tests)
DEFAULT_LONG_CHUNK_THRESHOLD = 1200
DEFAULT_DEBOUNCE_SEC = 1.8
DEFAULT_MAX_WAIT_SEC = 12.0
DEFAULT_MAX_CHUNKS = 14
RECENT_DOC_TTL_SEC = 20 * 60
RECENT_DOC_APPEND_WINDOW_SEC = 90.0
RECENT_DOC_MAX_CHARS = 150_000


@dataclass
class _PendingBatch:
    primary_message: Any
    chunks: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.monotonic)
    timer_task: asyncio.Task | None = None


@dataclass
class _RecentDocument:
    chunks: list[str]
    updated_at: float


_PENDING_BUFFERS: dict[int, _PendingBatch] = {}
_RECENT_LONG_DOCS: dict[int, _RecentDocument] = {}

# Exclusions so we never hijack image-to-pdf, pdf-merge, expense-pdf, or questions about an existing PDF
_PDF_EXPORT_EXCLUDE_RE = re.compile(
    r"(?:صور|صورة|صوره|ادمج|دمج|مصاريف|مصروف|فاتورة|فواتير|سيرة|سي\s*في|\bcv\b|خطاب\s+رسمي|"
    r"لخص\s+(?:ال)?pdf|اشرح\s+(?:ال)?pdf|اقرا\s+(?:ال)?pdf|اقرأ\s+(?:ال)?pdf|"
    r"كويز\s+من\s+(?:ال)?pdf|اسئلة\s+من\s+(?:ال)?pdf|أسئلة\s+من\s+(?:ال)?pdf)",
    re.IGNORECASE,
)

# Transformation / rewrite / partial-edit intents that MUST go to the AI PDF editor (NEVER local verbatim re-send!)
_PDF_TRANSFORM_OR_EDIT_RE = re.compile(
    r"(?:بطريقتي|بطريقتى|باسلوبي|بأسلوبي|باسلوب|بأسلوب|بالمصري|بالمصرى|بالعامية|بالعاميه|مصري|مصرى|"
    r"بطريقه\s+مصريه|بطريقة\s+مصرية|عيد\s+صياغ|اعيد\s+صياغ|أعيد\s+صياغ|اعاده\s+صياغ|إعادة\s+صياغ|"
    r"اكتب\s+الكلام.{0,30}(?:تاني|تانى|بطريقتي|بالمصري|من\s+جديد)|"
    r"اكتبه.{0,25}(?:تاني|تانى|بطريقتي|بالمصري|من\s+جديد)|"
    r"شيل\s+(?:الجزء|الفقرة|الفقره|القسم|الحته|الحتة|المقطع|ده|دي)|"
    r"احذف\s+(?:الجزء|الفقرة|الفقره|القسم|الحته|الحتة|المقطع|ده|دي)|"
    r"امسح\s+(?:الجزء|الفقرة|الفقره|القسم|ده|دي)|"
    r"عدل\s+(?:في|فى|على|علي)?\s*(?:ال)?pdf|غير\s+(?:في|فى|اسلوب|أسلوب|طريقة|طريقه)|"
    r"ضيف\s+(?:جزء|قسم|فقرة|شرح)|زود\s+(?:جزء|قسم|فقرة|شرح)|ترجم\s+(?:ال)?(?:كلام|نص|pdf)|"
    r"\b(?:rewrite|rephrase|paraphrase|egyptian|in\s+my\s+style|remove\s+(?:this|the)\s+(?:part|section)|"
    r"delete\s+(?:this|the)\s+(?:part|section)|edit\s+(?:the\s+)?pdf)\b)",
    re.IGNORECASE,
)

# Natural Arabic & English PDF conversion/export intents
_PDF_EXPORT_INTENT_RE = re.compile(
    r"(?:"
    r"(?:حطه|حطها|حطهم|حط\s+(?:الكلام|النص|الشرح|المحاضرة|المحاضره|المحتوى|الجزء|ده|دول|كل\s+ده)(?:\s+ده|\s+كله)?)\s+(?:في|فى|ف)\s*(?:ملف\s+)?pdf"
    r"|(?:اعمله|اعملها|اعملهم|اعملي|اعمللى|اعمل)\s*(?:لي|لى|لنا)?\s*(?:ده|دول|الكلام(?:\s+ده)?|الشرح|المحاضرة|المحاضره)?\s*(?:في\s+|فى\s+|ف\s+|كـ?\s*)?(?:ملف\s+)?pdf"
    r"|(?:حوله|حولها|حولهم|حولي|حول)\s*(?:ده|دول|الكلام(?:\s+ده)?|النص|الشرح|المحاضرة|المحاضره)?\s*(?:لـ?\s*|الى\s+|إلى\s+|في\s+|فى\s+)?(?:ملف\s+)?pdf"
    r"|(?:ابعته|ابعتها|ابعتهم|ابعتهولي|ابعتهولى|صدره|صدرها|صدرهم|عايزه|عايزها|عايزهم|عايز\s+الكلام(?:\s+ده)?|اكتبه|اكتبهم)\s*(?:في\s+|فى\s+|ف\s+|كـ?\s*)?(?:ملف\s+)?pdf"
    r"|\b(?:put\s+(?:this|it|them|all\s+of\s+this)\s+(?:in|into)\s+(?:a\s+)?pdf|"
    r"make\s+(?:this|it|them)\s+(?:a\s+)?pdf|"
    r"convert\s+(?:this|it|them)?\s*to\s+pdf|"
    r"export\s+(?:this|it|them)?\s*(?:as|to)\s+pdf|"
    r"save\s+(?:this|it|them)?\s*(?:as|to)\s+pdf)\b"
    r")",
    re.IGNORECASE,
)

# Matches a standalone short PDF command line at the start or end of a pasted lecture
_SHORT_PDF_CMD_LINE_RE = re.compile(
    r"^[\s\-•:*»«\"'()]*?(?:لو\s+سمحت|ممكن|عايزك|من\s+فضلك|يا\s+\S+)?[\s،,:]*?"
    r"(?:حطه|حطها|حطهم|حط\s+الكلام|حط\s+ده|اعمله|اعملها|اعملهم|اعملي|اعمل|حوله|حولها|حولهم|حول|ابعته|صدره|عايزه|عايزهم|put|make|convert|export|save)"
    r".{0,90}pdf[\s.!؟?،,:]*$",
    re.IGNORECASE,
)


def is_pdf_transform_or_edit_request(text: str) -> bool:
    """Return True when the user wants to rewrite, restyle (e.g. Egyptian / 'بطريقتي'),
    remove a section ('شيل الجزء ده'), or edit an existing PDF rather than verbatim raw export."""
    s = (text or "").strip()
    if not s:
        return False
    probe = s if len(s) <= 280 else f"{s[:240]}\n{s[-240:]}"
    return bool(_PDF_TRANSFORM_OR_EDIT_RE.search(probe))


def is_pdf_export_request(text: str) -> bool:
    """Return True ONLY if the user is asking for verbatim paste-to-PDF export (NOT rewrite/edit/remove)."""
    s = (text or "").strip()
    if not s or "pdf" not in s.lower():
        return False
    # Check exclusion only on short messages or on the first/last 220 chars (the command wrapper),
    # so words like "مصاريف" or "صورة" inside a 5,000-char pasted lecture don't block export!
    probe = s if len(s) <= 260 else f"{s[:220]}\n{s[-220:]}"
    if _PDF_EXPORT_EXCLUDE_RE.search(probe):
        return False
    if _PDF_TRANSFORM_OR_EDIT_RE.search(probe):
        return False
    return bool(_PDF_EXPORT_INTENT_RE.search(probe))


def strip_pdf_command_wrapper(text: str) -> str:
    """Remove only the short leading/trailing PDF instruction line from a pasted lecture,
    preserving 100% of the actual study/document content."""
    raw = (text or "").strip()
    if not raw:
        return ""
    lines = raw.splitlines()
    # Strip short PDF command lines from top
    while lines and len(lines[0].strip()) <= 140 and (
        not lines[0].strip() or _SHORT_PDF_CMD_LINE_RE.match(lines[0].strip())
    ):
        if not lines[0].strip():
            lines.pop(0)
            continue
        lines.pop(0)
    # Strip short PDF command lines from bottom
    while lines and len(lines[-1].strip()) <= 140 and (
        not lines[-1].strip() or _SHORT_PDF_CMD_LINE_RE.match(lines[-1].strip())
    ):
        if not lines[-1].strip():
            lines.pop()
            continue
        lines.pop()
    cleaned = "\n".join(lines).strip()
    # If the command was glued inline at the very start of line 1 before a colon/newline, clean only the prefix
    if cleaned and len(cleaned) > 250:
        inline_prefix = re.match(
            r"^(?:(?:ممكن|لو\s+سمحت|عايزك)\s+)?(?:حط(?:ه|هم|ها|\s+الكلام\s+ده)?|اعمل(?:ه|هم|لي|ها)?|حول(?:ه|هم|ها)?)\s+(?:في|فى|ف|لـ?|الى|إلى)?\s*(?:ملف\s+)?pdf\s*[:،\-]+\s*",
            cleaned,
            re.IGNORECASE,
        )
        if inline_prefix:
            cleaned = cleaned[inline_prefix.end():].strip()
    return cleaned


def remember_long_user_text(user_id: int, text: str, *, now: float | None = None) -> None:
    """Cache the user's full verbatim pasted content in RAM (TTL 20 min, up to 150k chars).
    Consecutive long pastes within 90s are automatically stitched together so multi-part
    manual pastes never overwrite earlier parts!"""
    cleaned = strip_pdf_command_wrapper(text)
    if len(cleaned) < 250:
        return
    ts = time.monotonic() if now is None else now
    existing = _RECENT_LONG_DOCS.get(user_id)
    if (
        existing is not None
        and (ts - existing.updated_at) <= RECENT_DOC_APPEND_WINDOW_SEC
        and cleaned not in existing.chunks
    ):
        total_len = sum(len(c) for c in existing.chunks)
        if total_len + len(cleaned) <= RECENT_DOC_MAX_CHARS:
            existing.chunks.append(cleaned)
            existing.updated_at = ts
            return
    _RECENT_LONG_DOCS[user_id] = _RecentDocument(
        chunks=[cleaned[:RECENT_DOC_MAX_CHARS]],
        updated_at=ts,
    )


def get_recent_long_user_text(
    user_id: int,
    max_age_sec: float = RECENT_DOC_TTL_SEC,
    *,
    now: float | None = None,
) -> str | None:
    """Return the user's recently pasted full verbatim text, or None if expired/absent."""
    doc = _RECENT_LONG_DOCS.get(user_id)
    if doc is None:
        return None
    ts = time.monotonic() if now is None else now
    if (ts - doc.updated_at) > max_age_sec:
        _RECENT_LONG_DOCS.pop(user_id, None)
        return None
    merged = "\n\n".join(c for c in doc.chunks if c.strip()).strip()
    return merged or None


def set_recent_long_user_text(user_id: int, text: str, *, now: float | None = None) -> None:
    """Replace the user's cached long-text document verbatim (used after PDF edits/rewrites)."""
    body = (text or "").strip()
    if not body:
        return
    ts = time.monotonic() if now is None else now
    _RECENT_LONG_DOCS[user_id] = _RecentDocument(
        chunks=[body[:RECENT_DOC_MAX_CHARS]],
        updated_at=ts,
    )


def clear_recent_long_user_text(user_id: int) -> None:
    """Clear the cached long-paste buffer for a user."""
    _RECENT_LONG_DOCS.pop(user_id, None)


def has_pending_coalesce(user_id: int) -> bool:
    """Return True if user_id currently has an open multi-part coalescing batch."""
    return user_id in _PENDING_BUFFERS


async def _flush_batch(
    user_id: int,
    on_ready: Callable[[Any, str], Awaitable[None]],
) -> None:
    batch = _PENDING_BUFFERS.pop(user_id, None)
    if not batch or not batch.chunks:
        return
    merged_text = "\n\n".join(c.strip() for c in batch.chunks if c and c.strip()).strip()
    if not merged_text:
        return
    remember_long_user_text(user_id, merged_text)
    try:
        await on_ready(batch.primary_message, merged_text)
    except Exception:
        logging.exception("Error while flushing coalesced message batch for user %s", user_id)


async def coalesce_incoming_text(
    user_id: int,
    message: Any,
    text: str,
    on_ready: Callable[[Any, str], Awaitable[None]],
    *,
    debounce_sec: float = DEFAULT_DEBOUNCE_SEC,
    long_threshold: int = DEFAULT_LONG_CHUNK_THRESHOLD,
    max_wait_sec: float = DEFAULT_MAX_WAIT_SEC,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> bool:
    """Buffer and merge rapid multi-part long Telegram messages for a user.

    Returns:
        False -> Message was NOT buffered (normal short message with 0ms delay).
                 Caller should process immediately.
        True  -> Message WAS absorbed into the coalescer; `on_ready(primary_msg, merged_text)`
                 will be invoked once automatically when the debounce window completes.
    """
    stripped = (text or "").strip()
    existing = _PENDING_BUFFERS.get(user_id)

    # Fast path: short standalone message with no active batch -> 0ms latency!
    if existing is None and len(stripped) < long_threshold:
        return False

    now = time.monotonic()
    if existing is None:
        batch = _PendingBatch(
            primary_message=message,
            chunks=[stripped],
            started_at=now,
        )
        _PENDING_BUFFERS[user_id] = batch
    else:
        batch = existing
        batch.chunks.append(stripped)
        if batch.timer_task and not batch.timer_task.done():
            batch.timer_task.cancel()

    elapsed = now - batch.started_at
    if len(batch.chunks) >= max_chunks or elapsed >= max_wait_sec:
        asyncio.create_task(_flush_batch(user_id, on_ready))
        return True

    remaining_cap = max(0.05, max_wait_sec - elapsed)
    delay = min(debounce_sec, remaining_cap)

    async def _delayed_flush() -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        await _flush_batch(user_id, on_ready)

    batch.timer_task = asyncio.create_task(_delayed_flush())
    return True
