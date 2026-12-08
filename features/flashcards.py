"""Interactive AI Flashcards (كروت المذاكرة التفاعلية) from Photo, PDF, or Text.
Supports spaced-repetition review loop: '👀 إظهار الإجابة' -> '✅ حفظتها' / '🔁 راجعها تاني'."""
import asyncio
import io
import json
import logging
import os
import re

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.session_store import delete_session_sync, load_session_sync, save_session_sync
from features.format_converter import get_user_photo
from features.smart_summarizer import extract_pdf_text_sync

_FC_KEYWORDS = ("كروت مذاكرة", "كروت مذاكره", "فلاش كارد", "فلاش كاردز", "flashcard", "flashcards", "كروت مراجعة", "كروت مراجعه")

# Cache backed by SQLite (`user_sessions` table) so decks survive server restarts
_DECKS: dict[int, dict] = {}


def _get_deck(user_id: int) -> dict | None:
    deck = _DECKS.get(user_id)
    if deck is not None:
        return deck
    restored = load_session_sync(user_id, "flashcards")
    if isinstance(restored, dict) and "queue" in restored:
        _DECKS[user_id] = restored
        return restored
    return None


def _save_deck(user_id: int, deck: dict) -> None:
    _DECKS[user_id] = deck
    save_session_sync(user_id, "flashcards", deck)


def _clear_deck(user_id: int) -> None:
    _DECKS.pop(user_id, None)
    delete_session_sync(user_id, "flashcards")


def is_flashcards_request(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(k in t for k in _FC_KEYWORDS)


def _generate_cards_sync(
    *, text_content: str = "", image_bytes: bytes | None = None
) -> list[dict]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return []
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        "استخرج أهم 6 إلى 8 أسئلة وإجابات قصيرة ومفيدة جداً للمذاكرة (Flashcards) من المحتوى التالي باللغة العربية "
        "(واحتفظ بالمصطلحات العلمية الإنجليزية كما هي إن وجدت).\n"
        'أرجع JSON فقط بهذا الشكل بدون أي نص إضافي: [{"q": "السؤال", "a": "الإجابة المختصرة"}]'
    )
    parts: list = []
    if image_bytes:
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"))
    if text_content:
        parts.append(f"{prompt}\n\nالمحتوى:\n{text_content[:12000]}")
    else:
        parts.append(prompt)

    try:
        resp = client.models.generate_content(
            model=model_name,
            contents=parts,
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.3),
        )
        raw = (resp.text or "").strip()
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        data = json.loads(m.group(0) if m else raw)
        if isinstance(data, list):
            return [
                {"q": str(c["q"]).strip(), "a": str(c["a"]).strip()}
                for c in data
                if isinstance(c, dict) and c.get("q") and c.get("a")
            ][:10]
    except Exception:
        logging.exception("Flashcards generation failed")
    return []


def _render_card(user_id: int, reveal: bool = False) -> tuple[str, InlineKeyboardMarkup | None]:
    deck = _get_deck(user_id)
    if not deck or not deck["queue"]:
        total = deck["total"] if deck else 0
        _clear_deck(user_id)
        return f"🎉 عاش يا بطل! خلّصت وحفظت كل الـ {total} كروت مذاكرة بنجاح! 🔥", None

    card = deck["queue"][0]
    done = deck["done"]
    total = deck["total"]
    rem = len(deck["queue"])

    if not reveal:
        text = (
            f"🃏 كارت مذاكرة ({done + 1} / {total}) — متبقي {rem}\n\n"
            f"❓ السؤال:\n{card['q']}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="👀 إظهار الإجابة", callback_data="fc:show")]]
        )
        return text, kb

    text = (
        f"🃏 كارت مذاكرة ({done + 1} / {total})\n\n"
        f"❓ السؤال:\n{card['q']}\n\n"
        f"💡 الإجابة:\n{card['a']}"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ حفظتها", callback_data="fc:ok"),
                InlineKeyboardButton(text="🔁 راجعها تاني", callback_data="fc:again"),
            ]
        ]
    )
    return text, kb


def handle_flashcard_action(user_id: int, action: str) -> tuple[str, InlineKeyboardMarkup | None]:
    deck = _get_deck(user_id)
    if not deck or not deck["queue"]:
        return "🃏 مفيش جلسة كروت مذاكرة شغالة حالياً. ابعت صورة أو PDF واكتب «كروت مذاكرة»!", None
    if action == "show":
        return _render_card(user_id, reveal=True)
    if action == "ok":
        deck["queue"].pop(0)
        deck["done"] += 1
        _save_deck(user_id, deck)
        return _render_card(user_id, reveal=False)
    if action == "again":
        card = deck["queue"].pop(0)
        deck["queue"].append(card)
        _save_deck(user_id, deck)
        return _render_card(user_id, reveal=False)
    return _render_card(user_id, reveal=False)


async def start_flashcards_from_photo(bot: Bot, user_id: int, chat_id: int, image_bytes: bytes) -> None:
    wait = await bot.send_message(chat_id=chat_id, text="🃏 جاري استخراج كروت المذاكرة من الصورة...")
    cards = await asyncio.to_thread(_generate_cards_sync, image_bytes=image_bytes)
    if not cards:
        await wait.edit_text("⚠️ مقدرتش أستخرج كروت مذاكرة واضحة من الصورة دي، جرب صورة أوضح.")
        return
    _save_deck(user_id, {"queue": cards, "total": len(cards), "done": 0})
    txt, kb = _render_card(user_id, reveal=False)
    await wait.edit_text(txt, reply_markup=kb)


async def start_flashcards_from_pdf(bot: Bot, user_id: int, chat_id: int, pdf_bytes: bytes) -> None:
    wait = await bot.send_message(chat_id=chat_id, text="🃏 جاري قراءة الـ PDF وتجهيز كروت المذاكرة...")
    text = await asyncio.to_thread(extract_pdf_text_sync, pdf_bytes, 15)
    if len(text.strip()) < 40:
        await wait.edit_text("⚠️ ملف الـ PDF ده مفيهوش نص واضح أعمل منه كروت مذاكرة.")
        return
    cards = await asyncio.to_thread(_generate_cards_sync, text_content=text)
    if not cards:
        await wait.edit_text("⚠️ تعذر تجهيز كروت المذاكرة حالياً، جرب تاني.")
        return
    _save_deck(user_id, {"queue": cards, "total": len(cards), "done": 0})
    txt, kb = _render_card(user_id, reveal=False)
    await wait.edit_text(txt, reply_markup=kb)


async def try_local_flashcards_command(bot: Bot | None, user_id: int, chat_id: int, norm: str, clean_raw: str) -> str | None:
    """Start interactive flashcards from last photo or inline topic."""
    if not is_flashcards_request(norm) or bot is None:
        return None
    # Check if user gave a topic after the keyword, otherwise use last photo
    m = re.search(r"(?:عن|في|ف)\s+(.+)$", clean_raw.strip())
    if m and len(m.group(1).strip()) >= 3:
        topic = m.group(1).strip()
        cards = await asyncio.to_thread(_generate_cards_sync, text_content=f"موضوع المذاكرة: {topic}")
        if not cards:
            return "⚠️ تعذر تجهيز كروت المذاكرة حالياً، جرب تاني."
        _save_deck(user_id, {"queue": cards, "total": len(cards), "done": 0})
        txt, kb = _render_card(user_id, reveal=False)
        await bot.send_message(chat_id=chat_id, text=txt, reply_markup=kb)
        return "__QR_SENT__"

    file_id = get_user_photo(user_id)
    if not file_id:
        return "🃏 ابعتلي صورة ورقة الكشكول أو ملف PDF واكتب عليه «كروت مذاكرة» (أو قولي: اعمل كروت مذاكرة عن OOP)!"
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    await start_flashcards_from_photo(bot, user_id, chat_id, buf.getvalue())
    return "__QR_SENT__"
