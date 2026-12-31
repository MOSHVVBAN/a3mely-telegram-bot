"""Autonomous Multi-Step Device Control Facade (Windows COM UIA + Android Accessibility).

Delegates the core Tier 1 + Tier 2 Streaming UI Loop to `core/streaming_ui_loop.py`
while providing clean, low-latency platform adapters, Tier 0 instant matching,
cancellation hooks, and telemetry tracing for both Android and Windows PC.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

from core.autonomous_brain import (
    _parse_mobile_screenshot,
    decide_next_ui_action_sync,
    stream_next_ui_action_chunks,
)
from core.control_telemetry import ControlTrace, TaskState
from core.freefall_instant import (
    is_open_only_goal,
    match_instant_command,
    open_android_app_smart as _open_app_smart,
    resolve_site_fallback_url as _resolve_site_fallback_url,
)
from core.streaming_ui_loop import run_streaming_ui_loop, wait_until_settled

_ORIG_DECIDE_SYNC = decide_next_ui_action_sync
_ABORT_EVENTS: dict[int, asyncio.Event] = {}
_ACTIVE_TASK_USERS: set[int] = set()
_STEERING_QUEUES: dict[int, list[str]] = {}
_PROGRESS_EMITTERS: dict[int, Callable[[str], Awaitable[None]]] = {}
_PC_LOCAL_RUNNERS: dict[int, Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str, dict[str, Any]]]]] = {}
_PHONE_LOCAL_RUNNERS: dict[int, Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str]]]] = {}


def register_pc_local_runner(user_id: int, fn: Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str, dict[str, Any]]]]) -> None:
    _PC_LOCAL_RUNNERS[int(user_id)] = fn
def unregister_pc_local_runner(user_id: int) -> None: _PC_LOCAL_RUNNERS.pop(int(user_id), None)
def register_phone_local_runner(user_id: int, fn: Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str]]]) -> None:
    _PHONE_LOCAL_RUNNERS[int(user_id)] = fn
def unregister_phone_local_runner(user_id: int) -> None: _PHONE_LOCAL_RUNNERS.pop(int(user_id), None)
def register_progress_emitter(user_id: int, fn: Callable[[str], Awaitable[None]]) -> None: _PROGRESS_EMITTERS[int(user_id)] = fn
def unregister_progress_emitter(user_id: int) -> None: _PROGRESS_EMITTERS.pop(int(user_id), None)
def is_autonomous_task_active(user_id: int) -> bool:
    return int(user_id) in _ACTIVE_TASK_USERS
def request_abort_autonomous_task(user_id: int) -> None:
    ev = _ABORT_EVENTS.get(int(user_id))
    if ev is not None: ev.set()
def inject_user_steering(user_id: int, text: str) -> str:
    """Inject a live mid-task correction/hint from the user; returns 'abort' | 'steered' | 'idle'."""
    uid = int(user_id)
    clean = (text or "").strip()
    if not clean or uid not in _ACTIVE_TASK_USERS:
        return "idle"
    low = clean.strip(" .،,!؟?…").lower()
    if low in (
        "stop", "cancel", "abort", "وقف", "وقّف", "الغي", "ألغي", "كفاية", "استوب", "بلاش",
        "خلاص وقف", "وقف خلاص", "الغي الامر", "ألغي الأمر", "سيبه خلاص", "استنى وقف",
    ):
        request_abort_autonomous_task(uid)
        return "abort"
    _STEERING_QUEUES.setdefault(uid, []).append(clean[:300])
    return "steered"
def _drain_steering(user_id: int) -> list[str]:
    q = _STEERING_QUEUES.get(int(user_id))
    if not q:
        return []
    out = list(q)
    q.clear()
    return out
def _fresh_abort_event(user_id: int) -> asyncio.Event:
    uid = int(user_id)
    _STEERING_QUEUES.pop(uid, None)
    ev = asyncio.Event(); _ABORT_EVENTS[uid] = ev; return ev


async def _emit_progress(user_id: int, text: str) -> None:
    fn = _PROGRESS_EMITTERS.get(int(user_id))
    if fn is not None:
        try: await fn((text or "")[:54])
        except Exception: pass


async def run_autonomous_mobile_task(
    user_id: int, goal: str, *, app_name: str = "", max_steps: int = 14, budget_sec: float = 75.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Android app via Accessibility."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الموبايل."
    from core.limiter import check_user_daily_quota
    ok_q, q_msg = check_user_daily_quota(user_id, kind="autonomous", consume=True)
    if not ok_q:
        return False, q_msg
    from phone.android_bridge import send_command_to_phone
    local_ph = _PHONE_LOCAL_RUNNERS.get(int(user_id))

    async def _phone_dispatch(uid: int, action: str, params: dict[str, Any], timeout_sec: float = 12.0) -> tuple[bool, str]:
        if local_ph is not None:
            ok_l, msg_l = await local_ph(action, params, min(timeout_sec, 4.0))
            if ok_l or "انتهت مهلة" not in (msg_l or ""):
                return ok_l, msg_l
        return await send_command_to_phone(uid, action, params, timeout_sec=timeout_sec)

    trace = ControlTrace(platform="Android", goal=clean_goal)
    abort_ev = _fresh_abort_event(user_id)
    _ACTIVE_TASK_USERS.add(int(user_id))
    history: list[str] = []
    try:
        return await _run_autonomous_mobile_task_inner(
            user_id=user_id, clean_goal=clean_goal, app_name=app_name,
            max_steps=max_steps, budget_sec=budget_sec,
            send_command_to_phone=_phone_dispatch,
            trace=trace, abort_ev=abort_ev, history=history,
        )
    finally:
        _ACTIVE_TASK_USERS.discard(int(user_id))
        _STEERING_QUEUES.pop(int(user_id), None)


async def _run_autonomous_mobile_task_inner(
    *, user_id: int, clean_goal: str, app_name: str, max_steps: int, budget_sec: float,
    send_command_to_phone: Any, trace: ControlTrace, abort_ev: asyncio.Event, history: list[str],
) -> tuple[bool, str]:

    if not (app_name or "").strip():
        instant = match_instant_command(clean_goal, "Android")
        if instant is not None:
            trace.fast_path_tier = "instant"
            trace.mark_first_action()
            ok_i, res_i = await send_command_to_phone(
                user_id, "screen_automate", {"steps_json": json.dumps(instant[0], ensure_ascii=False)}, timeout_sec=10.0
            )
            if ok_i:
                trace.finish(TaskState.COMPLETED, instant[1])
                return True, f"{instant[1]} ✅"
            if "ACCESSIBILITY_REQUIRED" in res_i:
                trace.finish(TaskState.FAILED, res_i)
                return False, res_i

    prefetched_screen = ""
    if (app_name or "").strip():
        target_app = app_name.strip()
        await _emit_progress(user_id, f"بفتح {target_app}...")
        want_open_only = is_open_only_goal(clean_goal, target_app)
        trace.mark_first_action()
        ok_open, open_msg = await _open_app_smart(user_id, target_app, also_read=(not want_open_only))
        if not ok_open:
            fallback_url = _resolve_site_fallback_url(target_app)
            if fallback_url:
                ok_u, msg_u = await send_command_to_phone(user_id, "open_url", {"url": fallback_url}, timeout_sec=10.0)
                if ok_u:
                    ok_open, open_msg = True, msg_u
                    history.append(f"Opened website on mobile: {fallback_url}")
                    await asyncio.sleep(0.7)
            if not ok_open:
                trace.finish(TaskState.FAILED, open_msg)
                return False, open_msg or f"تعذر فتح {target_app} على الموبايل."
        else:
            history.append(f"Opened mobile app: {target_app}")
            if "ELEMENTS:" in (open_msg or ""):
                prefetched_screen = open_msg
        if want_open_only:
            await _emit_progress(user_id, "")
            trace.finish(TaskState.COMPLETED, f"Opened {target_app}")
            return True, f"تم فتح {target_app} ✅"
        await _emit_progress(user_id, "بقرأ الشاشة...")

    async def _read_mobile() -> tuple[bool, str]:
        trace.device_rtts += 1
        return await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=12.0)

    async def _auto_mobile(steps_json: str) -> tuple[bool, str]:
        trace.device_rtts += 1
        return await send_command_to_phone(user_id, "screen_automate", {"steps_json": steps_json}, timeout_sec=16.0)

    async def _cap_mobile() -> tuple[bool, str, str, tuple[int, int]]:
        trace.device_rtts += 1
        ok_c, msg_c = await send_command_to_phone(user_id, "screen_capture", {}, timeout_sec=3.5)
        return _parse_mobile_screenshot(msg_c) if ok_c else (False, "", "image/jpeg", (0, 0))

    if prefetched_screen:
        ok_read, screen_text = True, prefetched_screen
    else:
        ok_read, screen_text = await wait_until_settled(
            _read_mobile, "APP: ai.vora.a3mely" if (app_name or "").strip() else "", abort_ev, max_wait_sec=1.2
        )
    if not ok_read or "ACCESSIBILITY_REQUIRED" in screen_text:
        await _emit_progress(user_id, "")
        trace.finish(TaskState.FAILED, screen_text)
        return False, screen_text or "تعذر قراءة شاشة الموبايل."

    async def _open_mobile(target: str) -> tuple[bool, str]:
        if target.lower().startswith(("http://", "https://", "market://", "geo:", "tel:", "sms:", "mailto:", "spotify:", "whatsapp:", "tg:")):
            return await send_command_to_phone(user_id, "open_uri", {"uri": target}, timeout_sec=10.0)
        return await _open_app_smart(user_id, target)

    ok_final, msg_final, final_state = await run_streaming_ui_loop(
        platform="Android", goal=clean_goal, read_fn=_read_mobile, automate_fn=_auto_mobile,
        capture_fn=_cap_mobile, open_fn=_open_mobile, emit_progress=lambda t: _emit_progress(user_id, t),
        decide_sync_fn=decide_next_ui_action_sync, stream_chunks_fn=stream_next_ui_action_chunks,
        use_sync_decider=(decide_next_ui_action_sync is not _ORIG_DECIDE_SYNC),
        initial_screen=screen_text, history=history, abort_ev=abort_ev, trace=trace,
        max_steps=max_steps, budget_sec=budget_sec, drain_steering_fn=lambda: _drain_steering(user_id),
    )
    await _emit_progress(user_id, "")
    trace.finish(final_state, msg_final)
    return ok_final, msg_final


async def run_autonomous_pc_task(
    user_id: int, goal: str, *, app_name: str = "", max_steps: int = 14, budget_sec: float = 75.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Windows PC app via UI Automation."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الكمبيوتر."
    from core.limiter import check_user_daily_quota
    ok_q, q_msg = check_user_daily_quota(user_id, kind="autonomous", consume=True)
    if not ok_q:
        return False, q_msg
    from pc.pc_bridge import send_command_to_pc

    trace = ControlTrace(platform="Windows Desktop (UIA)", goal=clean_goal)
    local_pc = _PC_LOCAL_RUNNERS.get(int(user_id))

    async def _pc_exec(act_name: str, params: dict[str, Any], timeout_sec: float) -> tuple[bool, str, dict[str, Any]]:
        trace.device_rtts += 1
        if local_pc is not None:
            return await local_pc(act_name, params, timeout_sec)
        ok_r, msg_r, pay_r = await send_command_to_pc(user_id, act_name, params, timeout_sec=timeout_sec)
        return ok_r, msg_r, pay_r if isinstance(pay_r, dict) else {}

    abort_ev = _fresh_abort_event(user_id)
    history: list[str] = []
    inline_frame: list[str] = ["", "image/jpeg"]

    if not (app_name or "").strip():
        instant = match_instant_command(clean_goal, "Windows Desktop (UIA)")
        if instant is not None:
            trace.fast_path_tier = "instant"
            trace.mark_first_action()
            ok_i, _, _ = await _pc_exec(
                "ui_automate", {"steps_json": json.dumps(instant[0], ensure_ascii=False), "include_screenshot": False}, 8.0
            )
            if ok_i:
                trace.finish(TaskState.COMPLETED, instant[1])
                return True, f"{instant[1]} ✅"

    if (app_name or "").strip():
        target_app = app_name.strip()
        await _emit_progress(user_id, f"بفتح {target_app}...")
        trace.mark_first_action()
        ok_open, open_msg, _ = await _pc_exec("app_launch", {"query": target_app, "app_name": target_app}, 10.0)
        if not ok_open:
            fallback_url = _resolve_site_fallback_url(target_app)
            if fallback_url:
                ok_u, msg_u, _ = await _pc_exec("web_open", {"url": fallback_url}, 10.0)
                if ok_u:
                    ok_open, open_msg = True, msg_u
                    history.append(f"Opened website in browser: {fallback_url}")
                    await asyncio.sleep(1.0)
            if not ok_open:
                trace.finish(TaskState.FAILED, open_msg)
                return False, open_msg or f"تعذر فتح {target_app} على الكمبيوتر."
        else:
            history.append(f"Opened Windows app: {target_app}")
        if is_open_only_goal(clean_goal, target_app):
            await _emit_progress(user_id, "")
            trace.finish(TaskState.COMPLETED, f"Opened {target_app}")
            return True, f"تم فتح {target_app} ✅"

    def _stash_inline(pay: dict[str, Any]) -> None:
        b64 = str((pay or {}).get("image_b64") or "").strip()
        if b64:
            inline_frame[0], inline_frame[1] = b64, str((pay or {}).get("mime") or "image/jpeg")

    async def _read_pc() -> tuple[bool, str]:
        ok, msg, pay = await _pc_exec("ui_read", {"include_screenshot": True}, 10.0)
        _stash_inline(pay)
        return ok, msg

    async def _auto_pc(steps_json: str) -> tuple[bool, str]:
        ok, msg, pay = await _pc_exec("ui_automate", {"steps_json": steps_json, "include_screenshot": True}, 16.0)
        _stash_inline(pay)
        return ok, msg

    async def _cap_pc() -> tuple[bool, str, str, tuple[int, int]]:
        if inline_frame[0]:
            b64, mime = inline_frame[0], inline_frame[1]
            inline_frame[0] = ""
            return True, b64, mime, (1000, 1000)
        ok_c, _, payload = await _pc_exec("capture_screen", {"quality": 62, "max_width": 1280}, 8.0)
        b64 = str((payload or {}).get("image_b64") or "").strip()
        return bool(ok_c and b64), b64, str((payload or {}).get("mime") or "image/jpeg"), (1000, 1000)

    async def _open_pc(target: str) -> tuple[bool, str]:
        if target.startswith(("http://", "https://")):
            ok_u, msg_u, _ = await _pc_exec("web_open", {"url": target}, 10.0)
            return ok_u, msg_u
        ok_a, msg_a, _ = await _pc_exec("app_launch", {"query": target, "app_name": target}, 10.0)
        if not ok_a:
            fb_url = _resolve_site_fallback_url(target)
            if fb_url:
                ok_u, msg_u, _ = await _pc_exec("web_open", {"url": fb_url}, 10.0)
                return ok_u, msg_u
        return ok_a, msg_a

    ok_read, screen_text = await wait_until_settled(_read_pc, "", abort_ev, max_wait_sec=1.6, poll_interval_sec=0.14)
    if not ok_read:
        trace.finish(TaskState.FAILED, screen_text)
        return False, screen_text or "تعذر قراءة عناصر النافذة على الكمبيوتر."

    _ACTIVE_TASK_USERS.add(int(user_id))
    try:
        ok_final, msg_final, final_state = await run_streaming_ui_loop(
            platform="Windows Desktop (UIA)", goal=clean_goal, read_fn=_read_pc, automate_fn=_auto_pc,
            capture_fn=_cap_pc, open_fn=_open_pc, emit_progress=lambda t: _emit_progress(user_id, t),
            decide_sync_fn=decide_next_ui_action_sync, stream_chunks_fn=stream_next_ui_action_chunks,
            use_sync_decider=(decide_next_ui_action_sync is not _ORIG_DECIDE_SYNC),
            initial_screen=screen_text, history=history, abort_ev=abort_ev, trace=trace,
            max_steps=max_steps, budget_sec=budget_sec, drain_steering_fn=lambda: _drain_steering(user_id),
        )
    finally:
        _ACTIVE_TASK_USERS.discard(int(user_id))
        _STEERING_QUEUES.pop(int(user_id), None)
    await _emit_progress(user_id, "")
    trace.finish(final_state, msg_final)
    return ok_final, msg_final
