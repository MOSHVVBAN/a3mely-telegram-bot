"""Small, focused filters separating real Android app launches from in-app/chat/profile requests."""
import re

NON_APP_OPEN_WORDS = (
    "لينك",
    "موقع",
    "جوجل ميت",
    "موبايل",
    "الموبايل",
    "الفون",
    "التليفون",
    "الشاشه",
    "الشاشة",
    "قفل",
    "وضع",
    "شات",
    "محادثه",
    "محادثة",
    "رساله",
    "رسالة",
    "رسايل",
    "بروفايل",
    "صفحه",
    "صفحة",
    "حساب",
    "اكونت",
    "بوست",
    "منشور",
    "ستوري",
    "فيديو",
    "صوره",
    "صورة",
    "صور",
    "مكالمه",
    "مكالمة",
    "كومنت",
    "تعليق",
    "جروب",
    "قناه",
    "قناة",
    "ملف",
    "بحث",
    "البحث",
    "chat",
    "message",
    "profile",
    "post",
    "story",
)

_CHAT_PHONE_RE = re.compile(
    r"(?:شات|محادث[هة]|واتس(?:اب)?)\s+(?:رقم\s+)?(\+?\d{10,15})"
)

_EXPLICIT_APP_CUES = (
    "تطبيق ",
    "برنامج ",
    "لعبه ",
    "لعبة ",
    "علي الموبايل",
    "على الموبايل",
    "في الموبايل",
    "جوجل بلاي",
    "بلاي ستور",
    "google play",
    "play store",
)


def has_explicit_app_cue(norm_text: str) -> bool:
    """Return True only when the user explicitly mentioned an app/game/Play Store/phone."""
    low = (norm_text or "").strip().lower()
    return any(cue in low for cue in _EXPLICIT_APP_CUES)


_ACTION_FOLLOWUP_PREFIXES = (
    "قدم",
    "قدمل",
    "ابعت",
    "ارسل",
    "ادخل",
    "افتح",
    "عدل",
    "احفظ",
    "سجل",
    "اضف",
    "ضيف",
    "امسح",
    "احذف",
    "نفذ",
    "كمل",
    "يلا",
    "ابدا",
    "شوفلي",
    "شوف ",
)


def is_contextual_action_followup(norm_text: str) -> bool:
    """Return True for action/follow-up commands that need live chat context instead of static KB cache."""
    low = (norm_text or "").strip().lower()
    if not low:
        return False
    if len(low.split()) <= 5 and any(low.startswith(p) for p in _ACTION_FOLLOWUP_PREFIXES):
        return True
    return False


def is_non_app_open_target(app_key: str) -> bool:
    """Return True if the phrase refers to an in-app item (chat/profile/post) or phone state, NOT an app."""
    low = (app_key or "").strip().lower()
    if not low or "http://" in low or "https://" in low or "www." in low:
        return True
    tokens = set(low.split())
    for word in NON_APP_OPEN_WORDS:
        if word in tokens or word in low:
            return True
    return False


def extract_whatsapp_phone_from_chat_cmd(raw_text: str) -> str | None:
    """If the user says 'افتح شات 01012345678', return the phone number to open WhatsApp directly."""
    m = _CHAT_PHONE_RE.search(raw_text or "")
    return m.group(1) if m else None
