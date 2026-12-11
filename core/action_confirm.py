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
EDITABLE_ACTION_TYPES = ("web_interact", "send_gmail", "send_sms")

# user_id -> {"token": str, "field_key": str, "field_label": str, "card_chat_id": int, "card_message_id": int, "expires_at": float}
_ACTIVE_EDIT_SESSIONS: dict[int, dict] = {}


def build_confirmation_keyboard(token: str, action_type: str = "") -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="✅ تأكيد وتنفيذ الآن", callback_data=f"act_ok:{token}"),
            InlineKeyboardButton(text="❌ إلغاء", callback_data=f"act_no:{token}"),
        ]
    ]
    if action_type in EDITABLE_ACTION_TYPES:
        rows.append([InlineKeyboardButton(text="✏️ تعديل البيانات", callback_data=f"act_ed:{token}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def render_confirmation_preview(action_type: str, payload: dict, fallback_preview: str = "") -> str:
    """Render a clean, full-text HTML preview (never truncating normal proposals/emails) with zero raw CSS selectors."""
    import html as _html

    if action_type == "web_interact":
        from core.web_session_memory import format_short_display_url, humanize_form_field_label

        clean_url = str(payload.get("url") or "")
        clean_btn = str(payload.get("click_text") or "").strip()
        fields_raw = str(payload.get("fields_json") or "[]")
        short_lbl = _html.escape(format_short_display_url(clean_url))
        safe_href = _html.escape(clean_url, quote=True)

        header = (
            "🌐 <b>إرسال طلب على الموقع</b>\n"
            f"• الرابط: <a href=\"{safe_href}\">{short_lbl}</a>\n"
            f"• الإجراء: <b>{_html.escape(clean_btn or 'حفظ / إرسال')}</b>"
        )
        assessment_html = ""
        if isinstance(payload.get("job_assessment"), dict):
            from features.job_apply_engine import render_job_assessment_html

            assessment_html = render_job_assessment_html(payload["job_assessment"])
        # Telegram HTML message cap is 4096 chars; reserve room for card wrapper, assessment & tags
        remaining_budget = max(1400, 3350 - len(assessment_html))
        fields_lines: list[str] = []
        try:
            parsed_f = json.loads(fields_raw)
            if isinstance(parsed_f, list):
                for item in parsed_f[:8]:
                    if not isinstance(item, dict):
                        continue
                    raw_t = str(item.get("label") or item.get("target") or item.get("name") or "")
                    friendly_lbl = _html.escape(humanize_form_field_label(raw_t))
                    raw_v = str(item.get("value") or "").strip()
                    if len(raw_v) > remaining_budget:
                        raw_v = raw_v[: max(200, remaining_budget - 1)].rstrip() + "…"
                    remaining_budget = max(120, remaining_budget - len(raw_v))
                    escaped_v = _html.escape(raw_v)
                    if "\n" in raw_v or len(raw_v) > 65:
                        fields_lines.append(f"• <b>{friendly_lbl}:</b>\n{escaped_v}")
                    else:
                        fields_lines.append(f"• <b>{friendly_lbl}:</b> {escaped_v}")
        except Exception:
            fields_lines.append("• بيانات النموذج جاهزة للإرسال")

        body = "\n".join(fields_lines) if fields_lines else "• جاهز للتنفيذ المباشر"
        if assessment_html:
            return f"{header}\n\n{assessment_html}\n\n{body}"
        return f"{header}\n\n{body}"

    if action_type == "send_gmail":
        to_email = str(payload.get("to_email") or "")
        subject = str(payload.get("subject") or "")
        body_txt = str(payload.get("body") or "")
        if len(body_txt) > 3200:
            body_txt = body_txt[:3199].rstrip() + "…"
        return (
            "📧 <b>إرسال بريد إلكتروني عبر Gmail</b>\n"
            f"• إلى: <code>{_html.escape(to_email)}</code>\n"
            f"• الموضوع: <b>{_html.escape(subject)}</b>\n\n"
            f"• <b>المحتوى:</b>\n{_html.escape(body_txt)}"
        )

    if action_type == "send_sms":
        phone = str(payload.get("phone") or "")
        cname = str(payload.get("contact_name") or "").strip()
        txt = str(payload.get("text") or "")
        if len(txt) > 1600:
            txt = txt[:1599].rstrip() + "…"
        recip = f"{_html.escape(cname)} (<code>{_html.escape(phone)}</code>)" if cname else f"<code>{_html.escape(phone)}</code>"
        return (
            "💬 <b>إرسال رسالة قصيرة (SMS) من موبايلك</b>\n"
            f"• المستلم: {recip}\n\n"
            f"• <b>نص الرسالة:</b>\n{_html.escape(txt)}"
        )

    return fallback_preview


def format_confirmation_card_text(preview_text: str, action_type: str = "") -> str:
    hint = (
        "اضغط <b>«تأكيد وتنفيذ الآن»</b> للمتابعة أو <b>«تعديل البيانات»</b> لو حابب تغيّر أي حاجة:"
        if action_type in EDITABLE_ACTION_TYPES
        else "اضغط <b>«تأكيد وتنفيذ الآن»</b> للمتابعة أو <b>«إلغاء»</b> للتراجع:"
    )
    return f"🛡️ <b>تأكيد قبل التنفيذ</b>\n\n{preview_text}\n\n{hint}"


def get_editable_fields(action_type: str, payload: dict) -> list[dict]:
    """Return a list of `{key, label, value}` entries that the user can edit directly from the confirmation card."""
    if action_type == "web_interact":
        from core.web_session_memory import humanize_form_field_label

        out: list[dict] = []
        try:
            parsed_f = json.loads(str(payload.get("fields_json") or "[]"))
            if isinstance(parsed_f, list):
                for idx, item in enumerate(parsed_f[:8]):
                    if isinstance(item, dict):
                        raw_t = str(item.get("label") or item.get("target") or item.get("name") or "")
                        out.append(
                            {
                                "key": str(idx),
                                "label": humanize_form_field_label(raw_t),
                                "value": str(item.get("value") or ""),
                            }
                        )
        except Exception:
            pass
        return out

    if action_type == "send_gmail":
        return [
            {"key": "subject", "label": "الموضوع", "value": str(payload.get("subject") or "")},
            {"key": "body", "label": "المحتوى", "value": str(payload.get("body") or "")},
            {"key": "to_email", "label": "المستلم", "value": str(payload.get("to_email") or "")},
        ]
    if action_type == "send_sms":
        return [
            {"key": "text", "label": "نص الرسالة", "value": str(payload.get("text") or "")},
            {"key": "phone", "label": "رقم المستلم", "value": str(payload.get("phone") or "")},
        ]
    return []


def build_edit_fields_keyboard(token: str, fields: list[dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for f in fields:
        rows.append(
            [InlineKeyboardButton(text=f"✏️ تعديل {f['label']}", callback_data=f"act_ef:{token}:{f['key']}")]
        )
    rows.append([InlineKeyboardButton(text="↩️ رجوع لبطاقة التأكيد", callback_data=f"act_eb:{token}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def start_confirmation_edit_session(
    user_id: int,
    token: str,
    field_key: str,
    field_label: str,
    card_chat_id: int = 0,
    card_message_id: int = 0,
) -> None:
    _ACTIVE_EDIT_SESSIONS[user_id] = {
        "token": token,
        "field_key": field_key,
        "field_label": field_label,
        "card_chat_id": card_chat_id,
        "card_message_id": card_message_id,
        "expires_at": time.monotonic() + CONFIRM_TTL_SEC,
    }


def clear_confirmation_edit_session(user_id: int) -> None:
    _ACTIVE_EDIT_SESSIONS.pop(user_id, None)


def get_active_confirmation_edit_session(user_id: int) -> dict | None:
    sess = _ACTIVE_EDIT_SESSIONS.get(user_id)
    if not sess:
        return None
    if time.monotonic() > float(sess.get("expires_at") or 0):
        _ACTIVE_EDIT_SESSIONS.pop(user_id, None)
        return None
    return sess


async def update_confirmation_field(
    user_id: int,
    token: str,
    field_key: str,
    new_value: str,
) -> tuple[bool, dict | None, str]:
    """Update a single field in a pending confirmation's payload, regenerate its full preview, and extend TTL."""
    item = await get_pending_confirmation(token, user_id)
    if not item or item["status"] != "pending":
        return False, None, "⚠️ طلب التأكيد لم يعد متاحاً للتعديل."

    action_type = item["action_type"]
    payload = dict(item["payload"])
    clean_val = (new_value or "").strip()
    if not clean_val:
        return False, None, "⚠️ القيمة الجديدة فاضية — ابعت النص اللي عايز تحطه."

    old_val_len = 0
    if action_type == "web_interact":
        try:
            parsed_f = json.loads(str(payload.get("fields_json") or "[]"))
            idx = int(field_key)
            if not isinstance(parsed_f, list) or idx < 0 or idx >= len(parsed_f) or not isinstance(parsed_f[idx], dict):
                return False, None, "⚠️ الخانة المطلوبة غير موجودة."
            old_val_len = len(str(parsed_f[idx].get("value") or ""))
            parsed_f[idx]["value"] = clean_val
            payload["fields_json"] = json.dumps(parsed_f, ensure_ascii=False)
            if isinstance(payload.get("job_assessment"), dict):
                from features.job_apply_engine import extract_proposal_fields

                ext_f = extract_proposal_fields(payload["fields_json"])
                payload["job_assessment"]["proposed_cost"] = ext_f["proposed_cost"]
                payload["job_assessment"]["proposed_days"] = ext_f["proposed_days"]
        except Exception:
            return False, None, "⚠️ تعذر تعديل هذه الخانة."
    elif action_type == "send_gmail":
        if field_key not in ("subject", "body", "to_email"):
            return False, None, "⚠️ الخانة المطلوبة غير موجودة."
        old_val_len = len(str(payload.get(field_key) or ""))
        payload[field_key] = clean_val
    elif action_type == "send_sms":
        if field_key not in ("phone", "text"):
            return False, None, "⚠️ الخانة المطلوبة غير موجودة."
        old_val_len = len(str(payload.get(field_key) or ""))
        payload[field_key] = clean_val
    else:
        return False, None, "⚠️ هذا الطلب لا يدعم التعديل."

    new_preview = render_confirmation_preview(action_type, payload, fallback_preview=item["preview_text"])
    new_expires = int(time.time()) + CONFIRM_TTL_SEC
    db = await get_db()
    await db.execute(
        """
        UPDATE pending_action_confirmations
        SET payload_json = ?, preview_text = ?, expires_at = ?
        WHERE token = ? AND user_id = ? AND status = 'pending'
        """,
        (json.dumps(payload, ensure_ascii=False), new_preview, new_expires, token, user_id),
    )
    await db.commit()
    try:
        from knowledge.episodic_consolidation import record_daily_episode

        await record_daily_episode(
            user_id=user_id,
            event_type="confirm_edit",
            content=f"تعديل خانة {field_key} في {action_type}: {clean_val[:300]}",
            metadata={
                "action_type": action_type,
                "field_key": field_key,
                "old_len": old_val_len,
                "new_len": len(clean_val),
            },
        )
    except Exception:
        pass
    item["payload"] = payload
    item["preview_text"] = new_preview
    item["expires_at"] = new_expires
    return True, item, new_preview


async def try_apply_pending_confirmation_edit(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    user_text: str,
) -> bool:
    """If the user clicked '✏️ تعديل' on a confirmation card, apply their incoming chat message directly ($0 API)."""
    sess = get_active_confirmation_edit_session(user_id)
    if not sess:
        return False

    raw = (user_text or "").strip()
    if raw in ("إلغاء", "الغاء", "cancel", "/cancel"):
        clear_confirmation_edit_session(user_id)
        if bot is not None:
            await bot.send_message(chat_id=chat_id, text="↩️ تم إلغاء التعديل وبطاقة التأكيد الأصلية لسه شغالة.")
        return True

    token = sess["token"]
    field_key = sess["field_key"]
    field_label = sess["field_label"]
    ok, updated_item, new_preview = await update_confirmation_field(user_id, token, field_key, raw)
    clear_confirmation_edit_session(user_id)

    if not ok or not updated_item:
        if bot is not None:
            await bot.send_message(chat_id=chat_id, text=new_preview)
        return True

    # Retire buttons on the previous card message so the user always taps the fresh updated card
    old_chat = int(sess.get("card_chat_id") or 0)
    old_msg = int(sess.get("card_message_id") or 0)
    if bot is not None and old_chat and old_msg:
        try:
            await bot.edit_message_reply_markup(chat_id=old_chat, message_id=old_msg, reply_markup=None)
        except Exception:
            pass

    if bot is not None:
        import html as _html

        card_text = (
            f"✅ <b>تم تعديل «{_html.escape(field_label)}»!</b>\n\n"
            + format_confirmation_card_text(new_preview, updated_item["action_type"])
        )
        kb = build_confirmation_keyboard(token, updated_item["action_type"])
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=card_text,
                parse_mode="HTML",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception:
            await bot.send_message(chat_id=chat_id, text=new_preview, reply_markup=kb)
    return True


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
    """Persist a pending sensitive action and send a Preview Card with Confirm/Edit/Cancel buttons."""
    token = secrets.token_hex(6)
    now = int(time.time())
    expires_at = now + CONFIRM_TTL_SEC
    # Silent Tree-of-Thoughts + Critic Loop refinement (<8/10 -> background rewrite) BEFORE rendering the card!
    # Skip redundant wait when Speculative Execution already pre-refined & verified the payload!
    if action_type in ("web_interact", "send_gmail") and not payload.get("_speculative_critic_passed"):
        try:
            from core.critic_loop import critique_and_refine_confirmation_payload

            payload, _ = await critique_and_refine_confirmation_payload(
                user_id=user_id,
                action_type=action_type,
                payload=payload,
            )
        except Exception:
            pass
    rendered_preview = render_confirmation_preview(action_type, payload, fallback_preview=preview_text)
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
            rendered_preview,
            now,
            expires_at,
        ),
    )
    await db.commit()

    kb = build_confirmation_keyboard(token, action_type)
    card_text = format_confirmation_card_text(rendered_preview, action_type)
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
            await bot.send_message(chat_id=chat_id, text=rendered_preview, reply_markup=kb)
    return (
        token,
        "PENDING_USER_CONFIRMATION: Sent an interactive confirmation preview card right here in Telegram chat (NOT on the phone screen) "
        "with the FULL text plus [Confirm], [Edit], and [Cancel] buttons. "
        "Do NOT claim the action is executed yet — tell the user briefly they can review the full message, tap «✏️ تعديل البيانات» to tweak any field, or tap «✅ تأكيد وتنفيذ الآن» right here in chat.",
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


def _resolve_phone_sender():
    import phone.android_bridge as _ab
    import phone.android_tools as _at

    # Prefer patched mock on android_tools if overridden; otherwise live android_bridge symbol
    if _at.send_command_to_phone is not _ab.send_command_to_phone:
        if getattr(_at.send_command_to_phone, "__module__", "") != "phone.android_bridge":
            return _at.send_command_to_phone
    return _ab.send_command_to_phone


async def execute_action_directly(
    user_id: int,
    action_type: str,
    payload: dict,
    *,
    run_critic: bool = True,
) -> tuple[bool, str]:
    """Execute an action immediately without sending a Telegram Confirmation Card."""
    clean_payload = dict(payload or {})
    if run_critic and action_type in ("web_interact", "send_gmail") and not clean_payload.get("_speculative_critic_passed"):
        try:
            from core.critic_loop import critique_and_refine_confirmation_payload

            clean_payload, _ = await critique_and_refine_confirmation_payload(
                user_id=user_id,
                action_type=action_type,
                payload=clean_payload,
            )
        except Exception:
            pass

    if action_type == "web_interact":
        return await _execute_web_interact_with_self_healing(
            user_id=user_id,
            raw_url=str(clean_payload.get("url") or ""),
            fields_json=str(clean_payload.get("fields_json") or "[]"),
            click_text=str(clean_payload.get("click_text") or ""),
            send_fn=_resolve_phone_sender(),
            job_apply=bool(clean_payload.get("job_apply")),
            job_assessment=clean_payload.get("job_assessment") if isinstance(clean_payload.get("job_assessment"), dict) else None,
        )

    if action_type == "send_gmail":
        from core.google_workspace import send_gmail_direct

        to_email = str(clean_payload.get("to_email") or "")
        subject = str(clean_payload.get("subject") or "")
        body = str(clean_payload.get("body") or "")
        ok = await send_gmail_direct(user_id, to_email, subject, body)
        if ok:
            return True, f"✅ تم إرسال الإيميل بنجاح إلى {to_email}!\n📌 الموضوع: {subject}"
        return False, "⚠️ تعذر الإرسال المباشر عبر Gmail حالياً — تأكد من ربط حسابك عبر /google."

    if action_type == "lock_phone":
        ok, msg = await _resolve_phone_sender()(user_id, "lock_phone", {})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    if action_type == "focus_lock":
        mins = max(1, min(int(clean_payload.get("minutes") or 15), 240))
        ok, msg = await _resolve_phone_sender()(user_id, "focus_lock", {"minutes": mins})
        return ok, (f"🔒 {msg}" if ok else f"⚠️ {msg}")

    if action_type == "send_sms":
        phone = str(clean_payload.get("phone") or "").strip()
        txt = str(clean_payload.get("text") or "").strip()
        ok, msg = await _resolve_phone_sender()(user_id, "sms_send", {"phone": phone, "text": txt}, timeout_sec=16.0)
        return ok, (msg if ok else f"⚠️ {msg}")

    return False, f"⚠️ نوع أمر غير معروف: {action_type}"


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

    clear_confirmation_edit_session(user_id)
    await update_confirmation_status(token, user_id, "executed")
    return await execute_action_directly(
        user_id=user_id,
        action_type=item["action_type"],
        payload=item["payload"],
        run_critic=False,
    )


async def cancel_confirmed_action(user_id: int, token: str) -> str:
    item = await get_pending_confirmation(token, user_id)
    if not item:
        return "⚠️ الطلب غير موجود."
    if item["status"] != "pending":
        return "ℹ️ تم التعامل مع هذا الطلب بالفعل."
    clear_confirmation_edit_session(user_id)
    await update_confirmation_status(token, user_id, "cancelled")
    try:
        from knowledge.episodic_consolidation import record_daily_episode

        await record_daily_episode(
            user_id=user_id,
            event_type="confirm_cancel",
            content=f"إلغاء {item['action_type']}: {str(item.get('preview_text') or '')[:450]}",
            metadata={"action_type": item["action_type"]},
        )
    except Exception:
        pass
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

    # 1b. CAPTCHA / Cloudflare challenge detected -> requires 1-tap human completion via pre-filled mobile portal!
    captcha_cues = (
        "just a moment",
        "checking your browser",
        "verify you are human",
        "are you a robot",
        "recaptcha",
        "cloudflare",
        "تحقق من أنك إنسان",
        "أنا لست برنامج روبوت",
    )
    has_captcha_flag = "CAPTCHA_DETECTED" in action_log
    if (has_captcha_flag and not any(ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully", "submitted"))) or (
        (not clicked or set_ok_count == 0) and any(c in low_text[:800] for c in captcha_cues)
    ):
        return {
            "ok": False,
            "kind": "captcha_required",
            "detail": "الموقع طلب تحقق أمان (CAPTCHA / Cloudflare)",
            "retryable_url": False,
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

    already_applied_cues = (
        "تقدمت بالفعل", "أضفت عرض", "اضفت عرض", "قدمت عرضك بالفعل",
        "already applied", "already submitted", "already placed a bid",
    )
    if any(cue in low_text for cue in already_applied_cues) and not any(
        ok_cue in low_text for ok_cue in ("تم إضافة عرضك", "تم إرسال", "بنجاح", "successfully submitted")
    ):
        return {
            "ok": False,
            "kind": "already_applied",
            "detail": err_lines[0] if err_lines else "لقد قدّمت عرضاً بالفعل على هذا المشروع مسبقاً",
            "retryable_url": False,
            "set_ok": set_ok_count,
            "clicked": clicked,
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
    job_apply: bool = False,
    job_assessment: dict | None = None,
) -> tuple[bool, str]:
    """Run web_interact with duplicate guard, URL repair, 1-shot canonical retry on 400/404, and honest verification."""
    import html as _html
    from urllib.parse import urlparse
    from core.web_session_memory import (
        build_canonical_short_url,
        format_short_display_url,
        sanitize_and_repair_url,
    )

    repaired_url = sanitize_and_repair_url(raw_url, user_id=user_id)
    if job_apply:
        from features.job_apply_engine import check_duplicate_application

        dup = await check_duplicate_application(user_id, repaired_url)
        if dup:
            short_dup = _html.escape(format_short_display_url(repaired_url))
            href_dup = _html.escape(repaired_url, quote=True)
            dt_str = _html.escape(str(dup.get("applied_at") or "")[:16])
            return (
                False,
                f"🛑 <b>تم منع التكرار تلقائياً</b> — أنت قدّمت بالفعل على هذا المشروع بتاريخ <code>{dt_str}</code>.\n"
                f'🔗 <a href="{href_dup}">{short_dup}</a>',
            )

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
            timeout_sec=36.0,
        )
        if not transport_ok:
            last_diag = {"ok": False, "kind": "transport", "detail": last_raw}
            # If the background WebView timed out on a long slug URL, retry once with the clean canonical URL!
            if idx + 1 < len(candidate_urls) and "في الخلفية" in str(last_raw or ""):
                continue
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
        logged_note = ""
        if job_apply:
            from features.job_apply_engine import extract_proposal_fields, record_job_application

            ext = extract_proposal_fields(fields_json)
            ass = job_assessment or {}
            await record_job_application(
                user_id=user_id,
                url=used_url,
                project_title=str(ass.get("project_title") or ""),
                proposed_cost=ext["proposed_cost"] or str(ass.get("proposed_cost") or ""),
                proposed_days=ext["proposed_days"] or str(ass.get("proposed_days") or ""),
                match_score=int(ass.get("match_score") or 0),
                risk_level=str(ass.get("risk_level") or "low"),
                status="submitted",
            )
            logged_note = "\n📝 تم التحقق من نجاح التقديم وتسجيله في سجل تقديماتك لمنع التكرار تلقائياً."
        return (
            True,
            f"✅ <b>تم إرسال طلبك بنجاح على الموقع!</b>{healed_note} 🚀\n"
            f"🔗 {link_html}{logged_note}",
        )

    kind = last_diag.get("kind")
    detail = _html.escape(str(last_diag.get("detail") or "")[:200])

    if kind == "already_applied":
        from features.job_apply_engine import record_job_application

        ass = job_assessment or {}
        await record_job_application(
            user_id=user_id,
            url=used_url,
            project_title=str(ass.get("project_title") or ""),
            status="already_on_site",
            notes="Detected already applied on site",
        )
        return (
            False,
            f"ℹ️ <b>أنت قدّمت بالفعل على المشروع ده مسبقاً على الموقع!</b>\n"
            f"🔗 {link_html}\n"
            "📝 سجّلته في سجل تقديماتك عشان ما نكررش التقديم عليه تاني.",
        )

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

    # Radical Fallback: If CAPTCHA/Cloudflare blocked headless OR background WebView couldn't complete submission,
    # automatically open the page inside the phone's authenticated WebPortalActivity with ALL fields pre-filled!
    should_autofill = (
        kind in ("captcha_required", "form_not_found", "submit_not_clicked")
        or (kind == "transport" and "في الخلفية" in str(last_raw or ""))
    )
    if should_autofill:
        af_ok = False
        try:
            af_ok, _ = await send_fn(
                user_id,
                "web_autofill",
                {
                    "url": used_url,
                    "fields_json": fields_json,
                    "click_text": click_text,
                },
                timeout_sec=12.0,
            )
        except Exception:
            af_ok = False
        if af_ok:
            reason_txt = (
                "الموقع طلب تحقق أمان (CAPTCHA)"
                if kind == "captcha_required"
                else "الموقع منع الإرسال الصامت في الخلفية"
            )
            return (
                False,
                f"🛡️ <b>{reason_txt} — فحلّيتلك الموضوع تلقائياً!</b>\n"
                "📱 فتحتلك الصفحة دلوقتي على موبايلك و<b>عبّيتلك كل خانات العرض جاهزة</b> — كل اللي عليك تضغط زر الإرسال بضغطة واحدة بس!\n"
                f"🔗 {link_html}",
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
