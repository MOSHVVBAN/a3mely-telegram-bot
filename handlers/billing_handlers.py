"""Telegram Billing Router: /upgrade, /grant_pro, /revoke_pro, and Owner sub_approve/sub_reject callbacks."""
from __future__ import annotations

import asyncio
import os

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from core.subscriptions import (
    approve_payment_request,
    get_billing_plans_config,
    get_user_subscription,
    grant_pro_manual,
    is_owner_user,
    reject_payment_request,
    revoke_pro_manual,
)

billing_router = Router()


@billing_router.callback_query(F.data.startswith("sub_approve:"))
async def handle_sub_approve(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else 0
    if not is_owner_user(uid):
        await callback.answer("هذا الإجراء متاح للمالك فقط.", show_alert=True)
        return
    try:
        req_id = int((callback.data or "").split(":", 1)[1].strip())
    except Exception:
        await callback.answer("رقم طلب غير صالح.", show_alert=True)
        return

    res = await asyncio.to_thread(approve_payment_request, req_id, uid)
    if not res.get("ok"):
        await callback.answer(str(res.get("error") or "تعذر التأكيد."), show_alert=True)
        return

    sub = res["subscription"]
    exp_date = str(sub.get("expires_at") or "")[:10]
    status_line = f"\n\n[تم التأكيد وتفعيل Pro حتى {exp_date} بواسطة {uid}]"
    try:
        if callback.message:
            if callback.message.caption is not None:
                await callback.message.edit_caption(caption=(callback.message.caption + status_line)[:1024], reply_markup=None)
            elif callback.message.text is not None:
                await callback.message.edit_text(text=(callback.message.text + status_line)[:4096], reply_markup=None)
    except Exception:
        pass
    await callback.answer("تم تفعيل Pro وإشعار العميل فوراً.")


@billing_router.callback_query(F.data.startswith("sub_reject:"))
async def handle_sub_reject(callback: CallbackQuery) -> None:
    uid = callback.from_user.id if callback.from_user else 0
    if not is_owner_user(uid):
        await callback.answer("هذا الإجراء متاح للمالك فقط.", show_alert=True)
        return
    try:
        req_id = int((callback.data or "").split(":", 1)[1].strip())
    except Exception:
        await callback.answer("رقم طلب غير صالح.", show_alert=True)
        return

    res = await asyncio.to_thread(reject_payment_request, req_id, uid)
    if not res.get("ok"):
        await callback.answer(str(res.get("error") or "تعذر الرفض."), show_alert=True)
        return

    status_line = f"\n\n[تم رفض الطلب #{req_id} بواسطة {uid}]"
    try:
        if callback.message:
            if callback.message.caption is not None:
                await callback.message.edit_caption(caption=(callback.message.caption + status_line)[:1024], reply_markup=None)
            elif callback.message.text is not None:
                await callback.message.edit_text(text=(callback.message.text + status_line)[:4096], reply_markup=None)
    except Exception:
        pass
    await callback.answer("تم رفض الطلب وإشعار العميل.")


@billing_router.message(Command("upgrade"))
async def cmd_upgrade(message: Message) -> None:
    uid = message.from_user.id if message.from_user else 0
    sub = await asyncio.to_thread(get_user_subscription, uid)
    cfg = get_billing_plans_config()
    web_url = os.getenv("WEB_APP_URL", "https://a3mely-ai.vercel.app/").strip()

    plan_label = "Pro" if sub.get("plan") == "pro" else "Free"
    exp_line = f"\nتاريخ الانتهاء: {str(sub['expires_at'])[:10]}" if sub.get("expires_at") else ""
    instapay = cfg["instapay_handle"] or "غير محدد حالياً"
    vfcash = cfg["vodafone_cash_number"] or "غير محدد حالياً"
    price = int(cfg["pro_price_egp"]) if float(cfg["pro_price_egp"]).is_integer() else cfg["pro_price_egp"]

    text = (
        f"باقتك الحالية: {plan_label}{exp_line}\n\n"
        f"باقة A3MELY Pro ({price} جنيه / 30 يوم):\n"
        f"- رصيد استخدام أكبر {cfg['multiplier']}x كل 5 ساعات وأسبوعياً\n"
        f"- أولوية للمهام الطويلة والتحكم التلقائي\n\n"
        f"بيانات التحويل:\n"
        f"- InstaPay: {instapay}\n"
        f"- Vodafone Cash: {vfcash}\n\n"
        f"لرفع صورة الإيصال والتفعيل الفوري افتح الإعدادات في التطبيق:\n{web_url}"
    )
    await message.answer(text)


@billing_router.message(Command("grant_pro"))
async def cmd_grant_pro(message: Message) -> None:
    actor = message.from_user.id if message.from_user else 0
    if not is_owner_user(actor):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("الاستخدام: /grant_pro <uid> [days]")
        return
    target_uid = int(parts[1])
    days = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 30
    sub = await asyncio.to_thread(grant_pro_manual, target_uid, days, actor_id=actor)
    exp_date = str(sub.get("expires_at") or "")[:10]
    await message.answer(f"تم تفعيل Pro للمستخدم {target_uid} لمدة {days} يوم (حتى {exp_date}).")


@billing_router.message(Command("revoke_pro"))
async def cmd_revoke_pro(message: Message) -> None:
    actor = message.from_user.id if message.from_user else 0
    if not is_owner_user(actor):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("الاستخدام: /revoke_pro <uid>")
        return
    target_uid = int(parts[1])
    await asyncio.to_thread(revoke_pro_manual, target_uid, actor_id=actor)
    await message.answer(f"تم إرجاع المستخدم {target_uid} إلى باقة Free.")
