"""Modular Images-to-PDF collector & converter (100% local using Pillow, zero external APIs)."""
import asyncio
import io
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from PIL import Image

from core.db import record_local_brain_hit
from core.session_store import (
    decode_bytes_list,
    delete_session_sync,
    encode_bytes_list,
    load_session_sync,
    save_session_sync,
)

_pdf_sessions: dict[int, list[bytes]] = {}
MAX_PDF_IMAGES = 25


def _load_pdf_session(user_id: int) -> list[bytes] | None:
    if user_id in _pdf_sessions:
        return _pdf_sessions[user_id]
    data = load_session_sync(user_id, "img_pdf")
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        decoded = decode_bytes_list(data["items"])
        _pdf_sessions[user_id] = decoded
        return decoded
    return None


def is_collecting_pdf(user_id: int) -> bool:
    return _load_pdf_session(user_id) is not None


def start_pdf_session(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    _pdf_sessions[user_id] = []
    save_session_sync(user_id, "img_pdf", {"items": []})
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
    imgs = _load_pdf_session(user_id)
    if imgs is None:
        imgs = []
        _pdf_sessions[user_id] = imgs
    if len(imgs) >= MAX_PDF_IMAGES:
        return (
            f"⚠️ وصلت للحد الأقصى ({MAX_PDF_IMAGES} صورة). اضغط تحت لتحويلهم لـ PDF الآن:",
            build_pdf_action_kb(len(imgs)),
        )
    imgs.append(img_bytes)
    save_session_sync(user_id, "img_pdf", {"items": encode_bytes_list(imgs)})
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
    delete_session_sync(user_id, "img_pdf")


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
    raw_images = _load_pdf_session(user_id)
    _pdf_sessions.pop(user_id, None)
    delete_session_sync(user_id, "img_pdf")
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
