"""Smart Semantic Intent & Complexity Guard for `core/local_brain.py`.

Prevents rigid $0 keyword interceptors and shared FTS5 cache from hijacking
nuanced, conditional, negated, follow-up, correction, multi-intent, mutation,
or conversational Arabic/English requests that require full AI reasoning.
"""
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

# Conditional / cross-entity / recurring / relative rules that NEVER fit a dumb 1-keyword lookup
_CONDITIONAL_OR_BATCH_RULE_RE = re.compile(
    r"(?:"
    r"(?:^|\s)(?:قبل|بعد)\s+(?:كل|ال|ميعاد|معاد|موعد|كويز|امتحان|صلاه|محاضر|فاتور|جرع|اجتماع)"
    r"|(?:^|\s)كل\s+(?:ما|كويز|امتحان|محاضر|فاتور|صلاه|جرع|مهمه|يومين|اسبوع|شهر)"
    r"|(?:^|\s)(?:لما|لو|اول ما|ساعه ما|بشرط|بحيث)\s+"
    r"|before\s+every|before\s+each|whenever|every\s+time"
    r")",
    re.IGNORECASE,
)

# Conditional negation / exclusion / monitoring guards (must NEVER be hijacked by local reminder/feature NLU)
_CONDITIONAL_NEGATION_RE = re.compile(
    r"(?:^|\s)و?(?:"
    r"لو|اذا|ملقتش|ملقيتش|محصلش|ماتحصلش|غير كده|الا لو|بلاش|استني|لا\s+استني|"
    r"متبعتش|ماتبعتش|متعملش|ماتعملش|بدون ما|من غير ما|راقبلي|راقب\s+"
    r"|unless|otherwise|if\s+not|don'?t\s+send|only\s+if|never\s*mind|wait\b"
    r")(?:\s|$)",
    re.IGNORECASE,
)

# Polite / conversational requests & coaching / planning / mutation verbs that need real semantic reasoning
_CONVERSATIONAL_ACTION_RE = re.compile(
    r"(?:^|\s)و?(?:"
    r"عايزك|محتاجك|ياريت|ممكن\s+ت|تقدر\s+ت|ساعدني|اقترح|انصحني|خطط|رتبلي|اشرح|قارن|"
    r"احسب\w*|متوسط|اجمالي|مجموع|فلتر\w*|صفي|استخرج|حلل\w*|احصائ\w*|"
    r"تفكرني|تذكرني|تنبهني|"
    r"حدث|تحديث|عدل|تعديل|غير|اجل|اتاجل|تاجيل|انقل|بدل|"
    r"امسح(?:ه|ها|هم)?|احذف(?:ه|ها|هم)?|الغي(?:ه|ها|هم)?|الغاء|شيل(?:ه|ها|هم)?|"
    r"اقفل(?:ه|ها|هم)?|وقف(?:ه|ها|هم)?|اطفي(?:ه|ها|هم)?|طفي(?:ه|ها|هم)?|خلي(?:ه|ها|هم)"
    r")(?:\s|$)",
    re.IGNORECASE,
)

# Multi-clause connectors when combined with a longer natural sentence
_MULTI_CLAUSE_RE = re.compile(r"(?:^|\s)(?:عشان|علشان|ان|اني|بحيث|وبعدين|وكمان|بس|لكن|ولا)(?:\s|$)")

# Chained second-step actions (e.g., "افتح ... واكتب ...", "شغل ... واعمل ...")
_COMPOUND_IMPERATIVE_RE = re.compile(
    r"(?:^|\s)(?:واكتب|وسجل|واحفظ|ودون|واعمل|وابعت|واضيف|وضيف|وفكرني|وانشر|وعدل|وامسح|"
    r"واحسب\w*|وهات\w*|وشوف\w*|ولخص\w*|وقارن\w*|وفلتر\w*|وطلع\w*|واستخرج\w*"
    r"|and\s+(?:write|save|send|add|create|update|delete|calculate|compute|filter|summarize|compare))(?:\s|$)",
    re.IGNORECASE,
)

# Corrections & context-dependent follow-ups referencing prior chat turns
_CORRECTION_OR_FOLLOWUP_RE = re.compile(
    r"(?:^|\s)و?(?:"
    r"لا\s+انا\s+قصدي|انا\s+قصدي|قصدي|اقصد|مش\s+ده|مش\s+دي|مش\s+كده|مش\s+كدا|"
    r"فهمت\s+غلط|فهمتني\s+غلط|الرد\s+غلط|ملهاش\s+علاقه|ملوش\s+علاقه|"
    r"استني|لا\s+استني|لا\s+انت\s+عملت|انت\s+عملته|"
    r"اعملها|ابعتها|ابعته|خليها|خليه|شوفه|شوفها|قولي\s+تاني|مره\s+تانيه|"
    r"امسحه|امسحها|احذفه|احذفها|الغيه|الغيها|شيله|شيلها|اقفله|اقفلها|وقفه|وقفها|"
    r"اللي\s+قولتلك|اللي\s+قلتلك|اللي\s+بعته|اللي\s+فات|بخصوص\s+ده|عن\s+ده"
    r")(?:\s|$)",
    re.IGNORECASE,
)


def is_conversational_question(raw_text: str, norm_text: str) -> bool:
    """Return True if the message is a question, hypothetical, or casual chat
    rather than a direct command to execute a side-effect action."""
    if _IMPERATIVE_EXPLICIT.search(norm_text):
        if "؟" not in raw_text and "?" not in raw_text and not any(q in norm_text for q in ("كام", "ازاي", "ليه", "المفروض")):
            return False

    if "؟" in raw_text or "?" in raw_text:
        return True

    if any(norm_text.startswith(s) for s in _QUESTION_STARTERS):
        return True

    if any(q in norm_text for q in _QUESTION_CUES):
        return True

    return False


def has_conditional_or_negation_intent(norm_text: str) -> bool:
    """Return True if normalized text expresses conditional/negation/exclusion/batch-rule logic
    that MUST go to the AI Agent rather than blind local reminder or keyword handlers."""
    norm = (norm_text or "").strip()
    if not norm:
        return False
    return bool(_CONDITIONAL_OR_BATCH_RULE_RE.search(norm) or _CONDITIONAL_NEGATION_RE.search(norm))


def is_conversational_followup_or_correction(raw_text: str, norm_text: str) -> bool:
    """Return True when the user is correcting the bot or sending an anaphoric follow-up
    that depends on recent conversation history (must NEVER be hijacked by stateless local NLU/KB)."""
    norm = (norm_text or "").strip()
    if not norm:
        return False
    if _CORRECTION_OR_FOLLOWUP_RE.search(norm):
        return True
    words = norm.split()
    if len(words) <= 4 and any(tok in ("ده", "دي", "دول", "تاني", "برضو", "كمان", "نفسه", "نفسها") for tok in words):
        # Preserve ultra-short explicit standalone greetings/commands
        if norm not in ("تمام", "شكرا", "حبيبي", "عاش"):
            return True
    return False


def requires_ai_reasoning(raw_text: str, norm_text: str) -> bool:
    """Return True when a message has nuanced phrasing, conditions, negations, follow-ups,
    corrections, reminders tied to entities, mutations, chained actions, or multi-clause structure
    that rigid local keyword matchers must NOT hijack."""
    norm = (norm_text or "").strip()
    if not norm:
        return False

    if _CONDITIONAL_OR_BATCH_RULE_RE.search(norm):
        return True

    if _CONDITIONAL_NEGATION_RE.search(norm):
        return True

    if is_conversational_followup_or_correction(raw_text, norm):
        return True

    if _CONVERSATIONAL_ACTION_RE.search(norm):
        return True

    if _COMPOUND_IMPERATIVE_RE.search(norm):
        return True

    words = norm.split()
    if len(words) >= 7 and _MULTI_CLAUSE_RE.search(norm):
        return True

    # Long natural narrative/explanatory prompts (>= 13 words) without an explicit direct imperative prefix
    if len(words) >= 13 and not _IMPERATIVE_EXPLICIT.search(norm):
        return True

    return False
