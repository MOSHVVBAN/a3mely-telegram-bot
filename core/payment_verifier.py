"""Receipt Vision verification (Gemini) and Telegram/Web billing notifications."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from typing import Any

import requests

_VISION_MODELS = (
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.1-flash-lite-preview",
)

_RECEIPT_PROMPT = (
    "Inspect this Egyptian payment transfer screenshot (InstaPay or Vodafone Cash). "
    "Return ONLY valid JSON with keys: "
    '{"is_valid_receipt": true/false, "amount": number or null, "currency": "EGP", '
    '"reference_number": string, "method_detected": "instapay"|"vodafone_cash"|"unknown", "notes": string}. '
    "Keep notes concise in Arabic (max 80 chars). Never invent numbers not clearly visible."
)


def compute_receipt_hash(image_bytes: bytes) -> str:
    """Return SHA-256 hex digest of raw receipt bytes for duplicate prevention."""
    return hashlib.sha256(image_bytes or b"").hexdigest()


def _parse_vision_json(raw_text: str) -> dict[str, Any]:
    txt = (raw_text or "").strip()
    m = re.search(r"\{[\s\S]*\}", txt)
    if not m:
        raise ValueError("No JSON object in Vision output")
    data = json.loads(m.group(0))
    amount_raw = data.get("amount")
    amount_val: float | None = None
    if amount_raw is not None and str(amount_raw).strip() != "":
        try:
            amount_val = float(str(amount_raw).replace(",", "").strip())
        except Exception:
            amount_val = None
    return {
        "is_valid_receipt": bool(data.get("is_valid_receipt", False)),
        "amount": amount_val,
        "currency": str(data.get("currency") or "EGP")[:10],
        "reference_number": str(data.get("reference_number") or "").strip()[:80],
        "method_detected": str(data.get("method_detected") or "unknown").strip().lower()[:24],
        "notes": str(data.get("notes") or "").strip()[:160],
        "vision_ok": True,
    }


def verify_receipt_with_vision(
    image_bytes: bytes,
    *,
    mime_type: str = "image/jpeg",
    expected_amount: float = 0.0,
) -> dict[str, Any]:
    """Extract amount, reference_number, and validity from a receipt image using Gemini Vision."""
    fallback = {
        "is_valid_receipt": False,
        "amount": None,
        "currency": "EGP",
        "reference_number": "",
        "method_detected": "unknown",
        "notes": "تعذر الفحص التلقائي — راجع الإيصال يدوياً",
        "vision_ok": False,
    }
    if not image_bytes:
        return fallback
    try:
        from google.genai import types as genai_types
        from core.api_key_pool import iter_gemini_api_keys, make_genai_client, report_key_error
    except Exception:
        return fallback

    prompt = _RECEIPT_PROMPT
    if expected_amount > 0:
        prompt += f" Expected Pro price is roughly {expected_amount:.0f} EGP."

    for model in _VISION_MODELS:
        for api_key in iter_gemini_api_keys(model=model, ai_studio_only=True):
            try:
                client = make_genai_client(api_key)
                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        genai_types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"),
                        prompt,
                    ],
                )
                text = getattr(resp, "text", "") or ""
                if text.strip():
                    return _parse_vision_json(text)
            except Exception as exc:
                report_key_error("gemini", api_key, exc, model=model)
                logging.debug("Receipt vision attempt failed (%s): %s", model, exc)
    return fallback


def _get_owner_chat_ids() -> list[int]:
    ids: list[int] = []
    for env_name in ("OWNER_ID", "OWNER_USER_ID", "ADMIN_USER_ID"):
        raw = os.getenv(env_name, "").strip()
        if raw.isdigit():
            uid = int(raw)
            if uid not in ids:
                ids.append(uid)
    return ids


def _tg_bot_token() -> str:
    return os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def notify_owner_payment_request(
    req: dict[str, Any],
    image_bytes: bytes,
    *,
    filename: str = "receipt.jpg",
    user_name: str = "",
    vision: dict[str, Any] | None = None,
) -> bool:
    """Send receipt photo + Vision summary + Approve/Reject inline buttons to Owner on Telegram."""
    token = _tg_bot_token()
    owners = _get_owner_chat_ids()
    if not token or not owners:
        return False

    v = vision or {}
    valid_lbl = "صالح" if v.get("is_valid_receipt") else "يحتاج مراجعة يدوية"
    ext_amt = f"{v['amount']} EGP" if v.get("amount") is not None else "غير مقروء"
    ext_ref = v.get("reference_number") or "غير مقروء"
    req_id = int(req["id"])

    caption = (
        f"طلب ترقية Pro جديد (#{req_id})\n"
        f"العميل: {user_name or 'مستخدم'} (UID: {req['user_id']})\n"
        f"الطريقة: {req['method']} | المبلغ المطلوب: {req['amount']} EGP\n"
        f"مرجع العميل: {req.get('sender_ref') or '—'}\n"
        f"--- فحص Vision ---\n"
        f"الحالة: {valid_lbl}\n"
        f"المبلغ المستخرج: {ext_amt} | المرجع: {ext_ref}\n"
        f"ملاحظة: {v.get('notes') or '—'}"
    )[:1000]

    reply_markup = json.dumps(
        {
            "inline_keyboard": [
                [
                    {"text": "تأكيد وتفعيل Pro", "callback_data": f"sub_approve:{req_id}"},
                    {"text": "رفض", "callback_data": f"sub_reject:{req_id}"},
                ]
            ]
        },
        ensure_ascii=False,
    )

    sent_any = False
    for owner_id in owners:
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={
                    "chat_id": str(owner_id),
                    "caption": caption,
                    "reply_markup": reply_markup,
                },
                files={"photo": (filename or "receipt.jpg", image_bytes)},
                timeout=15,
            )
            if resp.ok:
                sent_any = True
            else:
                logging.warning("Owner receipt Telegram notification failed (%s): %s", resp.status_code, resp.text[:200])
        except Exception:
            logging.debug("Failed notifying owner %s for payment request #%s", owner_id, req_id, exc_info=True)
    return sent_any


def notify_user_subscription_event(
    user_id: int,
    *,
    title: str,
    body: str,
    telegram_text: str,
    dedup_key: str = "",
) -> None:
    """Deliver instant Web proactive alert + Telegram message (if linked to a real Telegram UID)."""
    try:
        from features.proactive_alerts_store import enqueue_proactive_alert
        enqueue_proactive_alert(
            int(user_id),
            kind="billing",
            title=title,
            body=body,
            dedup_key=dedup_key,
        )
    except Exception:
        logging.debug("Could not enqueue web billing alert for %s", user_id, exc_info=True)

    # Transactional email via EmailJS (silent non-blocking fallback if user has no email)
    try:
        from core.email_service import send_email_bg
        from core.web_auth import get_account_identity
        ident = get_account_identity(int(user_id))
        email = str(ident.get("email") or "").strip()
        if email:
            send_email_bg(
                email,
                to_name=str(ident.get("user_name") or ""),
                subject=title,
                title=title,
                message=body,
            )
    except Exception:
        logging.debug("Could not dispatch billing email for %s", user_id, exc_info=True)

    token = _tg_bot_token()
    if not token:
        return
    try:
        from core.web_auth import is_telegram_uid
        if not is_telegram_uid(int(user_id)):
            return
    except Exception:
        if not (1 <= int(user_id) < 800_000_000_000):
            return

    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": int(user_id), "text": telegram_text},
            timeout=10,
        )
    except Exception:
        logging.debug("Could not send Telegram billing notice to %s", user_id, exc_info=True)
