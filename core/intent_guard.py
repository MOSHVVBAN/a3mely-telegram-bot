"""Smart Question & Hypothetical Guard for `core/local_brain.py`.
Prevents side-effect actions (expenses, tasks, alarms, phone commands, routines)
from firing accidentally when the user is asking a question or chatting naturally."""
import re

_QUESTION_STARTERS = (
    "هل ",
    "ازاي ",
    "كيف ",
    "ليه ",
    "امتي ",
    "متي ",
    "فين ",
    "مين ",
    "هو لو ",
    "لو ",
    "تفتكر ",
    "ايه رايك",
    "رايك ايه",
    "ممكن تشرح",
    "يعني ايه",
    "معني ",
    "ما هو ",
    "ما هي ",
)

_QUESTION_CUES = (
    "كام",
    "بكام",
    "قد ايه",
    "المفروض",
    "كل واحد",
    "نصيب",
    "ازاي",
    "ليه",
    "هل ",
    "تفتكر",
    "رايك",
)

_IMPERATIVE_EXPLICIT = re.compile(
    r"^(?:سجل|ضيف|اضف|اعمل|افتح|اقفل|شغل|وقف|رن|صور|ابعت|احذف|امسح|ذكرني|فكرني|صحيني|نبهني)\b"
)


def is_conversational_question(raw_text: str, norm_text: str) -> bool:
    """Return True if the message is a question, hypothetical, or casual chat
    rather than a direct command to execute a side-effect action."""
    if _IMPERATIVE_EXPLICIT.search(norm_text):
        # Even if it starts with a verb, a trailing question mark or "ازاي/ليه/كام" indicates a question
        if "؟" not in raw_text and "?" not in raw_text and not any(q in norm_text for q in ("كام", "ازاي", "ليه", "المفروض")):
            return False

    if "؟" in raw_text or "?" in raw_text:
        return True

    if any(norm_text.startswith(s) for s in _QUESTION_STARTERS):
        return True

    if any(q in norm_text for q in _QUESTION_CUES):
        return True

    return False
