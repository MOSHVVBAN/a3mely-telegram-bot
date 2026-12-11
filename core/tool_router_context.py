"""Conversation-context awareness for `core/tool_router.py`.
Detects anaphoric follow-ups, corrections, and numeric selections so the tool router
inherits the EXACT active domain(s) from recent chat turns instead of routing blindly,
while keeping pure chit-chat / conceptual explanations lean.
"""
from __future__ import annotations

import re
from typing import Callable, Iterable

_NUMERIC_PICK_RE = re.compile(r"^\s*(?:رقم\s*)?[1-9]\d?\s*$")

_CONTEXT_FOLLOWUP_CUES: tuple[str, ...] = (
    # Arabic corrections, retries & anaphoric pronouns
    "مبعتش", "مابعتش", "مرسلتش", "منفذتش", "بعتلك", "باعتلك",
    "ارسمها", "اشرحها", "ابعتها", "ابعته", "اعملها", "اعمله",
    "تاني", "مره تانيه", "نفسه", "نفسها", "نفس الشيء", "نفس الحاجه",
    "برضو", "كمان", "ابعتلي", "ابحث انت", "دور انت", "شوفه", "شوفها",
    "في الشات", "ف الشات", "شيله", "شيلها", "احذفه", "احذفها",
    "امسحه", "امسحها", "الغيه", "الغيها", "عدله", "عدلها",
    "اجله", "اجلها", "خليه", "خليها", "بدلها", "بدله", "غيره", "غيرها",
    "ابعتله", "ابعتلها", "رد عليه", "رد عليها", "افتحه", "افتحها",
    "اقراه", "اقراها", "هاته", "هاتها", "وريهولي", "وريهالي",
    "كمل", "كمّل", "كملها", "التاني", "التانيه", "الاول", "الاولي",
    "اول واحد", "تاني واحد", "تالت واحد", "اللي فات", "الاخير", "الاخيره",
    "لا قصدي", "انا قصدي", "مش ده", "مش دي", "زوده", "زودها", "قلله", "قللها",
    # English follow-ups / corrections
    "do it again", "try again", "send it", "delete it", "cancel it",
    "change it", "make it", "open it", "read it", "reply to", "same one",
    "the first one", "the second one", "actually", "instead", "never mind",
)

_SHORT_CORRECTION_PREFIXES: tuple[str, ...] = (
    "لا ", "لأ ", "طب ", "طيب ", "بس ", "غير ", "بدل ", "خلي ", "زود ", "قلل ",
    "و ", "وكمان ", "no ", "instead ", "make it ", "change ",
)

_PURE_CHAT_PREFIXES: tuple[str, ...] = (
    "ازيك", "عامل ايه", "عامله ايه", "اخبارك", "صباح الخير", "مساء الخير",
    "السلام عليكم", "اهلا", "مرحبا", "هاي", "هلو", "شكرا", "تسلم", "يعطيك العافيه",
    "اشرحلي", "اشرح لي", "فهمني", "يعني ايه", "ما هو", "ما هي", "ايه الفرق",
    "الفرق بين", "كيف يعمل", "ازاي بيشتغل", "ليه ",
    "hello", "hi ", "hey ", "thanks", "thank you", "explain ", "what is ", "difference between",
)


def is_context_dependent_followup(norm_text: str, raw_text: str = "") -> bool:
    """Return True when the message refers back to recent turns (pronouns, corrections, picks)."""
    norm = (norm_text or "").strip()
    if not norm:
        return False
    if _NUMERIC_PICK_RE.match(norm):
        return True
    if any(cue in norm for cue in _CONTEXT_FOLLOWUP_CUES):
        return True
    words = norm.split()
    if len(words) <= 8 and any(norm.startswith(pref) for pref in _SHORT_CORRECTION_PREFIXES):
        return True
    # Very short 1-3 word follow-ups (e.g. "الساعه 8", "بكره", "200 جنيه") that aren't greetings
    if len(words) <= 3 and not is_pure_chitchat_or_knowledge_question(norm):
        return True
    return False


def is_pure_chitchat_or_knowledge_question(norm_text: str) -> bool:
    """Return True for greetings or pure conceptual/educational questions with no tool-action intent."""
    norm = (norm_text or "").strip()
    if not norm:
        return True
    if norm in ("ازيك", "اهلا", "مرحبا", "هاي", "هلو", "شكرا", "تسلم", "تمام", "ok", "hi", "hello", "thanks"):
        return True
    return any(norm.startswith(pref) for pref in _PURE_CHAT_PREFIXES)


def extract_domains_from_history(
    recent_history: Iterable[dict] | None,
    domain_keywords: dict[str, tuple[str, ...]],
    normalize_fn: Callable[[str], str],
    *,
    max_messages: int = 4,
) -> set[str]:
    """Infer active tool domain(s) from the most recent conversation turns.
    Scans the last `max_messages` messages (weighted toward recent user messages +
    latest assistant reply) so follow-ups like 'لا خليها 8' or 'احذف التاني'
    inherit the exact right domain(s) without loading unrelated domains.
    """
    if not recent_history:
        return set()

    msgs = [m for m in recent_history if isinstance(m, dict) and str(m.get("content") or "").strip()]
    if not msgs:
        return set()

    recent_slice = msgs[-max_messages:]
    # Prefer domains found in the most recent user turns first, falling back to the last assistant turn
    user_domains: set[str] = set()
    model_domains: set[str] = set()

    for m in reversed(recent_slice):
        role = str(m.get("role") or "").lower()
        snippet = normalize_fn(str(m.get("content") or "")[:360])
        if not snippet:
            continue

        matched: set[str] = set()
        for domain, keywords in domain_keywords.items():
            if any(kw in snippet for kw in keywords):
                matched.add(domain)
        if "http://" in snippet or "https://" in snippet:
            matched.add("web")

        if role == "user":
            user_domains.update(matched)
            if user_domains:
                break
        elif not model_domains:
            model_domains.update(matched)

    inherited = user_domains or model_domains
    # Cap inherited domains to avoid bloating if an assistant reply mentioned many topics
    if len(inherited) > 3:
        # Keep the domains from the single latest turn only
        last_snippet = normalize_fn(str(recent_slice[-1].get("content") or "")[:240])
        narrowed = {
            d for d in inherited if any(kw in last_snippet for kw in domain_keywords.get(d, ()))
        }
        return narrowed or inherited
    return inherited


__all__ = [
    "extract_domains_from_history",
    "is_context_dependent_followup",
    "is_pure_chitchat_or_knowledge_question",
]
