"""Agent tools for Android phone alarms, timers, apps, hardware controls, and sensors."""
from __future__ import annotations

import re

from phone.tools.apps_and_sites import (
    _find_saved_contact_phone,
    resolve_app_package,
    save_learned_app,
)


async def get_paired_device(user_id: int):
    import phone.android_tools as _at
    return await _at.get_paired_device(user_id)


async def send_command_to_phone(user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0):
    import phone.android_tools as _at
    return await _at.send_command_to_phone(user_id, action, params or {}, timeout_sec=timeout_sec)


def build_device_control_tools(user_id: int, _mark, bot=None, chat_id: int = 0, tz=None) -> list:
    """Gemini tools to control the user's paired Android phone AND self-learn new app mappings."""

    async def set_phone_native_alarm(
        hour: int, minute: int = 0, label: str = "منبه", daily: bool = False
    ) -> str:
        """Set a REAL native Clock alarm directly on the user's Android phone (`hour` 0-23, `minute` 0-59).
        ONLY call when the user EXPLICITLY asks for a phone alarm or wake-up ('منبه' / 'صحيني' / 'alarm' / 'wake me up').
        For general reminders ('فكرني بكرة أخلص اللي ورايا' / 'ذكرني...' / 'remind me...'), ALWAYS use `create_reminder` or `create_daily_reminder` (Telegram chat message) instead!"""
        _mark("set_phone_native_alarm")
        if bot is not None and tz is not None:
            from phone.smart_fallback import set_alarm_with_smart_fallback

            _, msg = await set_alarm_with_smart_fallback(
                bot=bot,
                user_id=user_id,
                chat_id=chat_id or user_id,
                tz=tz,
                hour=hour,
                minute=minute,
                message=label,
                daily=daily,
            )
            return msg
        _, msg = await send_command_to_phone(
            user_id, "set_alarm", {"hour": hour, "minute": minute, "message": label, "daily": daily}
        )
        return msg

    async def set_phone_native_timer(seconds: int, label: str = "مؤقت") -> str:
        """Start a native countdown timer on the user's Android Clock app."""
        _mark("set_phone_native_timer")
        _, msg = await send_command_to_phone(
            user_id, "set_timer", {"seconds": max(5, seconds), "message": label}
        )
        return msg

    async def read_phone_alarms_and_reminders(open_clock_screen: bool = False) -> str:
        """Read BOTH the user's REAL Android phone alarms (next system Clock alarm via AlarmManager.getNextAlarmClock()
        + A3MELY-registered phone alarms) AND all active Telegram chat reminders from the database!
        Set `open_clock_screen=True` only when the user explicitly asks to open the Clock alarms screen on their phone."""
        _mark("read_phone_alarms_and_reminders", open_clock_screen=open_clock_screen)
        from core.db import get_user_active_reminders

        sections: list[str] = []
        dev = await get_paired_device(user_id)
        if dev:
            ok, ph_msg = await send_command_to_phone(
                user_id, "get_alarms", {"open_ui": open_clock_screen}, timeout_sec=12.0
            )
            if ok:
                sections.append(ph_msg)
            else:
                sections.append(f"📱 تعذر قراءة منبهات الموبايل الآن ({ph_msg}).")
        else:
            sections.append("📱 لا يوجد موبايل مربوط حالياً لقراءة منبهات الساعة المحلية.")

        rems = await get_user_active_reminders(user_id)
        if rems:
            rem_lines = ["💬 تذكيرات الشات النشطة على تليجرام:"]
            for r in rems[:15]:
                when = f"يومياً {r['cron_expr']}" if r.get("cron_expr") else str(r.get("run_at") or "")[:16].replace("T", " ")
                rem_lines.append(f"• [#{r['id']}] {r['text']} — {when}")
            sections.append("\n".join(rem_lines))
        else:
            sections.append("💬 لا توجد تذكيرات شات نشطة مسجلة حالياً.")
        return "\n\n".join(sections)

    async def update_or_install_phone_app(app_name_spoken: str, android_package_id: str = "") -> str:
        """Open Google Play Store directly on the user's Android phone to the exact app/game page for updating or installing.
        Pass `android_package_id` when known (e.g. 'jp.konami.pesam' for eFootball/PES) so the local DB permanently learns it."""
        _mark("update_or_install_phone_app")
        pkg = android_package_id.strip() or (await resolve_app_package(app_name_spoken) or "")
        if android_package_id.strip():
            await save_learned_app(app_name_spoken, android_package_id.strip())
        _, msg = await send_command_to_phone(
            user_id, "play_store_open", {"package": pkg, "query": app_name_spoken}
        )
        return msg

    async def control_phone_screen_or_hardware(action: str, value: str = "") -> str:
        """Execute Android phone hardware or app-listing actions.
        `action`: 'flashlight_on', 'flashlight_off', 'ringer_silent', 'ringer_vibrate',
        'ringer_loud', 'find_phone', 'lock_phone', 'focus_lock' (value=minutes as string, e.g. '15' — keeps phone locked until timer ends!),
        'focus_unlock', 'status', 'tts' (value=spoken text), or 'list_installed_apps'."""
        _mark("control_phone_screen_or_hardware")
        if action == "focus_lock":
            mins = max(1, min(int(value) if value.strip().isdigit() else 15, 240))
            if bot is not None:
                from core.action_confirm import create_pending_confirmation

                preview = (
                    f"🔒 <b>قفل شاشة الموبايل (وضع التركيز الصارم)</b>\n"
                    f"• المدة: {mins} دقيقة (مع تحويل الصوت لصامت)\n"
                    "• تقدر تفتحه للطوارئ بـ 5 ضغطات على زر الصوت."
                )
                _, status_msg = await create_pending_confirmation(
                    bot,
                    user_id,
                    chat_id or user_id,
                    action_type="focus_lock",
                    payload={"minutes": mins},
                    preview_text=preview,
                )
                return status_msg
            _, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": mins})
            return msg
        if action == "lock_phone" and bot is not None:
            from core.action_confirm import create_pending_confirmation

            preview = "🔒 <b>قفل شاشة موبايلك فوراً</b>\nسيتم إغلاق الشاشة الآن."
            _, status_msg = await create_pending_confirmation(
                bot,
                user_id,
                chat_id or user_id,
                action_type="lock_phone",
                payload={},
                preview_text=preview,
            )
            return status_msg
        if action == "focus_unlock":
            _, msg = await send_command_to_phone(user_id, "focus_unlock", {})
            return msg
        if action == "list_installed_apps":
            _, msg = await send_command_to_phone(user_id, "list_apps", {})
            return msg

        mapping = {
            "flashlight_on": ("flashlight", {"on": True}),
            "flashlight_off": ("flashlight", {"on": False}),
            "ringer_silent": ("ringer", {"mode": "silent"}),
            "ringer_vibrate": ("ringer", {"mode": "vibrate"}),
            "ringer_loud": ("ringer", {"mode": "normal", "max_volume": True}),
            "find_phone": ("find_phone", {}),
            "lock_phone": ("lock_phone", {}),
            "status": ("status", {}),
            "tts": ("tts", {"text": value}),
        }
        if action not in mapping:
            return "Unsupported action."
        act, params = mapping[action]
        _, msg = await send_command_to_phone(user_id, act, params)
        return msg

    async def launch_phone_app_or_action(
        intent_type: str, target: str, extra_text: str = "", android_package_id: str = ""
    ) -> str:
        """Open an ALREADY-INSTALLED app, perform REAL IN-APP SEARCH across ANY major app, or launch deep actions (YouTube, Maps, Facebook, Instagram, TikTok, X, LinkedIn, Spotify, Amazon/Noon/Jumia, WhatsApp, SMS, Email, Calendar, Dialer).
        CRITICAL RULES (APPLY TO ALL APPS):
- WHENEVER the user asks to open an app AND search/play/find something inside it (e.g. 'افتح تطبيق الفيس وابحث عن احمد جمال', 'افتح تيك توك ودور على برمجة', 'افتح سبوتيفاي وشغل عمرو دياب', 'افتح امازون وابحث عن سماعات'):
          ALWAYS call `intent_type='app_search'`, `target=<app name>` (e.g. 'facebook' / 'الفيس' / 'tiktok' / 'spotify' / 'amazon'), `extra_text=<search query>` (e.g. 'احمد جمال')!
          NEVER just call `intent_type='app'` and tell the user to search manually!
- NEVER use this to open a Notes app and tell the user to paste text — use `manage_phone_notes(show_on_screen=True)` instead (it opens the user's real phone Notes app pre-filled!).
- If this tool returns `NOT_INSTALLED:`, the app is NOT on the user's phone: DO NOT auto-call `update_or_install_phone_app` / Google Play! Tell the user intelligently that the app isn't installed and ask if they want to open Google Play to download it.
- If this tool returns `FAILED:`, NEVER claim you opened the app on screen — report the exact reason honestly!
        `intent_type` options:
- `'app_search'`: in-app search (target=app name like 'facebook'/'instagram'/'tiktok'/'twitter'/'linkedin'/'spotify'/'amazon'/'noon'/'jumia'/'youtube'/'maps'/'google'/any app, extra_text=search query)
- `'app'`: open installed app home screen (target=app name, pass `android_package_id` when known)
- `'youtube'` (target=search query), `'maps'` (target=place), `'dial'` (target=phone),
- `'whatsapp'` (target=phone or empty, extra_text=pre-filled message),
- `'sms'` (target=phone, extra_text=sms body),
- `'email'` (target=email address, extra_text='subject||body' or body),
- `'calendar'` (target=event title, extra_text=event description),
- `'url'` (target=https URL)."""
        _mark("launch_phone_app_or_action")
        clean_target = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|لعبة|اسمه|اسمها|باسم)\s+", "", (target or "").strip()).strip()
        pkg = android_package_id.strip() or (await resolve_app_package(clean_target) or "")
        if intent_type == "app":
            if android_package_id.strip():
                await save_learned_app(clean_target, android_package_id.strip())
            ok, msg = await send_command_to_phone(user_id, "open_app", {"package": pkg, "label": clean_target})
            if not ok and not msg.startswith(("FAILED:", "NOT_INSTALLED:")):
                return f"FAILED: {msg}"
            return msg
        if intent_type == "app_search" and pkg == "com.whatsapp" and extra_text.strip():
            saved_ph = await _find_saved_contact_phone(user_id, extra_text.strip())
            if saved_ph:
                ok, msg = await send_command_to_phone(
                    user_id, "intent_action", {"type": "whatsapp", "target": saved_ph, "text": ""}
                )
                return msg if ok else f"FAILED: {msg}"
        ok, msg = await send_command_to_phone(
            user_id, "intent_action", {"type": intent_type, "target": clean_target, "package": pkg, "text": extra_text}
        )
        if not ok and not msg.startswith(("FAILED:", "NOT_INSTALLED:")):
            return f"FAILED: {msg}"
        return msg

    async def copy_to_phone_clipboard(text_to_copy: str) -> str:
        """ONLY call when the user EXPLICITLY asks to copy text into the phone clipboard ('انسخ' / 'copy to clipboard').
        NEVER use this as a workaround to write notes, lists, or tasks (NEVER tell the user to Paste)! Use `manage_phone_notes` instead."""
        _mark("copy_to_phone_clipboard")
        _, msg = await send_command_to_phone(user_id, "clipboard", {"text": text_to_copy})
        return msg

    async def configure_phone_shake_or_find_gps(
        feature: str, shake_mode: str = "", app_name: str = ""
    ) -> str:
        """Use advanced phone sensors:
- `feature='locate_gps'`: sends the lost phone's live GPS pin directly into Telegram chat!
- `feature='shake'`: programs what happens physically when the user double-shakes their phone!
          `shake_mode` can be 'flashlight', 'silent_toggle', 'app' (pass `app_name`), or 'off'."""
        _mark("configure_phone_shake_or_find_gps")
        if feature == "locate_gps":
            _, msg = await send_command_to_phone(user_id, "locate_phone", {})
            return msg
        pkg = (await resolve_app_package(app_name) or "") if app_name else ""
        _, msg = await send_command_to_phone(
            user_id, "shake_config", {"mode": shake_mode or "flashlight", "package": pkg, "label": app_name}
        )
        return msg

    async def toggle_smart_secretary_mode(enable: bool) -> str:
        """Enable or disable Focus/Secretary Silent Mode on the user's Android phone.
        Silences phone ringer for uninterrupted focus when enabled and restores normal ringer when disabled (does NOT read private notifications)."""
        _mark("toggle_smart_secretary_mode")
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": enable})
        return msg

    return [
        set_phone_native_alarm,
        set_phone_native_timer,
        read_phone_alarms_and_reminders,
        update_or_install_phone_app,
        control_phone_screen_or_hardware,
        launch_phone_app_or_action,
        copy_to_phone_clipboard,
        configure_phone_shake_or_find_gps,
        toggle_smart_secretary_mode,
    ]