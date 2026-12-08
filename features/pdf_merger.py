"""Modular PDF Merger using `pypdf` (100% local, $0 API)."""
import asyncio
import io
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from core.db import record_local_brain_hit

_merge_sessions: dict[int, list[bytes]] = {}
MAX_PDF_FILES = 15


def is_merging_pdf(user_id: int) -> bool:
    return user_id in _merge_sessions


def start_pdf_merge(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    _merge_sessions[user_id] = []
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ إلغاء", callback_data="pdfm_cancel")]]
    )
    return (
        "📚 وضع دمج ملفات PDF مفعّل!\n\n"
        "ابعت ملفات الـ PDF اللي عايز تدمجها بالترتيب، ولما تخلص اضغط على زرار الدمج 👇",
        kb,
    )


def add_pdf_to_merge(user_id: int, pdf_bytes: bytes) -> tuple[str, InlineKeyboardMarkup]:
    files = _merge_sessions.setdefault(user_id, [])
    if len(files) >= MAX_PDF_FILES:
        return f"⚠️ وصلت للحد الأقصى ({MAX_PDF_FILES} ملف).", build_merge_kb(len(files))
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
    raw_pdfs = _merge_sessions.pop(user_id, None)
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
