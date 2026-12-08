"""Modular Local Format Converter (Voice->MP3 via ffmpeg, Photo->PNG/JPG/WEBP/Compressed/Sticker via Pillow)."""
import asyncio
import io
import tempfile
from pathlib import Path

from aiogram import Bot
from aiogram.types import BufferedInputFile, Message
from PIL import Image

from core.db import record_local_brain_hit

_last_photo: dict[int, str] = {}


def remember_user_photo(user_id: int, file_id: str) -> None:
    _last_photo[user_id] = file_id


def get_user_photo(user_id: int) -> str | None:
    return _last_photo.get(user_id)


def _convert_image_sync(raw: bytes, fmt: str) -> tuple[bytes, str]:
    img = Image.open(io.BytesIO(raw))
    buf = io.BytesIO()
    if fmt == "sticker":
        img = img.convert("RGBA")
        img.thumbnail((512, 512), Image.LANCZOS)
        img.save(buf, format="WEBP", quality=90)
        return buf.getvalue(), "sticker.webp"
    if fmt == "png":
        img.convert("RGBA").save(buf, format="PNG")
        return buf.getvalue(), "a3mely_image.png"
    if fmt == "webp":
        img.convert("RGB").save(buf, format="WEBP", quality=88)
        return buf.getvalue(), "a3mely_image.webp"
    if fmt == "compress":
        img.convert("RGB").save(buf, format="JPEG", quality=55, optimize=True)
        return buf.getvalue(), "a3mely_compressed.jpg"
    img.convert("RGB").save(buf, format="JPEG", quality=92)
    return buf.getvalue(), "a3mely_image.jpg"


async def _voice_to_mp3(raw_audio: bytes) -> bytes | None:
    with tempfile.TemporaryDirectory(prefix="a3mely_v2m_") as tmp:
        in_p = str(Path(tmp) / "in.ogg")
        out_p = str(Path(tmp) / "out.mp3")
        Path(in_p).write_bytes(raw_audio)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", in_p, "-b:a", "192k", out_p,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(), timeout=30.0)
        if proc.returncode == 0 and Path(out_p).exists():
            return Path(out_p).read_bytes()
    return None


def detect_image_convert_fmt(text: str) -> str:
    low = (text or "").strip().lower()
    if any(k in low for k in ("ستيكر", "ملصق", "sticker")):
        return "sticker"
    if "png" in low:
        return "png"
    if "webp" in low:
        return "webp"
    if any(k in low for k in ("jpg", "jpeg")):
        return "jpg"
    if any(k in low for k in ("اضغط", "ضغط", "صغر")):
        return "compress"
    return ""


async def convert_and_send_photo_bytes(message: Message, raw_bytes: bytes, fmt: str) -> None:
    out_bytes, fname = await asyncio.to_thread(_convert_image_sync, raw_bytes, fmt)
    if fmt == "sticker":
        await message.answer_sticker(BufferedInputFile(out_bytes, filename=fname))
    else:
        await message.answer_document(BufferedInputFile(out_bytes, filename=fname), caption=f"✅ تم تحويل الصورة ({fname})")


async def try_local_convert_last_photo(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, today_str: str
) -> str | None:
    """Convert the user's most recently sent photo when they say 'حوله png' / 'ستيكر' without re-sending it."""
    if bot is None:
        return None
    if not any(w in norm for w in ("حول", "صوره", "ستيكر", "ملصق", "اضغط", "png", "jpg", "jpeg", "webp")):
        return None
    fmt = detect_image_convert_fmt(norm)
    fid = get_user_photo(user_id)
    if not fmt or not fid:
        return None
    await record_local_brain_hit(today_str)
    fi = await bot.get_file(fid)
    buf = io.BytesIO()
    await bot.download_file(fi.file_path, destination=buf)
    out_bytes, fname = await asyncio.to_thread(_convert_image_sync, buf.getvalue(), fmt)
    if fmt == "sticker":
        await bot.send_sticker(chat_id=chat_id, sticker=BufferedInputFile(out_bytes, filename=fname))
    else:
        await bot.send_document(chat_id=chat_id, document=BufferedInputFile(out_bytes, filename=fname), caption=f"✅ تم تحويل الصورة ({fname})")
    return "__QR_SENT__"


async def try_reply_format_convert(message: Message, bot: Bot) -> bool:
    """Handle Reply-to-Voice (MP3) and Reply-to-Photo (PNG/JPG/WEBP/Compress/Sticker)."""
    rep = message.reply_to_message
    if not rep or not message.text:
        return False
    low = message.text.strip().lower()

    # 1. Reply to Voice -> MP3
    if (rep.voice or rep.audio) and any(k in low for k in ("mp3", "ام بي ثري", "حوله صوت", "حول صوت")):
        media = rep.voice or rep.audio
        fi = await bot.get_file(media.file_id)
        buf = io.BytesIO()
        await bot.download_file(fi.file_path, destination=buf)
        mp3_bytes = await _voice_to_mp3(buf.getvalue())
        if not mp3_bytes:
            await message.answer("⚠️ تعذر تحويل الصوت لـ MP3.")
            return True
        await message.answer_audio(BufferedInputFile(mp3_bytes, filename="a3mely_voice.mp3"), caption="🎵 تم التحويل لـ MP3 ✅")
        return True

    # 2. Reply to Photo -> PNG / JPG / WEBP / Compress / Sticker
    if rep.photo:
        fmt = ""
        if any(k in low for k in ("ستيكر", "ملصق", "sticker")):
            fmt = "sticker"
        elif "png" in low:
            fmt = "png"
        elif "webp" in low:
            fmt = "webp"
        elif any(k in low for k in ("jpg", "jpeg")):
            fmt = "jpg"
        elif any(k in low for k in ("اضغط", "ضغط", "صغر")):
            fmt = "compress"
        if fmt:
            fi = await bot.get_file(rep.photo[-1].file_id)
            buf = io.BytesIO()
            await bot.download_file(fi.file_path, destination=buf)
            out_bytes, fname = await asyncio.to_thread(_convert_image_sync, buf.getvalue(), fmt)
            if fmt == "sticker":
                await message.answer_sticker(BufferedInputFile(out_bytes, filename=fname))
            else:
                await message.answer_document(BufferedInputFile(out_bytes, filename=fname), caption=f"✅ تم تحويل الصورة ({fname})")
            return True
    return False
