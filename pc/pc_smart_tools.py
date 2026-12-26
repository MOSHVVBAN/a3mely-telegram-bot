"""Smart PC & Cross-Device AI Tools: PC Apps, Smart Web Browse/Open, Alarms/Timers, Media, Notes & Study."""
from __future__ import annotations

import time
from zoneinfo import ZoneInfo

from pc.device_orchestrator import choose_best_device
from pc.pc_bridge import send_command_to_pc, set_pc_preferences
from phone.android_bridge import send_command_to_phone


def build_pc_smart_tools(user_id: int, tz: ZoneInfo, _mark, bot=None, chat_id: int = 0) -> list:
    """Return modular v1.5 AI tools giving Windows PC full parity with mobile + smart cross-device routing."""

    async def find_installed_pc_apps(query: str = "", force_refresh: bool = False) -> str:
        """Discover and search ALL installed applications on the user's Windows PC (Start Menu, Microsoft Store, Desktop, Registry).
        Use when the user asks: 'ايه البرامج اللي عندي على الكمبيوتر؟', 'شوف عندي فوتوشوب أو VS Code ولا لأ',
        or BEFORE launching an unfamiliar PC app to confirm its exact installed name."""
        _mark("find_installed_pc_apps", query=query[:60])
        ok, msg, data = await send_command_to_pc(
            user_id,
            "apps_search" if query.strip() else "apps_list",
            {"query": query.strip(), "force_refresh": bool(force_refresh), "limit": 35},
            timeout_sec=25.0,
        )
        if not ok:
            return msg
        apps = data.get("apps") or []
        if not apps:
            return f"🔍 ملقتش تطبيق مطابق لـ «{query}» على الكمبيوتر." if query.strip() else "💻 لم يتم العثور على تطبيقات."
        header = f"💻 التطبيقات المطابقة لـ «{query}» على الكمبيوتر:" if query.strip() else f"💻 التطبيقات المثبتة على الكمبيوتر ({len(apps)}):"
        lines = [header]
        for a in apps[:35]:
            lines.append(f"• {a.get('name', '')}")
        return "\n".join(lines)

    async def launch_or_close_pc_app(
        app_name: str,
        action: str = "launch",
        target: str = "auto",
    ) -> str:
        """Open or close an application on the user's Windows PC — OR automatically pick the best online device (PC vs Phone) when target='auto'!
        - action='launch': opens any installed PC app (VS Code, Chrome, WhatsApp, Discord, Word, Excel, Photoshop, Calculator, Steam, etc.) or Android app.
        - action='close': safely closes a running PC app by name.
        - target='auto' | 'pc' | 'phone'."""
        act = (action or "launch").strip().lower()
        name = (app_name or "").strip()
        if not name:
            return "⚠️ قولي اسم التطبيق أو البرنامج اللي عايز تفتحه أو تقفله."
        _mark("launch_or_close_pc_app", app_name=name[:60], action=act, target=target)

        decision = await choose_best_device(user_id, "app_launch", preferred=target, hint=name)
        chosen = decision["chosen"]
        if chosen == "none":
            return "⚠️ مفيش كمبيوتر أو موبايل مربوط حالياً — اربط اللاب من /pc أو الموبايل من /phone."

        if act == "close" or chosen == "pc":
            cmd = "app_close" if act == "close" else "app_launch"
            ok, msg, _ = await send_command_to_pc(user_id, cmd, {"query": name}, timeout_sec=20.0)
            if ok or target.lower() == "pc" or act == "close" or not decision["phone_online"]:
                return msg
            # Transparent failover to online Android phone if PC couldn't find the app
            _, ph_msg = await send_command_to_phone(
                user_id, "launch_app", {"query": name, "intent_type": "app_name"}, timeout_sec=18.0
            )
            return f"📱 ملقتوش على الكمبيوتر ففتحته على الموبايل:\n{ph_msg}"

        # Chosen = phone
        _, ph_msg = await send_command_to_phone(
            user_id, "launch_app", {"query": name, "intent_type": "app_name"}, timeout_sec=18.0
        )
        return ph_msg

    async def browse_or_open_website_smart(
        url: str = "",
        mode: str = "open",
        device: str = "auto",
        find_text: str = "",
        click_text: str = "",
    ) -> str:
        """Open, verify (CAPTCHA HITL), read, OR click/navigate inside ANY website/SPA from the best connected device!
        - mode='open': opens the URL visibly in the user's real browser on PC (preferred) or Phone in 1-2s.
        - mode='hitl': opens the site on PC/Phone for 2-second human CAPTCHA/verification + sends a 1-tap auto-resume button!
        - mode='read': reads full rendered page content (automatically runs real JS browser on React/Vite/Vercel SPAs!).
        - `click_text`: pass an Arabic/English button, tab, or section name (e.g. 'لوحة التحكم', 'المنتجات', 'تسجيل الدخول', 'Admin')
          to autonomously click/navigate inside the website/SPA and return the new page! Leave `url` empty to continue on the active website.
        - device='auto' | 'pc' | 'phone'."""
        from core.web_session_memory import record_browsed_output, sanitize_and_repair_url, score_links_against_query
        from features.job_apply_engine import evaluate_project_for_user, format_evaluation_for_agent, is_job_listing_url
        from features.playwright_navigator import is_js_spa_empty_shell, read_and_navigate_with_playwright
        from phone.tools.apps_and_sites import resolve_website_homepage_url

        m = (mode or "open").strip().lower()
        if click_text.strip() and m == "open":
            m = "read"
        raw_target = resolve_website_homepage_url(url) if (url or "").strip() else ""
        clean_url = sanitize_and_repair_url(raw_target, user_id=user_id)
        if not clean_url:
            return "⚠️ حدد رابط أو اسم الموقع اللي عايزني أفتحه أو أقرأه."

        if m == "login" and bot is not None and chat_id:
            from features.browser_agent import (
                build_secure_login_portal_message,
                resolve_login_target,
                start_background_secure_login_consumer,
            )

            site_label, resolved_url = resolve_login_target(clean_url)
            sid, _, portal_text, portal_kb = build_secure_login_portal_message(user_id, site_label, ttl_sec=180)
            await bot.send_message(chat_id=chat_id, text=portal_text, reply_markup=portal_kb)
            start_background_secure_login_consumer(bot, user_id, chat_id, sid, site_label, resolved_url)
            return (
                f"PORTAL_BUTTON_ALREADY_SENT: تم إرسال زر بوابة الدخول الآمن المشفّر لـ {site_label} في الشات الآن. "
                "رد بجملة قصيرة بلّغ المستخدم يكتب بياناته في الزر اللي فوق وأنت هتدخل بنفسك وتكمل تلقائياً. "
                "ممنوع تماماً تكتب أي رابط URL في ردك!"
            )

        _mark("browse_or_open_website_smart", mode=m, device=device, url=clean_url[:90], click_text=click_text[:40])

        if m in ("hitl", "verify", "captcha"):
            from features.web_hitl_handoff import trigger_human_handoff

            return await trigger_human_handoff(
                bot, user_id, chat_id, clean_url, action_kind="read", find_text=find_text, preferred_device=device
            )

        task_type = "web_open" if m == "open" else "web_read"
        decision = await choose_best_device(user_id, task_type, preferred=device, hint=clean_url)
        chosen = decision["chosen"]

        if m == "open":
            if chosen == "none":
                from features.lexmount_agent_tool import execute_browser_interact

                return await execute_browser_interact(
                    user_id, action="open", url=clean_url, bot=bot, chat_id=chat_id
                )
            if chosen == "pc":
                ok, msg, _ = await send_command_to_pc(user_id, "web_open", {"url": clean_url}, timeout_sec=15.0)
                if ok or not decision["phone_online"]:
                    return msg
                _, ph_msg = await send_command_to_phone(
                    user_id, "intent_action", {"type": "url", "target": clean_url}, timeout_sec=15.0
                )
                return f"📱 الكمبيوتر غير متاح حالياً ففتحته على الموبايل:\n{ph_msg}"
            ok_ph, ph_msg = await send_command_to_phone(
                user_id, "intent_action", {"type": "url", "target": clean_url}, timeout_sec=15.0
            )
            if ok_ph or not decision["pc_online"]:
                return ph_msg
            _, pc_msg, _ = await send_command_to_pc(user_id, "web_open", {"url": clean_url}, timeout_sec=15.0)
            return f"💻 الموبايل غير متاح حالياً ففتحته على الكمبيوتر:\n{pc_msg}"

        from pc.pc_web_auth_helper import execute_smart_web_read

        return await execute_smart_web_read(
            bot,
            user_id,
            chat_id,
            clean_url,
            decision,
            mode=m,
            device=device,
            find_text=find_text,
            click_text=click_text,
            send_pc_fn=send_command_to_pc,
            send_phone_fn=send_command_to_phone,
        )

    async def manage_pc_alarms_and_timers(
        action: str = "set_alarm",
        hour: int = -1,
        minute: int = 0,
        seconds: int = 0,
        label: str = "",
        repeat_daily: bool = False,
        target: str = "auto",
    ) -> str:
        """Set, list, or cancel native Alarms & Timers across Windows PC, Android Phone, or BOTH automatically!
        - action='set_alarm': requires `hour` (0-23) and `minute` (0-59), optional `label` & `repeat_daily`.
        - action='set_timer': requires `seconds` (e.g. 600 for 10 mins), optional `label`.
        - action='list': list active alarms & timers.
        - action='cancel' | 'cancel_all': cancel matching alarm/timer (`label`) or all alarms.
        - target='auto' (picks best online device or BOTH if both online!) | 'pc' | 'phone' | 'both'."""
        act = (action or "set_alarm").strip().lower()
        _mark("manage_pc_alarms_and_timers", action=act, hour=hour, minute=minute, seconds=seconds, target=target)

        decision = await choose_best_device(user_id, "alarm", preferred=target)
        chosen = decision["chosen"]
        if chosen == "none":
            return "⚠️ مفيش كمبيوتر أو موبايل مربوط حالياً — اربط اللاب من /pc أو الموبايل من /phone."

        reports: list[str] = []
        run_pc = chosen in ("pc", "both")
        run_ph = chosen in ("phone", "both")

        if act == "set_alarm":
            if hour < 0 or hour > 23:
                return "⚠️ حدد الساعة (0–23) والدقيقة لضبط المنبه."
            if run_pc:
                _, msg_pc, _ = await send_command_to_pc(
                    user_id,
                    "alarm_set",
                    {"hour": int(hour), "minute": int(minute), "label": label or "منبه اعملي", "repeat_daily": bool(repeat_daily)},
                    timeout_sec=18.0,
                )
                reports.append(f"💻 الكمبيوتر: {msg_pc}")
            if run_ph:
                _, msg_ph = await send_command_to_phone(
                    user_id,
                    "set_alarm",
                    {"hour": int(hour), "minute": int(minute), "label": label or "منبه اعملي"},
                    timeout_sec=18.0,
                )
                reports.append(f"📱 الموبايل: {msg_ph}")
            return "\n".join(reports)

        if act == "set_timer":
            secs = max(5, int(seconds or 0))
            if run_pc:
                _, msg_pc, _ = await send_command_to_pc(
                    user_id, "timer_set", {"seconds": secs, "label": label or "مؤقت اعملي"}, timeout_sec=18.0
                )
                reports.append(f"💻 الكمبيوتر: {msg_pc}")
            if run_ph:
                _, msg_ph = await send_command_to_phone(
                    user_id, "set_timer", {"seconds": secs, "label": label or "مؤقت اعملي"}, timeout_sec=18.0
                )
                reports.append(f"📱 الموبايل: {msg_ph}")
            return "\n".join(reports)

        if act == "list":
            if run_pc:
                ok_pc, msg_pc, data_pc = await send_command_to_pc(user_id, "alarm_list", {}, timeout_sec=18.0)
                if ok_pc:
                    items = data_pc.get("alarms") or []
                    if items:
                        lines = [f"• {it.get('time_str')} — {it.get('label')} ({it.get('kind')})" for it in items]
                        reports.append("💻 منبهات ومؤقتات الكمبيوتر:\n" + "\n".join(lines))
                    else:
                        reports.append("💻 مفيش منبهات نشطة على الكمبيوتر حالياً.")
                else:
                    reports.append(f"💻 {msg_pc}")
            if run_ph:
                _, msg_ph = await send_command_to_phone(user_id, "list_alarms", {}, timeout_sec=18.0)
                reports.append(f"📱 الموبايل:\n{msg_ph}")
            return "\n\n".join(reports)

        if act in ("cancel", "cancel_all"):
            cancel_all = act == "cancel_all"
            if run_pc:
                _, msg_pc, _ = await send_command_to_pc(
                    user_id, "alarm_cancel", {"query": label, "cancel_all": cancel_all}, timeout_sec=18.0
                )
                reports.append(f"💻 الكمبيوتر: {msg_pc}")
            if run_ph:
                _, msg_ph = await send_command_to_phone(
                    user_id, "dismiss_alarm", {"dismiss_all": cancel_all, "label": label}, timeout_sec=18.0
                )
                reports.append(f"📱 الموبايل: {msg_ph}")
            return "\n".join(reports)

        return f"⚠️ أمر منبه غير معروف: {act}"

    async def control_pc_media_notes_and_study(
        category: str,
        action: str = "",
        title: str = "",
        content: str = "",
        minutes: int = 25,
        steps: int = 3,
        url: str = "",
        target: str = "auto",
    ) -> str:
        """Full mobile-parity controller on Windows PC (with smart cross-device routing when Phone is also paired):
        - category='study': action='start'|'stop', `minutes` (e.g. 25/45/60), optional `title` & study `url` -> starts Focus Mode + Study Timer across PC & Phone!
        - category='media': action='volume_up'|'volume_down'|'mute'|'play_pause'|'next'|'prev', optional `steps`.
        - category='notes': action='list'|'read'|'write'|'append'|'delete', `title`, `content` (safe `A3mely_Notes` folder on PC).
        - category='windows': lists all currently open desktop windows on the PC."""
        cat = (category or "").strip().lower()
        act = (action or "").strip().lower()
        _mark("control_pc_media_notes_and_study", category=cat, action=act, target=target)

        if cat == "windows":
            ok, msg, data = await send_command_to_pc(user_id, "windows_list", {}, timeout_sec=18.0)
            if not ok:
                return msg
            wins = data.get("windows") or []
            if not wins:
                return "🪟 مفيش نوافذ مفتوحة حالياً على الكمبيوتر."
            return "🪟 النوافذ المفتوحة حالياً على الكمبيوتر:\n" + "\n".join(f"• {w}" for w in wins)

        if cat == "study":
            mins = max(1, min(int(minutes or 25), 240))
            mode = "stop" if act in ("stop", "off", "end") else "start"
            decision = await choose_best_device(user_id, "study", preferred=target)
            chosen = decision["chosen"]
            if chosen == "none":
                return "⚠️ مفيش كمبيوتر أو موبايل مربوط حالياً — اربط اللاب من /pc أو الموبايل من /phone."
            reports: list[str] = []
            if chosen in ("pc", "both"):
                ok_pc, msg_pc, _ = await send_command_to_pc(
                    user_id,
                    "study_session",
                    {"mode": mode, "minutes": mins, "label": title or f"مذاكرة ({mins} دقيقة)", "url": url},
                    timeout_sec=20.0,
                )
                if ok_pc:
                    await set_pc_preferences(user_id, focus_until=(int(time.time()) + mins * 60) if mode == "start" else 0)
                reports.append(f"💻 الكمبيوتر: {msg_pc}")
            if chosen in ("phone", "both"):
                ph_act = "focus_lock" if mode == "start" else "focus_unlock"
                _, msg_ph = await send_command_to_phone(
                    user_id, ph_act, {"minutes": mins} if mode == "start" else {}, timeout_sec=18.0
                )
                reports.append(f"📱 الموبايل: {msg_ph}")
            return "\n".join(reports)

        if cat == "media":
            decision = await choose_best_device(user_id, "media", preferred=target)
            if decision["chosen"] == "phone":
                ph_map = {"mute": "silent", "volume_up": "volume_up", "volume_down": "volume_down"}
                _, msg_ph = await send_command_to_phone(user_id, ph_map.get(act, "volume_up"), {}, timeout_sec=15.0)
                return msg_ph
            _, msg_pc, _ = await send_command_to_pc(
                user_id, "media_control", {"media_action": act or "play_pause", "steps": int(steps or 3)}, timeout_sec=15.0
            )
            return msg_pc

        if cat == "notes":
            ok, msg, data = await send_command_to_pc(
                user_id,
                "notes_action",
                {"notes_action": act or "list", "title": title, "content": content},
                timeout_sec=18.0,
            )
            if not ok:
                return msg
            if (act or "list") == "list":
                notes = data.get("notes") or []
                if not notes:
                    return "📝 مفيش ملاحظات محفوظة على الكمبيوتر حالياً."
                return "📝 ملاحظاتك على الكمبيوتر:\n" + "\n".join(f"• {n.get('title')}" for n in notes)
            if act == "read":
                return f"{msg}\n\n{data.get('content', '')}"
            return msg

        return f"⚠️ فئة غير معروفة: {cat}"

    async def control_pc_windows_brightness_and_stats(
        category: str,
        action: str = "",
        query: str = "",
        level: int = -1,
    ) -> str:
        """Deep Windows PC control for Brightness, Window Management, and Live System Stats.
        - category='brightness': action='get' | 'set' (level 0-100) | 'up' | 'down'.
        - category='window': action='minimize_all' | 'minimize' | 'maximize' | 'restore' | 'focus' | 'snap_left' | 'snap_right' | 'pin' | 'unpin' (optional `query` window/app name).
        - category='stats': returns live CPU %, RAM GB/%, Disk free GB, Battery %, and Uptime."""
        cat = (category or "").strip().lower()
        act = (action or "").strip().lower()
        _mark("control_pc_windows_brightness_and_stats", category=cat, action=act)
        if cat == "brightness":
            p = {"brightness_action": act or ("set" if level >= 0 else "get")}
            if level >= 0:
                p["level"] = max(0, min(100, int(level)))
            _, msg, _ = await send_command_to_pc(user_id, "brightness_control", p, timeout_sec=15.0)
            return msg
        if cat == "window":
            _, msg, _ = await send_command_to_pc(
                user_id, "window_control", {"window_action": act or "minimize_all", "query": query}, timeout_sec=15.0
            )
            return msg
        if cat == "stats":
            _, msg, _ = await send_command_to_pc(user_id, "system_stats", {}, timeout_sec=15.0)
            return msg
        return f"⚠️ فئة غير معروفة: {cat}"

    return [
        find_installed_pc_apps,
        launch_or_close_pc_app,
        browse_or_open_website_smart,
        manage_pc_alarms_and_timers,
        control_pc_media_notes_and_study,
        control_pc_windows_brightness_and_stats,
    ]
