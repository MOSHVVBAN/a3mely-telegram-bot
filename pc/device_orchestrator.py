"""Smart Cross-Device Orchestrator: picks the best available device (Windows PC, Android Phone, or BOTH)."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from pc.pc_bridge import get_paired_pc
from phone.android_bridge import get_paired_device

_AVAIL_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
_AVAIL_CACHE_TTL = 15.0


def invalidate_devices_cache(user_id: int) -> None:
    _AVAIL_CACHE.pop(int(user_id), None)

_PC_PREFERRED_APPS = (
    "vs code", "vscode", "visual studio", "pycharm", "intellij", "android studio",
    "photoshop", "premiere", "illustrator", "after effects", "blender", "figma",
    "excel", "word", "powerpoint", "steam", "epic", "obs", "postman", "docker",
    "terminal", "powershell", "cmd", "notepad", "paint", "vlc", "obsidian", "notion",
    "في اس كود", "فوتوشوب", "بريمير", "اكسيل", "اكسل", "وورد", "باوربوينت", "ستيم",
    "باي تشارم", "بوستمان", "نوتباد", "المفكرة", "الرسام", "تيرمينال",
)

_PHONE_PREFERRED_APPS = (
    "camera", "flashlight", "torch", "sms", "call", "dialer", "uber", "careem",
    "talabat", "instapay", "snapchat", "tiktok", "كاميرا", "كشاف", "فلاش", "اتصال",
    "اوبر", "كريم", "طلبات", "انستاباي", "سناب", "تيك توك",
)

_AUTH_COOKIE_SITES = (
    "mostaql.com", "khamsat.com", "fiverr.com", "upwork.com", "freelancer.com",
    "kafiil.com", "nafezly.com", "bahr.sa", "wuzzuf.net", "linkedin.com",
)


_MOBILE_MODEL_PREFIXES = (
    "samsung ", "sm-", "xiaomi", "redmi", "poco", "oppo", "realme",
    "vivo", "huawei", "honor", "pixel ", "oneplus", "infinix", "tecno", "iphone",
)


def _looks_like_mobile_name(name: str) -> bool:
    low = (name or "").strip().lower()
    return any(low.startswith(p) for p in _MOBILE_MODEL_PREFIXES)


async def get_devices_availability(user_id: int, *, force_refresh: bool = False) -> dict[str, Any]:
    """Fetch live availability of BOTH the user's paired Windows PC and paired Android phone (15s TTL cache)."""
    uid = int(user_id)
    now_m = time.monotonic()
    if not force_refresh:
        cached = _AVAIL_CACHE.get(uid)
        if cached and (now_m - cached[0]) < _AVAIL_CACHE_TTL:
            return dict(cached[1])

    async def _safe_pc() -> Any:
        try:
            return await asyncio.wait_for(get_paired_pc(uid), timeout=2.2)
        except Exception:
            return None

    async def _safe_ph() -> Any:
        try:
            return await asyncio.wait_for(get_paired_device(uid), timeout=2.2)
        except Exception:
            return None

    pc_dev, ph_dev = await asyncio.gather(_safe_pc(), _safe_ph(), return_exceptions=True)
    pc = pc_dev if isinstance(pc_dev, dict) else None
    ph = ph_dev if isinstance(ph_dev, dict) else None

    pc_tok = str(pc.get("device_token") or "") if pc else ""
    ph_tok = str(ph.get("device_token") or "") if ph else ""
    token_collision = bool(pc_tok and ph_tok and pc_tok == ph_tok)

    pc_paired = bool(not token_collision and pc and pc_tok and int(pc.get("last_seen") or 0) > 0)
    ph_paired = bool(ph and ph_tok and int(ph.get("last_seen") or 0) > 0)
    pc_online = bool(pc_paired and pc and pc.get("online"))
    ph_online = bool(ph_paired and ph and ph.get("online"))

    ph_name = str(ph.get("device_name") or "الموبايل").strip() if ph else "الموبايل"
    raw_pc_name = str(pc.get("device_name") or "الكمبيوتر").strip() if (pc and not token_collision) else "الكمبيوتر"
    if (
        (ph_name not in ("", "الموبايل", "الكمبيوتر") and raw_pc_name.lower() == ph_name.lower())
        or _looks_like_mobile_name(raw_pc_name)
    ):
        raw_pc_name = "الكمبيوتر"

    from pc.pc_bridge import LATEST_PC_AGENT_VERSION
    from phone.android_bridge import LATEST_APK_VERSION

    pc_ver = int(pc.get("agent_version") or 0) if (pc and not token_collision) else 0
    ph_ver = int(ph.get("app_version") or 0) if ph else 0
    pc_update = bool(pc_paired and pc_ver > 0 and pc_ver < LATEST_PC_AGENT_VERSION)
    ph_update = bool(ph_paired and ph_ver > 0 and ph_ver < LATEST_APK_VERSION)

    res = {
        "pc_paired": pc_paired,
        "pc_online": pc_online,
        "pc_name": raw_pc_name or "الكمبيوتر",
        "pc_version": pc_ver,
        "latest_pc_version": LATEST_PC_AGENT_VERSION,
        "pc_update_available": pc_update,
        "phone_paired": ph_paired,
        "phone_online": ph_online,
        "phone_name": ph_name or "الموبايل",
        "phone_version": ph_ver,
        "latest_phone_version": LATEST_APK_VERSION,
        "phone_update_available": ph_update,
    }
    _AVAIL_CACHE[uid] = (time.monotonic(), res)
    return dict(res)


async def choose_best_device(
    user_id: int,
    task_type: str,
    *,
    preferred: str = "auto",
    hint: str = "",
) -> dict[str, Any]:
    """Intelligently choose `'pc'`, `'phone'`, `'both'`, or `'none'` based on live availability & task fit."""
    avail = await get_devices_availability(user_id)
    pref = (preferred or "auto").strip().lower()
    task = (task_type or "general").strip().lower()
    h_low = (hint or "").strip().lower()

    pc_on = avail["pc_online"]
    ph_on = avail["phone_online"]
    pc_p = avail["pc_paired"]
    ph_p = avail["phone_paired"]

    # 1. Explicit user device preference is always respected
    if pref in ("pc", "laptop", "windows", "computer"):
        return {**avail, "chosen": "pc" if pc_p else "none", "reason": "explicit_pc"}
    if pref in ("phone", "mobile", "android"):
        return {**avail, "chosen": "phone" if ph_p else "none", "reason": "explicit_phone"}
    if pref == "both":
        if pc_p and ph_p:
            return {**avail, "chosen": "both", "reason": "explicit_both"}
        if pc_p:
            return {**avail, "chosen": "pc", "reason": "only_pc_paired"}
        if ph_p:
            return {**avail, "chosen": "phone", "reason": "only_phone_paired"}
        return {**avail, "chosen": "none", "reason": "none_paired"}

    # 2. Automatic smart selection
    if not pc_p and not ph_p:
        return {**avail, "chosen": "none", "reason": "none_paired"}

    # Single online device -> always use the live online device!
    if pc_on and not ph_on:
        return {**avail, "chosen": "pc", "reason": "pc_only_online"}
    if ph_on and not pc_on:
        return {**avail, "chosen": "phone", "reason": "phone_only_online"}

    # Both online OR both paired-offline -> pick the smartest device(s) for this specific task
    both_usable = (pc_on and ph_on) or (not pc_on and not ph_on and pc_p and ph_p)
    if both_usable:
        if task in ("study", "focus", "alarm", "timer"):
            return {**avail, "chosen": "both", "reason": f"best_both_for_{task}"}
        if task == "web_open":
            return {**avail, "chosen": "pc", "reason": "pc_bigger_screen_browser"}
        if task == "web_read":
            if any(dom in h_low for dom in _AUTH_COOKIE_SITES):
                return {**avail, "chosen": "phone", "reason": "phone_authenticated_cookies"}
            return {**avail, "chosen": "pc", "reason": "pc_fast_web_read"}
        if task == "app_launch":
            if any(k in h_low for k in _PHONE_PREFERRED_APPS):
                return {**avail, "chosen": "phone", "reason": "mobile_native_app"}
            if any(k in h_low for k in _PC_PREFERRED_APPS):
                return {**avail, "chosen": "pc", "reason": "desktop_native_app"}
            return {**avail, "chosen": "pc", "reason": "pc_active_default"}
        if task in ("media", "notes", "windows"):
            return {**avail, "chosen": "pc", "reason": f"pc_preferred_for_{task}"}
        return {**avail, "chosen": "pc", "reason": "pc_default"}

    # One paired (currently backgrounded) and the other unpaired
    if pc_p:
        return {**avail, "chosen": "pc", "reason": "only_pc_paired"}
    return {**avail, "chosen": "phone", "reason": "only_phone_paired"}
