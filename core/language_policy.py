"""Context-Aware Language Policy & Anti-Drift Guard for A3MELY.

Intelligently decides the right response language based on *context* rather than blindly
copying the previous message or getting hijacked by English tool outputs/profiles:
- Explicit user request ("اشرح بالعربي" / "in English") ALWAYS wins.
- Normal Arabic chat (even full of English tech terms like Python/FastAPI/WordPress/URLs)
  ALWAYS replies in natural Arabic — never drifts into English.
- English exams / quizzes / academic questions / coding problems (without an Arabic
  explanation request) are answered in English so the answer is directly usable.
- Explicit English deliverables (e.g. "اكتبلي عرض بالإنجليزي" / "cover letter") allow English output.
- Post-response anti-drift guard detects accidental English replies on Arabic turns so the
  agent rewrites them cleanly into Arabic before sending to Telegram.
"""
from __future__ import annotations

import re

from knowledge.text_utils import normalize_text

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|`[^`\n]+`")
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")

_EXPLICIT_ARABIC_CUES = (
    "بالعربي",
    "بالعربيه",
    "عربي",
    "للعربي",
    "للعربيه",
    "اشرح بالعربي",
    "اشرحلي بالعربي",
    "اشرحها بالعربي",
    "وضح بالعربي",
    "وضحلي بالعربي",
    "ترجم للعربي",
    "ترجمها عربي",
    "رد بالعربي",
    "اتكلم عربي",
    "in arabic",
    "explain in arabic",
    "reply in arabic",
    "answer in arabic",
    "arabic please",
)

_EXPLICIT_ENGLISH_CUES = (
    "بالانجليزي",
    "بالانجليزيه",
    "بالانجلش",
    "انجليزي",
    "انجلش",
    "للانجليزي",
    "للانجليزيه",
    "اكتب بالانجليزي",
    "رد بالانجليزي",
    "جاوب بالانجليزي",
    "اشرح بالانجليزي",
    "ترجم للانجليزي",
    "ترجمها انجليزي",
    "in english",
    "write in english",
    "reply in english",
    "answer in english",
    "explain in english",
    "english please",
)

# Phrases that explicitly request an Arabic explanation (distinguished from bare mentions of "عربي" as a topic!)
_STRONG_ARABIC_REQUEST_CUES = (
    "بالعربي",
    "بالعربيه",
    "للعربي",
    "للعربيه",
    "اتكلم عربي",
    "رد عربي",
    "اشرح عربي",
    "اشرحلي عربي",
    "ترجم عربي",
    "ترجمها عربي",
    "in arabic",
    "explain in arabic",
    "reply in arabic",
    "answer in arabic",
    "arabic please",
)

_STRONG_ENGLISH_REQUEST_CUES = (
    "بالانجليزي",
    "بالانجليزيه",
    "بالانجلش",
    "للانجليزي",
    "للانجليزيه",
    "اتكلم انجليزي",
    "اتكلم انجلش",
    "رد انجليزي",
    "جاوب انجليزي",
    "ترجم انجليزي",
    "ترجمها انجليزي",
    "in english",
    "write in english",
    "reply in english",
    "answer in english",
    "explain in english",
    "english please",
)

_ENGLISH_DELIVERABLE_CUES = (
    "cover letter",
    "upwork proposal",
    "english email",
    "english cv",
    "english resume",
    "كفر ليتر",
    "ايميل بالانجليزي",
    "عرض بالانجليزي",
    "سي في بالانجليزي",
)

_ENGLISH_EXAM_CUES = (
    "which of the following",
    "choose the correct",
    "true or false",
    "multiple choice",
    "select the correct",
    "fill in the blank",
    "what is the output",
    "what is the time complexity",
    "prove that",
    "solve for",
    "calculate the",
    "define ",
    "explain the difference between",
    "compare and contrast",
    "a)",
    "b)",
    "c)",
    "d)",
)


def _strip_urls_and_code(text: str) -> str:
    cleaned = _CODE_BLOCK_RE.sub(" ", text or "")
    cleaned = _URL_RE.sub(" ", cleaned)
    return cleaned


def _count_scripts(text: str) -> tuple[int, int]:
    """Return `(arabic_chars, latin_chars)` ignoring URLs and code blocks."""
    cleaned = _strip_urls_and_code(text)
    return len(_ARABIC_CHAR_RE.findall(cleaned)), len(_LATIN_CHAR_RE.findall(cleaned))


def resolve_target_language(
    user_message: str,
    has_image: bool = False,
    stored_dialect: str = "ar_eg",
) -> dict:
    """Decide the smart contextual target language for this turn.

    Returns:
        {
            "target": "ar" | "en" | "en_deliverable" | "context_auto",
            "reason": str,
            "prompt_directive": str,
        }
    """
    raw = (user_message or "").strip()
    norm = normalize_text(raw)
    low = raw.lower()
    ar_chars, en_chars = _count_scripts(raw)

    # 1. Explicit Arabic request ALWAYS wins (e.g. "اشرح السؤال ده بالعربي" on an English exam)
    if any(c in norm for c in _STRONG_ARABIC_REQUEST_CUES) or any(c in low for c in ("in arabic", "explain in arabic", "reply in arabic", "answer in arabic")):
        return {
            "target": "ar",
            "reason": "explicit_arabic",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: ARABIC (EXPLICIT USER REQUEST). "
                "Explain and reply clearly in natural Arabic. Keep essential English technical/exam terms in parentheses where helpful."
            ),
        }

    # 2. Explicit English request or English deliverable (e.g. "اكتب الإيميل بالإنجليزي", "cover letter")
    if any(c in norm for c in _STRONG_ENGLISH_REQUEST_CUES) or any(c in low for c in ("in english", "write in english", "reply in english", "answer in english")):
        return {
            "target": "en",
            "reason": "explicit_english",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: ENGLISH (EXPLICIT USER REQUEST). "
                "Reply clearly and accurately in English."
            ),
        }

    if any(c in low or c in norm for c in _ENGLISH_DELIVERABLE_CUES):
        return {
            "target": "en_deliverable",
            "reason": "english_deliverable",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: Write the requested English deliverable (email/cover letter/proposal) in natural English, "
                "with any brief framing note in Arabic if the user spoke Arabic."
            ),
        }

    # 3. English exam / academic question detection (even if preceded by a tiny Arabic wrapper like "حل ده:")
    is_english_exam = (
        en_chars >= 25
        and (
            sum(1 for cue in _ENGLISH_EXAM_CUES if cue in low) >= 1
            or (en_chars > ar_chars * 3 and any(q in low for q in ("?", "question", "exam", "quiz", "mcq", "solve", "find the")))
        )
    )
    if is_english_exam:
        return {
            "target": "en",
            "reason": "english_exam_question",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: ENGLISH (English exam/academic question detected). "
                "Answer directly in clear, exam-ready English because the question is in English and the user did NOT ask for an Arabic explanation."
            ),
        }

    # 4. Image-only or minimal-caption image: let vision context decide smartly!
    if has_image and ar_chars < 6 and en_chars < 15:
        return {
            "target": "context_auto",
            "reason": "image_context_auto",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: CONTEXT-AWARE (Image attached). "
                "If the image is an English exam/quiz/homework question, answer in English (exam-ready). "
                "Otherwise (Arabic image, receipt, schedule, general photo), reply in natural Arabic."
            ),
        }

    # 5. Normal Arabic message (even when mentioning English tech names like Python, FastAPI, WordPress, Mostaql, GitHub!)
    if ar_chars >= 4 and (en_chars == 0 or ar_chars >= en_chars * 0.25):
        return {
            "target": "ar",
            "reason": "arabic_message",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: ARABIC (MANDATORY). "
                "The user wrote in Arabic and did NOT ask for English — you MUST write your ENTIRE reply in natural Arabic "
                "(matching their Egyptian Arabic or clean Arabic tone), EVEN IF tool outputs, user profiles, or technical keywords are in English! "
                "Keep technical names (Python, FastAPI, WordPress, React, URLs) inline inside Arabic sentences."
            ),
        }

    # 6. Pure / overwhelmingly English normal message
    if en_chars >= 6 and ar_chars < 4:
        return {
            "target": "en",
            "reason": "english_message",
            "prompt_directive": (
                "TARGET LANGUAGE FOR THIS TURN: ENGLISH. "
                "The user wrote in English — reply clearly in natural English."
            ),
        }

    # 7. Ultra-short / numeric / emoji / URL-only follow-up -> prefer Arabic by default unless user is purely English
    if stored_dialect == "en" and en_chars > 0 and ar_chars == 0:
        return {
            "target": "en",
            "reason": "short_followup_en",
            "prompt_directive": "TARGET LANGUAGE FOR THIS TURN: ENGLISH (matching user's active English context).",
        }
    return {
        "target": "ar",
        "reason": "default_arabic",
        "prompt_directive": (
            "TARGET LANGUAGE FOR THIS TURN: ARABIC (DEFAULT). "
            "Reply naturally in Arabic unless the task itself is an English exam/academic question."
        ),
    }


_ENGLISH_PROSE_RUN_RE = re.compile(r"(?:\b[A-Za-z]{2,}\b[\s,:;'-]+){6,}\b[A-Za-z]{2,}\b")

_LINK_REQUEST_CUES: tuple[str, ...] = (
    "لينك", "لينكات", "رابط", "روابط", "المصدر", "المصادر", "مصدر", "مصادر",
    "موقع", "الموقع", "url", "urls", "link", "links", "source", "sources",
)


def user_explicitly_requested_links(user_message: str) -> bool:
    """Return True ONLY if the user explicitly asked for URLs, links, or clickable sources."""
    raw = (user_message or "").strip()
    if not raw:
        return False
    norm = normalize_text(raw)
    low = raw.lower()
    if "http://" in low or "https://" in low:
        return True
    return any(normalize_text(c) in norm or c in low for c in _LINK_REQUEST_CUES)


def strip_unrequested_search_urls(reply_text: str) -> str:
    """Cleanly remove unrequested raw web/RSS URLs from synthesized search replies while keeping clean formatting."""
    if not reply_text:
        return reply_text
    cleaned = re.sub(r"\s*\(\s*https?://[^\s)]+\s*\)", "", reply_text)
    cleaned = re.sub(r"\s*\[\s*https?://[^\s\]]+\s*\]", "", cleaned)
    cleaned = re.sub(r"https?://(?:news\.google\.com/rss/|www\.bing\.com/news/apiclick)[^\s)]+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*https?://\S+\s*$", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def is_unexpected_english_drift(reply_text: str, lang_decision: dict) -> bool:
    """Return True if the model accidentally replied in English (or pasted English news blocks) on an Arabic turn."""
    if not reply_text or reply_text.strip() == "__SILENT__":
        return False
    if lang_decision.get("target") != "ar":
        return False
    ar_chars, en_chars = _count_scripts(reply_text)
    # Require clear English prose drift (not just a few English tech words or URLs)
    if en_chars >= 70 and en_chars > ar_chars * 2.2:
        return True
    if ar_chars < 15 and en_chars >= 45:
        return True
    # Also catch mixed-language leaks where full English news headlines/paragraphs (>=7 consecutive words) were dumped
    stripped = _strip_urls_and_code(reply_text)
    en_runs = _ENGLISH_PROSE_RUN_RE.findall(stripped)
    if en_runs and sum(len(r) for r in en_runs) >= 75 and en_chars >= ar_chars * 0.7:
        return True
    return False
