"""Modular Images-to-PDF collector & converter (100% local using Pillow, zero external APIs)."""
import asyncio
from collections import OrderedDict
import io
import time
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from PIL import Image

from core.db import record_local_brain_hit

MAX_PDF_IMAGES = 25
MAX_ACTIVE_SESSIONS = 100
SESSION_TTL_SEC = 1800.0  # 30 minutes
MAX_SESSION_BYTES = 25 * 1024 * 1024  # 25 MB per session

# {user_id: (last_activity_monotonic, [img_bytes, ...])}
_pdf_sessions: OrderedDict[int, tuple[float, list[bytes]]] = OrderedDict()


def _prune_expired_sessions() -> None:
    now = time.monotonic()
    expired = [uid for uid, (ts, _) in _pdf_sessions.items() if (now - ts) > SESSION_TTL_SEC]
    for uid in expired:
        _pdf_sessions.pop(uid, None)
    while len(_pdf_sessions) > MAX_ACTIVE_SESSIONS:
        _pdf_sessions.popitem(last=False)


def is_collecting_pdf(user_id: int) -> bool:
    _prune_expired_sessions()
    return user_id in _pdf_sessions


def start_pdf_session(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    _prune_expired_sessions()
    _pdf_sessions[user_id] = (time.monotonic(), [])
    _pdf_sessions.move_to_end(user_id)
    _prune_expired_sessions()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ إلغاء", callback_data="pdf_cancel")],
        ]
    )
    text = (
        "📄 وضع تحويل الصور لـ PDF مفعّل!\n\n"
        "ابعت الصور اللي عايز تجمعها في ملف واحد (صورة ورا التانية)، "
        "ولما تخلص اضغط على زرار التحويل 👇"
    )
    return text, kb


def add_image_to_pdf_session(user_id: int, img_bytes: bytes) -> tuple[str, InlineKeyboardMarkup]:
    _prune_expired_sessions()
    entry = _pdf_sessions.get(user_id)
    imgs = entry[1] if entry else []
    _pdf_sessions[user_id] = (time.monotonic(), imgs)
    _pdf_sessions.move_to_end(user_id)

    if len(imgs) >= MAX_PDF_IMAGES:
        return (
            f"⚠️ وصلت للحد الأقصى ({MAX_PDF_IMAGES} صورة). اضغط تحت لتحويلهم لـ PDF الآن:",
            build_pdf_action_kb(len(imgs)),
        )
    current_bytes = sum(len(b) for b in imgs)
    if current_bytes + len(img_bytes) > MAX_SESSION_BYTES:
        return (
            "⚠️ وصلت للحد الأقصى لحجم الصور في الجلسة (25 ميجا). اضغط تحت لتحويل الصور الحالية لـ PDF:",
            build_pdf_action_kb(len(imgs)),
        )
    imgs.append(img_bytes)
    return (
        f"✅ استلمت الصورة رقم {len(imgs)}! ابعت باقي الصور أو اضغط تحت للتحويل:",
        build_pdf_action_kb(len(imgs)),
    )


def build_pdf_action_kb(count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"📄 حوّلهم لـ PDF ({count} صور)", callback_data="pdf_build")],
            [InlineKeyboardButton(text="❌ إلغاء", callback_data="pdf_cancel")],
        ]
    )


def cancel_pdf_session(user_id: int) -> None:
    _pdf_sessions.pop(user_id, None)


def _render_pdf_bytes_sync(raw_images: list[bytes]) -> bytes:
    pil_pages: list[Image.Image] = []
    for raw in raw_images:
        img = Image.open(io.BytesIO(raw))
        if img.mode != "RGB":
            img = img.convert("RGB")
        pil_pages.append(img)
    buf = io.BytesIO()
    pil_pages[0].save(buf, format="PDF", save_all=True, append_images=pil_pages[1:], resolution=150.0)
    return buf.getvalue()


async def build_and_pop_pdf(user_id: int) -> BufferedInputFile | None:
    _prune_expired_sessions()
    entry = _pdf_sessions.pop(user_id, None)
    raw_images = entry[1] if entry else None
    if not raw_images:
        return None
    pdf_bytes = await asyncio.to_thread(_render_pdf_bytes_sync, raw_images)
    return BufferedInputFile(pdf_bytes, filename="a3mely_images.pdf")


async def try_local_pdf_command(user_id: int, norm: str, today_str: str) -> str | None:
    triggers = (
        "صور ل pdf", "صور لpdf", "حول صور ل pdf", "حول الصور ل pdf",
        "تحويل صور ل pdf", "تحويل الصور ل pdf", "دمج صور pdf", "دمج الصور pdf",
        "images to pdf", "img to pdf",
    )
    if any(t in norm for t in triggers):
        await record_local_brain_hit(today_str)
        return "__START_IMG_PDF__"
    return None