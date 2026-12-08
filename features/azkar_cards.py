"""Interactive Azkar Card Deck with per-Zikr Tasbeeh counter matching each Zikr's exact repeat count."""
import re
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from features.islamic_hub import _clean_zikr_text, ensure_azkar_cached

# Active in-memory reading decks per user: {user_id: {"title": str, "items": list[tuple[str, int]], "idx": int, "cur": int}}
_AZKAR_DECKS: dict[int, dict] = {}


def _parse_repeat_count(count_str: str) -> int:
    m = re.search(r"\d+", str(count_str or ""))
    if not m:
        return 1
    n = int(m.group(0))
    return max(1, min(n, 100))


def _is_valid_zikr(content: str) -> bool:
    c = _clean_zikr_text(content).strip()
    if len(c) < 8 or c.lower() == "stop":
        return False
    return any("\u0600" <= ch <= "\u06ff" for ch in c)


def _render_deck_card(deck: dict) -> tuple[str, InlineKeyboardMarkup]:
    items = deck["items"]
    idx = deck["idx"]
    title = deck["title"]
    if idx >= len(items):
        text = f"🎉 تقبّل الله منك!\nأتممت {title} بالكامل ({len(items)} ذكر) ✅🤲"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="↩️ رجوع للمركز الإسلامي", callback_data="islamic:back")]]
        )
        return text, kb

    zikr_text, target = items[idx]
    cur = deck["cur"]
    text = (
        f"📿 {title} ({idx + 1} / {len(items)})\n\n"
        f"{zikr_text}\n\n"
        f"🔢 التكرار: {cur} / {target}"
    )
    btn_label = f"📿 سبّح ({cur + 1} / {target})" if target > 1 else "✅ تم (التالي)"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=btn_label, callback_data="islamic:azk_tap")],
            [
                InlineKeyboardButton(text="⏭️ الذكر التالي", callback_data="islamic:azk_skip"),
                InlineKeyboardButton(text="↩️ رجوع", callback_data="islamic:back"),
            ],
        ]
    )
    return text, kb


async def start_azkar_deck(user_id: int, keyword: str, title: str, limit: int = 12) -> tuple[str, InlineKeyboardMarkup]:
    await ensure_azkar_cached()
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT content, count_str FROM islamic_azkar
            WHERE category LIKE ?
              AND lower(trim(content)) != 'stop'
              AND length(trim(content)) >= 8
            ORDER BY id ASC LIMIT ?
            """,
            (f"%{keyword}%", limit * 2),
        )
    ).fetchall()

    items: list[tuple[str, int]] = []
    for r in rows:
        if _is_valid_zikr(r["content"]):
            items.append((_clean_zikr_text(r["content"]), _parse_repeat_count(r["count_str"])))
            if len(items) >= limit:
                break

    if not items:
        return "تعذر تحميل الأذكار حالياً، جرب مرة تانية بعد لحظة.", InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="↩️ رجوع", callback_data="islamic:back")]]
        )

    deck = {"title": title, "items": items, "idx": 0, "cur": 0}
    _AZKAR_DECKS[user_id] = deck
    return _render_deck_card(deck)


def advance_azkar_deck(user_id: int, skip: bool = False) -> tuple[str, InlineKeyboardMarkup] | None:
    deck = _AZKAR_DECKS.get(user_id)
    if not deck:
        return None
    items = deck["items"]
    idx = deck["idx"]
    if idx >= len(items):
        return _render_deck_card(deck)

    _, target = items[idx]
    if skip:
        deck["idx"] = idx + 1
        deck["cur"] = 0
    else:
        deck["cur"] += 1
        if deck["cur"] >= target:
            deck["idx"] = idx + 1
            deck["cur"] = 0
    return _render_deck_card(deck)
