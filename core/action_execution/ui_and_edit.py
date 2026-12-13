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
    from core.action_execution.store_and_dispatch import get_pending_confirmation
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

__all__ = ['annotations', 'json', 'secrets', 'time', 'Bot', 'InlineKeyboardButton', 'InlineKeyboardMarkup', 'get_db', 'CONFIRM_TTL_SEC', 'EDITABLE_ACTION_TYPES', '_ACTIVE_EDIT_SESSIONS', 'build_confirmation_keyboard', 'render_confirmation_preview', 'format_confirmation_card_text', 'get_editable_fields', 'build_edit_fields_keyboard', 'start_confirmation_edit_session', 'clear_confirmation_edit_session', 'get_active_confirmation_edit_session', 'update_confirmation_field', 'try_apply_pending_confirmation_edit']
