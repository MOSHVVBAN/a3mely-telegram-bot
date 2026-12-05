import re
from db import get_db
from knowledge.text_utils import normalize_text

_EGYPTIAN_MARKERS = {
    "ازيك", "عامل", "ايه", "كدا", "كده", "عشان", "علشان", "دلوقتي", "النهارده", "بكره",
    "امبارح", "فكرني", "عايز", "عاوز", "بتاع", "ورايا", "حاجات", "شويه", "خالص", "اوي",
    "باشا", "يسطا", "برضو", "طب", "طيب", "يعني", "فين", "ليه", "امتي", "كام",
}
_MSA_MARKERS = {
    "اريد", "الرجاء", "يرجي", "كيف", "ماذا", "متي", "اين", "لماذا", "سوف", "التي", "الذي", "هل",
}
_FORMAL_MARKERS = {"حضرتك", "لو سمحت", "من فضلك", "الرجاء", "يرجي", "please", "kindly"}
_PAMPERED_MARKERS = {
    "حبيبي", "قلبي", "روحي", "قمر", "عسل", "دلعني", "بدلع", "عسول", "بحبك", "حياتي", "دلوع", "غالي",
}
_DETAILED_MARKERS = {"بالتفصيل", "اشرحلي", "خطوه بخطوه", "تفصيل", "detailed", "explain in detail"}
_ASCII_LETTERS_RE = re.compile(r"[a-zA-Z]")
_ARABIC_LETTERS_RE = re.compile(r"[\u0600-\u06FF]")


async def observe_user_style(user_id: int, raw_text: str) -> dict:
    """Passively learn the user's preferred dialect, formality, and verbosity from their messages."""
    clean = raw_text.strip()
    if len(clean) < 3:
        return await get_user_style(user_id)

    norm = normalize_text(clean)
    words = set(norm.split())

    ar_chars = len(_ARABIC_LETTERS_RE.findall(clean))
    en_chars = len(_ASCII_LETTERS_RE.findall(clean))

    current = await get_user_style(user_id)
    dialect = current["dialect"]
    tone = current["tone"]
    verbosity = current["verbosity"]

    if en_chars > ar_chars * 2 and en_chars >= 6:
        dialect = "en"
    elif words & _EGYPTIAN_MARKERS:
        dialect = "ar_eg"
    elif (words & _MSA_MARKERS) and not (words & _EGYPTIAN_MARKERS):
        dialect = "ar_msa"

    if any(m in norm for m in _FORMAL_MARKERS):
        tone = "formal"
    elif (words & _PAMPERED_MARKERS) or "يا قلبي" in norm or "يا قمر" in norm or "يا عسل" in norm:
        tone = "pampered"
    elif words & {"باشا", "يسطا", "صاحبي", "عاش", "زعامه"} and tone != "pampered":
        tone = "casual"

    if any(m in norm for m in _DETAILED_MARKERS):
        verbosity = "detailed"
    elif any(m in norm for m in ("باختصار", "ملخص", "سريع", "briefly")):
        verbosity = "brief"

    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_styles (user_id, dialect, verbosity, tone, msg_count, updated_at)
        VALUES (?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id) DO UPDATE SET
            dialect = excluded.dialect,
            verbosity = excluded.verbosity,
            tone = excluded.tone,
            msg_count = user_styles.msg_count + 1,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_id, dialect, verbosity, tone),
    )
    await db.commit()
    return {"dialect": dialect, "verbosity": verbosity, "tone": tone}


async def get_user_style(user_id: int) -> dict:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT dialect, verbosity, tone FROM user_styles WHERE user_id = ?", (user_id,)
        )
    ).fetchone()
    if row:
        return {"dialect": row["dialect"], "verbosity": row["verbosity"], "tone": row["tone"]}
    return {"dialect": "ar_eg", "verbosity": "brief", "tone": "casual"}


def build_style_prompt_hint(style: dict) -> str:
    """Build a compact 1-line style directive for Gemini to mirror the user's vibe."""
    lang_map = {
        "en": "English",
        "ar_msa": "clear Modern Standard Arabic",
        "ar_eg": "natural Egyptian Arabic",
    }
    lang_desc = lang_map.get(style.get("dialect", "ar_eg"), "natural Egyptian Arabic")
    tone_val = style.get("tone", "casual")
    if tone_val == "formal":
        tone_desc = "polite & formal"
    elif tone_val == "pampered":
        tone_desc = "affectionate, playful, warm & pampering (دلع خفيف لطيف)"
    else:
        tone_desc = "warm & friendly"
    len_desc = "structured & detailed" if style.get("verbosity") == "detailed" else "short & punchy"
    return f"User Style Preference: Reply in {lang_desc}, {tone_desc}, {len_desc}."
