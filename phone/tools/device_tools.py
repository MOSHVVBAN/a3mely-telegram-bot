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
        hour: int,
        minute: int = 0,
        label: str = "منبه",
        daily: bool = False,
        days_of_week: str = "",
    ) -> str:
        """Set a REAL native Clock alarm directly on the user's Android phone (`hour` 0-23, `minute` 0-59).
        CRITICAL WEEKDAY RULE: Whenever the user specifies a weekday (e.g. 'يوم الأحد' / 'Sunday' / 'الاثنين والأربعاء'),
        ALWAYS pass `days_of_week` (e.g. 'sunday', 'الأحد', 'monday,wednesday') so Android sets it on that EXACT day instead of tomorrow!
        ONLY call when the user EXPLICITLY asks to SET a phone alarm/wake-up ('منبه' / 'صحيني' / 'alarm').
        NEVER call this when the user asks to DELETE/CANCEL/CLOSE an alarm — call `dismiss_phone_native_alarm` instead!"""
        from phone.tools.alarm_helpers import parse_android_calendar_days

        # Safety guard: if the label itself contains cancel/negation/complaint cues (e.g. "متقفلش" / "الغي"),
        # NEVER create a duplicate alarm — auto-redirect to dismiss_phone_native_alarm!
        _lbl_low = (label or "").strip().lower()
        _CANCEL_CUES = (
            "متقفلش", "ماتقفلش", "مقفلتوش", "اتلغاش", "ماتلغاش", "ملغيتوش",
            "اقفل", "الغي", "ألغي", "امسح", "شيل", "وقف", "لسه شغال",
            "cancel", "delete", "dismiss", "turn off", "didn't close",
        )
        if any(c in _lbl_low for c in _CANCEL_CUES):
            return await dismiss_phone_native_alarm(
                mode="time", hour=hour, minute=minute, label="", also_cancel_chat_reminders=True
            )

        days = parse_android_calendar_days(days_of_week) if (days_of_week and not daily) else []
        _mark("set_phone_native_alarm", hour=hour, minute=minute, label=label, daily=daily, days=days)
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
                days=days or None,
            )
            return msg
        payload: dict = {"hour": hour, "minute": minute, "message": label, "daily": daily}
        if days:
            payload["days"] = days
        _, msg = await send_command_to_phone(user_id, "set_alarm", payload)
        return msg

    async def dismiss_phone_native_alarm(
        mode: str = "time",
        hour: int = -1,
        minute: int = 0,
        label: str = "",
        also_cancel_chat_reminders: bool = False,
    ) -> str:
        """Dismiss, disable, or turn off REAL native Android Clock alarm(s) on the user's phone!
        ALWAYS call this when the user says 'اقفل كل المنبهات', 'امسح منبه الساعة 8', 'الغي المنبه', or 'turn off alarms'.
        - `mode='time'`: dismiss the phone alarm at `hour` (0-23) & `minute` (0-59) (e.g. 8 AM -> hour=8, minute=0).
        - `mode='label'`: dismiss the phone alarm matching `label`.
        - `mode='all'`: dismiss/turn off ALL active alarms on the phone (and set `also_cancel_chat_reminders=True` to clear Telegram reminders too).
        - `mode='next'`: dismiss the next upcoming phone alarm."""
        norm_mode = (mode or "time").strip().lower()
        if norm_mode not in ("time", "label", "all", "next"):
            norm_mode = "all" if hour < 0 and not label.strip() else "time"
        _mark(
            "dismiss_phone_native_alarm",
            mode=norm_mode,
            hour=hour,
            minute=minute,
            label=label,
            also_cancel_chat_reminders=also_cancel_chat_reminders,
        )

        notes: list[str] = []
        if also_cancel_chat_reminders or norm_mode == "all":
            from core.db import cancel_reminder, get_user_active_reminders
            from core.scheduler import unschedule_reminder

            active_rems = await get_user_active_reminders(user_id)
            cancelled_count = 0
            for r in active_rems:
                rid = int(r["id"])
                if await cancel_reminder(user_id, rid):
                    unschedule_reminder(rid)
                    cancelled_count += 1
            if cancelled_count:
                notes.append(f"💬 تم إلغاء {cancelled_count} تذكير نشط على تليجرام.")
            else:
                notes.append("💬 لا توجد تذكيرات نشطة على تليجرام لإلغائها.")

        dev = await get_paired_device(user_id)
        if not dev:
            notes.append("📱 لا يوجد موبايل مربوط حالياً لقفل منبهات الساعة المحلية.")
            return "\n".join(notes)

        dev_ver = int(dev.get("app_version") or 0)
        if dev_ver and dev_ver < 51:
            await send_command_to_phone(user_id, "get_alarms", {"open_ui": True}, timeout_sec=12.0)
            notes.append(
                f"📱 نسخة تطبيق اعملي على موبايلك (v{dev_ver}) لسه مش بتدعم قفل منبهات ساعة الموبايل تلقائياً، "
                "ففتحتلك شاشة المنبهات على الموبايل عشان تقفلها بضغطة واحدة (وحدّث التطبيق لـ v51 عشان أقفلها تلقائياً بعد كده)."
            )
            return "\n".join(notes)

        payload: dict = {"mode": norm_mode}
        if norm_mode == "time" and 0 <= hour <= 23:
            payload["hour"] = hour
            payload["minute"] = max(0, min(59, int(minute)))
        if label.strip():
            payload["label"] = label.strip()

        ok, ph_msg = await send_command_to_phone(user_id, "dismiss_alarm", payload, timeout_sec=15.0)
        notes.append(f"📱 {ph_msg}" if ok else f"⚠️ تعذر قفل منبه الموبايل تلقائياً: {ph_msg}")
        return "\n".join(notes)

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
        try:
            from phone.tools.app_cache import invalidate_app_cache

            await invalidate_app_cache(user_id)
        except Exception:
            pass
        return msg

    async def control_phone_screen_or_hardware(action: str, value: str = "") -> str:
        """Execute Android phone hardware or app-listing actions.
        `action`: 'flashlight_on', 'flashlight_off', 'ringer_silent', 'ringer_vibrate',
        'ringer_loud', 'find_phone', 'lock_phone', 'focus_lock' (value=minutes as string, e.g. '15' — keeps phone locked until timer ends!),
        'focus_unlock', 'status', 'tts' (value=spoken text), or 'list_installed_apps'."""
        _mark("control_phone_screen_or_hardware")
        if action == "focus_lock":
            mins = max(1, min(int(value) if value.strip().isdigit() else 15, 240))
            _, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": mins})
            return msg
        if action == "lock_phone":
            _, msg = await send_command_to_phone(user_id, "lock_phone", {})
            return msg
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
        ok, msg = await send_command_to_phone(user_id, act, params)
        if not ok and act == "status":
            try:
                from phone.android_bridge import get_paired_device
                import time as _t

                dev = await get_paired_device(user_id)
                bat = int(dev.get("battery_pct", -1)) if dev else -1
                last_seen = int(dev.get("last_seen", 0)) if dev else 0
                age_sec = max(0, int(_t.time()) - last_seen) if last_seen else 99999
                if dev and 0 <= bat <= 100 and age_sec < 900:
                    mins = max(1, age_sec // 60)
                    name = dev.get("device_name") or "الموبايل"
                    return f"🔋 آخر قراءة مسجّلة لبطارية {name}: {bat}% (منذ {mins} د — الموبايل في وضع السكون حالياً)."
            except Exception:
                pass
        return msg

    async def find_installed_phone_apps(
        category: str = "",
        query: str = "",
        save_choice_app: str = "",
        save_choice_package: str = "",
        force_refresh: bool = False,
    ) -> str:
        """UNIVERSAL APP DISCOVERY: Search ALL real apps installed on the user's Android phone for ANY category or task
        (e.g. category='notes', 'music', 'browser', 'email', 'maps', 'calendar', 'chat', 'pdf', 'video', 'files', 'shopping')
        OR search by a specific app name (`query='colornote'`, `'spotify'`, etc.).
        - Uses a fast 6-hour local cache; pass `force_refresh=True` if the user just installed/uninstalled an app!
        - If 1 suitable app is installed -> use it immediately!
        - If 2+ suitable apps are installed -> returns `CHOOSE_APP_REQUIRED:` listing them (and sends 1-tap inline buttons) so you ask the user which one to use!
        - Once the user picks their preferred app for a category, pass `category=<cat>`, `save_choice_app=<label>`, `save_choice_package=<pkg>` so A3MELY remembers it permanently!"""
        from phone.tools.app_discovery import (
            discover_phone_apps_for_task,
            set_preferred_app,
        )

        _mark(
            "find_installed_phone_apps",
            category=category,
            query=query,
            save_choice_app=save_choice_app,
            force_refresh=force_refresh,
        )
        if save_choice_app.strip() and category.strip():
            pkg_to_save = save_choice_package.strip() or (await resolve_app_package(save_choice_app.strip()) or "")
            if not pkg_to_save:
                found = await discover_phone_apps_for_task(
                    user_id,
                    category=category,
                    query=save_choice_app.strip(),
                    respect_saved_preference=False,
                    force_refresh=force_refresh,
                )
                if found.get("chosen"):
                    pkg_to_save = found["chosen"]["package"]
                    save_choice_app = found["chosen"]["label"]
            if pkg_to_save:
                await set_preferred_app(user_id, category, save_choice_app.strip(), pkg_to_save)
                await save_learned_app(save_choice_app.strip(), pkg_to_save)
                return f"✅ حفظت «{save_choice_app.strip()}» ({pkg_to_save}) كتطبيقك المفضل لـ {category}."

        res = await discover_phone_apps_for_task(
            user_id,
            category=category,
            query=query,
            force_refresh=force_refresh,
        )
        if res.get("status") == "multiple" and bot is not None and res.get("apps"):
            from phone.tools.app_picker_ui import send_app_picker_keyboard

            sent, _ = await send_app_picker_keyboard(
                bot=bot,
                user_id=user_id,
                chat_id=chat_id or user_id,
                category=(category or "general").strip().lower(),
                action_type="pick_only",
                payload={"category": category, "query": query},
                apps=res["apps"],
            )
            if sent:
                return (
                    f"{res['message']}\n"
                    "📲 بعتلك أزرار اختيار سريعة تحت — اضغط على التطبيق المفضل عندك وهحفظهولك فوراً!"
                )
        return res["message"]

    async def launch_phone_app_or_action(
        intent_type: str, target: str, extra_text: str = "", android_package_id: str = ""
    ) -> str:
        """Open an ALREADY-INSTALLED app, perform REAL IN-APP SEARCH across ANY major app, or launch deep actions (YouTube, Maps, Facebook, Instagram, TikTok, X, LinkedIn, Spotify, Amazon/Noon/Jumia, WhatsApp, SMS, Email, Calendar, Dialer).
        CRITICAL RULES (APPLY TO ALL APPS):
- If the user asks for a generic category ('افتح تطبيق موسيقى', 'افتح متصفح', 'افتح قارئ PDF') without naming an app, this tool automatically discovers installed apps on the phone: if 1 matches it opens it; if 2+ match it returns `CHOOSE_APP_REQUIRED:` so you ask the user to pick!
- WHENEVER the user asks to open an app AND search/play/find something inside it (e.g. 'افتح تطبيق الفيس وابحث عن احمد جمال', 'افتح تيك توك ودور على برمجة', 'افتح سبوتيفاي وشغل عمرو دياب', 'افتح امازون وابحث عن سماعات'):
          ALWAYS call `intent_type='app_search'`, `target=<app name>` (e.g. 'facebook' / 'الفيس' / 'tiktok' / 'spotify' / 'amazon'), `extra_text=<search query>` (e.g. 'احمد جمال')!
          NEVER just call `intent_type='app'` and tell the user to search manually!
- NEVER use this to open a Notes app and tell the user to paste text — use `manage_phone_notes(show_on_screen=True, target_app=...)` instead (it opens the user's real phone Notes app pre-filled!).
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
            if not pkg and clean_target:
                from phone.tools.app_discovery import (
                    detect_generic_app_category,
                    discover_phone_apps_for_task,
                )

                gen_cat = detect_generic_app_category(clean_target)
                if gen_cat:
                    disc = await discover_phone_apps_for_task(user_id, category=gen_cat)
                    if disc["status"] == "multiple":
                        if bot is not None and disc.get("apps"):
                            from phone.tools.app_picker_ui import send_app_picker_keyboard

                            sent, _ = await send_app_picker_keyboard(
                                bot=bot,
                                user_id=user_id,
                                chat_id=chat_id or user_id,
                                category=gen_cat,
                                action_type="open_app",
                                payload={"target": clean_target},
                                apps=disc["apps"],
                            )
                            if sent:
                                return (
                                    f"{disc['message']}\n"
                                    "📲 بعتلك أزرار اختيار سريعة تحت — اضغط على التطبيق وهفتحهولك فوراً!"
                                )
                        return disc["message"]
                    if disc["status"] == "none":
                        return disc["message"]
                    if disc["status"] in ("single", "preferred") and disc.get("chosen"):
                        pkg = disc["chosen"]["package"]
                        clean_target = disc["chosen"]["label"]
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
        dismiss_phone_native_alarm,
        set_phone_native_timer,
        read_phone_alarms_and_reminders,
        update_or_install_phone_app,
        find_installed_phone_apps,
        control_phone_screen_or_hardware,
        launch_phone_app_or_action,
        copy_to_phone_clipboard,
        configure_phone_shake_or_find_gps,
        toggle_smart_secretary_mode,
    ]