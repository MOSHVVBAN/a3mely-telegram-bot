"""Smart Arabic-aware Telegram chat reminder cancellation & recently-fired context helper.

Fixes real-world follow-up issues like:
  - User says "الغي التذكير ده" right after a reminder fires -> cancels any active recurring/duplicate
    reminder immediately, OR honestly confirms the one-time reminder just fired and won't repeat
    (NEVER gaslights the user with "ماكنش متسجل أصلاً"!).
  - User says "قصدي تذكير كلم احمد الغيه" -> fuzzy-matches normalized Arabic ("كلم احمد" -> "أكلم أحمد")
    and cancels ALL matching active reminders at $0 LLM cost.
"""
from __future__ import annotations

import re

from core.db import (
    cancel_reminder,
    get_recent_fired_reminders,
    get_reminder_by_id,
    get_user_active_reminders,
)
from core.nag_alarm import acknowledge_all_chat_nags
from core.scheduler import unschedule_reminder
from knowledge.text_utils import normalize_text

_CANCEL_STOPWORDS = frozenset({
    "الغي", "الغيه", "الغيهو", "الغيهولي", "الغيها", "الغى", "الغيلي", "لغي", "اللغي",
    "امسح", "امسحه", "امسحها", "امسحلي", "احذف", "احذفه", "احذفها", "احذفلي",
    "وقف", "وقفه", "وقفها", "وقفلي", "اقفل", "اقفله", "شيل", "شيله", "شيلها",
    "بلاش", "كسل", "كنسل", "تذكير", "التذكير", "تذكيرات", "التذكيرات", "تنبيه", "التنبيه",
    "قصدي", "انا", "اني", "بتاع", "اللي", "ده", "دي", "دول", "دا", "هنا", "فورا", "دلوقتي",
    "من", "في", "عن", "ان", "اني", "على", "علي", "يا", "لو", "سمحت", "بليز", "خلاص",
    "cancel", "delete", "remove", "stop", "reminder", "reminders", "this", "that", "the", "please",
})

_CANCEL_VERBS = (
    "الغي", "الغيه", "الغيها", "الغيهولي", "الغيلي",
    "امسح", "امسحه", "امسحها", "امسحلي",
    "احذف", "احذفه", "احذفها", "احذفلي",
    "وقف", "وقفه", "وقفها", "وقفلي",
    "شيل", "شيله", "شيلها",
    "بلاش", "كنسل", "cancel", "delete", "remove", "stop",
)

_REMINDER_NOUNS = ("تذكير", "التذكير", "تذكيرات", "التذكيرات", "تنبيه", "التنبيه", "reminder", "reminders")
_PHONE_ALARM_GUARD = ("منبه", "المنبه", "منبهات", "المنبهات", "ساعه الموبايل", "alarm", "alarms")
_NON_CANCEL_MUTATION_GUARD = (
    "فكرني", "ذكرني", "نبهني", "خليه", "خليها", "اجل", "اجله", "اجلها", "اتاجل",
    "عدل", "عدله", "غير", "غيره", "بدل", "ظبط", "اعمل", "ضيف", "سجل", "بعد ", "الساعه ",
)
_CONDITIONAL_OR_QUESTION_GUARD = ("؟", "?", "هل ", "ليه ", "ازاي ", "امتى ", "امتي ", "لو ", "اذا ", "غير كده")


def _extract_meaningful_tokens(text: str) -> list[str]:
    norm = normalize_text(text or "")
    raw_tokens = re.findall(r"[\w\u0600-\u06FF]+", norm)
    tokens: list[str] = []
    for tok in raw_tokens:
        clean = tok.strip("_")
        if len(clean) < 2 or clean in _CANCEL_STOPWORDS:
            continue
        tokens.append(clean)
    return tokens


def _token_matches(q_tok: str, cand_tokens: list[str]) -> bool:
    for c in cand_tokens:
        if q_tok == c or q_tok in c or c in q_tok:
            return True
        # Handle Arabic verb/prefix variations like "اكلم" vs "كلم" or "الاجتماع" vs "اجتماع"
        c_stem = c[1:] if len(c) >= 4 and c[0] in ("ا", "و", "ب", "ت", "ن", "ي") else c
        q_stem = q_tok[1:] if len(q_tok) >= 4 and q_tok[0] in ("ا", "و", "ب", "ت", "ن", "ي") else q_tok
        if len(q_stem) >= 3 and len(c_stem) >= 3 and (q_stem == c_stem or q_stem in c_stem or c_stem in q_stem):
            return True
    return False


def reminder_matches_query(rem_text: str, query: str) -> bool:
    """Fuzzy Arabic/English match between a user cancel query ('كلم احمد') and reminder text ('أكلم أحمد')."""
    q_tokens = _extract_meaningful_tokens(query)
    if not q_tokens:
        return False
    rem_tokens = _extract_meaningful_tokens(rem_text)
    if not rem_tokens:
        return False
    hits = sum(1 for qt in q_tokens if _token_matches(qt, rem_tokens))
    return hits == len(q_tokens) or (len(q_tokens) >= 2 and hits >= max(1, len(q_tokens) - 1))


def _format_reminder_brief(r: dict) -> str:
    when = f"يومياً {r['cron_expr']}" if r.get("cron_expr") else str(r.get("run_at") or "")[:16].replace("T", " ")
    return f"• [#{r['id']}] «{r['text']}» ({when})"


async def _cancel_many(user_id: int, rows: list[dict]) -> list[dict]:
    cancelled: list[dict] = []
    for r in rows:
        rid = int(r["id"])
        if await cancel_reminder(user_id, rid):
            unschedule_reminder(rid)
            cancelled.append(r)
    return cancelled


async def execute_smart_reminder_cancel(
    user_id: int,
    chat_id: int = 0,
    reminder_id: int = 0,
    query: str = "",
    cancel_all: bool = False,
) -> str:
    """Cancel Telegram chat reminder(s) by ID, Arabic fuzzy text query, 'all', or latest context — honestly."""
    if chat_id:
        acknowledge_all_chat_nags(chat_id)

    # 1. Explicit numeric ID
    if reminder_id and int(reminder_id) > 0:
        rid = int(reminder_id)
        ok = await cancel_reminder(user_id, rid)
        if ok:
            unschedule_reminder(rid)
            row = await get_reminder_by_id(user_id, rid)
            txt = f" «{row['text']}»" if row else ""
            return f"✅ تم إلغاء تذكير الشات #{rid}{txt} بنجاح ومش هيبعتلك تاني."
        existing = await get_reminder_by_id(user_id, rid)
        if existing and existing.get("fired_at"):
            return (
                f"✅ التذكير #{rid} («{existing['text']}») كان تذكير لمرة واحدة "
                "ولسه رانن وخلص بالفعل، ومفيش تكرار متبقي له (مش هيرن تاني)."
            )
        return f"لم أجد تذكير شات نشط برقم #{rid}."

    active = await get_user_active_reminders(user_id)
    recent_fired = await get_recent_fired_reminders(user_id, within_minutes=20, limit=5)

    # 2. Cancel ALL active reminders
    if cancel_all:
        cancelled = await _cancel_many(user_id, active)
        if cancelled:
            labels = "، ".join(f"«{r['text']}»" for r in cancelled[:5])
            return f"✅ ألغيت كل التذكيرات النشطة في الشات ({len(cancelled)}): {labels}."
        if recent_fired:
            last = recent_fired[0]
            return (
                f"✅ مفيش تذكيرات نشطة حالياً — آخر تذكير «{last['text']}» كان لمرة واحدة "
                "ولسه رانن وخلص بالفعل، ومش هيرن تاني."
            )
        return "مافيش أي تذكيرات شات نشطة مسجلة حالياً."

    # 3. Cancel by text / fuzzy Arabic query ("كلم احمد" -> "أكلم أحمد")
    clean_q = (query or "").strip()
    if clean_q:
        matched_active = [r for r in active if reminder_matches_query(r.get("text", ""), clean_q)]
        if matched_active:
            cancelled = await _cancel_many(user_id, matched_active)
            if len(cancelled) == 1:
                return f"✅ ألغيت تذكير «{cancelled[0]['text']}» بنجاح ومش هيبعتلك تاني."
            return f"✅ ألغيت {len(cancelled)} تذكير مطابق لـ «{cancelled[0]['text']}» ومش هيبعتولك تاني."

        matched_recent = [r for r in recent_fired if reminder_matches_query(r.get("text", ""), clean_q)]
        if matched_recent:
            last = matched_recent[0]
            return (
                f"✅ التذكير «{last['text']}» كان تذكير لمرة واحدة ولسه مبعوتلك من لحظات وخلص بالفعل — "
                "ومفيش أي تذكيرات نشطة تانية ليه دلوقتي (مش هيرن تاني)."
            )

        if active:
            lines = "\n".join(_format_reminder_brief(r) for r in active[:8])
            return f"ملقتش تذكير نشط مطابق لـ «{clean_q}»، بس دي التذكيرات النشطة عندك حالياً:\n{lines}"
        return f"مفيش تذكير نشط حالياً باسم «{clean_q}»."

    # 4. Demonstrative / contextual cancel ("الغي التذكير ده")
    if recent_fired:
        latest = recent_fired[0]
        same_active = [
            r
            for r in active
            if int(r["id"]) == int(latest["id"])
            or reminder_matches_query(r.get("text", ""), latest.get("text", ""))
        ]
        if same_active:
            cancelled = await _cancel_many(user_id, same_active)
            if len(cancelled) == 1:
                return f"✅ ألغيت تذكير «{cancelled[0]['text']}» بنجاح ومش هيبعتلك تاني."
            return f"✅ ألغيت {len(cancelled)} تذكير لـ «{cancelled[0]['text']}» ومش هيبعتلك تاني."
        if not active:
            return (
                f"✅ التذكير «{latest['text']}» كان تذكير لمرة واحدة ولسه مبعوتلك من لحظات وخلص بالفعل — "
                "ومفيش أي تذكيرات نشطة تانية ليه دلوقتي (مش هيرن تاني)."
            )

    if len(active) == 1:
        cancelled = await _cancel_many(user_id, active)
        if cancelled:
            return f"✅ ألغيت تذكير «{cancelled[0]['text']}» بنجاح ومش هيبعتلك تاني."

    if len(active) > 1:
        lines = "\n".join(_format_reminder_brief(r) for r in active[:8])
        return f"عندك أكتر من تذكير نشط حالياً — قولي عايز تلغي أنهي واحد (أو قولي الغي كل التذكيرات):\n{lines}"

    return "مافيش أي تذكيرات شات نشطة مسجلة حالياً."


async def try_local_reminder_cancel_command(
    user_id: int,
    chat_id: int,
    norm: str,
    clean_raw: str,
) -> str | None:
    """Zero-API instant handler for clear Telegram chat reminder cancellation commands."""
    if not norm or len(norm) > 120:
        return None
    if any(g in norm for g in _PHONE_ALARM_GUARD):
        return None
    if any(g in norm or g in clean_raw for g in _CONDITIONAL_OR_QUESTION_GUARD):
        return None
    if any(g in norm for g in _NON_CANCEL_MUTATION_GUARD):
        return None
    if not any(n in norm for n in _REMINDER_NOUNS):
        return None
    if not any(v in norm for v in _CANCEL_VERBS):
        return None

    # Cancel ALL chat reminders
    if any(k in norm for k in ("كل التذكيرات", "جميع التذكيرات", "كل التنبيهات", "all reminders")):
        return await execute_smart_reminder_cancel(user_id=user_id, chat_id=chat_id, cancel_all=True)

    # Explicit numeric ID like "الغي تذكير #5" or "الغي التذكير رقم 5"
    m_id = re.search(r"(?:#|رقم\s*)(\d+)\b", clean_raw)
    if m_id:
        return await execute_smart_reminder_cancel(
            user_id=user_id, chat_id=chat_id, reminder_id=int(m_id.group(1))
        )

    # Extract meaningful target query (if any remains after stripping cancel verbs & filler)
    q_tokens = _extract_meaningful_tokens(norm)
    query_str = " ".join(q_tokens) if q_tokens else ""
    return await execute_smart_reminder_cancel(
        user_id=user_id, chat_id=chat_id, query=query_str
    )
