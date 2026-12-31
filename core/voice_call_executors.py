"""Ultra-fast direct tool executors for A3MELY Normal Voice Call.

Every executor runs directly against SQLite / Firebase device bridges / browser WS
actions with zero unnecessary LLM overhead, enabling sub-second parallel execution.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

logger = logging.getLogger("a3mely.voice_call_exec")

_CAIRO_TZ = ZoneInfo("Africa/Cairo")
_ACTION_TIMEOUT_SEC = 10.0


def resolve_call_url(raw: str) -> tuple[str, str]:
    """Resolve any URL, domain, or site name into `(url, clean_label)`."""
    q = (raw or "").strip()
    if not q:
        return "", ""
    if re.match(r"^https?://", q, re.I):
        label = re.sub(r"^https?://(www\.)?", "", q, flags=re.I).split("/")[0]
        return q, label or q
    if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?$", q, re.I):
        return f"https://{q}", q.split("/")[0]
    try:
        from phone.tools.apps_and_sites import resolve_website_homepage_url

        resolved = (resolve_website_homepage_url(q) or "").strip()
        if resolved and resolved.startswith("http"):
            label = re.sub(r"^https?://(www\.)?", "", resolved, flags=re.I).split("/")[0]
            return resolved, label or q
    except Exception:
        pass
    return f"https://www.google.com/search?q={quote_plus(q)}", q


def _local_pc_event(pc_action: str, params: dict[str, Any], label: str) -> dict[str, Any]:
    return {"type": "call_action", "action": "pc_local_exec", "pc_action": pc_action, "params": params, "label": label}


async def resolve_call_url_smart(raw: str) -> tuple[str, str]:
    """Resolve any site/service name to its REAL official website URL (not a Google search page!)."""
    url, label = resolve_call_url(raw)
    if not url or not url.startswith("https://www.google.com/search?"):
        return url, label
    q = (raw or "").strip()
    # If user explicitly asked to search Google, keep the search URL
    if re.search(r"(?:ابحث|سيرش|دور على|search\s+for|google\s+search)", q, re.I):
        return url, label
    # Universal live domain lookup: resolve any Arabic/English site/game/service to its #1 official URL
    try:
        from features.live_search_engines import search_live_web_multi_engine_sync

        hits = await asyncio.wait_for(
            asyncio.to_thread(search_live_web_multi_engine_sync, f"{q} official website", max_results=4),
            timeout=2.8,
        )
        for h in hits or []:
            cand = str(h.get("url") or h.get("href") or "").strip()
            if cand.startswith(("http://", "https://")) and "google.com/search" not in cand.lower():
                clean_lbl = re.sub(r"^https?://(www\.)?", "", cand, flags=re.I).split("/")[0]
                return cand, clean_lbl or label
    except Exception:
        pass
    return url, label


async def exec_open_website(
    user_id: int, args: dict[str, Any], *, is_desktop: bool = False, is_android: bool = False
) -> tuple[dict[str, Any] | None, str]:
    raw = str(args.get("url_or_name") or args.get("url") or "").strip()
    target = str(args.get("target") or "auto").strip().lower()
    browser = str(args.get("browser") or "").strip()
    if re.match(r"^(?:geo|tel|sms|mailto|whatsapp|tg|spotify|market):", raw, re.I):
        from core.voice_call_mobile import exec_open_uri
        return await exec_open_uri(user_id, {"uri": raw, "target": target}, is_desktop=is_desktop, is_android=is_android)
    url, label = await resolve_call_url_smart(raw)
    if not url: return None, "يرجى تحديد اسم الموقع أو الرابط."
    if is_desktop and target in ("auto", "pc", "browser", "web", "here"):
        pc_p: dict[str, Any] = {"url": url, **({"browser": browser} if browser else {})}
        return _local_pc_event("web_open", pc_p, f"{label} (الكمبيوتر)"), f"تم فتح {label} على الكمبيوتر."
    if is_android and target in ("auto", "phone"):
        from core.voice_call_mobile import local_android_event
        return local_android_event("open_url", {"url": url}, f"{label} (الموبايل)"), f"تم فتح {label} على الموبايل."

    dispatched: list[str] = []
    client_action: dict[str, Any] | None = None

    if target in ("browser", "web", "here"):
        return {"type": "call_action", "action": "open_url", "url": url, "label": label}, f"تم فتح {label} في المتصفح."

    from pc.device_orchestrator import choose_best_device

    choice = await choose_best_device(user_id, "web_open", preferred=target, hint=url)
    chosen = choice.get("chosen", "none")
    tasks = []
    if chosen in ("pc", "both") and (choice.get("pc_online") or target == "pc"):
        from pc.pc_bridge import send_command_to_pc

        pc_params: dict[str, Any] = {"url": url}
        if browser:
            pc_params["browser"] = browser
        tasks.append(("pc", send_command_to_pc(user_id, "web_open", pc_params, timeout_sec=_ACTION_TIMEOUT_SEC)))
    if chosen in ("phone", "both") and (choice.get("phone_online") or target == "phone"):
        from phone.android_bridge import send_command_to_phone

        tasks.append(("phone", send_command_to_phone(user_id, "open_url", {"url": url}, timeout_sec=_ACTION_TIMEOUT_SEC)))
    if tasks:
        results = await asyncio.gather(*(t[1] for t in tasks), return_exceptions=True)
        for (dev_kind, _), res in zip(tasks, results):
            if bool(isinstance(res, tuple) and res[0]):
                dispatched.append("الكمبيوتر" if dev_kind == "pc" else "الموبايل")

    if dispatched:
        where = " و".join(dispatched)
        client_action = {"type": "call_action", "action": "badge", "url": url, "label": f"{label} ({where})"}
        return client_action, f"تم فتح {label} على {where}."

    client_action = {"type": "call_action", "action": "open_url", "url": url, "label": label}
    return client_action, f"تم فتح {label} في المتصفح."


async def exec_open_app(
    user_id: int, args: dict[str, Any], *, is_desktop: bool = False, is_android: bool = False
) -> tuple[dict[str, Any] | None, str]:
    app_name = str(args.get("app_name") or "").strip()
    action = str(args.get("action") or "open").strip().lower()
    target = str(args.get("target") or "auto").strip().lower()
    if not app_name: return None, "حدد اسم التطبيق المطلوب."
    if is_desktop and target in ("auto", "pc"):
        pc_act = "app_close" if action == "close" else "app_launch"
        verb = "إغلاق" if action == "close" else "فتح"
        return _local_pc_event(pc_act, {"query": app_name}, f"{verb} {app_name}"), f"تم {verb} {app_name} على الكمبيوتر."
    if is_android and target in ("auto", "phone"):
        from core.voice_call_mobile import local_android_event
        return local_android_event("open_app", {"label": app_name, "app_name": app_name}, f"فتح {app_name}"), f"تم فتح {app_name} على الموبايل."

    from pc.device_orchestrator import choose_best_device

    choice = await choose_best_device(user_id, "app_launch", preferred=target, hint=app_name)
    chosen = choice.get("chosen", "none")

    if chosen == "none":
        pc_code, phone_code = "", ""
        try:
            from pc.pc_bridge import create_pc_pairing_code
            from phone.android_bridge import create_pairing_code

            res = await asyncio.gather(
                create_pc_pairing_code(user_id),
                create_pairing_code(user_id),
                return_exceptions=True,
            )
            pc_code = res[0] if isinstance(res[0], str) else ""
            phone_code = res[1] if isinstance(res[1], str) else ""
        except Exception:
            pass
        return (
            {
                "type": "call_action",
                "action": "device_setup",
                "label": f"اربط جهازك لفتح {app_name}",
                "pc_download": "/download/a3mely-pc-agent.exe",
                "phone_download": "/download/a3mely-companion.apk",
                "pc_code": pc_code,
                "phone_code": phone_code,
            },
            (
                f"عشان أفتحلك تطبيق {app_name} مباشرة على جهازك، ظهرتلك دلوقتي لينكات تحميل تطبيق الكمبيوتر والأندرويد "
                f"— نزّل التطبيق وسجّل دخولك وهيتربط تلقائياً بدون أكواد."
            ),
        )

    if chosen in ("pc", "both"):
        from pc.pc_bridge import send_command_to_pc

        pc_act = "app_close" if action == "close" else "app_launch"
        ok, msg, _ = await send_command_to_pc(
            user_id, pc_act, {"query": app_name, "app_name": app_name}, timeout_sec=_ACTION_TIMEOUT_SEC
        )
        if ok:
            verb = "إغلاق" if action == "close" else "فتح"
            return {"type": "call_action", "action": "badge", "label": f"تم {verb} {app_name} (الكمبيوتر)"}, (msg or f"تم {verb} {app_name} على الكمبيوتر.")
        if chosen == "pc":
            return None, msg or f"تعذر {action} {app_name} على الكمبيوتر."

    from phone.android_bridge import send_command_to_phone
    from phone.tools.apps_and_sites import resolve_app_package

    pkg = await resolve_app_package(app_name)
    params: dict[str, Any] = {"label": app_name, "app_name": app_name}
    if pkg:
        params["package"] = pkg
    ok, msg = await send_command_to_phone(user_id, "open_app", params, timeout_sec=_ACTION_TIMEOUT_SEC)
    if ok:
        return {"type": "call_action", "action": "badge", "label": f"تم فتح {app_name} (الموبايل)"}, (msg or f"تم فتح {app_name} على الموبايل.")
    return None, msg or f"تعذر فتح {app_name} على الموبايل."


def _parse_hhmm(raw: str) -> tuple[int, int] | None:
    m = re.search(r"(\d{1,2})\s*[:：.]\s*(\d{2})", raw or "")
    if m:
        h, mn = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mn <= 59:
            return h, mn
    m2 = re.search(r"\b(\d{1,2})\b", raw or "")
    if m2:
        h = int(m2.group(1))
        if 0 <= h <= 23:
            return h, 0
    return None


def _parse_duration_minutes(raw: str) -> int:
    s = (raw or "").strip().lower()
    m_hr = re.search(r"(\d+)\s*(?:h|hr|hour|ساعة|ساعات|ساعه)", s)
    m_mn = re.search(r"(\d+)\s*(?:m|min|دقيقة|دقايق|دقائق|دقيقه)", s)
    total = (int(m_hr.group(1)) * 60 if m_hr else 0) + (int(m_mn.group(1)) if m_mn else 0)
    if total > 0:
        return total
    m_num = re.search(r"(\d+)", s)
    return max(1, int(m_num.group(1))) if m_num else 5


async def exec_alarm_or_timer(
    user_id: int, args: dict[str, Any], *, is_desktop: bool = False, is_android: bool = False
) -> tuple[dict[str, Any] | None, str]:
    kind = str(args.get("kind") or "reminder").strip().lower()
    action = str(args.get("action") or "set").strip().lower()
    raw_time = str(args.get("time_or_duration") or "").strip()
    label = str(args.get("label") or "تذكير من اعملي").strip()[:80]
    target = str(args.get("target") or "auto").strip().lower()

    if action == "list":
        from core.db import get_user_active_reminders

        items = await get_user_active_reminders(user_id)
        if not items:
            return None, "مفيش تذكيرات نشطة حالياً."
        lines = [f"- {it.get('message', '')} ({it.get('remind_at', '')})" for it in items[:5]]
        return None, "التذكيرات النشطة:\n" + "\n".join(lines)

    from pc.device_orchestrator import choose_best_device

    choice = await choose_best_device(user_id, "alarm", preferred=target)
    chosen = choice.get("chosen", "none")

    if kind == "timer":
        mins = _parse_duration_minutes(raw_time)
        secs = mins * 60
        fire_at = (datetime.now(_CAIRO_TZ) + timedelta(minutes=mins)).isoformat()
        from core.db import add_reminder

        await add_reminder(user_id, user_id, f"⏱️ {label}", fire_at)
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("timer_set", {"seconds": secs, "label": label}, f"تايمر {mins} دقيقة"), f"تم ضبط تايمر {mins} دقيقة ({label})."
        if is_android and target in ("auto", "phone"):
            from core.voice_call_mobile import local_android_event

            return local_android_event("set_timer", {"seconds": secs, "label": label}, f"تايمر {mins} دقيقة"), f"تم ضبط تايمر {mins} دقيقة ({label})."
        if chosen in ("pc", "both"):
            from pc.pc_bridge import send_command_to_pc
            await send_command_to_pc(user_id, "timer_set", {"seconds": secs, "label": label}, timeout_sec=_ACTION_TIMEOUT_SEC)
        if chosen in ("phone", "both"):
            from phone.android_bridge import send_command_to_phone
            await send_command_to_phone(user_id, "set_timer", {"seconds": secs, "label": label}, timeout_sec=_ACTION_TIMEOUT_SEC)
        return {"type": "call_action", "action": "badge", "label": f"تايمر {mins} دقيقة — {label}"}, f"تم ضبط تايمر لمدة {mins} دقيقة ({label})."

    if kind == "alarm":
        parsed = _parse_hhmm(raw_time)
        if not parsed:
            return None, "محتاج الساعة بالظبط لضبط المنبه (مثلاً 7:30)."
        hh, mm = parsed
        hhmm = f"{hh:02d}:{mm:02d}"
        now = datetime.now(_CAIRO_TZ)
        target_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target_dt <= now:
            target_dt += timedelta(days=1)
        from core.db import add_reminder
        await add_reminder(user_id, user_id, f"⏰ {label}", target_dt.isoformat())
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("alarm_set", {"hour": hh, "minute": mm, "label": label}, f"منبه {hhmm}"), f"تم ضبط المنبه الساعة {hhmm} ({label})."
        if is_android and target in ("auto", "phone"):
            from core.voice_call_mobile import local_android_event
            return local_android_event("set_alarm", {"hour": hh, "minute": mm, "message": label}, f"منبه {hhmm}"), f"تم ضبط المنبه الساعة {hhmm} ({label})."
        if chosen in ("pc", "both"):
            from pc.pc_bridge import send_command_to_pc
            await send_command_to_pc(user_id, "alarm_set", {"hour": hh, "minute": mm, "label": label}, timeout_sec=_ACTION_TIMEOUT_SEC)
        if chosen in ("phone", "both"):
            from phone.android_bridge import send_command_to_phone
            await send_command_to_phone(user_id, "set_alarm", {"hour": hh, "minute": mm, "label": label}, timeout_sec=_ACTION_TIMEOUT_SEC)
        return {"type": "call_action", "action": "badge", "label": f"منبه {hhmm} — {label}"}, f"تم ضبط المنبه الساعة {hhmm} ({label})."

    # Default: reminder (minutes from now or HH:MM)
    now = datetime.now(_CAIRO_TZ)
    parsed = _parse_hhmm(raw_time) if ":" in raw_time else None
    if parsed:
        target_dt = now.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        if target_dt <= now:
            target_dt += timedelta(days=1)
    else:
        mins = _parse_duration_minutes(raw_time)
        target_dt = now + timedelta(minutes=mins)
    from core.db import add_reminder

    await add_reminder(user_id, user_id, label, target_dt.isoformat())
    hhmm = target_dt.strftime("%H:%M")
    return {"type": "call_action", "action": "badge", "label": f"تذكير {hhmm} — {label}"}, f"تم حفظ التذكير الساعة {hhmm}: {label}."


async def exec_tasks_and_notes(user_id: int, args: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    from core.db import add_memory, add_task, complete_task, get_tasks

    action = str(args.get("action") or "add_task").strip().lower()
    title = str(args.get("title") or "").strip()[:200]
    content = str(args.get("content") or title).strip()[:600]

    if action == "add_task":
        if not title:
            return None, "حدد عنوان المهمة."
        tid = await add_task(user_id, title)
        return {"type": "call_action", "action": "badge", "label": f"مهمة #{tid}: {title[:40]}"}, f"تم إضافة المهمة: {title}."
    if action == "list_tasks":
        tasks = await get_tasks(user_id, include_done=False)
        if not tasks:
            return None, "مفيش مهام مفتوحة حالياً."
        summary = " | ".join(f"#{t['id']} {t['title']}" for t in tasks[:6])
        return None, f"مهامك الحالية: {summary}"
    if action == "complete_task":
        tid = int(args.get("task_id") or 0)
        ok = await complete_task(user_id, tid) if tid > 0 else False
        return ({"type": "call_action", "action": "badge", "label": f"تم إنهاء مهمة #{tid}"} if ok else None), (
            f"تم إنهاء المهمة رقم {tid}." if ok else "ملقتش المهمة بالرقم ده."
        )
    if action == "save_note":
        if not content:
            return None, "اكتب محتوى الملاحظة."
        await add_memory(user_id, content, category="voice_note")
        return {"type": "call_action", "action": "badge", "label": f"ملاحظة: {content[:36]}"}, f"تم حفظ الملاحظة: {content[:80]}."
    return None, "الإجراء غير مدعوم."


async def exec_device_quick_control(
    user_id: int, args: dict[str, Any], *, is_desktop: bool = False, is_android: bool = False
) -> tuple[dict[str, Any] | None, str]:
    action = str(args.get("action") or "").strip().lower()
    value = str(args.get("value") or "").strip().lower()
    target = str(args.get("target") or "auto").strip().lower()
    from core.voice_call_mobile import exec_phone_media_brightness_stats, local_android_event

    if action == "toggle_theme":
        return {"type": "call_action", "action": "toggle_theme", "label": "تم تبديل المظهر"}, "تم تبديل مظهر التطبيق."

    if action in ("play_pause", "next", "prev", "vol_up", "vol_down", "volume_up", "volume_down", "mute", "unmute", "set_volume"):
        params: dict[str, Any] = {"media_action": action, "steps": 6}
        phone_action = {"vol_up": "volume_up", "vol_down": "volume_down"}.get(action, action)
        phone_params: dict[str, Any] = {"media_action": phone_action, "steps": 3}
        if action == "set_volume":
            m_num = re.search(r"\d+", value)
            lvl = max(0, min(100, int(m_num.group(0)) if m_num else 50))
            params["level"] = lvl
            phone_params["level"] = lvl
        lbl = f"الصوت: {params['level']}%" if action == "set_volume" else f"تحكم ميديا: {action}"
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("media_control", params, lbl), f"تم تنفيذ {lbl}."
        if (is_android and target in ("auto", "phone")) or target == "phone":
            return await exec_phone_media_brightness_stats(user_id, "media_control", phone_params, lbl, is_android=is_android)
        from pc.device_orchestrator import choose_best_device
        chosen = (await choose_best_device(user_id, "media", preferred=target)).get("chosen", "none")
        if chosen in ("pc", "both"):
            from pc.pc_bridge import send_command_to_pc
            ok, msg, _ = await send_command_to_pc(user_id, "media_control", params, timeout_sec=_ACTION_TIMEOUT_SEC)
            return ({"type": "call_action", "action": "badge", "label": lbl} if ok else None), (msg or "تم تنفيذ أمر الصوت.")
        if chosen == "phone":
            return await exec_phone_media_brightness_stats(user_id, "media_control", phone_params, lbl, is_android=is_android)
        return None, "مفيش جهاز متصل لتنفيذ أمر الصوت."

    if action == "free_ram":
        return await exec_phone_media_brightness_stats(user_id, "free_ram", {}, "تنظيف الرامات", is_android=is_android)

    if action in ("brightness_up", "brightness_down", "set_brightness"):
        b_map = {"brightness_up": "up", "brightness_down": "down", "set_brightness": "set"}
        lvl_kw = {"level": max(0, min(100, int((re.search(r"\d+", value) or [60])[0])))} if action == "set_brightness" else {}
        pc_b = {"brightness_action": action, **lvl_kw}
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("brightness_control", pc_b, "سطوع الشاشة"), "تم تعديل سطوع الشاشة."
        if (is_android and target in ("auto", "phone")) or target == "phone":
            return await exec_phone_media_brightness_stats(user_id, "brightness_control", {"brightness_action": b_map[action], **lvl_kw}, "سطوع الشاشة", is_android=is_android)
        from pc.pc_bridge import send_command_to_pc
        ok, msg, _ = await send_command_to_pc(user_id, "brightness_control", pc_b, timeout_sec=_ACTION_TIMEOUT_SEC)
        return ({"type": "call_action", "action": "badge", "label": msg[:42]} if ok else None), (msg or "تم تعديل السطوع.")

    if action in ("minimize_all", "minimize", "maximize", "snap_left", "snap_right", "focus_window", "pin_window", "unpin_window"):
        w_params = {"window_action": {"focus_window": "focus", "pin_window": "pin", "unpin_window": "unpin"}.get(action, action), "query": value}
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("window_control", w_params, "إدارة النوافذ"), "تم تنفيذ أمر النافذة."
        from pc.pc_bridge import send_command_to_pc
        ok, msg, _ = await send_command_to_pc(user_id, "window_control", w_params, timeout_sec=_ACTION_TIMEOUT_SEC)
        return ({"type": "call_action", "action": "badge", "label": msg[:42]} if ok else None), (msg or "تم تنفيذ أمر النافذة.")

    if action == "system_stats":
        if is_desktop and target in ("auto", "pc"):
            return _local_pc_event("system_stats", {}, "حالة الكمبيوتر"), "جاري قراءة حالة الكمبيوتر."
        if (is_android and target in ("auto", "phone")) or target == "phone":
            return await exec_phone_media_brightness_stats(user_id, "device_stats", {}, "حالة الموبايل", is_android=is_android)
        from pc.pc_bridge import send_command_to_pc
        ok, msg, _ = await send_command_to_pc(user_id, "system_stats", {}, timeout_sec=_ACTION_TIMEOUT_SEC)
        return ({"type": "call_action", "action": "badge", "label": "حالة الكمبيوتر"} if ok else None), (msg or "تعذر قراءة حالة الكمبيوتر.")

    if action in ("flashlight", "ringer", "find_phone"):
        params = {"state": value or "on"} if action == "flashlight" else ({"mode": value or "silent"} if action == "ringer" else {})
        if is_android and action in ("flashlight", "ringer"):
            return local_android_event(action, params, f"تنفيذ {action}"), f"تم تنفيذ {action} على الموبايل."
        from phone.android_bridge import send_command_to_phone
        ok, msg = await send_command_to_phone(user_id, action, params, timeout_sec=_ACTION_TIMEOUT_SEC)
        return ({"type": "call_action", "action": "badge", "label": f"تم تنفيذ {action} (الموبايل)"} if ok else None), (msg or f"تم تنفيذ {action}.")

    if action in ("lock", "sleep", "shutdown", "restart", "cancel_power", "focus_mode"):
        p = {"mode": "on", "minutes": 25} if action == "focus_mode" else {"delay_minutes": 0}
        if is_desktop and target in ("auto", "pc") and action in ("lock", "sleep", "focus_mode"):
            lbl = {"sleep": "وضع السكون", "focus_mode": "وضع التركيز"}.get(action, "قفل الشاشة")
            return _local_pc_event(action, p, lbl), f"تم تنفيذ {lbl} على الكمبيوتر."
        from pc.device_orchestrator import choose_best_device
        chosen = (await choose_best_device(user_id, "focus", preferred=target)).get("chosen", "none")
        if chosen in ("pc", "both"):
            from pc.pc_bridge import send_command_to_pc
            ok, msg, _ = await send_command_to_pc(user_id, action, p, timeout_sec=_ACTION_TIMEOUT_SEC)
            return ({"type": "call_action", "action": "badge", "label": f"تم تنفيذ {action}"} if ok else None), (msg or f"تم تنفيذ {action}.")
        if chosen == "phone" and action in ("lock", "focus_mode"):
            from phone.android_bridge import send_command_to_phone
            ok, msg = await send_command_to_phone(user_id, "focus_lock" if action == "focus_mode" else "lock_phone", {"minutes": 25}, timeout_sec=_ACTION_TIMEOUT_SEC)
            return ({"type": "call_action", "action": "badge", "label": f"تم تنفيذ {action}"} if ok else None), (msg or f"تم تنفيذ {action}.")
        return None, "مفيش جهاز متصل لتنفيذ الأمر ده."

    return None, "أمر التحكم السريع غير معروف."


async def exec_quick_web_search(args: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    query = str(args.get("query") or "").strip()[:180]
    if not query:
        return None, "حدد موضوع البحث."
    try:
        from features.live_search_engines import search_live_web_multi_engine_sync

        hits = await asyncio.wait_for(
            asyncio.to_thread(search_live_web_multi_engine_sync, query, max_results=4),
            timeout=9.0,
        )
        if not hits:
            return None, f"ملقتش نتائج حديثة عن {query}."
        snippets = [f"- {h.get('title', '')}: {h.get('snippet', '')[:160]}" for h in hits[:3]]
        return {"type": "call_action", "action": "badge", "label": f"بحث سريع: {query[:36]}"}, "\n".join(snippets)
    except Exception as exc:
        logger.warning("voice_call quick_web_search error: %s", exc)
        return None, "تعذر البحث حالياً."


async def exec_full_assistant_task(
    user_id: int,
    args: dict[str, Any],
    *,
    recent_turns: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    req_text = str(args.get("request") or "").strip()[:800]
    if not req_text:
        return None, "حدد المطلوب."
    try:
        from core.agent import run_agent
        from core.web_bot_adapter import WebBotAdapter

        history_override: list[dict[str, str]] | None = None
        if recent_turns:
            history_override = []
            for line in recent_turns[-8:]:
                if line.startswith("المستخدم:"):
                    history_override.append({"role": "user", "content": line.split(":", 1)[1].strip()})
                elif line.startswith("اعملي:"):
                    history_override.append({"role": "assistant", "content": line.split(":", 1)[1].strip()})

        adapter = WebBotAdapter()
        res = await asyncio.wait_for(
            run_agent(bot=adapter, user_id=user_id, chat_id=user_id, user_message=req_text, history_override=history_override or None),
            timeout=16.0,
        )
        reply = res[0] if isinstance(res, tuple) else str(res or "")
        clean = (reply or "تم تنفيذ الطلب.").strip()[:1200]
        # Internal deep_action does not need a noisy badge chip — A3MELY speaks the result directly
        return None, clean
    except Exception as exc:
        logger.warning("voice_call deep_action error (%s): %s", type(exc).__name__, exc)
        return None, "الخدمة بتاخد وقت أطول من المعتاد حالياً — جرب تسألني تاني بعد لحظات."
