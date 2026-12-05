import os
import time
from collections import OrderedDict, deque
from datetime import datetime
from zoneinfo import ZoneInfo

from db import check_and_consume_quota

# Bounded in-memory structures so 100k+ users never cause unbounded RAM growth
MAX_TRACKED_USERS = 50_000
_user_windows: OrderedDict[int, deque[float]] = OrderedDict()
_inflight_users: set[int] = set()

# Instant zero-token responses for common acknowledgments
ZERO_TOKEN_REPLIES: dict[str, str] = {
    "شكرا": "العفو يا بطل! تحت أمرك في أي وقت 🙌",
    "شكراً": "العفو! موجود دايماً لو احتجت أي حاجة 🙌",
    "تسلم": "حبيبي الله يسلمك! 🚀",
    "تسلم ايدك": "تسلملي! لو محتاج نرتب أي حاجة تانية قولي ✨",
    "تمام": "زي الفل! 👍 لو احتجت أي حاجة تانية ابعتلي.",
    "تمام شكرا": "العفو! يومك جميل ✨",
    "ok": "تمام! 👍",
    "thanks": "You're welcome! Anytime 🙌",
    "thank you": "Happy to help! 🚀",
}


def get_admin_ids() -> set[int]:
    raw = os.getenv("ADMIN_USER_IDS", "")
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


def check_zero_token_reply(text: str) -> str | None:
    """Return a free instant reply for trivial acknowledgments without calling Gemini."""
    normalized = " ".join(text.strip().lower().split())
    return ZERO_TOKEN_REPLIES.get(normalized)


def is_user_inflight(user_id: int) -> bool:
    return user_id in _inflight_users


def mark_inflight(user_id: int, active: bool) -> None:
    if active:
        _inflight_users.add(user_id)
    else:
        _inflight_users.discard(user_id)


def check_minute_rate_limit(user_id: int) -> tuple[bool, int]:
    """Sliding-window rate limiter per user (returns allowed, retry_after_seconds)."""
    if user_id in get_admin_ids():
        return True, 0

    limit_per_min = int(os.getenv("USER_RATE_LIMIT_PER_MINUTE", "6"))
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


async def authorize_ai_request(user_id: int, is_media: bool = False) -> tuple[bool, str]:
    """Check in-flight guard, per-minute burst limit, global daily budget, and user quota."""
    if is_user_inflight(user_id):
        return False, "⏳ ثانية واحدة بخلص طلبك اللي فات الأول..."

    allowed_rate, retry_after = check_minute_rate_limit(user_id)
    if not allowed_rate:
        return False, f"🐢 براحة شوية! استنى {retry_after} ثانية وابعت تاني."

    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    today_str = datetime.now(tz).strftime("%Y-%m-%d")

    is_admin = user_id in get_admin_ids()
    free_ai = int(os.getenv("FREE_DAILY_AI_LIMIT", "25"))
    free_media = int(os.getenv("FREE_DAILY_MEDIA_LIMIT", "5"))
    pro_ai = int(os.getenv("PRO_DAILY_AI_LIMIT", "300"))
    pro_media = int(os.getenv("PRO_DAILY_MEDIA_LIMIT", "50"))
    global_cap = int(os.getenv("GLOBAL_DAILY_API_CAP", "10000"))

    return await check_and_consume_quota(
        user_id=user_id,
        today_str=today_str,
        is_media=is_media,
        free_ai_limit=free_ai,
        free_media_limit=free_media,
        pro_ai_limit=pro_ai,
        pro_media_limit=pro_media,
        global_daily_cap=global_cap,
        is_admin=is_admin,
    )
