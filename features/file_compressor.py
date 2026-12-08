"""Local File & Image Compressor (ضغط الصور وملفات PDF — 100% local, 0 API)."""
import asyncio
import io
import logging
from aiogram import Bot
from aiogram.types import BufferedInputFile
from PIL import Image, ImageOps

from core.db import record_local_brain_hit
from features.format_converter import get_user_photo

_COMPRESS_KEYWORDS = ("اضغط", "ضغط", "صغر الحجم", "قلل الحجم", "compress")


def is_compress_request(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(k in t for k in _COMPRESS_KEYWORDS)


def compress_image_sync(raw_bytes: bytes, quality: int = 45, max_side: int = 1600) -> bytes:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def compress_pdf_sync(raw_bytes: bytes) -> bytes:
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(raw_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        page.compress_content_streams()
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


async def compress_and_send_photo(bot: Bot, chat_id: int, raw_bytes: bytes) -> bool:
    try:
        orig_kb = len(raw_bytes) / 1024
        comp = await asyncio.to_thread(compress_image_sync, raw_bytes)
        new_kb = len(comp) / 1024
        await bot.send_document(
            chat_id=chat_id,
            document=BufferedInputFile(comp, filename="A3MELY_Compressed.jpg"),
            caption=f"🗜️ تم ضغط الصورة بنجاح!\n📉 الحجم: {orig_kb:.0f} KB ⬅️ {new_kb:.0f} KB ✅",
        )
        return True
    except Exception:
        logging.exception("Image compression failed")
        return False


async def compress_and_send_pdf(bot: Bot, chat_id: int, raw_bytes: bytes, orig_name: str = "file.pdf") -> bool:
    try:
        orig_kb = len(raw_bytes) / 1024
        comp = await asyncio.to_thread(compress_pdf_sync, raw_bytes)
        new_kb = len(comp) / 1024
        out_name = f"compressed_{orig_name}" if orig_name.lower().endswith(".pdf") else "A3MELY_Compressed.pdf"
        await bot.send_document(
            chat_id=chat_id,
            document=BufferedInputFile(comp, filename=out_name),
            caption=f"🗜️ تم ضغط ملف الـ PDF بنجاح!\n📉 الحجم: {orig_kb:.0f} KB ⬅️ {new_kb:.0f} KB ✅",
        )
        return True
    except Exception:
        logging.exception("PDF compression failed")
        return False


async def try_local_compress_command(bot: Bot | None, user_id: int, chat_id: int, norm: str, today_str: str) -> str | None:
    """Compress the user's last sent photo at 0 API when they type 'اضغط الصورة'."""
    if not is_compress_request(norm) or bot is None:
        return None
    if not any(w in norm for w in ("صور", "ملف", "حجم", "pdf", "compress")):
        return None
    file_id = get_user_photo(user_id)
    if not file_id:
        return "🗜️ ابعتلي الصورة أو ملف الـ PDF واكتب في الكابشن «اضغط» وهضغطهولك فوراً!"
    await record_local_brain_hit(today_str)
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    ok = await compress_and_send_photo(bot, chat_id, buf.getvalue())
    return "__QR_SENT__" if ok else "⚠️ تعذر ضغط الصورة حالياً."
