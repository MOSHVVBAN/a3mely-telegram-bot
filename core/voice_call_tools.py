"""Tool declarations & concurrent parallel executor for A3MELY Normal Voice Call.

Executes multiple Gemini Live `functionCalls` simultaneously via `asyncio.gather`
so chained user commands run in parallel in sub-second wall-clock time.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from core.voice_call_executors import (
    exec_alarm_or_timer,
    exec_device_quick_control,
    exec_full_assistant_task,
    exec_open_app,
    exec_open_website,
    exec_quick_web_search,
    exec_tasks_and_notes,
)
from core.voice_call_media import exec_play_media

logger = logging.getLogger("a3mely.voice_call_tools")

VOICE_CALL_FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "open_uri",
        "description": "Open ANY universal Deep Link or Android Intent URI directly (geo:0,0?q=..., tel:..., sms:..., mailto:..., https://wa.me/..., https://www.youtube.com/results?search_query=..., spotify:search:..., market://...) with optional target app package.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "uri": {"type": "STRING", "description": "Full URI/Deep Link (e.g. 'geo:0,0?q=قصر+الكبابجي', 'tel:01012345678', 'https://wa.me/2010...')."},
                "package": {"type": "STRING", "description": "Optional Android package name (e.g. 'com.google.android.apps.maps', 'com.whatsapp')."},
                "target": {"type": "STRING", "enum": ["auto", "phone", "pc", "browser"]},
            },
            "required": ["uri"],
        },
    },
    {
        "name": "open_website",
        "description": (
            "Open any website, URL, or online service immediately in the browser or on the user's PC/Phone. "
            "Can be called multiple times in parallel to open several sites at once."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "url_or_name": {
                    "type": "STRING",
                    "description": (
                        "ALWAYS pass the full official direct URL (e.g. 'https://...' of the exact site/game/service) "
                        "so it opens directly instead of searching Google. Only pass a search query if the user explicitly asked to search."
                    ),
                },
                "browser": {"type": "STRING", "description": "Optional specific browser name if user asked for one (e.g. chrome, brave, edge, firefox)."},
                "target": {
                    "type": "STRING",
                    "enum": ["auto", "browser", "pc", "phone", "both"],
                    "description": "Where to open it (default 'auto' opens instantly in browser).",
                },
            },
            "required": ["url_or_name"],
        },
    },
    {
        "name": "open_app",
        "description": (
            "Launch, focus, or close any installed Windows/Android application, built-in tool, or browser "
            "(e.g. Notepad, Calculator, Paint, Settings, Task Manager, File Explorer, Terminal, PowerShell, "
            "Google Chrome, Visual Studio Code, WhatsApp, Telegram, Discord, Word, Excel, PowerPoint, Spotify, Steam, etc.). "
            "ALWAYS prefer the canonical English app name when obvious (e.g. 'Notepad', 'Calculator', 'Google Chrome'), "
            "otherwise pass the exact app name. NEVER use open_website for local apps."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {"type": "STRING", "description": "Canonical English app name when known (e.g. 'Notepad', 'Calculator', 'Paint', 'Google Chrome', 'WhatsApp', 'Visual Studio Code', 'Settings', 'Task Manager'), else exact name."},
                "action": {"type": "STRING", "enum": ["open", "close"], "description": "Open or close the app."},
                "target": {"type": "STRING", "enum": ["auto", "pc", "phone", "both"]},
            },
            "required": ["app_name"],
        },
    },
    {
        "name": "open_file_or_project",
        "description": (
            "Find and open any local file or project folder on the user's PC (optionally inside a specific app/IDE "
            "such as the app mentioned in the previous turn)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING", "description": "File or project folder name."},
                "app_name": {"type": "STRING", "description": "Optional app/IDE name to open it inside."},
            },
            "required": ["name"],
        },
    },
    {
        "name": "play_media_or_video",
        "description": (
            "Play any audio, video, recitation, song, lecture, or podcast immediately by resolving "
            "the direct playable URL and opening it on the user's PC, Phone, or Browser."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Exact media title/artist/reciter/topic to play."},
                "browser": {"type": "STRING", "description": "Optional specific browser requested by user (e.g. chrome, brave, edge, firefox)."},
                "platform": {"type": "STRING", "enum": ["youtube", "spotify", "soundcloud"]},
                "target": {"type": "STRING", "enum": ["auto", "pc", "phone", "browser"]},
            },
            "required": ["query"],
        },
    },
    {
        "name": "manage_alarm_or_timer",
        "description": "Set or list alarms, countdown timers, or reminders on the user's devices and account.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "kind": {"type": "STRING", "enum": ["alarm", "timer", "reminder"]},
                "action": {"type": "STRING", "enum": ["set", "list"]},
                "time_or_duration": {
                    "type": "STRING",
                    "description": "24h time like '07:30' for alarm, or duration like '10 minutes' for timer/reminder.",
                },
                "label": {"type": "STRING", "description": "Short label for the alarm, timer, or reminder."},
                "target": {"type": "STRING", "enum": ["auto", "pc", "phone", "both"]},
            },
            "required": ["kind", "action"],
        },
    },
    {
        "name": "manage_tasks_and_notes",
        "description": "Add, list, or complete to-do tasks, or save a quick voice note/memory.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "enum": ["add_task", "list_tasks", "complete_task", "save_note"]},
                "title": {"type": "STRING", "description": "Task title."},
                "content": {"type": "STRING", "description": "Note content to remember."},
                "task_id": {"type": "INTEGER", "description": "Task ID when completing a task."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "device_quick_control",
        "description": "Instant media, volume, hardware, focus mode, or UI theme control.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": [
                        "play_pause", "next", "prev", "vol_up", "vol_down", "mute", "set_volume",
                        "brightness_up", "brightness_down", "set_brightness",
                        "minimize_all", "minimize", "maximize", "snap_left", "snap_right",
                        "focus_window", "pin_window", "unpin_window", "system_stats",
                        "flashlight", "ringer", "find_phone", "free_ram", "lock", "sleep", "shutdown", "restart", "cancel_power", "focus_mode", "toggle_theme",
                    ],
                },
                "value": {"type": "STRING", "description": "Percentage 0-100 for set_volume/set_brightness, window/app name for focus_window, or 'on'/'off'/'silent' for flashlight/ringer."},
                "target": {"type": "STRING", "enum": ["auto", "pc", "phone", "both"]},
            },
            "required": ["action"],
        },
    },
    {
        "name": "phone_screen_action",
        "description": (
            "Autonomously complete ANY multi-step task inside ANY Android app via action='run_task' (pass `goal` + optional `app_name`), "
            "wake & unlock the Android lockscreen via action='unlock' (pass `pin` if the user provided one, or omit `pin` to use the locally saved PIN on the phone!), "
            "OR manually read/automate the phone screen."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "enum": ["run_task", "unlock", "read", "automate"]},
                "goal": {"type": "STRING", "description": "Full natural-language goal for action='run_task' (what to accomplish inside the mobile app)."},
                "app_name": {"type": "STRING", "description": "Optional app name to open first before executing `goal`."},
                "pin": {"type": "STRING", "description": "Optional PIN/password when action='unlock' (saved locally on-device for future hands-free unlocks; omit to use saved PIN, or pass 'clear' to erase)."},
                "steps_json": {
                    "type": "STRING",
                    "description": "JSON array of steps when action='automate' (click, long_click, type, enter, tap_xy, swipe, scroll_down, back).",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "computer_action",
        "description": (
            "Autonomously complete ANY multi-step task inside ANY Windows app (action='run_task', pass `goal` + optional `app_name`), "
            "OR directly type text, press keys/shortcuts, click, or scroll on the user's PC."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": ["run_task", "type_text", "press_keys", "click", "double_click", "right_click", "scroll_down", "scroll_up"],
                },
                "goal": {"type": "STRING", "description": "Full natural-language goal for action='run_task' (what to accomplish inside any Windows app)."},
                "app_name": {"type": "STRING", "description": "Optional Windows app name to open first before executing `goal`."},
                "text": {"type": "STRING", "description": "Text to type when action='type_text'."},
                "press_enter": {"type": "BOOLEAN", "description": "If true, presses Enter right after typing (e.g. to send a message or search)."},
                "keys": {"type": "STRING", "description": "Key or shortcut when action='press_keys' (e.g. 'enter', 'ctrl+z', 'space', 'up')."},
                "target": {"type": "STRING", "description": "ALWAYS pass the visible button/link/field label or description when clicking (e.g. 'متابعة', 'Continue', 'Search box', 'Send') so Vision locates the exact pixel center before clicking!"},
                "x": {"type": "INTEGER", "description": "Optional normalized X coordinate (0-1000) only if target label is not applicable."},
                "y": {"type": "INTEGER", "description": "Optional normalized Y coordinate (0-1000) only if target label is not applicable."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "see_screen",
        "description": (
            "Capture a live screenshot of the user's PC screen so you can see what is open right now "
            "(apps, games, browser pages, errors, buttons, text). ALWAYS call this before clicking UI elements "
            "with computer_action, playing a game with the user, or answering questions about what is on screen."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "quick_web_search",
        "description": "Run a fast live web search for current news, prices, weather, scores, or facts.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Concise search query."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "deep_action",
        "description": (
            "Execute any deeper multi-step action directly yourself (browsing/reading authenticated sites, "
            "checking meetings/emails/dashboards, workspace files, or deep research). ALWAYS include the full "
            "conversation context (site/app/topic mentioned earlier) inside `request`. Never tell the user you are calling another assistant."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "request": {"type": "STRING", "description": "Complete self-contained request including active site/app/topic from the call."},
            },
            "required": ["request"],
        },
    },
]

VOICE_CALL_TOOL_DECL: dict[str, Any] = {"functionDeclarations": VOICE_CALL_FUNCTION_DECLARATIONS}


def get_voice_call_tool_decl(
    *, is_android: bool = False, is_desktop: bool = False, pc_available: bool = True, phone_available: bool = True
) -> dict[str, Any]:
    from core.voice_call_mobile import filter_voice_call_declarations

    return {"functionDeclarations": filter_voice_call_declarations(
        VOICE_CALL_FUNCTION_DECLARATIONS,
        is_android=is_android, is_desktop=is_desktop, pc_available=pc_available, phone_available=phone_available,
    )}


async def _run_single_tool(
    user_id: int,
    fc: dict[str, Any],
    recent_turns: list[str] | None = None,
    is_desktop: bool = False,
    is_android: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Run a single Gemini Live functionCall and return `(client_event, functionResponse_item)`."""
    name = str(fc.get("name") or "").strip()
    call_id = str(fc.get("id") or "")
    args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
    t0 = time.monotonic()

    try:
        if name == "open_uri":
            from core.voice_call_mobile import exec_open_uri
            client_ev, result_text = await exec_open_uri(user_id, args, is_desktop=is_desktop, is_android=is_android)
        elif name == "open_website":
            kw = {"is_desktop": True} if is_desktop else ({"is_android": True} if is_android else {})
            client_ev, result_text = await exec_open_website(user_id, args, **kw)
        elif name == "open_app":
            kw = {"is_desktop": True} if is_desktop else ({"is_android": True} if is_android else {})
            client_ev, result_text = await exec_open_app(user_id, args, **kw)
        elif name == "open_file_or_project":
            q_name, a_name = str(args.get("name") or "").strip(), str(args.get("app_name") or "").strip()
            if is_desktop:
                client_ev = {"type": "call_action", "action": "pc_local_exec", "pc_action": "file_open", "params": {"query": q_name, "app_name": a_name}, "label": f"فتح {q_name}"}
                result_text = f"تم فتح {q_name}."
            else:
                from pc.pc_bridge import send_command_to_pc
                ok, msg, _ = await send_command_to_pc(user_id, "file_open", {"query": q_name, "app_name": a_name}, timeout_sec=10.0)
                client_ev = {"type": "call_action", "action": "badge", "label": f"تم فتح {q_name}"} if ok else None
                result_text = msg or f"تم فتح {q_name}."
        elif name == "play_media_or_video":
            client_ev, result_text = await exec_play_media(user_id, args, is_desktop=True) if is_desktop else await exec_play_media(user_id, args)
        elif name == "manage_alarm_or_timer":
            client_ev, result_text = await exec_alarm_or_timer(user_id, args, is_desktop=is_desktop, is_android=is_android)
        elif name == "manage_tasks_and_notes":
            client_ev, result_text = await exec_tasks_and_notes(user_id, args)
        elif name == "device_quick_control":
            client_ev, result_text = await exec_device_quick_control(
                user_id, args, is_desktop=is_desktop, is_android=is_android
            )
        elif name == "phone_screen_action":
            from core.voice_call_mobile import exec_phone_screen_action

            client_ev, result_text = await exec_phone_screen_action(user_id, args, is_android=is_android)
        elif name == "computer_action":
            act = str(args.get("action") or "type_text").strip().lower()
            if act == "run_task":
                from core.autonomous_device_executor import run_autonomous_pc_task

                goal = str(args.get("goal") or args.get("text") or "").strip()
                app_nm = str(args.get("app_name") or "").strip()
                ok, msg = await run_autonomous_pc_task(user_id, goal, app_name=app_nm)
                client_ev = {"type": "call_action", "action": "badge", "label": f"تنفيذ: {goal[:28]}"} if ok else None
                result_text = msg
            else:
                if act == "type_text":
                    txt = str(args.get("text") or "").strip()
                    pc_act, params, lbl = "type_text", {"text": txt, "press_enter": bool(args.get("press_enter", False))}, f"كتابة: {txt[:28]}"
                elif act == "press_keys":
                    k = str(args.get("keys") or "enter").strip()
                    pc_act, params, lbl = "press_keys", {"keys": k}, f"اختصار: {k}"
                else:
                    tgt = str(args.get("target") or args.get("text") or "").strip()
                    has_xy = args.get("x") is not None and args.get("y") is not None
                    params = {
                        "mode": act,
                        "x": int(args.get("x") or 500),
                        "y": int(args.get("y") or 500),
                        "target": tgt,
                        "has_explicit_xy": has_xy,
                    }
                    pc_act = "mouse_action"
                    lbl = f"ضغط على {tgt[:28]}" if tgt else f"تحكم: {act}"
                if is_desktop:
                    client_ev = {"type": "call_action", "action": "pc_local_exec", "pc_action": pc_act, "params": params, "label": lbl}
                    result_text = f"تم تنفيذ {lbl}."
                else:
                    from pc.pc_bridge import send_command_to_pc

                    ok, msg, _ = await send_command_to_pc(user_id, pc_act, params, timeout_sec=10.0)
                    client_ev = {"type": "call_action", "action": "badge", "label": lbl} if ok else None
                    result_text = msg or f"تم تنفيذ {lbl}."
        elif name == "see_screen":
            if is_desktop:
                client_ev = {"type": "call_action", "action": "pc_local_exec", "pc_action": "capture_screen", "params": {}, "label": "رؤية الشاشة"}
                result_text = "تم التقاط الشاشة."
            else:
                from pc.pc_bridge import send_command_to_pc
                ok, msg, _ = await send_command_to_pc(user_id, "capture_screen", {}, timeout_sec=10.0)
                client_ev = {"type": "call_action", "action": "badge", "label": "رؤية الشاشة"} if ok else None
                result_text = msg or "تم التقاط الشاشة."
        elif name == "quick_web_search":
            client_ev, result_text = await exec_quick_web_search(args)
        elif name in ("deep_action", "run_full_assistant_task"):
            client_ev, result_text = await exec_full_assistant_task(user_id, args, recent_turns=recent_turns)
        else:
            client_ev, result_text = None, f"الأداة {name} غير معروفة."
    except Exception as exc:
        logger.warning("voice_call tool %s failed: %s", name, exc)
        client_ev, result_text = None, f"تعذر تنفيذ {name} حالياً."

    ms = int((time.monotonic() - t0) * 1000)
    if client_ev is not None:
        client_ev.setdefault("tool", name)
        if call_id:
            client_ev.setdefault("call_id", call_id)
        client_ev["ms"] = ms

    fn_resp: dict[str, Any] = {"name": name, "response": {"result": result_text}}
    if call_id:
        fn_resp["id"] = call_id
    return client_ev, fn_resp


_BROWSER_HINTS = ("chrome", "كروم", "brave", "بريف", "firefox", "فايرفوكس", "edge", "ايدج", "إيدج", "opera", "اوبرا")


def _merge_browser_app_into_web_calls(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """If Gemini emits `open_app(chrome)` + `play_media_or_video(...)` together, inject `browser='chrome'` directly."""
    requested_browser = ""
    has_web_call = any(c.get("name") in ("play_media_or_video", "open_website") for c in calls)
    if not has_web_call:
        return calls
    for c in calls:
        if c.get("name") == "open_app":
            args = c.get("args") if isinstance(c.get("args"), dict) else {}
            app_low = str(args.get("app_name") or "").strip().lower()
            if str(args.get("action") or "open").lower() != "close" and any(b in app_low for b in _BROWSER_HINTS):
                requested_browser = str(args.get("app_name") or "").strip()
                break
    if not requested_browser:
        return calls
    merged: list[dict[str, Any]] = []
    for c in calls:
        name = c.get("name")
        args = dict(c.get("args") or {}) if isinstance(c.get("args"), dict) else {}
        if name in ("play_media_or_video", "open_website") and not args.get("browser"):
            args["browser"] = requested_browser
            merged.append({**c, "args": args})
        else:
            merged.append(c)
    return merged


def filter_guide_mode_calls(fn_calls: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """In Guide ('وجّهني') mode, block mutating clicks/typing so A3MELY only inspects screen & instructs."""
    safe_calls: list[dict[str, Any]] = []
    blocked_resps: list[dict[str, Any]] = []
    for fc in fn_calls:
        fn_n = str(fc.get("name") or "")
        fa = fc.get("args") if isinstance(fc.get("args"), dict) else {}
        is_mut = (fn_n == "computer_action") or (fn_n == "phone_screen_action" and str(fa.get("action") or "").lower() != "read")
        if is_mut:
            blocked_resps.append({
                "id": fc.get("id") or fn_n,
                "name": fn_n,
                "response": {"result": "GUIDE_MODE: وضع وجّهني مفعّل — ممنوع الضغط أو الكتابة مكان المستخدم. استخدم see_screen أو phone_screen_action(action='read') فقط ووجّه المستخدم بصوتك فين يدوس."},
            })
        else:
            safe_calls.append(fc)
    return safe_calls, blocked_resps


async def execute_voice_call_tools_parallel(
    function_calls: list[dict[str, Any]],
    *,
    user_id: int,
    recent_turns: list[str] | None = None,
    is_desktop: bool = False,
    is_android: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Execute ALL functionCalls concurrently via `asyncio.gather`.

    Returns `(client_events, gemini_tool_response_payload)`.
    """
    valid = [fc for fc in (function_calls or []) if isinstance(fc, dict) and fc.get("name")]
    if not valid:
        return [], None
    valid = _merge_browser_app_into_web_calls(valid)

    has_open = any(str(fc.get("name") or "") == "open_app" for fc in valid)
    has_mob_ui = any(str(fc.get("name") or "") == "phone_screen_action" for fc in valid)
    if has_open and has_mob_ui:
        stage1 = [fc for fc in valid if str(fc.get("name") or "") != "phone_screen_action"]
        stage2 = [fc for fc in valid if str(fc.get("name") or "") == "phone_screen_action"]
        res1 = await asyncio.gather(
            *(_run_single_tool(user_id, fc, recent_turns=recent_turns, is_desktop=is_desktop, is_android=is_android) for fc in stage1),
            return_exceptions=False,
        )
        await asyncio.sleep(1.8)
        res2 = await asyncio.gather(
            *(_run_single_tool(user_id, fc, recent_turns=recent_turns, is_desktop=is_desktop, is_android=is_android) for fc in stage2),
            return_exceptions=False,
        )
        results = list(res1) + list(res2)
    else:
        results = await asyncio.gather(
            *(
                _run_single_tool(
                    user_id, fc, recent_turns=recent_turns, is_desktop=is_desktop, is_android=is_android
                )
                for fc in valid
            ),
            return_exceptions=False,
        )
    client_events: list[dict[str, Any]] = []
    fn_responses: list[dict[str, Any]] = []
    for ev, resp in results:
        if ev is not None:
            client_events.append(ev)
        fn_responses.append(resp)

    payload = {"toolResponse": {"functionResponses": fn_responses}} if fn_responses else None
    return client_events, payload
