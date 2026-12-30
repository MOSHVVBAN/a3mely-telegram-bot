"""Extended Android Device Bridge Agent Tools (v50.0):
- Local file browsing, smart search, preview, folder creation, renaming & direct app sharing
- Contacts search, SMS inbox reading & confirmation-gated SMS sending
- On-device Background Task Runner (conditional delayed/periodic multi-step automation)
"""
from __future__ import annotations

import json
import re

from phone.tools.apps_and_sites import _find_saved_contact_phone, resolve_app_package


async def send_command_to_phone(
    user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0
):
    import phone.android_tools as _at

    return await _at.send_command_to_phone(user_id, action, params or {}, timeout_sec=timeout_sec)


def build_extended_device_tools(user_id: int, _mark, bot=None, chat_id: int = 0) -> list:
    """Expose Extended Device Bridge tools for local files, SMS/Contacts, and background tasks."""

    async def manage_phone_local_files(
        action: str = "search",
        path: str = "",
        query: str = "",
        ext_filter: str = "",
        new_name: str = "",
        target_app: str = "",
        extra_text: str = "",
        limit: int = 15,
    ) -> str:
        """Browse, search, inspect, organize, or share REAL local files on the user's Android phone!
        - `action='list'`: list files inside `path` (e.g. 'downloads', 'documents', 'pictures', or full `/storage/...` path).
        - `action='search'`: recursively search across Downloads, Documents, DCIM, WhatsApp Media & MediaStore using `query` and optional `ext_filter` (e.g. 'pdf', 'jpg').
        - `action='read_info'`: inspect metadata + read text preview of a local file (`path`).
        - `action='mkdir'`: create a folder at `path`.
        - `action='rename'`: rename file at `path` to `new_name`.
        - `action='share'`: share/send local file `path` directly into `target_app` (e.g. 'واتساب', 'تيليجرام', 'جيميل') with optional `extra_text`!"""
        _mark("manage_phone_local_files", action=action, query=query[:50], path=path[:60])
        act = (action or "search").strip().lower()

        if act == "list":
            _, msg = await send_command_to_phone(
                user_id,
                "files_list",
                {"path": path.strip(), "ext": ext_filter.strip(), "limit": max(1, min(int(limit or 25), 50))},
                timeout_sec=18.0,
            )
            return msg

        if act == "search":
            _, msg = await send_command_to_phone(
                user_id,
                "files_search",
                {"query": query.strip(), "ext": ext_filter.strip(), "limit": max(1, min(int(limit or 15), 30))},
                timeout_sec=18.0,
            )
            return msg

        if act in ("read", "read_info", "info", "inspect"):
            _, msg = await send_command_to_phone(
                user_id, "files_read_info", {"path": path.strip()}, timeout_sec=15.0
            )
            return msg

        if act in ("mkdir", "rename", "share"):
            pkg = (await resolve_app_package(target_app.strip()) or "") if target_app.strip() else ""
            _, msg = await send_command_to_phone(
                user_id,
                "files_manage",
                {
                    "op": act,
                    "path": path.strip(),
                    "new_name": new_name.strip(),
                    "package": pkg,
                    "text": extra_text.strip(),
                },
                timeout_sec=18.0,
            )
            return msg

        return "⚠️ إجراء غير مدعوم للملفات — استخدم: list | search | read_info | mkdir | rename | share."

    async def manage_phone_sms_and_contacts(
        action: str = "contacts_search",
        query: str = "",
        phone_or_name: str = "",
        message_text: str = "",
        sender_filter: str = "",
        limit: int = 10,
    ) -> str:
        """Read phone Contacts, read SMS inbox messages, or send an SMS (ALWAYS protected by a Confirmation Card!).
        - `action='contacts_search'`: find contact names & phone numbers on the user's phone (also checks saved memories).
        - `action='sms_read'`: read recent SMS inbox messages matching optional `query` or `sender_filter`.
        - `action='sms_send'`: resolve recipient (`phone_or_name` can be a phone number OR a contact name!) and open an interactive Confirmation Card before sending the SMS."""
        _mark("manage_phone_sms_and_contacts", action=action, query=(query or phone_or_name)[:50])
        act = (action or "contacts_search").strip().lower()

        if act in ("contacts", "contacts_search", "find_contact"):
            q = (query or phone_or_name).strip()
            ok, msg = await send_command_to_phone(
                user_id, "contacts_search", {"query": q, "limit": max(1, min(int(limit or 15), 30))}, timeout_sec=15.0
            )
            if ok:
                return msg
            saved_ph = await _find_saved_contact_phone(user_id, q) if q else None
            if saved_ph:
                return f"📇 وجدت رقم «{q}» في ذاكرتك المحفوظة: {saved_ph}\n({msg})"
            return msg

        if act in ("sms_read", "read_sms", "inbox"):
            _, msg = await send_command_to_phone(
                user_id,
                "sms_read",
                {
                    "query": query.strip(),
                    "sender": sender_filter.strip(),
                    "limit": max(1, min(int(limit or 10), 25)),
                },
                timeout_sec=16.0,
            )
            return msg

        if act in ("sms_send", "send_sms"):
            raw_target = (phone_or_name or query).strip()
            body = (message_text or "").strip()
            if not raw_target or not body:
                return "⚠️ لازم تحدد اسم/رقم المستلم ونص الرسالة لإرسال SMS."

            digits = re.sub(r"[^0-9+]", "", raw_target)
            contact_name = ""
            resolved_phone = digits if len(digits) >= 7 else ""

            if not resolved_phone:
                contact_name = raw_target
                ok_c, c_msg = await send_command_to_phone(
                    user_id, "contacts_search", {"query": raw_target, "limit": 5}, timeout_sec=12.0
                )
                m_ph = re.search(r"(\+?\d[\d\s\-]{6,16}\d)", c_msg or "") if ok_c else None
                if m_ph:
                    resolved_phone = re.sub(r"[\s\-]+", "", m_ph.group(1))
                else:
                    saved_ph = await _find_saved_contact_phone(user_id, raw_target)
                    if saved_ph:
                        resolved_phone = saved_ph

            if not resolved_phone:
                return f"⚠️ ملقتش رقم محفوظ لـ «{raw_target}» — ابعتلي رقمه عشان أجهّزلك رسالة SMS فوراً."

            _, msg = await send_command_to_phone(
                user_id, "sms_send", {"phone": resolved_phone, "text": body}, timeout_sec=15.0
            )
            return msg

        return "⚠️ إجراء غير مدعوم — استخدم: contacts_search | sms_read | sms_send."

    async def manage_phone_background_tasks(
        action: str = "run",
        task_name: str = "مهمة أتمتة خلفية",
        steps_json: str = "[]",
        delay_seconds: int = 0,
        interval_minutes: int = 0,
        condition: str = "always",
        task_id: str = "",
    ) -> str:
        """Run, schedule, list, or cancel local Android Background Automation Tasks directly on the phone!
        - `action='run'` (or `'schedule'`): run or schedule a multi-step local workflow (`steps_json` is a JSON list of `{"action": "<DeviceExecutor action>", "params": {...}}`).
          Supports `delay_seconds` (0..86400), optional `interval_minutes` (0..1440), and runtime `condition`:
          `'always'`, `'charging'`, `'not_charging'`, `'wifi_connected'`, `'battery_below:<N>'`, `'battery_above:<N>'`.
        - `action='list'`: list active/scheduled on-device background tasks and their latest execution logs.
        - `action='cancel'`: stop & remove a scheduled background task by `task_id`."""
        _mark("manage_phone_background_tasks", action=action, task_name=task_name[:50])
        act = (action or "run").strip().lower()

        if act == "list":
            _, msg = await send_command_to_phone(user_id, "bg_task_list", {}, timeout_sec=14.0)
            return msg

        if act in ("cancel", "stop", "delete"):
            _, msg = await send_command_to_phone(
                user_id, "bg_task_cancel", {"task_id": task_id.strip()}, timeout_sec=14.0
            )
            return msg

        # Validate steps_json cleanly before dispatching to Android
        try:
            parsed = json.loads(steps_json or "[]")
            if not isinstance(parsed, list) or not parsed:
                return "⚠️ لازم تمرر `steps_json` كقائمة JSON فيها خطوة واحدة على الأقل للتنفيذ الخلفي."
            safe_steps_json = json.dumps(parsed[:10], ensure_ascii=False)
        except Exception:
            return "⚠️ صيغة `steps_json` غير صالحة — يجب أن تكون JSON array."

        params = {
            "task_name": (task_name or "مهمة خلفية").strip()[:100],
            "steps_json": safe_steps_json,
            "delay_seconds": max(0, min(int(delay_seconds or 0), 86400)),
            "interval_minutes": max(0, min(int(interval_minutes or 0), 1440)),
            "condition": (condition or "always").strip()[:40],
        }
        if task_id.strip():
            params["task_id"] = task_id.strip()[:40]
        _, msg = await send_command_to_phone(user_id, "bg_task_run", params, timeout_sec=16.0)
        return msg

    async def control_phone_media_brightness_and_calendar(
        category: str,
        action: str = "",
        level: int = -1,
        title: str = "",
        description: str = "",
        location: str = "",
        start_ms: int = 0,
        end_ms: int = 0,
    ) -> str:
        """Control Android phone media/volume, screen brightness, calendar events, RAM cleanup, and live device stats.
        - category='media': action='play_pause'|'next'|'prev'|'mute'|'unmute'|'volume_up'|'volume_down'|'set_volume'|'get_volume', optional `level` (0-100).
        - category='brightness': action='get'|'set'|'up'|'down', optional `level` (0-100).
        - category='calendar': action='add' (with `title`, optional `description`, `location`, `start_ms`, `end_ms`) or 'open'.
        - category='free_ram': close all recent/background apps via Android Accessibility Recents ("Close all") to free RAM immediately.
        - category='stats': get live phone battery, charging state, Wi-Fi, RAM, free storage, and volume."""
        cat = (category or "").strip().lower()
        act = (action or "").strip().lower()
        _mark("control_phone_media_brightness_and_calendar", category=cat, action=act)

        if cat == "free_ram" or act == "free_ram":
            _, msg = await send_command_to_phone(user_id, "free_ram", {}, timeout_sec=16.0)
            return msg

        if cat == "media":
            act = {"vol_up": "volume_up", "vol_down": "volume_down"}.get(act, act)
            params: dict = {"media_action": act or "play_pause"}
            if int(level) >= 0:
                params["level"] = max(0, min(100, int(level)))
            _, msg = await send_command_to_phone(user_id, "media_control", params, timeout_sec=14.0)
            return msg

        if cat == "brightness":
            params = {"brightness_action": act or "get"}
            if int(level) >= 0:
                params["level"] = max(0, min(100, int(level)))
            _, msg = await send_command_to_phone(user_id, "brightness_control", params, timeout_sec=14.0)
            return msg

        if cat == "calendar":
            if act in ("open", "list", "show", ""):
                _, msg = await send_command_to_phone(user_id, "calendar_open", {}, timeout_sec=14.0)
                return msg
            params = {
                "title": (title or "").strip()[:120],
                "description": (description or "").strip()[:400],
                "location": (location or "").strip()[:120],
                "start_ms": max(0, int(start_ms or 0)),
                "end_ms": max(0, int(end_ms or 0)),
            }
            _, msg = await send_command_to_phone(user_id, "calendar_add", params, timeout_sec=14.0)
            return msg

        if cat == "stats":
            _, msg = await send_command_to_phone(user_id, "device_stats", {}, timeout_sec=14.0)
            return msg

        return f"⚠️ فئة غير معروفة للهاتف: {cat}"

    async def control_phone_screen_ui(
        action: str = "read",
        steps_json: str = "",
        goal: str = "",
        app_name: str = "",
    ) -> str:
        """Autonomously execute multi-step tasks or read/automate UI elements inside ANY Android app.
        - action='run_task': autonomous Observe->Plan->Act->Verify loop for `goal` (optional `app_name` opened & auto-discovered first).
        - action='read': returns active app package and visible clickable/editable elements with @(x,y) coords.
        - action='automate': runs a JSON array `steps_json` of up to 15 steps (click, long_click, type, enter, tap_xy, swipe, scroll_down, back, home, wait)."""
        act = (action or "read").strip().lower()
        _mark("control_phone_screen_ui", action=act)
        if act == "run_task":
            from core.autonomous_device_executor import run_autonomous_mobile_task

            _, msg = await run_autonomous_mobile_task(user_id, goal, app_name=app_name)
            return msg
        if act == "read":
            _, msg = await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=14.0)
            return msg
        if act == "automate":
            try:
                parsed = json.loads(steps_json or "[]")
                if not isinstance(parsed, list) or not parsed:
                    return "⚠️ مرر `steps_json` كقائمة JSON فيها خطوة واحدة على الأقل (مثل click أو type)."
                safe_steps = json.dumps(parsed[:15], ensure_ascii=False)
            except Exception:
                return "⚠️ صيغة `steps_json` غير صالحة."
            _, msg = await send_command_to_phone(
                user_id, "screen_automate", {"steps_json": safe_steps}, timeout_sec=24.0
            )
            return msg
        return f"⚠️ أمر شاشة غير معروف: {act}"

    return [
        manage_phone_local_files,
        manage_phone_sms_and_contacts,
        manage_phone_background_tasks,
        control_phone_media_brightness_and_calendar,
        control_phone_screen_ui,
    ]
