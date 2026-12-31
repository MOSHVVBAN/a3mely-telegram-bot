import asyncio
import os
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from core.db import check_and_record_ai_call

MAX_TRACKED_USERS = 50_000
_FIVE_HOURS_SEC = 5 * 3600
_user_windows: OrderedDict[int, deque[float]] = OrderedDict()
_inflight_users: set[int] = set()
# Rolling 5-hour window per user: user_id -> {"start_ts": float, "tokens": int, "chat": int, "autonomous": int}
_window_5h_usage: OrderedDict[int, dict[str, Any]] = OrderedDict()
# ISO-week bucket per user: (week_key, user_id) -> {"tokens": int, "chat": int, "autonomous": int}
_weekly_usage: OrderedDict[tuple[str, int], dict[str, int]] = OrderedDict()


def _now_cairo() -> datetime:
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    return datetime.now(tz)


def _today_cairo() -> str:
    return _now_cairo().strftime("%Y-%m-%d")


def _iso_week_info() -> tuple[str, int, float]:
    """Return `(iso_week_key, seconds_until_next_monday_00, next_monday_epoch)` in Cairo timezone."""
    now = _now_cairo()
    iso_year, iso_week, iso_weekday = now.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"
    days_until_mon = 8 - iso_weekday
    next_mon = (now + timedelta(days=days_until_mon)).replace(hour=0, minute=0, second=0, microsecond=0)
    reset_in = max(0, int((next_mon - now).total_seconds()))
    return week_key, reset_in, next_mon.timestamp()


def _is_quota_exempt(user_id: int) -> bool:
    """Owner / Admin users are exempt from per-user fair-use caps."""
    try:
        uid = int(user_id)
        for env_name in ("OWNER_ID", "OWNER_USER_ID", "ADMIN_USER_ID"):
            raw = os.getenv(env_name, "").strip()
            if raw and int(raw) == uid:
                return True
        from core.web_telemetry_store import is_admin_user
        if is_admin_user(uid):
            return True
    except Exception:
        pass
    return False


def _get_5h_bucket(user_id: int) -> dict[str, Any]:
    uid = int(user_id)
    now_ts = time.time()
    bucket = _window_5h_usage.get(uid)
    if bucket is None or (now_ts - float(bucket.get("start_ts", 0.0))) >= _FIVE_HOURS_SEC:
        if len(_window_5h_usage) >= MAX_TRACKED_USERS and uid not in _window_5h_usage:
            _window_5h_usage.popitem(last=False)
        bucket = {"start_ts": now_ts, "tokens": 0, "chat": 0, "autonomous": 0}
        _window_5h_usage[uid] = bucket
    else:
        _window_5h_usage.move_to_end(uid)
    return bucket


def _get_weekly_bucket(user_id: int, week_key: str | None = None) -> dict[str, int]:
    wk = week_key or _iso_week_info()[0]
    key = (wk, int(user_id))
    bucket = _weekly_usage.get(key)
    if bucket is None:
        if len(_weekly_usage) >= MAX_TRACKED_USERS:
            _weekly_usage.popitem(last=False)
        bucket = {"tokens": 0, "chat": 0, "autonomous": 0}
        _weekly_usage[key] = bucket
    else:
        _weekly_usage.move_to_end(key)
    return bucket


def _format_reset_ar(seconds: int) -> str:
    sec = max(60, int(seconds))
    days = sec // 86400
    hours = (sec % 86400) // 3600
    mins = (sec % 3600) // 60
    if days > 0:
        return f"{days} يوم و {hours} س" if hours else f"{days} يوم"
    if hours > 0:
        return f"{hours} س و {mins} د" if mins else f"{hours} ساعة"
    return f"{mins} دقيقة"


def record_user_tokens(user_id: int, tokens: int) -> None:
    """Record estimated input+output tokens used by a user across both 5h and weekly windows."""
    if not user_id or tokens <= 0:
        return
    t = int(tokens)
    _get_5h_bucket(user_id)["tokens"] += t
    _get_weekly_bucket(user_id)["tokens"] += t


def _resolve_user_limits(user_id: int) -> tuple[str, int, int, int]:
    """Return `(plan, limit_5h, limit_wk, limit_auto_5h)` dynamically based on Free/Pro plan."""
    free_5h = max(1, int(os.getenv("USER_5H_TOKEN_LIMIT", "60000")))
    free_wk = max(1, int(os.getenv("USER_WEEKLY_TOKEN_LIMIT", "500000")))
    free_auto = max(1, int(os.getenv("USER_5H_AUTONOMOUS_LIMIT", "25")))
    plan = "free"
    try:
        from core.subscriptions import get_user_plan
        plan = get_user_plan(user_id)
    except Exception:
        plan = "free"
    if plan == "pro":
        pro_5h = max(free_5h, int(os.getenv("PRO_5H_TOKEN_LIMIT", str(free_5h * 5))))
        pro_wk = max(free_wk, int(os.getenv("PRO_WEEKLY_TOKEN_LIMIT", str(free_wk * 5))))
        pro_auto = max(free_auto, int(os.getenv("PRO_5H_AUTONOMOUS_LIMIT", str(free_auto * 5))))
        return "pro", pro_5h, pro_wk, pro_auto
    return "free", free_5h, free_wk, free_auto


def check_user_daily_quota(user_id: int, kind: str = "chat", *, consume: bool = True) -> tuple[bool, str]:
    """Fair per-user 5-hour rolling + weekly token & task quota (owner/admin exempt from blocking)."""
    b5 = _get_5h_bucket(user_id)
    wk, wk_reset_sec, _ = _iso_week_info()
    bw = _get_weekly_bucket(user_id, wk)
    exempt = _is_quota_exempt(user_id)

    _plan, limit_5h, limit_wk, limit_auto_5h = _resolve_user_limits(user_id)
    reset_5h_sec = max(0, int((float(b5["start_ts"]) + _FIVE_HOURS_SEC) - time.time()))

    if not exempt:
        if limit_5h > 0 and b5["tokens"] >= limit_5h:
            return False, f"وصلت لحد الـ 5 ساعات للتوكنز — رصيدك هيتجدد تلقائياً بعد {_format_reset_ar(reset_5h_sec)}."
        if limit_wk > 0 and bw["tokens"] >= limit_wk:
            return False, f"وصلت للحد الأسبوعي للتوكنز — رصيدك الأسبوعي هيتجدد بعد {_format_reset_ar(wk_reset_sec)}."
        if kind == "autonomous" and limit_auto_5h > 0 and b5["autonomous"] >= limit_auto_5h:
            return False, f"وصلت لحد مهام التحكم التلقائي خلال 5 ساعات — هيتجدد بعد {_format_reset_ar(reset_5h_sec)}."

    if consume:
        est_tokens = 1500 if kind == "autonomous" else 900
        if kind == "autonomous":
            b5["autonomous"] += 1
            bw["autonomous"] += 1
        else:
            b5["chat"] += 1
            bw["chat"] += 1
        b5["tokens"] += est_tokens
        bw["tokens"] += est_tokens
    return True, ""


def get_user_quota_status(user_id: int) -> dict[str, Any]:
    """Return user's live 5-hour rolling & weekly token quota counters, plan, expiry, and pending request."""
    b5 = _get_5h_bucket(user_id)
    wk, wk_reset_sec, wk_reset_ts = _iso_week_info()
    bw = _get_weekly_bucket(user_id, wk)

    plan, limit_5h, limit_wk, _limit_auto = _resolve_user_limits(user_id)
    used_5h = int(b5["tokens"])
    used_wk = int(bw["tokens"])

    reset_5h_ts = float(b5["start_ts"]) + _FIVE_HOURS_SEC
    reset_5h_sec = max(0, int(reset_5h_ts - time.time()))

    expires_at = None
    pending_request = None
    try:
        from core.subscriptions import get_pending_payment_request, get_user_subscription
        sub = get_user_subscription(user_id)
        plan = str(sub.get("plan") or plan)
        expires_at = sub.get("expires_at")
        pending_request = get_pending_payment_request(user_id)
    except Exception:
        pass

    return {
        "plan": plan,
        "expires_at": expires_at,
        "pending_request": pending_request,
        "window_5h": {
            "used": used_5h,
            "limit": limit_5h,
            "remaining": max(0, limit_5h - used_5h),
            "pct": min(100, round((used_5h / limit_5h) * 100, 1)),
            "reset_in_sec": reset_5h_sec,
            "reset_label": _format_reset_ar(reset_5h_sec),
            "reset_at_ts": int(reset_5h_ts),
        },
        "weekly": {
            "week": wk,
            "used": used_wk,
            "limit": limit_wk,
            "remaining": max(0, limit_wk - used_wk),
            "pct": min(100, round((used_wk / limit_wk) * 100, 1)),
            "reset_in_sec": wk_reset_sec,
            "reset_label": _format_reset_ar(wk_reset_sec),
            "reset_at_ts": int(wk_reset_ts),
        },
        "is_unlimited": _is_quota_exempt(user_id),
    }


def is_user_inflight(user_id: int) -> bool:
    return user_id in _inflight_users


def mark_inflight(user_id: int, active: bool) -> None:
    if active:
        _inflight_users.add(user_id)
    else:
        _inflight_users.discard(user_id)


def check_minute_rate_limit(user_id: int) -> tuple[bool, int]:
    """Invisible anti-spam burst limiter (default 10 msgs/min so normal users never hit it, bots get blocked)."""
    limit_per_min = int(os.getenv("USER_RATE_LIMIT_PER_MINUTE", "10"))
    now = time.monotonic()

    window = _user_windows.get(user_id)
    if window is None:
        if len(_user_windows) >= MAX_TRACKED_USERS:
            _user_windows.popitem(last=False)
        window = deque()
        _user_windows[user_id] = window
    else:
        _user_windows.move_to_end(user_id)

    while window and (now - window[0]) > 60.0:
        window.popleft()

    if len(window) >= limit_per_min:
        retry_after = max(1, int(60.0 - (now - window[0])))
        return False, retry_after

    window.append(now)
    return True, 0


async def authorize_ai_request(user_id: int) -> tuple[bool, str]:
    """Queue consecutive messages/files from the same user smoothly instead of dropping them."""
    waited = 0.0
    while is_user_inflight(user_id) and waited < 25.0:
        await asyncio.sleep(0.35)
        waited += 0.35
    if is_user_inflight(user_id):
        return False, "⏳ ثانية واحدة بخلص طلبك اللي فات الأول..."

    allowed_rate, retry_after = check_minute_rate_limit(user_id)
    if not allowed_rate:
        return False, f"🐢 استنى {retry_after} ثانية وابعت تاني."

    allowed_user_quota, quota_msg = check_user_daily_quota(user_id, kind="chat", consume=True)
    if not allowed_user_quota:
        return False, quota_msg

    today_str = _today_cairo()
    global_cap = int(os.getenv("GLOBAL_DAILY_API_CAP", "50000"))

    return await check_and_record_ai_call(today_str=today_str, global_daily_cap=global_cap)
