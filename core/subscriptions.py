"""A3MELY Subscription & Payment Request Workflows (Facade over core/billing_store.py)."""
from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
from typing import Any

from core.billing_store import (  # noqa: F401
    _open_db,
    _to_iso,
    _upsert_pro_subscription,
    _utcnow,
    clear_plan_cache,
    get_billing_plans_config,
    get_pending_payment_request,
    get_user_plan,
    get_user_subscription,
    invalidate_user_plan_cache,
    is_owner_user,
)
from core.payment_verifier import (
    compute_receipt_hash,
    notify_owner_payment_request,
    notify_user_subscription_event,
    verify_receipt_with_vision,
)


def create_payment_request(
    user_id: int,
    plan: str,
    method: str,
    sender_ref: str,
    image_bytes: bytes,
    *,
    user_name: str = "",
    filename: str = "receipt.jpg",
    mime_type: str = "image/jpeg",
    run_vision: bool = True,
    notify_owner: bool = True,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Validate receipt uniqueness, run Gemini Vision extraction, persist pending request, notify Owner."""
    uid = int(user_id)
    if not image_bytes:
        raise ValueError("يرجى رفع صورة الإيصال أولاً.")
    clean_plan = "pro"
    clean_method = (method or "instapay").strip().lower()
    if clean_method not in ("instapay", "vodafone_cash"):
        clean_method = "instapay"
    clean_ref = (sender_ref or "").strip()[:80]
    receipt_hash = compute_receipt_hash(image_bytes)
    expected_amount = float(get_billing_plans_config()["pro_price_egp"])

    with _open_db(db_path) as conn:
        dup = conn.execute(
            "SELECT id, status FROM payment_requests WHERE receipt_hash = ?",
            (receipt_hash,),
        ).fetchone()
        if dup:
            raise ValueError("تم رفع هذا الإيصال من قبل بالفعل (إيصال مكرر).")

        vision = (
            verify_receipt_with_vision(image_bytes, mime_type=mime_type, expected_amount=expected_amount)
            if run_vision
            else {"is_valid_receipt": False, "amount": None, "reference_number": "", "notes": "", "vision_ok": False}
        )
        receipt_url = ""
        if notify_owner:
            try:
                from core.media_storage import upload_bytes
                uploaded = upload_bytes(
                    image_bytes,
                    folder="a3mely/receipts",
                    filename=filename or "receipt.jpg",
                    mime_type=mime_type or "image/jpeg",
                    public_id=f"rcpt_{receipt_hash[:16]}",
                )
                if uploaded:
                    receipt_url = str(uploaded.get("url") or "")
            except Exception:
                receipt_url = ""
        now_iso = _to_iso(_utcnow())
        cur = conn.execute(
            """
            INSERT INTO payment_requests
            (user_id, plan, amount, method, sender_ref, extracted_ref, extracted_amount, receipt_hash, receipt_url, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                uid, clean_plan, expected_amount, clean_method, clean_ref,
                str(vision.get("reference_number") or "")[:80], vision.get("amount"), receipt_hash, receipt_url, now_iso,
            ),
        )
        req_id = int(cur.lastrowid or 0)
        if req_id <= 0:
            r_row = conn.execute("SELECT id FROM payment_requests WHERE receipt_hash = ?", (receipt_hash,)).fetchone()
            req_id = int(r_row["id"]) if r_row else 0
        conn.execute(
            "INSERT INTO subscription_logs (user_id, action, plan, duration_days, request_id, detail, created_at) "
            "VALUES (?, 'request_created', ?, 30, ?, ?, ?)",
            (uid, clean_plan, req_id, clean_method, now_iso),
        )
        conn.commit()

    req_obj = {
        "id": req_id, "user_id": uid, "plan": clean_plan, "amount": expected_amount,
        "method": clean_method, "sender_ref": clean_ref,
        "extracted_ref": str(vision.get("reference_number") or ""),
        "extracted_amount": vision.get("amount"), "receipt_hash": receipt_hash,
        "status": "pending", "vision": vision,
    }
    if notify_owner:
        notify_owner_payment_request(req_obj, image_bytes, filename=filename, user_name=user_name, vision=vision)
    return req_obj


def approve_payment_request(
    req_id: int,
    reviewer_id: int,
    *,
    duration_days: int = 30,
    notify_user: bool = True,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Approve a pending request atomically, activate/extend Pro for 30 days, and notify the customer."""
    rid = int(req_id)
    now_iso = _to_iso(_utcnow())
    with _open_db(db_path) as conn:
        req = conn.execute(
            "SELECT id, user_id, plan, status, method FROM payment_requests WHERE id = ?", (rid,)
        ).fetchone()
        if not req:
            return {"ok": False, "error": "الطلب غير موجود."}
        if str(req["status"]) != "pending":
            return {"ok": False, "error": f"الطلب تم التعامل معه مسبقاً ({req['status']}).", "status": str(req["status"])}

        upd = conn.execute(
            "UPDATE payment_requests SET status = 'approved', reviewed_by = ?, reviewed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (int(reviewer_id), now_iso, rid),
        )
        if upd.rowcount == 0:
            return {"ok": False, "error": "الطلب تم التعامل معه مسبقاً."}

        uid = int(req["user_id"])
        sub = _upsert_pro_subscription(
            conn, uid, plan=str(req["plan"] or "pro"), duration_days=duration_days,
            source=f"receipt:{req['method']}", action="approved", request_id=rid, detail=f"reviewed_by={reviewer_id}",
        )

    if notify_user:
        exp_date = (sub["expires_at"] or "")[:10]
        notify_user_subscription_event(
            uid,
            title="تم تفعيل باقة Pro بنجاح",
            body=f"تم قبول إيصالك وتفعيل باقة Pro لمدة {duration_days} يوماً (حتى {exp_date}). استمتع برصيد استخدام أكبر 5x!",
            telegram_text=f"تم قبول طلب الترقية وتفعيل باقة A3MELY Pro لمدة {duration_days} يوماً (حتى {exp_date}). استمتع برصيد استخدام أكبر 5x!",
            dedup_key=f"sub_approved:{rid}",
        )
    return {"ok": True, "request_id": rid, "subscription": sub}


def reject_payment_request(
    req_id: int,
    reviewer_id: int,
    reason: str = "",
    *,
    notify_user: bool = True,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Reject a pending payment request atomically and notify the customer."""
    rid = int(req_id)
    now_iso = _to_iso(_utcnow())
    clean_reason = (reason or "").strip()[:200]
    with _open_db(db_path) as conn:
        req = conn.execute("SELECT id, user_id, plan, status FROM payment_requests WHERE id = ?", (rid,)).fetchone()
        if not req:
            return {"ok": False, "error": "الطلب غير موجود."}
        if str(req["status"]) != "pending":
            return {"ok": False, "error": f"الطلب تم التعامل معه مسبقاً ({req['status']}).", "status": str(req["status"])}

        upd = conn.execute(
            "UPDATE payment_requests SET status = 'rejected', reviewed_by = ?, review_note = ?, reviewed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (int(reviewer_id), clean_reason, now_iso, rid),
        )
        if upd.rowcount == 0:
            return {"ok": False, "error": "الطلب تم التعامل معه مسبقاً."}
        uid = int(req["user_id"])
        conn.execute(
            "INSERT INTO subscription_logs (user_id, action, plan, duration_days, request_id, detail, created_at) "
            "VALUES (?, 'rejected', ?, 0, ?, ?, ?)",
            (uid, str(req["plan"] or "pro"), rid, clean_reason, now_iso),
        )
        conn.commit()
        invalidate_user_plan_cache(uid)

    if notify_user:
        suffix = f" السبب: {clean_reason}" if clean_reason else ""
        notify_user_subscription_event(
            uid,
            title="تم رفض طلب الترقية",
            body=f"تعذر تأكيد إيصال التحويل رقم #{rid}.{suffix} يمكنك إعادة رفع إيصال واضح أو التواصل مع الدعم.",
            telegram_text=f"تعذر تأكيد طلب الترقية رقم #{rid}.{suffix} يمكنك إعادة رفع إيصال واضح من الإعدادات.",
            dedup_key=f"sub_rejected:{rid}",
        )
    return {"ok": True, "request_id": rid, "user_id": uid, "status": "rejected"}


def grant_pro_manual(
    user_id: int, duration_days: int = 30, *, actor_id: int = 0, notify_user: bool = True, db_path: Path | str | None = None
) -> dict[str, Any]:
    with _open_db(db_path) as conn:
        sub = _upsert_pro_subscription(
            conn, int(user_id), plan="pro", duration_days=duration_days,
            source="owner_grant", action="owner_grant", detail=f"by={actor_id}",
        )
    if notify_user:
        exp_date = (sub["expires_at"] or "")[:10]
        notify_user_subscription_event(
            int(user_id),
            title="تم تفعيل باقة Pro لحسابك",
            body=f"تم تفعيل باقة Pro لمدة {duration_days} يوماً (حتى {exp_date}).",
            telegram_text=f"تم تفعيل باقة A3MELY Pro لحسابك لمدة {duration_days} يوماً (حتى {exp_date}).",
            dedup_key=f"owner_grant:{user_id}:{exp_date}",
        )
    return sub


def revoke_pro_manual(user_id: int, *, actor_id: int = 0, db_path: Path | str | None = None) -> dict[str, Any]:
    uid = int(user_id)
    now_iso = _to_iso(_utcnow())
    with _open_db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO billing_subscriptions (user_id, plan, status, started_at, expires_at, source, updated_at)
            VALUES (?, 'free', 'revoked', ?, ?, 'owner_revoke', ?)
            ON CONFLICT(user_id) DO UPDATE SET
                plan = 'free', status = 'revoked', expires_at = EXCLUDED.expires_at,
                source = 'owner_revoke', updated_at = EXCLUDED.updated_at
            """,
            (uid, now_iso, now_iso, now_iso),
        )
        conn.execute(
            "INSERT INTO subscription_logs (user_id, action, plan, duration_days, detail, created_at) "
            "VALUES (?, 'revoked', 'free', 0, ?, ?)",
            (uid, f"by={actor_id}", now_iso),
        )
        conn.commit()
    invalidate_user_plan_cache(uid)
    return {"user_id": uid, "plan": "free", "status": "revoked"}


def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    secret = os.getenv("BILLING_WEBHOOK_SECRET", "").strip()
    if not secret or not signature_header:
        return False
    sig = signature_header.strip()
    if sig.startswith("sha256="):
        sig = sig[7:]
    expected = hmac.new(secret.encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def activate_subscription_from_webhook(
    user_id: int,
    plan: str,
    duration_days: int,
    provider: str,
    external_ref: str,
    *,
    notify_user: bool = True,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    uid = int(user_id)
    clean_plan = (plan or "pro").strip().lower()
    clean_provider = (provider or "webhook").strip().lower()[:32]
    clean_ref = (external_ref or "").strip()[:120]
    detail_key = f"{clean_provider}:{clean_ref}" if clean_ref else clean_provider

    with _open_db(db_path) as conn:
        if clean_ref:
            dup = conn.execute(
                "SELECT id FROM subscription_logs WHERE action = 'webhook_activated' AND detail = ? LIMIT 1",
                (detail_key,),
            ).fetchone()
            if dup:
                return {"ok": True, "duplicate": True, "subscription": get_user_subscription(uid, db_path=db_path)}

        sub = _upsert_pro_subscription(
            conn, uid, plan=clean_plan, duration_days=max(1, int(duration_days or 30)),
            source=f"webhook:{clean_provider}", action="webhook_activated", detail=detail_key,
        )
    if notify_user:
        exp_date = (sub["expires_at"] or "")[:10]
        notify_user_subscription_event(
            uid,
            title="تم تفعيل اشتراك Pro تلقائياً",
            body=f"تم تأكيد الدفع عبر {clean_provider} وتفعيل باقة Pro حتى {exp_date}.",
            telegram_text=f"تم تأكيد الدفع عبر {clean_provider} وتفعيل باقة A3MELY Pro حتى {exp_date}.",
            dedup_key=f"webhook:{detail_key}",
        )
    return {"ok": True, "duplicate": False, "subscription": sub}
