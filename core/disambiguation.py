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
    # 1. Ambiguous chat open: "افتح شات أحمد" / "افتح شات فاطمه الموجود ع الواتس" / "كلم محمد على التليجرام"
    m_chat = re.match(
        r"^(?:افتح|افتحلي)\s+(?:شات|محادثه|واتس|واتساب|رسائل)\s+(.+)$",
        norm,
    )
    if m_chat and not _PHONE_RE.search(clean_raw):
        raw_person = m_chat.group(1).strip()
        # Detect explicitly named platform & strip trailing app qualifier so "فاطمه الموجود ع الواتس" -> "فاطمه"!
        target_app_pkg = "com.whatsapp"
        target_app_lbl = "واتساب"
        if any(k in raw_person for k in ("تليجرام", "تيليجرام", "telegram")):
            target_app_pkg, target_app_lbl = "org.telegram.messenger", "تليجرام"
        elif any(k in raw_person for k in ("ماسنجر", "messenger")):
            target_app_pkg, target_app_lbl = "com.facebook.orca", "ماسنجر"
        elif any(k in raw_person for k in ("انستا", "انستجرام", "instagram")):
            target_app_pkg, target_app_lbl = "com.instagram.android", "إنستجرام"

        person = re.sub(
            r"\s*(?:اللي\s+|الموجود[هة]?\s+|بتاع[هة]?\s+)?(?:علي|ع|في|ف)\s+(?:ال)?(?:واتساب|واتس|ماسنجر|تليجرام|تيليجرام|انستجرام|انستا|فيسبوك|فيس|رسايل|رسائل|whatsapp|telegram|messenger|instagram).*$",
            "",
            raw_person,
        ).strip()
        person = re.sub(r"^(?:مع|ل)\s+", "", person).strip()

        if len(person) >= 2 and person not in ("واتس", "واتساب", "الواتس", "الواتساب", "ماسنجر", "تليجرام", "الموبايل"):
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
                rows.append([InlineKeyboardButton(text=f"📱 افتح {target_app_lbl} عادي", callback_data=f"disamb:open:{target_app_pkg}")])
                return (
                    f"🤔 لقيت أكتر من خيار لـ «{person}» — اختار عايز تفتح أنهي محادثة:",
                    InlineKeyboardMarkup(inline_keyboard=rows),
                )
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text=f"💬 افتح {target_app_lbl}", callback_data=f"disamb:open:{target_app_pkg}"),
                        InlineKeyboardButton(
                            text="💙 افتح ماسنجر" if target_app_pkg != "com.facebook.orca" else "💬 افتح واتساب",
                            callback_data="disamb:open:com.facebook.orca" if target_app_pkg != "com.facebook.orca" else "disamb:open:com.whatsapp",
                        ),
                    ]
                ]
            )
            return (
                f"📱 معنديش رقم «{person}» محفوظ لسه عشان أفتحلك الشات بتاعه على {target_app_lbl} مباشرة.\n"
                f"ابعتلي رقمه مرة واحدة عشان أفتحه فوراً (وأحفظهولك للمرة الجاية)، أو افتح التطبيق من تحت 👇",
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
