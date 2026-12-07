import asyncio
import os
import time
from collections import OrderedDict, deque
from datetime import datetime
from zoneinfo import ZoneInfo

from core.db import check_and_record_ai_call

MAX_TRACKED_USERS = 50_000
_user_windows: OrderedDict[int, deque[float]] = OrderedDict()
_inflight_users: set[int] = set()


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

    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    global_cap = int(os.getenv("GLOBAL_DAILY_API_CAP", "50000"))

    return await check_and_record_ai_call(today_str=today_str, global_daily_cap=global_cap)
