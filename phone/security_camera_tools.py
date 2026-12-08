"""Zero-API NLU & Gemini tools for Remote Camera Snap (`take_photo`) and Anti-Theft Security Mode."""
from phone.android_bridge import send_command_to_phone
from core.db import record_local_brain_hit


async def try_local_security_camera_command(
    user_id: int, norm: str, today_str: str
) -> str | None:
    """Handle remote selfie/camera capture and anti-theft security mode locally."""
    front_triggers = (
        "صور بالكاميرا الاماميه",
        "صور سيلفي",
        "سيلفي من الموبايل",
        "التقط سيلفي",
        "التقط صوره اماميه",
        "صورني من الموبايل",
        "take front photo",
        "security snap",
    )
    if norm in front_triggers or ("صور" in norm and "اماميه" in norm):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "take_photo", {"camera": "front"}, timeout_sec=22.0)
        return f"📸 {msg}"

    back_triggers = (
        "صور بالكاميرا الخلفيه",
        "صور من الموبايل",
        "التقط صوره من الموبايل",
        "التقط صوره خلفيه",
        "take back photo",
        "take photo",
    )
    if norm in back_triggers or ("صور" in norm and "خلفيه" in norm):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "take_photo", {"camera": "back"}, timeout_sec=22.0)
        return f"📸 {msg}"

    arm_triggers = (
        "فعل وضع الامان",
        "شغل وضع الامان",
        "وضع الامان",
        "فعل وضع السرقه",
        "شغل وضع السرقه",
        "وضع السرقه",
        "مين مسك موبايلي",
        "فعل حمايه الموبايل",
        "anti theft on",
    )
    if norm in arm_triggers:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "anti_theft", {"enable": True})
        return f"🛡️ {msg}"

    disarm_triggers = (
        "اقفل وضع الامان",
        "وقف وضع الامان",
        "الغي وضع الامان",
        "اقفل وضع السرقه",
        "وقف وضع السرقه",
        "الغي وضع السرقه",
        "اقفل حمايه الموبايل",
        "anti theft off",
    )
    if norm in disarm_triggers:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "anti_theft", {"enable": False})
        return f"🔓 {msg}"

    if norm in ("رن علي موبايلي رنه سريعه", "رنه تنبيه علي الموبايل", "رنه مهمه"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "urgent_ring", {"label": "تنبيه مهم", "seconds": 10})
        return f"🔔 {msg}"

    return None


def build_security_camera_agent_tools(user_id: int, _mark) -> list:
    async def take_remote_phone_photo(camera: str = "front") -> str:
        """Capture a photo remotely from the user's paired Android phone and send it directly to Telegram.
        `camera`: 'front' (selfie/security snap) or 'back'."""
        _mark("take_remote_phone_photo")
        cam = "back" if camera.strip().lower() == "back" else "front"
        _, msg = await send_command_to_phone(user_id, "take_photo", {"camera": cam}, timeout_sec=22.0)
        return msg

    async def toggle_anti_theft_security(enable: bool) -> str:
        """Arm or disarm Anti-Theft / 'Who Touched My Phone?' security mode on the paired Android phone.
        When armed, strong motion or failed screen unlock sends an immediate Telegram alert with GPS location."""
        _mark("toggle_anti_theft_security")
        _, msg = await send_command_to_phone(user_id, "anti_theft", {"enable": enable})
        return msg

    return [take_remote_phone_photo, toggle_anti_theft_security]
