"""Interactive Human-in-the-Loop (HITL) CAPTCHA & Security Handoff Coordinator.

When a website genuinely presents a CAPTCHA / Cloudflare challenge:
1. Pause automation cleanly and hand off to the user's own Phone (`WebPortalActivity` in `hitl` mode)
   or Windows PC (`BrowserProfile` persistent window) with any form fields pre-filled!
2. Send a concise Arabic Telegram prompt with a 1-tap `✅ خلّصت التحقق — كمّل دلوقتي` button.
3. The instant the user passes the challenge (detected automatically by Android/PC OR via the Telegram button),
   cookies persist on their device and the bot automatically resumes the paused read/submit step!
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Any
from urllib.parse import urlparse

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

_HITL_TTL_SEC = 600.0  # 10 minutes
# task_id -> task dict
_PENDING_HITL_TASKS: dict[str, dict[str, Any]] = {}


def _prune_expired_tasks() -> None:
    now = time.monotonic()
    for tid in [k for k, v in _PENDING_HITL_TASKS.items() if now > float(v.get("expires_at") or 0)]:
        _PENDING_HITL_TASKS.pop(tid, None)


def register_hitl_task(
    user_id: int,
    chat_id: int,
    url: str,
    *,
    action_kind: str = "read",
    fields_json: str = "",
    click_text: str = "",
    device: str = "auto",
    find_text: str = "",
) -> str:
    """Create a short-lived pending HITL task and return its `task_id`."""
    _prune_expired_tasks()
    tid = f"h_{secrets.token_hex(5)}"
    _PENDING_HITL_TASKS[tid] = {
        "task_id": tid,
        "user_id": int(user_id),
        "chat_id": int(chat_id or user_id),
        "url": url.strip(),
        "action_kind": (action_kind or "read").strip().lower(),
        "fields_json": fields_json or "",
        "click_text": click_text or "",
        "device": device,
        "find_text": find_text or "",
        "created_at": time.monotonic(),
        "expires_at": time.monotonic() + _HITL_TTL_SEC,
    }
    return tid


def get_hitl_task(task_id: str, user_id: int | None = None) -> dict[str, Any] | None:
    _prune_expired_tasks()
    t = _PENDING_HITL_TASKS.get((task_id or "").strip())
    if not t:
        return None
    if user_id is not None and int(t["user_id"]) != int(user_id):
        return None
    return t


def find_latest_hitl_task_for_user(user_id: int, url_hint: str = "") -> dict[str, Any] | None:
    _prune_expired_tasks()
    uid = int(user_id)
    host_hint = (urlparse(url_hint).hostname or "").lower().removeprefix("www.") if url_hint else ""
    matches = [t for t in _PENDING_HITL_TASKS.values() if int(t["user_id"]) == uid]
    if not matches:
        return None
    if host_hint:
        host_matches = [
            t for t in matches if (urlparse(t["url"]).hostname or "").lower().removeprefix("www.") == host_hint
        ]
        if host_matches:
            matches = host_matches
    return max(matches, key=lambda x: float(x.get("created_at") or 0))


async def trigger_human_handoff(
    bot,
    user_id: int,
    chat_id: int,
    url: str,
    *,
    action_kind: str = "read",
    fields_json: str = "",
    click_text: str = "",
    find_text: str = "",
    preferred_device: str = "auto",
    already_opened_on_pc: bool = False,
) -> str:
    """Open the challenged page directly on the user's PC (real browser) or Phone (`WebPortalActivity`)
    for 2-second human verification, then queue automatic resume once verification finishes."""
    from core.web_hygiene import mark_domain_challenge_cooldown
    from pc.device_orchestrator import choose_best_device

    mark_domain_challenge_cooldown(url, cooldown_sec=600.0)
    # Prefer PC's real desktop browser for interactive verification unless form autofill requires Android WebView
    # or the user explicitly asked for Phone.
    task_hint = "web_read" if (fields_json or preferred_device == "phone") else "web_open"
    dec = await choose_best_device(user_id, task_hint, preferred=preferred_device, hint=url)
    chosen = dec.get("chosen", "none")

    host = (urlparse(url).hostname or url[:40]).removeprefix("www.")
    tid = register_hitl_task(
        user_id,
        chat_id,
        url,
        action_kind=action_kind,
        fields_json=fields_json,
        click_text=click_text,
        device=chosen,
        find_text=find_text,
    )

    if already_opened_on_pc or chosen == "pc":
        dispatch_order = ("pc", "phone")
    elif chosen == "phone":
        dispatch_order = ("phone", "pc")
    else:
        dispatch_order = ("pc", "phone") if dec.get("pc_online") else ("phone", "pc")

    dispatched_device = ""
    for dev_try in dispatch_order:
        if dispatched_device:
            break
        if dev_try == "phone" and (dec.get("phone_online") or chosen == "phone"):
            try:
                from phone.android_bridge import send_command_to_phone

                ok_ph, _ = await send_command_to_phone(
                    user_id,
                    "web_hitl_handoff",
                    {
                        "url": url,
                        "fields_json": fields_json,
                        "click_text": click_text,
                        "task_id": tid,
                    },
                    timeout_sec=14.0,
                )
                if ok_ph:
                    dispatched_device = "phone"
            except Exception:
                pass
        elif dev_try == "pc" and (dec.get("pc_online") or already_opened_on_pc or chosen == "pc"):
            try:
                from pc.pc_bridge import send_command_to_pc

                ok_pc, _, _ = await send_command_to_pc(
                    user_id,
                    "web_hitl_handoff",
                    {
                        "url": url,
                        "task_id": tid,
                        "reason": f"التحقق السريع على {host}",
                        "already_open": bool(already_opened_on_pc),
                    },
                    timeout_sec=14.0,
                )
                if ok_pc:
                    dispatched_device = "pc"
            except Exception:
                pass

    if dispatched_device:
        _PENDING_HITL_TASKS[tid]["device"] = dispatched_device
        dev_ar = "موبايلك 📱" if dispatched_device == "phone" else "كمبيوترك 💻"
        extra_fill = " (والبيانات متعبية جاهزة!)" if (fields_json and dispatched_device == "phone") else ""
        verb = "الصفحة مفتوحة قدامك بالفعل على" if (already_opened_on_pc and dispatched_device == "pc") else "فتحتلك الصفحة جاهزة على"
        msg_txt = (
            f"🛡️ موقع <b>{host}</b> طلب تحقق أمني سريع (CAPTCHA).\n"
            f"{verb} {dev_ar}{extra_fill} — عدّي التحقق في ثانيتين، "
            "وأول ما تخلص اضغط الزر تحت (أو على الشاشة) وهكمل تلقائياً 👇"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ خلّصت التحقق — كمّل دلوقتي", callback_data=f"hitl_done:{tid}")]
            ]
        )
        if bot is not None and chat_id:
            try:
                await bot.send_message(chat_id=chat_id, text=msg_txt, parse_mode="HTML", reply_markup=kb)
            except Exception:
                await bot.send_message(chat_id=chat_id, text=msg_txt.replace("<b>", "").replace("</b>", ""), reply_markup=kb)
        return (
            f"HITL_HANDOFF_OPENED ({dispatched_device}): فتحت صفحة التحقق على {dev_ar} للمستخدم "
            "وأرسلت له زر المتابعة التلقائية في الشات. أخبره بجملة واحدة قصيرة أن يعدّي التحقق على الشاشة "
            "ويضغط الزر وسأكمّل تلقائياً — ممنوع تماماً تقول له 'الحماية بتقفل الفتح التلقائي' أو 'افتحه بنفسك'!"
        )

    return (
        f"LOGIN_BLOCKED_CAPTCHA: موقع {host} عرض تحققاً أمنياً (CAPTCHA) ولا يوجد موبايل أو كمبيوتر متصل حالياً "
        "لفتحه أمامك بضغطة واحدة. اربط اللاب (/pc) أو الموبايل (/phone) ليتم التسليم الفوري تلقائياً."
    )


async def complete_hitl_task(
    bot,
    user_id: int,
    task_id: str = "",
    *,
    resumed_url: str = "",
    extracted_text: str = "",
    source_device: str = "",
) -> str:
    """Resume a paused HITL task automatically after the user clears the CAPTCHA on Phone or PC."""
    task = get_hitl_task(task_id, user_id=user_id) if task_id else find_latest_hitl_task_for_user(user_id, resumed_url)
    if not task:
        return "ℹ️ مفيش جلسة تحقق معلّقة حالياً — قولي محتاج أعملك إيه دلوقتي!"

    _PENDING_HITL_TASKS.pop(task["task_id"], None)
    chat_id = int(task["chat_id"])
    target_url = (resumed_url or task["url"]).strip()
    kind = task["action_kind"]
    dev = source_device or task.get("device") or "phone"

    result_text = (extracted_text or "").strip()
    try:
        if kind == "edit" and task.get("fields_json"):
            from core.action_confirm import execute_action_directly

            _, result_text = await execute_action_directly(
                user_id,
                "web_interact",
                {
                    "url": target_url,
                    "fields_json": task["fields_json"],
                    "click_text": task.get("click_text") or "",
                },
            )
        elif not result_text:
            if dev == "phone":
                from phone.android_bridge import send_command_to_phone

                ok_ph, ph_msg = await send_command_to_phone(user_id, "web_read", {"url": target_url}, timeout_sec=22.0)
                result_text = ph_msg if ok_ph else ""
            else:
                from pc.pc_web_auth_helper import handle_auth_wall_read

                result_text = await handle_auth_wall_read(
                    bot,
                    user_id,
                    chat_id,
                    target_url,
                    pc_online=True,
                    find_text=task.get("find_text") or "",
                    render_wait_sec=0.8,
                    reopen_tab=False,
                )
    except Exception as exc:
        logging.debug("HITL resume error: %s", exc)
        result_text = f"⚠️ تم حفظ الجلسة لكن تعذر إكمال الخطوة تلقائياً: {exc}"

    if result_text:
        try:
            from core.web_session_memory import record_browsed_output

            record_browsed_output(user_id, target_url, result_text)
        except Exception:
            pass

    final_msg = (
        f"✅ تم اجتياز التحقق بنجاح وحفظ الجلسة واستكمال خطوتك تلقائياً!\n\n{result_text[:3200]}"
        if result_text
        else "✅ تم اجتياز التحقق وحفظ الجلسة بنجاح — قولي لو عايزني أعمل خطوة تانية دلوقتي 🚀"
    )
    if bot is not None and chat_id:
        try:
            await bot.send_message(chat_id=chat_id, text=final_msg[:3900], disable_web_page_preview=True)
        except Exception:
            pass
    return final_msg
