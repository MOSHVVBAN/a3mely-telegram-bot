"""Modular Cryptographic Password Generator & Strength Checker (100% local, $0 API)."""
import re
import secrets
import string
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import record_local_brain_hit

_CHARS = string.ascii_letters + string.digits + "!@#$%&*_-+=?"


def generate_strong_password(length: int = 16) -> str:
    length = max(8, min(length, 32))
    while True:
        pw = "".join(secrets.choice(_CHARS) for _ in range(length))
        if (
            any(c.islower() for c in pw)
            and any(c.isupper() for c in pw)
            and any(c.isdigit() for c in pw)
            and any(c in "!@#$%&*_-+=?" for c in pw)
        ):
            return pw


def evaluate_password_strength(pw: str) -> str:
    score = 0
    tips: list[str] = []
    if len(pw) >= 12:
        score += 2
    elif len(pw) >= 8:
        score += 1
        tips.append("يفضل يكون 12 حرف أو أكتر")
    else:
        tips.append("قصير جداً (أقل من 8 حروف)")

    if any(c.isupper() for c in pw) and any(c.islower() for c in pw):
        score += 1
    else:
        tips.append("ضيف حروف كبيرة وصغيرة (A-z)")
    if any(c.isdigit() for c in pw):
        score += 1
    else:
        tips.append("ضيف أرقام")
    if any(not c.isalnum() for c in pw):
        score += 1
    else:
        tips.append("ضيف رموز زي !@#$")

    label = "🟢 قوي جداً (ممتاز)" if score >= 5 else ("🟡 متوسط" if score >= 3 else "🔴 ضعيف جداً")
    tips_txt = ("\n💡 نصايح: " + "، ".join(tips)) if tips else "\n✨ باسورد ممتاز وآمن!"
    return f"🔐 فحص قوة الباسورد:\n• التقييم: {label} ({score}/5){tips_txt}"


async def try_local_password_command(norm: str, clean_raw: str, today_str: str) -> tuple[str, InlineKeyboardMarkup | None] | None:
    if any(k in norm for k in ("اعمل باسورد", "اعملي باسورد", "باسورد قوي", "كلمه سر قويه", "باسورد عشوائي", "generate password")):
        m_len = re.search(r"(\d{1,2})", norm)
        length = int(m_len.group(1)) if m_len else 16
        pw = generate_strong_password(length)
        await record_local_brain_hit(today_str)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🔄 توليد باسورد جديد", callback_data=f"pw_gen:{length}")],
            ]
        )
        return (
            f"🔐 باسورد قوي ({len(pw)} حرف) — اضغط عليه لنسخه فوراً:\n\n<code>{pw}</code>",
            kb,
        )

    m_chk = re.match(r"^(?:افحص|فحص|قوه|قوة)\s+(?:الباسورد|باسورد|كلمه السر|كلمة السر)\s+(.+)$", clean_raw.strip())
    if m_chk:
        await record_local_brain_hit(today_str)
        return evaluate_password_strength(m_chk.group(1).strip()), None
    return None
