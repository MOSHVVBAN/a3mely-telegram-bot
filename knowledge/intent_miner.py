import re
from core.db import get_db
from knowledge.text_utils import normalize_text
from core.moderation import contains_profanity

_CURRENCY_STRIP_RE = re.compile(r"\b(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur)\b")
_OPT_CURR_RGX = r"(?:\s*(?:جنيه|جنيها|ج|egp|دولار|usd|ريال|sar|يورو|eur))?"
_OPT_PREP_RGX = r"(?:\s+(?:علي|في|عشان|ل|ب))?"

_UNSAFE_SOLO_TRIGGERS = {
    "انا", "انت", "هو", "هي", "لو", "ممكن", "عايز", "عاوز", "في", "من", "علي", "ب", "و",
}

# In-memory compiled pattern cache for sub-millisecond matching
_compiled_patterns: list[dict] | None = None


def invalidate_pattern_cache() -> None:
    global _compiled_patterns
    _compiled_patterns = None


async def _get_compiled_patterns() -> list[dict]:
    global _compiled_patterns
    if _compiled_patterns is not None:
        return _compiled_patterns

    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, regex_pattern, intent_type, slot_order
            FROM learned_patterns
            ORDER BY confidence DESC, hits DESC, id ASC
            LIMIT 500
            """
        )
    ).fetchall()

    compiled: list[dict] = []
    for r in rows:
        try:
            compiled.append(
                {
                    "id": r["id"],
                    "regex": re.compile(r["regex_pattern"]),
                    "intent_type": r["intent_type"],
                    "slot_order": r["slot_order"],
                }
            )
        except re.error:
            continue
    _compiled_patterns = compiled
    return _compiled_patterns


async def match_learned_pattern(norm_text: str) -> dict | None:
    """Match normalized user message against self-learned slang/intent patterns in <0.1ms."""
    patterns = await _get_compiled_patterns()
    for pat in patterns:
        m = pat["regex"].match(norm_text)
        if not m:
            continue

        db = await get_db()
        await db.execute("UPDATE learned_patterns SET hits = hits + 1 WHERE id = ?", (pat["id"],))
        await db.commit()

        itype = pat["intent_type"]
        if itype in ("view_tasks", "view_expenses", "view_reminders"):
            return {"intent_type": itype}

        if itype == "task":
            title = m.group(1).strip()
            if 2 <= len(title) <= 200:
                return {"intent_type": "task", "title": title}

        if itype == "expense":
            if pat["slot_order"] == "amount_first":
                amt_str, cat = m.group(1), m.group(2).strip()
            else:
                cat, amt_str = m.group(1).strip(), m.group(2)
            amount = float(amt_str)
            if amount > 0 and 1 < len(cat) <= 45:
                return {"intent_type": "expense", "amount": amount, "category": cat}
    return None


async def _save_pattern(
    template_key: str, regex_pattern: str, intent_type: str, slot_order: str = ""
) -> bool:
    db = await get_db()
    await db.execute(
        """
        INSERT INTO learned_patterns (template_key, regex_pattern, intent_type, slot_order, confidence)
        VALUES (?, ?, ?, ?, 1)
        ON CONFLICT(template_key) DO UPDATE SET confidence = confidence + 1
        """,
        (template_key, regex_pattern, intent_type, slot_order),
    )
    await db.commit()
    invalidate_pattern_cache()
    return True


def _is_valid_trigger_phrase(phrase: str) -> bool:
    words = phrase.split()
    if not (1 <= len(words) <= 4):
        return False
    if any(any(ch.isdigit() for ch in w) for w in words):
        return False
    if len(words) == 1 and words[0] in _UNSAFE_SOLO_TRIGGERS:
        return False
    return True


async def learn_from_gemini_tool_calls(raw_user_msg: str, tool_calls: list[dict]) -> bool:
    """Distill user slang/phrasing into reusable local NLU patterns when Gemini executes a single tool."""
    if len(tool_calls) != 1 or not raw_user_msg:
        return False
    if len(raw_user_msg) > 110 or contains_profanity(raw_user_msg):
        return False

    norm_msg = normalize_text(raw_user_msg)
    call = tool_calls[0]
    name = call["name"]
    args = call["args"]

    # 1. Zero-argument view intents
    if name == "list_user_tasks" and not args.get("include_completed") and 2 <= len(norm_msg.split()) <= 6:
        return await _save_pattern(f"view_tasks:{norm_msg}", rf"^{re.escape(norm_msg)}$", "view_tasks")

    if name == "get_expense_report" and args.get("days", 30) == 30 and 2 <= len(norm_msg.split()) <= 6:
        return await _save_pattern(f"view_expenses:{norm_msg}", rf"^{re.escape(norm_msg)}$", "view_expenses")

    if name == "list_active_reminders" and 2 <= len(norm_msg.split()) <= 6:
        return await _save_pattern(f"view_reminders:{norm_msg}", rf"^{re.escape(norm_msg)}$", "view_reminders")

    # 2. Task creation phrasing: e.g. "زود على الليستة اذاكر فيزياء" -> prefix "زود علي الليسته"
    if name == "add_user_task" and not args.get("due_date"):
        norm_title = normalize_text(str(args.get("title", "")))
        if len(norm_title) >= 3 and norm_msg.endswith(norm_title):
            prefix = norm_msg[: -len(norm_title)].strip()
            if _is_valid_trigger_phrase(prefix):
                rgx = rf"^{re.escape(prefix)}\s+(.+)$"
                return await _save_pattern(f"task:{prefix}", rgx, "task")

    # 3. Expense logging phrasing: e.g. "طار مني 200 جنيه في مواصلات" -> prefix "طار مني"
    if name == "log_expense":
        amount = args.get("amount", 0)
        norm_cat = normalize_text(str(args.get("category", "")))
        amt_str = f"{float(amount):g}" if amount else ""
        if not amt_str or len(norm_cat) < 2 or not norm_msg.endswith(norm_cat):
            return False

        before_cat = norm_msg[: -len(norm_cat)].strip()
        before_cat = _CURRENCY_STRIP_RE.sub(" ", before_cat)
        before_cat = re.sub(r"\s+(?:علي|في|عشان|ل|ب)\s*$", "", " ".join(before_cat.split())).strip()

        if before_cat.endswith(amt_str):
            prefix = before_cat[: -len(amt_str)].strip()
            if _is_valid_trigger_phrase(prefix):
                rgx = rf"^{re.escape(prefix)}\s+(\d+(?:\.\d+)?){_OPT_CURR_RGX}{_OPT_PREP_RGX}\s+(.+)$"
                return await _save_pattern(f"exp_amt:{prefix}", rgx, "expense", slot_order="amount_first")

    return False
