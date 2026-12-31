"""Android-aware & cross-device fallback helpers for A3MELY Normal Voice Call.

Keeps `voice_call_executors.py` and `voice_call_ws.py` compact (<500 lines) while
providing <20ms local Android execution, Accessibility UI control, and graceful
Firebase relay fallback when an older Desktop client rejects a local action.
"""
from __future__ import annotations

import json
import re
from typing import Any

_MOBILE_TIMEOUT_SEC = 18.0
_BLOCKED_URI_SCHEMES = ("file:", "content:", "javascript:", "data:")


async def exec_open_uri(
    user_id: int,
    args: dict[str, Any],
    *,
    is_desktop: bool = False,
    is_android: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """Universal Deep Link / Android Intent launcher (`open_uri(uri, package?)`)."""
    uri = str(args.get("uri") or args.get("url") or "").strip()
    pkg = str(args.get("package") or "").strip()
    target = str(args.get("target") or "auto").strip().lower()
    if not uri or ":" not in uri or uri.lower().startswith(_BLOCKED_URI_SCHEMES):
        return None, "رابط أو URI غير صالح."
    lbl = uri.split(":", 1)[0].upper() + " — " + uri.split("?", 1)[0][-28:]
    if is_android and target in ("auto", "phone"):
        return local_android_event("open_uri", {"uri": uri, "package": pkg}, lbl), f"تم فتح {uri[:60]} على الموبايل."
    if target == "phone" or (not is_desktop and not uri.lower().startswith(("http://", "https://"))):
        from phone.android_bridge import send_command_to_phone
        ok, msg = await send_command_to_phone(user_id, "open_uri", {"uri": uri, "package": pkg}, timeout_sec=12.0)
        return ({"type": "call_action", "action": "badge", "label": lbl} if ok else None), (msg or f"تم فتح {uri[:60]} على الموبايل.")
    if is_desktop and target in ("auto", "pc"):
        return {"type": "call_action", "action": "pc_local_exec", "pc_action": "web_open", "params": {"url": uri}, "label": lbl}, f"تم فتح {uri[:60]} على الكمبيوتر."
    return {"type": "call_action", "action": "open_url", "url": uri, "label": lbl}, f"تم فتح {uri[:60]}."


def filter_voice_call_declarations(
    decls: list[dict[str, Any]],
    *,
    is_android: bool = False,
    is_desktop: bool = False,
    pc_available: bool = True,
    phone_available: bool = True,
) -> list[dict[str, Any]]:
    """Trim & annotate tool schemas for Device-First routing + faster Gemini Live latency."""
    out: list[dict[str, Any]] = []
    for d in decls:
        name = str(d.get("name") or "")
        if is_android:
            if name in ("open_file_or_project", "see_screen"):
                continue
            if name == "computer_action":
                if not pc_available:
                    continue
                d = {**d, "description": "ONLY use when the user EXPLICITLY says PC/Laptop/Windows (اللاب/الكمبيوتر). NEVER use for phone/Android commands. " + str(d.get("description") or "")}
        elif is_desktop:
            if name == "phone_screen_action":
                if not phone_available:
                    continue
                d = {**d, "description": "ONLY use when the user EXPLICITLY says Phone/Mobile (الموبايل/التليفون). " + str(d.get("description") or "")}
        out.append(d)
    return out


def local_android_event(android_action: str, params: dict[str, Any], label: str) -> dict[str, Any]:
    """Dispatch a <20ms local Android action through window.A3melyAndroid."""
    return {
        "type": "call_action",
        "action": "android_local_exec",
        "android_action": android_action,
        "params": params,
        "label": label,
    }


async def exec_phone_media_brightness_stats(
    user_id: int,
    android_action: str,
    params: dict[str, Any],
    label: str,
    *,
    is_android: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """Execute media_control, brightness_control, or device_stats on Android."""
    if is_android:
        return local_android_event(android_action, params, label), f"تم تنفيذ {label} على الموبايل."
    from phone.android_bridge import send_command_to_phone

    ok, msg = await send_command_to_phone(user_id, android_action, params, timeout_sec=_MOBILE_TIMEOUT_SEC)
    return ({"type": "call_action", "action": "badge", "label": f"{label} (الموبايل)"} if ok else None), (
        msg or f"تم تنفيذ {label} على الموبايل."
    )


async def exec_phone_screen_action(
    user_id: int,
    args: dict[str, Any],
    *,
    is_android: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """Read visible UI elements or run Accessibility UI steps inside ANY Android app.

    Always dispatches via `BridgeService` (Foreground Service) rather than WebView JS
    because opening another app backgrounds the WebView and pauses its JS runtime.
    """
    act = str(args.get("action") or "read").strip().lower()
    if act == "run_task":
        from core.autonomous_device_executor import run_autonomous_mobile_task

        goal = str(args.get("goal") or "").strip()
        app_name = str(args.get("app_name") or "").strip()
        ok, msg = await run_autonomous_mobile_task(user_id, goal, app_name=app_name)
        lbl = f"تنفيذ: {goal[:28]}" if goal else "تنفيذ على الموبايل"
        return ({"type": "call_action", "action": "badge", "label": lbl} if ok else None), msg

    if act == "unlock":
        pin = str(args.get("pin") or args.get("password") or "").strip()
        if is_android:
            return local_android_event("unlock_phone", {"pin": pin}, "فتح قفل الموبايل"), "تم إرسال أمر فتح قفل الموبايل."
        from phone.android_bridge import send_command_to_phone
        ok, msg = await send_command_to_phone(user_id, "unlock_phone", {"pin": pin}, timeout_sec=16.0)
        return ({"type": "call_action", "action": "badge", "label": "فتح قفل الموبايل"} if ok else None), msg

    if act == "read":
        if is_android:
            return local_android_event("screen_read", {}, "قراءة شاشة الموبايل"), "تم قراءة شاشة الموبايل."
        from phone.android_bridge import send_command_to_phone
        ok, msg = await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=_MOBILE_TIMEOUT_SEC)
        return ({"type": "call_action", "action": "badge", "label": "قراءة شاشة الموبايل"} if ok else None), msg

    raw_steps = str(args.get("steps_json") or "").strip()
    try:
        parsed = json.loads(raw_steps or "[]")
        if not isinstance(parsed, list) or not parsed:
            return None, "حدد خطوة واحدة على الأقل (click/type/scroll_down/enter/back/home) للتنفيذ على شاشة الموبايل."
        safe_steps = json.dumps(parsed[:15], ensure_ascii=False)
    except Exception:
        return None, "صيغة خطوات التحكم في شاشة الموبايل غير صالحة."

    if is_android:
        return local_android_event("screen_automate", {"steps_json": safe_steps}, "تنفيذ على شاشة الموبايل"), "تم تنفيذ الخطوات على شاشة الموبايل."
    from phone.android_bridge import send_command_to_phone
    ok, msg = await send_command_to_phone(
        user_id, "screen_automate", {"steps_json": safe_steps}, timeout_sec=24.0
    )
    return ({"type": "call_action", "action": "badge", "label": "تنفيذ على شاشة الموبايل"} if ok else None), msg


async def fallback_local_pc_to_relay(
    user_id: int,
    pc_act: str,
    params: dict[str, Any],
    loc_ok: bool,
    loc_msg: str,
) -> tuple[bool, str]:
    """If an older Desktop client rejects a local action (`Action not allowed`), try encrypted Firebase relay."""
    if loc_ok or "action not allowed" not in (loc_msg or "").lower():
        return loc_ok, loc_msg
    try:
        from pc.pc_bridge import send_command_to_pc

        ok, msg, _ = await send_command_to_pc(user_id, pc_act, params, timeout_sec=16.0)
        return ok, msg
    except Exception:
        return loc_ok, loc_msg
