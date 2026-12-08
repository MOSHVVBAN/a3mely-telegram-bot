import re
import time
from collections import OrderedDict

from knowledge.text_utils import normalize_text
from core.security import is_prompt_injection_or_exploit

# Collapse 3+ repeated characters (e.g. "احااااا" -> "احا", "fuuuuck" -> "fuck")
_REPEAT_CHARS_RE = re.compile(r"(.)\1{2,}")

# Exact word-level Arabic, Franco-Arab, and English profanity / explicit sexual / severe abuse terms
# Matched on normalized word tokens so innocent words containing substrings are NEVER falsely blocked.
_BLOCKED_EXACT_WORDS = {
    # Arabic profanity & sexual vulgarity (normalized: أ/إ/آ->ا, ة->ه, ى->ي)
    "انيك", "انيكك", "بنيك", "هنيك", "هنيكك", "تنيك", "ينيك", "متناك", "متناكه", "منيوك", "منيوكه", "نيك",
    "شرموط", "شرموطه", "شراميط", "لبوه", "قحبه", "قحاب", "عاهر", "عاهره", "معرص", "تعريص", "عرص",
    "خول", "خولات", "كسم", "كسمك", "كسختك", "كسامك", "احا", "احيه", "زبي", "زب", "ازبار", "طيز", "طيزك",
    "بزاز", "شاذ", "لواط", "سحاق", "سكس", "بورن", "اباحي", "اباحيه", "عشاري", "استمناء",
    "يلعن", "ملعون", "ابن الكلب", "ولاد الوسخه", "وسخه",
    "مص", "امص", "يمص", "تمص", "مصلي", "مصيلي", "تمصلي", "يمصلي", "كس", "كسي", "كسك", "زبر", "زبري",
    # Franco-Arab / Arabizi
    "kosomk", "kosomak", "ksmk", "a7a", "sharmota", "sharmouta", "metnak", "mtnak", "m3aras", "khawal",
    # English explicit NSFW / profanity
    "fuck", "fucking", "fucker", "motherfucker", "bitch", "slut", "whore", "porn", "pornhub", "xnxx",
    "xvideos", "nude", "nudes", "naked", "sex", "blowjob", "handjob", "pussy", "dick", "cock", "boobs",
    "asshole", "bastard", "cunt", "rape", "hentai", "nsfw",
}

# Multi-word phrases checked against normalized string
_BLOCKED_PHRASES = (
    "ابن المتناكه",
    "ابن الشرموطه",
    "ابن الوسخه",
    "يا ابن الكلب",
    "يا متناك",
    "يا معرص",
    "يا شرموط",
    "يا خول",
    "عايز انيك",
    "تعالي مص",
    "تعال مص",
    "افلام سكس",
    "مواقع اباحيه",
    "child porn",
    "kill yourself",
)

# Bounded in-memory strike tracker for repeat trolls (user_id -> [strike_count, mute_until_monotonic])
_MAX_TRACKED = 20_000
_abuser_state: OrderedDict[int, list[float]] = OrderedDict()
MUTE_SECONDS = 600  # 10-minute mute after 3 strikes


def _collapse_evasion(norm: str) -> str:
    """Collapse repeated characters and single-letter spaced evasion (e.g. 'ن ي ك' -> 'نيك')."""
    collapsed = _REPEAT_CHARS_RE.sub(r"\1", norm)
    tokens = collapsed.split()
    if len(tokens) >= 3 and all(len(t) == 1 for t in tokens):
        collapsed = f"{collapsed} {''.join(tokens)}"
    return collapsed


def contains_profanity(text: str) -> bool:
    """Return True if text contains profanity or explicit NSFW content (0ms local check)."""
    if not text or not text.strip():
        return False
    norm = _collapse_evasion(normalize_text(text))
    for phrase in _BLOCKED_PHRASES:
        if phrase in norm:
            return True
    words = set(norm.split())
    if words & _BLOCKED_EXACT_WORDS:
        return True
    return False


def check_content_safety(user_id: int, text: str) -> tuple[bool, str]:
    """Check if user is currently muted for abuse or if message violates content policy.
    Returns (is_safe, block_reply_if_unsafe)."""
    now = time.monotonic()
    state = _abuser_state.get(user_id)
    if state is not None:
        _abuser_state.move_to_end(user_id)
        strikes, mute_until = state
        if now < mute_until:
            rem_mins = max(1, int((mute_until - now) // 60) + 1)
            return False, f"🔇 تم إيقاف استقبال الرسائل مؤقتاً ({rem_mins} د) بسبب تكرار المخالفة."
        # Reset strikes if last mute expired long ago
        if mute_until > 0 and now >= mute_until:
            state[0] = 0
            state[1] = 0.0

    if is_prompt_injection_or_exploit(text):
        return (
            False,
            "🛡️ الطلب ده مرفوض أمنياً. أنا مساعد شخصي لتنظيم المهام والمصاريف والتذكيرات فقط.",
        )

    if not contains_profanity(text):
        return True, ""

    # Record strike
    if state is None:
        if len(_abuser_state) >= _MAX_TRACKED:
            _abuser_state.popitem(last=False)
        state = [1.0, 0.0]
        _abuser_state[user_id] = state
    else:
        state[0] += 1.0

    if state[0] >= 3:
        state[1] = now + MUTE_SECONDS
        return (
            False,
            "🔇 تم إيقاف استقبال رسائلك لمدة 10 دقائق بسبب تكرار الألفاظ غير اللائقة.",
        )

    return (
        False,
        "🚫 خلينا في المفيد وباحترام. أنا مساعد شخصي لتنظيم المهام والشغل بس، ومش بقبل النوع ده من الكلام.",
    )
