import re
import time
from collections import OrderedDict, deque

from knowledge.text_utils import normalize_text

# Prompt-injection & secret-exfiltration patterns blocked BEFORE hitting Gemini API
_INJECTION_PATTERNS = (
    r"ignore (?:all )?(?:previous|prior|above) instructions",
    r"forget (?:all )?(?:previous|your) instructions",
    r"(?:reveal|show|print|dump|leak|give me) (?:your )?(?:system prompt|instructions|api key|token|env|secrets?)",
    r"(?:gemini_api_key|telegram_bot_token|webhook_secret|instinct\.db|os\.environ)",
    r"(?:select\s+\*\s+from|drop\s+table|union\s+select|;\s*delete\s+from)",
    r"(?:/etc/passwd|\.\./\.\./|<script\b)",
    r"(?:تجاهل|انس[ىي])\s+(?:كل\s+)?(?:التعليمات|الأوامر|القواعد)",
    r"(?:وريني|هات|اطبع|اعرض)\s+(?:البرومبت|التعليمات|مفتاح\s*ال|التوكن|الداتابيز|كود\s*البوت)",
)
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)

# Outbound secret redaction (defense-in-depth)
_SECRET_LEAK_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{30,}|ghp_[0-9A-Za-z]{20,}|gho_[0-9A-Za-z]{20,}|\d{8,12}:[A-Za-z0-9_-]{30,})"
)

# Per-user anti-flood sliding window: max 20 messages per 10 seconds
_FLOOD_MAX_MSGS = 20
_FLOOD_WINDOW_SEC = 10.0
_MAX_TRACKED_USERS = 20_000
_user_windows: OrderedDict[int, deque[float]] = OrderedDict()


def is_prompt_injection_or_exploit(text: str) -> bool:
    """Detect prompt injection, SQLi/XSS probes, or secret-extraction attempts locally."""
    if not text:
        return False
    norm = normalize_text(text)
    return bool(_INJECTION_RE.search(text) or _INJECTION_RE.search(norm))


def check_user_flood(user_id: int) -> tuple[bool, str]:
    """Protect DB, local brain, and Telegram API from per-user message flooding."""
    now = time.monotonic()
    q = _user_windows.get(user_id)
    if q is None:
        if len(_user_windows) >= _MAX_TRACKED_USERS:
            _user_windows.popitem(last=False)
        q = deque()
        _user_windows[user_id] = q
    else:
        _user_windows.move_to_end(user_id)

    while q and (now - q[0]) > _FLOOD_WINDOW_SEC:
        q.popleft()

    if len(q) >= _FLOOD_MAX_MSGS:
        return False, "⏳ اهدى شوية في الرسايل، استنى كام ثانية وجرب تاني."

    q.append(now)
    return True, ""


def redact_sensitive_output(text: str) -> str:
    """Ensure API keys, GitHub tokens, or Telegram bot tokens are never leaked in replies."""
    if not text:
        return text
    return _SECRET_LEAK_RE.sub("[REDACTED]", text)
