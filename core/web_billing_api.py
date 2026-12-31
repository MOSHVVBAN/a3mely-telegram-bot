"""FastAPI Billing Router (`/api/web/billing/*`) for Plans, Receipt Uploads, and Payment Webhooks."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from core.subscriptions import (
    activate_subscription_from_webhook,
    create_payment_request,
    get_billing_plans_config,
    verify_webhook_signature,
)
from core.web_security import enforce_rate_limit, require_authenticated_user

_MAX_RECEIPT_BYTES = 8 * 1024 * 1024  # 8 MB


def build_web_billing_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/billing", tags=["web-billing"])

    @router.get("/plans")
    async def get_plans(request: Request) -> dict[str, Any]:
        cfg = get_billing_plans_config()
        return {
            "ok": True,
            "currency": cfg["currency"],
            "pro_price_egp": cfg["pro_price_egp"],
            "duration_days": cfg["duration_days"],
            "multiplier": cfg["multiplier"],
            "instapay_handle": cfg["instapay_handle"],
            "vodafone_cash_number": cfg["vodafone_cash_number"],
            "plans": cfg["plans"],
        }

    @router.post("/submit-receipt")
    async def submit_receipt(
        request: Request,
        plan: str = Form("pro"),
        method: str = Form("instapay"),
        sender_ref: str = Form(""),
        receipt: UploadFile = File(...),
    ) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        from core.web_security import client_ip
        enforce_rate_limit(
            f"billing_receipt:{auth_uid}",
            max_hits=5,
            window_sec=3600,
            ip=client_ip(request),
            endpoint="/api/web/billing/submit-receipt",
        )
        auth_name = ""
        try:
            from core.web_auth import get_account_identity
            auth_name = str(get_account_identity(auth_uid).get("user_name") or "")
        except Exception:
            auth_name = ""

        ctype = (receipt.content_type or "image/jpeg").lower()
        if not ctype.startswith("image/"):
            raise HTTPException(status_code=400, detail="يرجى رفع صورة صالحة للإيصال (PNG / JPG / WebP).")

        raw = await receipt.read()
        if not raw:
            raise HTTPException(status_code=400, detail="ملف الإيصال فارغ.")
        if len(raw) > _MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=413, detail="حجم صورة الإيصال أكبر من الحد المسموح (8MB).")

        try:
            req_obj = await asyncio.to_thread(
                create_payment_request,
                auth_uid,
                plan,
                method,
                sender_ref,
                raw,
                user_name=auth_name or "",
                filename=receipt.filename or "receipt.jpg",
                mime_type=ctype,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "ok": True,
            "request": {
                "id": req_obj["id"],
                "plan": req_obj["plan"],
                "amount": req_obj["amount"],
                "method": req_obj["method"],
                "status": req_obj["status"],
            },
            "message": "تم استلام الإيصال بنجاح! طلبك الآن قيد المراجعة وسيتم التفعيل فور التأكيد.",
        }

    @router.post("/webhook")
    async def billing_webhook(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        sig = (
            request.headers.get("x-billing-signature")
            or request.headers.get("x-signature")
            or ""
        )
        if not verify_webhook_signature(raw_body, sig):
            raise HTTPException(status_code=401, detail="Invalid billing webhook signature.")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

        uid = int(payload.get("user_id") or 0)
        if uid <= 0:
            raise HTTPException(status_code=400, detail="Missing valid user_id.")

        plan = str(payload.get("plan") or "pro")
        duration_days = int(payload.get("duration_days") or 30)
        provider = str(payload.get("provider") or "webhook")
        external_ref = str(payload.get("external_ref") or payload.get("transaction_id") or "")

        res = await asyncio.to_thread(
            activate_subscription_from_webhook,
            uid,
            plan,
            duration_days,
            provider,
            external_ref,
        )
        return res

    return router
