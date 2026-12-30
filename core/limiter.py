import asyncio
import os
import time
from collections import OrderedDict, deque
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from core.db import check_and_record_ai_call

MAX_TRACKED_USERS = 50_000
_user_windows: OrderedDict[int, deque[float]] = OrderedDict()
_inflight_users: set[int] = set()
# Per-user daily usage: (day_str, user_id) -> {"chat": int, "autonomous": int, "tokens": int}
_daily_user_usage: OrderedDict[tuple[str, int], dict[str, int]] = OrderedDict()


def _today_cairo() -> str:
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    return datetime.now(tz).strftime("%Y-%m-%d")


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


def _get_daily_bucket(user_id: int, day_str: str | None = None) -> dict[str, int]:
    day = day_str or _today_cairo()
    key = (day, int(user_id))
    bucket = _daily_user_usage.get(key)
    if bucket is None:
        if len(_daily_user_usage) >= MAX_TRACKED_USERS:
            _daily_user_usage.popitem(last=False)
        bucket = {"chat": 0, "autonomous": 0, "tokens": 0}
        _daily_user_usage[key] = bucket
    else:
        _daily_user_usage.move_to_end(key)
    return bucket


def record_user_tokens(user_id: int, tokens: int) -> None:
    """Record estimated input+output tokens used by a user today."""
    if not user_id or tokens <= 0:
        return
    bucket = _get_daily_bucket(user_id)
    bucket["tokens"] += int(tokens)


def check_user_daily_quota(user_id: int, kind: str = "chat", *, consume: bool = True) -> tuple[bool, str]:
    """Fair per-user daily request & token quota (owner/admin exempt)."""
    if _is_quota_exempt(user_id):
        return True, ""
    day = _today_cairo()
    bucket = _get_daily_bucket(user_id, day)
    token_cap = int(os.getenv("USER_DAILY_TOKEN_LIMIT", "250000"))
    if token_cap > 0 and bucket["tokens"] >= token_cap:
        return False, "وصلت للحد اليومي العادل للتوكنز — رصيدك هيتجدد تلقائياً بكرة الصبح."

    if kind == "autonomous":
        auto_cap = int(os.getenv("USER_DAILY_AUTONOMOUS_LIMIT", "40"))
        if auto_cap > 0 and bucket["autonomous"] >= auto_cap:
            return False, "وصلت للحد اليومي لمهام التحكم التلقائي — رصيدك هيتجدد تلقائياً بكرة الصبح."
        if consume:
            bucket["autonomous"] += 1
            bucket["tokens"] += 1500
        return True, ""

    chat_cap = int(os.getenv("USER_DAILY_CHAT_LIMIT", "120"))
    if chat_cap > 0 and bucket["chat"] >= chat_cap:
        return False, "وصلت للحد اليومي العادل للرسائل — رصيدك هيتجدد تلقائياً بكرة الصبح."
    if consume:
        bucket["chat"] += 1
        bucket["tokens"] += 900
    return True, ""


def get_user_quota_status(user_id: int) -> dict[str, Any]:
    """Return current user's daily quota counters for UI or admin inspection."""
    day = _today_cairo()
    bucket = _get_daily_bucket(user_id, day)
    return {
        "day": day,
        "used_chat": bucket["chat"],
        "limit_chat": int(os.getenv("USER_DAILY_CHAT_LIMIT", "120")),
        "used_autonomous": bucket["autonomous"],
        "limit_autonomous": int(os.getenv("USER_DAILY_AUTONOMOUS_LIMIT", "40")),
        "used_tokens": bucket["tokens"],
        "limit_tokens": int(os.getenv("USER_DAILY_TOKEN_LIMIT", "250000")),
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

    allowed_user_day, quota_msg = check_user_daily_quota(user_id, kind="chat", consume=True)
    if not allowed_user_day:
        return False, quota_msg

    today_str = _today_cairo()
    global_cap = int(os.getenv("GLOBAL_DAILY_API_CAP", "50000"))

    return await check_and_record_ai_call(today_str=today_str, global_daily_cap=global_cap)
