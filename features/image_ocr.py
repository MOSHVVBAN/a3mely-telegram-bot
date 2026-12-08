"""Formatted Arabic & English Image OCR (استخراج النص من الصور بشكل منظم).
Extracts text from handwritten notes, books, slides, or whiteboards cleanly."""
import asyncio
import io
import logging
import os

from aiogram import Bot

from features.format_converter import get_user_photo

_OCR_KEYWORDS = (
    "طلع الكلام",
    "استخرج النص",
    "استخراج النص",
    "حولها لنص",
    "حول الصورة لنص",
    "حول الصوره لنص",
    "اكتب اللي في الصورة",
    "اكتب اللي في الصوره",
    "انسخ الكلام",
    "ocr",
)


def is_ocr_request(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(k in t for k in _OCR_KEYWORDS)


def _extract_text_from_image_sync(image_bytes: bytes) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "⚠️ الخدمة غير متاحة مؤقتاً، جرب تاني بعد لحظة."
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        "استخرج كل النص الموجود في الصورة دي بدقة عالية جداً (عربي وإنجليزي) ورتبه بشكل منظم وجاهز للنسخ.\n"
        "القواعد:\n"
        "• حافظ على العناوين والنقط والترقيم والترتيب الأصلي.\n"
        "• لو في خط يد، اقرأه بدقة وصحّح أي حروف مش واضحة حسب السياق.\n"
        "• ممنوع تستخدم علامات ** أو ###.\n"
        "• اكتب النص المستخرج مباشرة بدون مقدمات."
    )
    try:
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                prompt,
            ],
        )
        out = (resp.text or "").replace("**", "").replace("###", "").strip()
        if out:
            return f"📝 النص المستخرج من الصورة:\n\n{out}"
    except Exception:
        logging.exception("Image OCR failed")
    return "⚠️ مقدرتش أقرأ النص بوضوح من الصورة دي، جرب صورة أوضح شوية."


async def run_ocr_on_photo_bytes(bot: Bot, chat_id: int, image_bytes: bytes) -> None:
    wait = await bot.send_message(chat_id=chat_id, text="📝 جاري استخراج وتنظيم النص من الصورة...")
    res = await asyncio.to_thread(_extract_text_from_image_sync, image_bytes)
    await wait.edit_text(res[:4090])


async def try_local_ocr_command(bot: Bot | None, user_id: int, chat_id: int, norm: str) -> str | None:
    if not is_ocr_request(norm) or bot is None:
        return None
    file_id = get_user_photo(user_id)
    if not file_id:
        return "📸 ابعتلي صورة الورقة أو الكتاب واكتب عليها «طلع الكلام» أو «استخرج النص» وهنضفهولك جاهز للنسخ!"
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    await run_ocr_on_photo_bytes(bot, chat_id, buf.getvalue())
    return "__QR_SENT__"
