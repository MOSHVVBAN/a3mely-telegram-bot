import re
from android_bridge import get_paired_device, send_command_to_phone
from db import record_local_brain_hit

_APP_ALIASES: dict[str, str] = {
    "يوتيوب": "com.google.android.youtube",
    "youtube": "com.google.android.youtube",
    "واتساب": "com.whatsapp",
    "واتس": "com.whatsapp",
    "whatsapp": "com.whatsapp",
    "فيسبوك": "com.facebook.katana",
    "انستجرام": "com.instagram.android",
    "انستا": "com.instagram.android",
    "تيك توك": "com.zhiliaoapp.musically",
    "سبوتيفاي": "com.spotify.music",
    "خرائط": "com.google.android.apps.maps",
    "مابس": "com.google.android.apps.maps",
    "كاميرا": "ST_CAMERA",
    "الكاميرا": "ST_CAMERA",
    "الاعدادات": "ST_SETTINGS",
    "الضبط": "ST_SETTINGS",
    "جيميل": "com.google.android.gm",
    "كروم": "com.android.chrome",
}


async def try_local_android_command(user_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    """Zero-API ($0) local parser for common Android hardware & app commands."""
    # 1. Flashlight ON / OFF
    if norm in ("افتح الكشاف", "شغل الكشاف", "نور الكشاف", "افتح الفلاش", "شغل الفلاش", "flashlight on", "torch on"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": True})
        return f"🔦 {msg}"

    if norm in ("اطفي الكشاف", "اقفل الكشاف", "طفي الكشاف", "اقفل الفلاش", "اطفي الفلاش", "flashlight off", "torch off"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": False})
        return f"🌑 {msg}"

    # 2. Sound / Ringer Mode
    if norm in ("اعمل الموبايل صامت", "خلي الموبايل صامت", "موبايل صامت", "اقفل صوت الموبايل", "mute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "silent"})
        return f"🔇 {msg}"

    if norm in ("اعمل الموبايل هزاز", "خلي الموبايل هزاز", "وضع الاهتزاز", "vibrate mode"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "vibrate"})
        return f"📳 {msg}"

    if norm in ("علي صوت الموبايل", "افتح صوت الموبايل", "خلي الموبايل عام", "صوت عالي", "unmute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "normal", "max_volume": True})
        return f"🔊 {msg}"

    # 3. Find My Phone (Siren)
    if norm in ("موبايلي فين", "رن علي موبايلي", "دور علي موبايلي", "الاقي موبايلي ازاي", "find my phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "find_phone", {})
        return f"🚨 {msg}"

    # 4. Battery & Device Status
    if norm in ("بطاريه موبايلي كام", "شحن الموبايل كام", "البطاريه كام", "حاله الموبايل", "حاله موبايلي", "phone battery"):
        await record_local_brain_hit(today_str)
        ok, msg = await send_command_to_phone(user_id, "status", {})
        if ok:
            return f"🔋 {msg}"
        dev = await get_paired_device(user_id)
        if dev and dev["battery_pct"] >= 0:
            return f"📱 آخر قراءة لبطارية ({dev['device_name']}): {dev['battery_pct']}%"
        return msg

    # 5. Open installed apps directly on phone ("افتح يوتيوب على الموبايل" / "افتح الكاميرا")
    m_open = re.match(r"^(?:افتح|شغل)\s+(.+?)(?:\s+علي الموبايل|\s+في الموبايل)?$", norm)
    if m_open:
        app_key = m_open.group(1).strip()
        if app_key in _APP_ALIASES:
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_phone(
                user_id, "open_app", {"package": _APP_ALIASES[app_key], "label": app_key}
            )
            return f"📱 {msg}"

    # 6. Speak out loud on phone speaker ("خلي الموبايل يقول كذا")
    m_tts = re.match(r"^خلي الموبايل يقول\s+(.+)$", norm)
    if m_tts:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "tts", {"text": m_tts.group(1).strip()})
        return f"🗣️ {msg}"

    # 7. Dial phone number on device ("اتصل ب 010...")
    m_dial = re.match(r"^(?:اتصل ب|رن علي رقم)\s*(\+?\d{7,15})$", norm)
    if m_dial:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "dial", {"phone": m_dial.group(1)})
        return f"📞 {msg}"

    return None


def build_android_agent_tools(user_id: int, _mark) -> list:
    """Gemini tools to control the user's paired Android smartphone for complex requests."""

    async def set_phone_native_alarm(hour: int, minute: int = 0, label: str = "منبه A3MELY") -> str:
        """Set a REAL native system Clock alarm directly on the user's Android phone (0-23h, 0-59m)."""
        _mark("set_phone_native_alarm")
        _, msg = await send_command_to_phone(
            user_id, "set_alarm", {"hour": hour, "minute": minute, "message": label}
        )
        return msg

    async def set_phone_native_timer(seconds: int, label: str = "مؤقت A3MELY") -> str:
        """Start a native countdown timer on the user's Android Clock app."""
        _mark("set_phone_native_timer")
        _, msg = await send_command_to_phone(
            user_id, "set_timer", {"seconds": max(5, seconds), "message": label}
        )
        return msg

    async def control_phone_hardware(
        action: str, value: str = ""
    ) -> str:
        """Control Android phone hardware/settings.
        `action` can be: 'flashlight_on', 'flashlight_off', 'ringer_silent', 'ringer_vibrate',
        'ringer_loud', 'find_phone', 'status', or 'tts' (put spoken phrase in `value`)."""
        _mark("control_phone_hardware")
        mapping = {
            "flashlight_on": ("flashlight", {"on": True}),
            "flashlight_off": ("flashlight", {"on": False}),
            "ringer_silent": ("ringer", {"mode": "silent"}),
            "ringer_vibrate": ("ringer", {"mode": "vibrate"}),
            "ringer_loud": ("ringer", {"mode": "normal", "max_volume": True}),
            "find_phone": ("find_phone", {}),
            "status": ("status", {}),
            "tts": ("tts", {"text": value}),
        }
        if action not in mapping:
            return "Unsupported hardware action."
        act, params = mapping[action]
        _, msg = await send_command_to_phone(user_id, act, params)
        return msg

    async def launch_phone_app_or_action(
        intent_type: str, target: str, extra_text: str = ""
    ) -> str:
        """Open an app, YouTube search, Google Maps navigation, phone dialer, or WhatsApp message on the user's Android phone.
        `intent_type`: 'app' (target=app name or package), 'youtube' (target=search query),
        'maps' (target=destination), 'dial' (target=phone number), 'whatsapp' (target=phone number, extra_text=message),
        or 'url' (target=https URL)."""
        _mark("launch_phone_app_or_action")
        if intent_type == "app":
            pkg = _APP_ALIASES.get(target.strip().lower(), target.strip())
            _, msg = await send_command_to_phone(user_id, "open_app", {"package": pkg, "label": target})
            return msg
        _, msg = await send_command_to_phone(
            user_id, "intent_action", {"type": intent_type, "target": target, "text": extra_text}
        )
        return msg

    return [
        set_phone_native_alarm,
        set_phone_native_timer,
        control_phone_hardware,
        launch_phone_app_or_action,
    ]
