"""Modular QR Code generator using QuickChart POST /qr (zero API key, styled rounded PNG)."""
import re
import httpx
from aiogram import Bot
from aiogram.types import BufferedInputFile

from core.db import record_local_brain_hit


async def generate_qr_png(content: str) -> bytes | None:
    payload = {
        "text": content.strip()[:1200],
        "size": 500,
        "format": "png",
        "margin": 2,
        "dotStyle": "rounded",
        "finderStyle": "rounded",
        "ecLevel": "M",
    }
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.post("https://quickchart.io/qr", json=payload)
            resp.raise_for_status()
            return resp.content
    except Exception:
        return None


_SOCIAL_TEMPLATES = (
    (("تيكتوك", "تيك توك", "tiktok"), "https://www.tiktok.com/@{u}"),
    (("انستجرام", "انستا", "instagram", "insta"), "https://instagram.com/{u}"),
    (("فيسبوك", "فيس", "facebook"), "https://facebook.com/{u}"),
    (("يوتيوب", "youtube"), "https://youtube.com/@{u}"),
    (("تليجرام", "تلجرام", "telegram"), "https://t.me/{u}"),
    (("واتساب", "واتس", "whatsapp"), "https://wa.me/{u}"),
)


def _resolve_smart_qr_target(raw: str) -> str:
    txt = raw.strip()
    if txt.startswith(("http://", "https://", "tel:", "mailto:", "WIFI:")):
        return txt
    low = txt.lower()
    for kws, tmpl in _SOCIAL_TEMPLATES:
        for kw in kws:
            if kw in low:
                rest = re.sub(re.escape(kw), "", txt, flags=re.IGNORECASE)
                rest = re.sub(r"^(?:حساب|صفحه|صفحة|قناه|قناة|لـ|ل)\s+", "", rest.strip()).strip(" @:/")
                if rest and " " not in rest:
                    if "wa.me" in tmpl:
                        digits = re.sub(r"[^0-9]", "", rest)
                        if digits.startswith("01") and len(digits) == 11:
                            digits = "2" + digits
                        return tmpl.format(u=digits)
                    return tmpl.format(u=rest)
    return txt


async def send_qr_photo(bot: Bot | None, chat_id: int, content: str) -> str:
    if not content.strip():
        return "ابعتلي النص أو اللينك اللي عايز تعمله QR، مثلاً: «اعمل qr https://example.com»"
    resolved = _resolve_smart_qr_target(content)
    raw = await generate_qr_png(resolved)
    if not raw or bot is None:
        return "تعذر إنشاء رمز الـ QR حالياً، جرب مرة تانية بعد لحظة."
    preview = resolved[:70] + ("…" if len(resolved) > 70 else "")
    await bot.send_photo(
        chat_id=chat_id,
        photo=BufferedInputFile(raw, filename="a3mely_qr.png"),
        caption=f"📱 رمز QR جاهز للمسح:\n{preview}",
    )
    return "__QR_SENT__"


async def try_local_qr_command(
    bot: Bot | None, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Runs BEFORE the http:// filter so links can be converted to QR instantly."""
    m = re.match(
        r"^(?:اعمل|اعملي|اعمل لي|اعمللي|اعمله|اعملهولي|حول|اصنع|سوي|generate|make)?\s*(?:رمز\s+)?(?:qr|كيو ار|كيوار)(?:\s+ل|\s+لـ|\s+عن)?\s*[:\-]?\s*(.+)$",
        clean_raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return None
    target = m.group(1).strip()
    if not target:
        return None
    await record_local_brain_hit(today_str)
    return await send_qr_photo(bot, chat_id, target)


def build_qr_agent_tools(bot: Bot | None, chat_id: int, _mark) -> list:
    async def create_qr_code(content_or_url: str) -> str:
        """Generate and immediately send a styled QR Code PNG image into Telegram chat.
        For social accounts like TikTok/Instagram/WhatsApp, pass the full URL (e.g. 'https://www.tiktok.com/@voracoded')."""
        _mark("create_qr_code")
        res = await send_qr_photo(bot, chat_id, content_or_url)
        return "QR code image sent to user!" if res == "__QR_SENT__" else res

    return [create_qr_code]
