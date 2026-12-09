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
        "PENDING_USER_CONFIRMATION: Sent an interactive confirmation preview card right here in Telegram chat (NOT on the phone screen). "
        "Do NOT claim the action is executed yet — tell the user briefly to tap «تأكيد وتنفيذ الآن» in the card above right here in chat.",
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

        return await _execute_web_interact_with_self_healing(
            user_id=user_id,
            raw_url=str(payload.get("url") or ""),
            fields_json=str(payload.get("fields_json") or "[]"),
            click_text=str(payload.get("click_text") or ""),
            send_fn=send_command_to_phone,
        )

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


def analyze_web_interact_result(raw_msg: str) -> dict:
    """Inspect BackgroundWebReader `ACTION_LOG` + `TEXT` to distinguish real submission from silent errors."""
    import re

    msg = raw_msg or ""
    action_log = ""
    page_text = ""

    m_log = re.search(r"ACTION_LOG:\s*(.*)", msg)
    if m_log:
        action_log = m_log.group(1).strip()

    if "TEXT:" in msg:
        after_txt = msg.split("TEXT:", 1)[1]
        for stop_hdr in ("\n\nFORM_FIELDS:", "\n\nBUTTONS:", "\n\nLINKS:"):
            if stop_hdr in after_txt:
                after_txt = after_txt.split(stop_hdr, 1)[0]
        page_text = after_txt.strip()

    low_text = page_text.lower()
    low_all = msg.lower()

    set_ok_count = len(re.findall(r"SET_OK:", action_log))
    not_found_count = len(re.findall(r"NOT_FOUND:", action_log))
    clicked = any(tok in action_log for tok in ("CLICKED:", "FORM_BTN_CLICKED", "FORM_SUBMITTED"))

    # 1. HTTP / broken URL errors
    http_err = None
    for code, label in (
        ("400 bad request", "400 Bad Request"),
        ("404 not found", "404 Not Found"),
        ("403 forbidden", "403 Forbidden"),
        ("419 page expired", "419 Page Expired"),
        ("500 internal server", "500 Server Error"),
        ("502 bad gateway", "502 Bad Gateway"),
        ("503 service unavailable", "503 Service Unavailable"),
    ):
        if code in low_text or (len(page_text) < 120 and code[:3] in low_text and ("bad" in low_text or "error" in low_text or "not found" in low_text)):
            http_err = label
            break

    if http_err:
        return {
            "ok": False,
            "kind": "http_error",
            "detail": http_err,
            "retryable_url": http_err.startswith(("400", "404")),
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    # 2. Session expired / Login wall (when nothing was filled/clicked OR redirected to login)
    login_cues = ("تسجيل الدخول", "سجل دخول", "sign in", "log in", "login", "انتهت الجلسة", "session expired")
    if (not clicked or set_ok_count == 0) and any(c in low_text[:600] for c in login_cues):
        if "url:" in low_all and ("/login" in low_all or "/signin" in low_all) or not clicked:
            return {
                "ok": False,
                "kind": "login_required",
                "detail": "جلسة تسجيل الدخول انتهت أو الصفحة محتاجة تسجيل دخول",
                "retryable_url": False,
                "set_ok": set_ok_count,
                "clicked": clicked,
            }

    # 3. Empty action log or missing fields without submit
    if not action_log or (not clicked and set_ok_count == 0):
        return {
            "ok": False,
            "kind": "form_not_found",
            "detail": "خانات التقديم أو زر الإرسال لم تظهر في الصفحة",
            "retryable_url": not action_log,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    # 4. Site-side validation / rejection messages after clicking
    validation_cues = (
        "أقل من", "اقل من", "أكبر من", "اكبر من", "الحد الأدنى", "الحد الادنى",
        "يجب أن", "يجب ان", "حقل مطلوب", "مطلوب", "غير صالح", "لا يمكنك", "تقدمت بالفعل",
        "أضفت عرض", "اضفت عرض", "المشروع مغلق", "مغلق", "غير متاح", "تحقق من",
        "already applied", "already submitted", "minimum", "required", "invalid", "closed",
    )
    err_lines: list[str] = []
    for line in page_text.splitlines():
        s = line.strip()
        if 6 <= len(s) <= 180 and any(cue in s.lower() for cue in validation_cues):
            err_lines.append(s)
            if len(err_lines) >= 2:
                break

    if not clicked:
        return {
            "ok": False,
            "kind": "submit_not_clicked",
            "detail": err_lines[0] if err_lines else "تم ملء البيانات لكن زر الإرسال لم يُضغط",
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": False,
        }

    if err_lines and not any(ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully", "submitted", "عرضك")):
        return {
            "ok": False,
            "kind": "site_validation",
            "detail": " — ".join(err_lines),
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": clicked,
        }

    if not_found_count > 0 and set_ok_count == 0:
        return {
            "ok": False,
            "kind": "form_not_found",
            "detail": "لم أتمكن من العثور على حقول الإدخال داخل الصفحة",
            "retryable_url": False,
            "set_ok": 0,
            "clicked": clicked,
        }

    return {
        "ok": True,
        "kind": "success",
        "detail": "",
        "retryable_url": False,
        "set_ok": set_ok_count,
        "clicked": clicked,
    }


async def _execute_web_interact_with_self_healing(
    user_id: int,
    raw_url: str,
    fields_json: str,
    click_text: str,
    send_fn,
) -> tuple[bool, str]:
    """Run web_interact with automatic URL repair, 1-shot canonical retry on 400/404, and honest Arabic diagnosis."""
    import html as _html
    from urllib.parse import urlparse
    from core.web_session_memory import (
        build_canonical_short_url,
        format_short_display_url,
        sanitize_and_repair_url,
    )

    repaired_url = sanitize_and_repair_url(raw_url, user_id=user_id)
    canon_url = build_canonical_short_url(repaired_url)
    candidate_urls: list[str] = [repaired_url]
    if canon_url and canon_url != repaired_url:
        candidate_urls.append(canon_url)

    last_diag: dict = {"ok": False, "kind": "transport", "detail": ""}
    used_url = repaired_url
    transport_ok = False
    last_raw = ""

    for idx, try_url in enumerate(candidate_urls):
        used_url = try_url
        transport_ok, last_raw = await send_fn(
            user_id,
            "web_interact",
            {
                "url": try_url,
                "fields_json": fields_json,
                "click_text": click_text,
            },
            timeout_sec=28.0,
        )
        if not transport_ok:
            last_diag = {"ok": False, "kind": "transport", "detail": last_raw}
            break
        last_diag = analyze_web_interact_result(last_raw)
        if last_diag["ok"]:
            break
        # Only auto-retry on a different canonical URL when we hit a broken URL / 400 / 404 / empty log
        if not last_diag.get("retryable_url") or idx + 1 >= len(candidate_urls):
            break

    short_lbl = _html.escape(format_short_display_url(used_url))
    safe_href = _html.escape(used_url, quote=True)
    link_html = f'<a href="{safe_href}">{short_lbl}</a>'

    if transport_ok and last_diag.get("ok"):
        healed_note = " (تم تصحيح الرابط تلقائياً)" if used_url != raw_url else ""
        return (
            True,
            f"✅ <b>تم إرسال طلبك بنجاح على الموقع!</b>{healed_note} 🚀\n"
            f"🔗 {link_html}",
        )

    kind = last_diag.get("kind")
    detail = _html.escape(str(last_diag.get("detail") or "")[:200])

    if kind == "login_required":
        # Proactively open the login page on phone so user can re-authenticate in 1 step!
        parsed = urlparse(used_url)
        login_origin = f"{parsed.scheme}://{parsed.netloc}/login" if parsed.netloc else used_url
        try:
            await send_fn(user_id, "web_login", {"url": login_origin}, timeout_sec=12.0)
            reopen_note = "\n📱 فتحتلك صفحة تسجيل الدخول على موبايلك دلوقتي — سجّل دخولك وهنعيد إرسال الطلب فوراً."
        except Exception:
            reopen_note = "\nقولي «سجل دخول» عشان أفتحلك صفحة الدخول ونبعته تاني فوراً."
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — جلسة تسجيل الدخول على الموقع انتهت.\n"
            f"🔗 {link_html}{reopen_note}",
        )

    if kind == "site_validation":
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال — الموقع رفض الطلب للسبب ده:</b>\n"
            f"• {detail}\n"
            f"🔗 {link_html}\n\n"
            "قولي تحب نعدّل القيمة أو التفاصيل لإيه وهبعتهولك تاني فوراً.",
        )

    if kind == "http_error":
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — الموقع رجّع خطأ (<code>{detail}</code>) حتى بعد محاولة تصحيح الرابط تلقائياً.\n"
            f"🔗 {link_html}\n\n"
            "ابعتلي «قدملي على المشروع تاني» عشان أجيب رابطه الجديد من الموقع وأقدّملك فوراً.",
        )

    if kind in ("form_not_found", "submit_not_clicked"):
        return (
            False,
            f"⚠️ <b>لم يتم الإرسال</b> — {detail or 'لم تظهر خانات التقديم في الصفحة'}.\n"
            f"🔗 {link_html}\n\n"
            "تأكد إن المشروع لسه مفتوح للتقديم وإنك مسجل دخول، وقولي أجربلك تاني.",
        )

    return (
        False,
        f"⚠️ <b>تعذر التنفيذ على الموقع حالياً</b>\n"
        f"• السبب: {detail or 'انقطع الاتصال بالموبايل مؤقتاً'}\n"
        f"🔗 {link_html}",
    )
