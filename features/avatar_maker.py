"""Modular Avatar Maker using DiceBear PNG API with local Pillow fallback ($0 Gemini API)."""
import asyncio
import hashlib
import io
import re
import urllib.parse

import httpx
from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from core.db import record_local_brain_hit

STYLES = (
    ("lorelei", "🎨 كرتون"),
    ("adventurer", "✨ مغامر"),
    ("bottts", "🤖 روبوت"),
    ("pixel-art", "🎮 بيكسل"),
)


def _fallback_local_avatar_sync(seed: str) -> bytes:
    """100% local offline fallback geometric avatar using Pillow if remote service is down."""
    h = hashlib.sha256(seed.encode("utf-8")).digest()
    bg = (60 + h[0] % 140, 60 + h[1] % 140, 80 + h[2] % 140)
    fg = (255, 255, 255)
    img = Image.new("RGB", (512, 512), bg)
    draw = ImageDraw.Draw(img)
    # Symmetric 5x5 pixel-art identicon
    cell = 64
    margin = (512 - cell * 5) // 2
    for row in range(5):
        for col in range(3):
            if h[(row * 3 + col) % len(h)] % 2 == 0:
                x1, y1 = margin + col * cell, margin + row * cell
                draw.rounded_rectangle([x1, y1, x1 + cell - 6, y1 + cell - 6], radius=12, fill=fg)
                mx1 = margin + (4 - col) * cell
                draw.rounded_rectangle([mx1, y1, mx1 + cell - 6, y1 + cell - 6], radius=12, fill=fg)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def fetch_avatar_png(seed: str, style: str = "lorelei") -> bytes:
    safe_seed = urllib.parse.quote(seed.strip()[:40] or "A3MELY")
    url = f"https://api.dicebear.com/9.x/{style}/png?seed={safe_seed}&size=512&backgroundColor=b6e3f4,c0aede,d1d4f9,ffd5dc"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            if len(resp.content) > 1000:
                return resp.content
    except Exception:
        pass
    return await asyncio.to_thread(_fallback_local_avatar_sync, seed)


def build_avatar_style_kb(seed: str) -> InlineKeyboardMarkup:
    short_seed = seed.strip()[:24]
    row1 = [InlineKeyboardButton(text=lbl, callback_data=f"av:{st}:{short_seed}") for st, lbl in STYLES[:2]]
    row2 = [InlineKeyboardButton(text=lbl, callback_data=f"av:{st}:{short_seed}") for st, lbl in STYLES[2:]]
    return InlineKeyboardMarkup(inline_keyboard=[row1, row2])


async def send_avatar_photo(bot: Bot, chat_id: int, seed: str, style: str = "lorelei") -> str:
    raw = await fetch_avatar_png(seed, style)
    await bot.send_photo(
        chat_id=chat_id,
        photo=BufferedInputFile(raw, filename=f"avatar_{style}.png"),
        caption=f"🎨 أفاتار جاهز باسم «{seed}»!\nجرب ستايل تاني من تحت 👇",
        reply_markup=build_avatar_style_kb(seed),
    )
    return "__QR_SENT__"


async def try_local_avatar_command(
    bot: Bot | None, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    m = re.match(
        r"^(?:اعمل|اعملي|اعمللي|اصنع)?\s*(?:افاتار|أفاتار|avatar|صوره بروفايل|صورة بروفايل)(?:\s+باسم|\s+ل|\s+لـ)?\s*(.*)$",
        clean_raw.strip(),
        flags=re.IGNORECASE,
    )
    if not m or bot is None:
        return None
    seed = m.group(1).strip() or "A3MELY"
    await record_local_brain_hit(today_str)
    return await send_avatar_photo(bot, chat_id, seed, style="lorelei")


def _cartoonize_avatar_sync(raw_bytes: bytes) -> bytes:
    """Turn a user photo into a stylized circular cartoon/illustration avatar 100% locally via Pillow."""
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    # Smart upper-center square crop (focuses on face/portrait!)
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = max(0, int((h - side) * 0.25))
    img = img.crop((left, top, left + side, top + side)).resize((512, 512), Image.LANCZOS)

    # Smooth + posterize + vibrant color boost + soft ink edges = cartoon look
    smooth = img.filter(ImageFilter.ModeFilter(size=5)).filter(ImageFilter.SMOOTH_MORE)
    quant = ImageOps.posterize(smooth, 4)
    vivid = ImageEnhance.Color(quant).enhance(1.35)
    vivid = ImageEnhance.Contrast(vivid).enhance(1.15)
    edges = img.convert("L").filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(0.8))
    edges_inv = ImageOps.invert(edges).point(lambda p: 255 if p > 205 else int(p * 0.65)).convert("RGB")
    cartoon = ImageChops.multiply(vivid, edges_inv)

    # Circular avatar mask + clean white/blue ring
    out = Image.new("RGBA", (540, 540), (0, 0, 0, 0))
    draw = ImageDraw.Draw(out)
    draw.ellipse([4, 4, 536, 536], fill=(26, 115, 232, 255))
    draw.ellipse([10, 10, 530, 530], fill=(255, 255, 255, 255))

    mask = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 512, 512], fill=255)
    out.paste(cartoon.convert("RGBA"), (14, 14), mask)

    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


async def send_cartoon_avatar_from_photo(message: Message, raw_bytes: bytes) -> None:
    png_bytes = await asyncio.to_thread(_cartoonize_avatar_sync, raw_bytes)
    await message.answer_document(
        BufferedInputFile(png_bytes, filename="a3mely_avatar.png"),
        caption="🎨 عملتلك أفاتار كرتوني دائري من صورتك جاهز للبروفايل! ✨",
    )
