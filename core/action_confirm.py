"""Sensitive Action Confirmation Gate & Undo/Cancel Manager (SQLite-backed).
Before executing high-impact actions (submitting web forms/proposals via `web_interact`,
sending direct Gmail emails, or locking the phone screen via `lock_phone`/`focus_lock`),
A3MELY saves a pending confirmation in SQLite and sends an interactive Preview Card
with [✅ نفّذ الآن] and [❌ إلغاء] buttons.
"""
from __future__ import annotations

import json
import secrets
import time
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db

CONFIRM_TTL_SEC = 600  # 10 minutes


async def init_action_confirmations_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_action_confirmations (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            action_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            preview_text TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_confirm_user ON pending_action_confirmations(user_id, status)"
    )
    await db.commit()


async def create_pending_confirmation(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    action_type: str,
    payload: dict,
    preview_text: str,
) -> tuple[str, str]:
    """Persist a pending sensitive action and send a Preview Card with Confirm/Cancel buttons."""
    token = secrets.token_hex(6)
    now = int(time.time())
    expires_at = now + CONFIRM_TTL_SEC
    db = await get_db()
    await db.execute("DELETE FROM pending_action_confirmations WHERE expires_at < ?", (now - 3600,))
    await db.execute(
        """
        INSERT INTO pending_action_confirmations
            (token, user_id, chat_id, action_type, payload_json, preview_text, status, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (
            token,
            user_id,
            chat_id,
            action_type,
            json.dumps(payload, ensure_ascii=False),
            preview_text,
            now,
            expires_at,
        ),
    )
    await db.commit()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ تأكيد وتنفيذ الآن", callback_data=f"act_ok:{token}"),
                InlineKeyboardButton(text="❌ إلغاء", callback_data=f"act_no:{token}"),
            ]
        ]
    )
    card_text = (
        "🛡️ <b>تأكيد قبل التنفيذ</b>\n\n"
        f"{preview_text}\n\n"
        "اضغط <b>«تأكيد وتنفيذ الآن»</b> للمتابعة أو <b>«إلغاء»</b> للتراجع:"
    )
    if bot is not None:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=card_text,
                parse_mode="HTML",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception:
            await bot.send_message(chat_id=chat_id, text=preview_text, reply_markup=kb)
    return (
        token,
        "PENDING_USER_CONFIRMATION: Sent an interactive confirmation preview card to the user. "
        "Do NOT claim the action is executed yet — tell the user briefly to tap the Confirm button above to proceed.",
    )


async def get_pending_confirmation(token: str, user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT token, user_id, chat_id, action_type, payload_json, preview_text, status, expires_at
            FROM pending_action_confirmations
            WHERE token = ? AND user_id = ?
            """,
            (token, user_id),
        )
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["payload"] = json.loads(item["payload_json"])
    return item


async def update_confirmation_status(token: str, user_id: int, status: str) -> None:
    db = await get_db()
    await db.execute(
        "UPDATE pending_action_confirmations SET status = ? WHERE token = ? AND user_id = ?",
        (status, token, user_id),
    )
    await db.commit()


async def execute_confirmed_action(bot: Bot | None, user_id: int, token: str) -> tuple[bool, str]:
    """Execute a previously confirmed action safely with ownership & expiry checks."""
    item = await get_pending_confirmation(token, user_id)
    if not item:
        return False, "⚠️ طلب التأكيد غير موجود أو انتهت صلاحيته."
    if item["status"] != "pending":
        return False, "ℹ️ تم التعامل مع هذا الطلب بالفعل."
    if int(time.time()) > int(item["expires_at"]):
        await update_confirmation_status(token, user_id, "expired")
        return False, "⏳ انتهت مهلة التأكيد (10 دقائق). اطلب الأمر تاني لو لسه محتاجه."

    await update_confirmation_status(token, user_id, "executed")
    action_type = item["action_type"]
    payload = item["payload"]

    if action_type == "web_interact":
        from phone.android_bridge import send_command_to_phone

        ok, msg = await send_command_to_phone(
            user_id,
            "web_interact",
            {
                "url": str(payload.get("url") or ""),
                "fields_json": str(payload.get("fields_json") or "[]"),
                "click_text": str(payload.get("click_text") or ""),
            },
            timeout_sec=28.0,
        )
        return ok, (f"✅ تم التنفيذ على الموقع:\n{msg}" if ok else f"⚠️ تعذر التنفيذ على الموقع:\n{msg}")

    if action_type == "send_gmail":
        from core.google_workspace import send_gmail_direct

        to_email = str(payload.get("to_email") or "")
        subject = str(payload.get("subject") or "")
        body = str(payload.get("body") or "")
        ok = await send_gmail_direct(user_id, to_email, subject, body)
        if ok:
            return True, f"✅ تم إرسال الإيميل بنجاح إلى {to_email}!\n📌 الموضوع: {subject}"
        return False, "⚠️ تعذر الإرسال المباشر عبر Gmail حالياً — تأكد من ربط حسابك عبر /google."

    if action_type == "lock_phone":
        from phone.android_bridge import send_command_to_phone

        ok, msg = await send_command_to_phone(user_id, "lock_phone", {})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    if action_type == "focus_lock":
        from phone.android_bridge import send_command_to_phone

        mins = max(1, min(int(payload.get("minutes") or 15), 240))
        ok, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": mins})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    return False, f"⚠️ نوع أمر غير معروف: {action_type}"


async def cancel_confirmed_action(user_id: int, token: str) -> str:
    item = await get_pending_confirmation(token, user_id)
    if not item:
        return "⚠️ الطلب غير موجود."
    if item["status"] != "pending":
        return "ℹ️ تم التعامل مع هذا الطلب بالفعل."
    await update_confirmation_status(token, user_id, "cancelled")
    return "❌ تم إلغاء العملية بنجاح ولم يتم تنفيذ أي شيء."
