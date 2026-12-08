"""Modular PDF Merger using `pypdf` (100% local, $0 API)."""
import asyncio
from collections import OrderedDict
import io
import time
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from core.db import record_local_brain_hit

MAX_PDF_FILES = 15
MAX_ACTIVE_SESSIONS = 100
SESSION_TTL_SEC = 1800.0  # 30 minutes
MAX_SESSION_BYTES = 35 * 1024 * 1024  # 35 MB per session

# {user_id: (last_activity_monotonic, [pdf_bytes, ...])}
_merge_sessions: OrderedDict[int, tuple[float, list[bytes]]] = OrderedDict()


def _prune_expired_sessions() -> None:
    now = time.monotonic()
    expired = [uid for uid, (ts, _) in _merge_sessions.items() if (now - ts) > SESSION_TTL_SEC]
    for uid in expired:
        _merge_sessions.pop(uid, None)
    while len(_merge_sessions) > MAX_ACTIVE_SESSIONS:
        _merge_sessions.popitem(last=False)


def is_merging_pdf(user_id: int) -> bool:
    _prune_expired_sessions()
    return user_id in _merge_sessions


def start_pdf_merge(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    _prune_expired_sessions()
    _merge_sessions[user_id] = (time.monotonic(), [])
    _merge_sessions.move_to_end(user_id)
    _prune_expired_sessions()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ إلغاء", callback_data="pdfm_cancel")]]
    )
    return (
        "📚 وضع دمج ملفات PDF مفعّل!\n\n"
        "ابعت ملفات الـ PDF اللي عايز تدمجها بالترتيب، ولما تخلص اضغط على زرار الدمج 👇",
        kb,
    )


def add_pdf_to_merge(user_id: int, pdf_bytes: bytes) -> tuple[str, InlineKeyboardMarkup]:
    _prune_expired_sessions()
    entry = _merge_sessions.get(user_id)
    files = entry[1] if entry else []
    _merge_sessions[user_id] = (time.monotonic(), files)
    _merge_sessions.move_to_end(user_id)

    if len(files) >= MAX_PDF_FILES:
        return f"⚠️ وصلت للحد الأقصى ({MAX_PDF_FILES} ملف).", build_merge_kb(len(files))
    current_bytes = sum(len(b) for b in files)
    if current_bytes + len(pdf_bytes) > MAX_SESSION_BYTES:
        return "⚠️ وصلت للحد الأقصى لحجم الملفات في الجلسة (35 ميجا). اضغط تحت لدمج الملفات الحالية:", build_merge_kb(len(files))
    files.append(pdf_bytes)
    return f"✅ استلمت ملف PDF رقم {len(files)}! ابعت الباقي أو اضغط للدمج:", build_merge_kb(len(files))


def build_merge_kb(count: int) -> InlineKeyboardMarkup:
    rows = []
    if count >= 2:
        rows.append([InlineKeyboardButton(text=f"📚 ادمجهم الآن ({count} ملفات)", callback_data="pdfm_build")])
    rows.append([InlineKeyboardButton(text="❌ إلغاء", callback_data="pdfm_cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_pdf_merge(user_id: int) -> None:
    _merge_sessions.pop(user_id, None)


def _merge_sync(raw_pdfs: list[bytes]) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for raw in raw_pdfs:
        writer.append(io.BytesIO(raw))
    buf = io.BytesIO()
    writer.write(buf)
    writer.close()
    return buf.getvalue()


async def build_and_pop_merged_pdf(user_id: int) -> BufferedInputFile | None:
    _prune_expired_sessions()
    entry = _merge_sessions.pop(user_id, None)
    raw_pdfs = entry[1] if entry else None
    if not raw_pdfs or len(raw_pdfs) < 2:
        return None
    merged = await asyncio.to_thread(_merge_sync, raw_pdfs)
    return BufferedInputFile(merged, filename="a3mely_merged.pdf")


async def try_local_pdf_merge_cmd(norm: str, today_str: str) -> str | None:
    triggers = ("دمج pdf", "ادمج pdf", "دمج ملفات pdf", "ادمج ملفات pdf", "merge pdf")
    if any(t in norm for t in triggers):
        await record_local_brain_hit(today_str)
        return "__START_PDF_MERGE__"
    return None