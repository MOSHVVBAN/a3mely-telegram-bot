"""Smart Disambiguation for ambiguous user commands (e.g. 'افتح شات أحمد', 'ابعت الإيميل').
Instead of guessing or flatly refusing, inspects saved user memories for matching contacts
or emails and offers fast 1-tap Inline Buttons (or asks one concise clarifying question).
"""
from __future__ import annotations

import re
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_memories
from knowledge.text_utils import normalize_text

_PHONE_RE = re.compile(r"(\+?\d[\d\s\-]{8,15}\d)")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")


async def try_smart_disambiguation(
    user_id: int, norm: str, clean_raw: str
) -> tuple[str, InlineKeyboardMarkup | None] | None:
    """Return a concise disambiguation prompt + quick inline options when a command lacks target info."""
    # 1. Ambiguous chat open: "افتح شات أحمد" / "كلم محمد واتساب" (no phone number included)
    m_chat = re.match(
        r"^(?:افتح|افتحلي)\s+(?:شات|محادثه|واتس|واتساب|رسائل)\s+(.+)$",
        norm,
    )
    if m_chat and not _PHONE_RE.search(clean_raw):
        person = m_chat.group(1).strip()
        if len(person) >= 2 and person not in ("واتس", "واتساب", "ماسنجر", "تليجرام", "الموبايل"):
            memories = await get_memories(user_id)
            matches: list[tuple[str, str]] = []
            for mem in memories:
                fact = str(mem.get("fact") or "")
                if person in normalize_text(fact):
                    m_ph = _PHONE_RE.search(fact)
                    if m_ph:
                        clean_ph = re.sub(r"[^\d+]", "", m_ph.group(1))
                        matches.append((fact[:36], clean_ph))
            if matches:
                rows = [
                    [
                        InlineKeyboardButton(
                            text=f"💬 واتساب: {label} ({ph})",
                            callback_data=f"disamb:wa:{ph[:18]}",
                        )
                    ]
                    for label, ph in matches[:4]
                ]
                rows.append([InlineKeyboardButton(text="📱 افتح واتساب عادي", callback_data="disamb:open:com.whatsapp")])
                return (
                    f"🤔 لقيت أكتر من خيار لـ «{person}» — اختار عايز تفتح أنهي محادثة:",
                    InlineKeyboardMarkup(inline_keyboard=rows),
                )
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="💬 افتح واتساب", callback_data="disamb:open:com.whatsapp"),
                        InlineKeyboardButton(text="💙 افتح ماسنجر", callback_data="disamb:open:com.facebook.orca"),
                    ]
                ]
            )
            return (
                f"📱 معنديش رقم «{person}» محفوظ لسه.\n"
                f"ابعتلي رقمه عشان أفتحلك الشات فوراً (وأحفظهولك للمرة الجاية)، أو اختار التطبيق تحت 👇",
                kb,
            )

    # 2. Ambiguous email send: "ابعت الإيميل" / "ارسل الايميل" with no recipient email address
    if norm in ("ابعت الايميل", "ارسل الايميل", "ابعت ايميل", "ارسل ايميل") and not _EMAIL_RE.search(clean_raw):
        memories = await get_memories(user_id)
        email_matches: list[tuple[str, str]] = []
        for mem in memories:
            fact = str(mem.get("fact") or "")
            m_em = _EMAIL_RE.search(fact)
            if m_em:
                email_matches.append((fact[:32], m_em.group(0)))
        if email_matches:
            rows = [
                [
                    InlineKeyboardButton(
                        text=f"📧 {em}",
                        callback_data=f"disamb:gmail:{em[:45]}",
                    )
                ]
                for _, em in email_matches[:4]
            ]
            return (
                "📧 تحب تبعت الإيميل لمين من العناوين المحفوظة عندك؟ (أو اكتبلي الإيميل والموضوع في رسالة واحدة)",
                InlineKeyboardMarkup(inline_keyboard=rows),
            )
        return (
            "📧 تمام! ابعتلي في رسالة واحدة: عنوان الإيميل اللي هتبعتله + الموضوع والمحتوى، وهجهزهولك فوراً للتأكيد.",
            None,
        )

    return None
