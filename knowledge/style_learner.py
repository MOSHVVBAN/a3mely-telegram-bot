import re
from core.db import get_db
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
_PAMPERED_MARKERS = {"دلعني", "بدلع", "دلوع"}
_NATURAL_OVERRIDE_PHRASES = (
    "مش عايزك مصطنع",
    "بلاش دلع",
    "من غير دلع",
    "اتكلم طبيعي",
    "اتكلم عادي",
    "خليك طبيعي",
    "بلاش ايموجي",
    "اتكلم جد",
    "خليك جد",
    "بلاش اوفر",
)
_BRO_SLANG_MARKERS = {"باشا", "يسطا", "صاحبي", "عاش", "زعامه", "وحش", "غالي", "رجوله", "ياخويا", "برنس"}
_DETAILED_MARKERS = {"بالتفصيل", "اشرحلي", "خطوه بخطوه", "تفصيل", "detailed", "explain in detail"}
_ASCII_LETTERS_RE = re.compile(r"[a-zA-Z]")
_ARABIC_LETTERS_RE = re.compile(r"[\u0600-\u06FF]")


_URL_STRIP_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)


async def observe_user_style(user_id: int, raw_text: str) -> dict:
    """Passively learn the user's preferred dialect, formality, and verbosity — mirroring their live register naturally."""
    clean = raw_text.strip()
    if len(clean) < 3:
        return await get_user_style(user_id)

    norm = normalize_text(clean)
    words = set(norm.split())

    no_url = _URL_STRIP_RE.sub(" ", clean)
    ar_chars = len(_ARABIC_LETTERS_RE.findall(no_url))
    en_chars = len(_ASCII_LETTERS_RE.findall(no_url))

    current = await get_user_style(user_id)
    dialect = current["dialect"]
    tone = current["tone"]
    verbosity = current["verbosity"]

    if ar_chars >= 4 and (en_chars == 0 or ar_chars >= en_chars * 0.4):
        if words & _EGYPTIAN_MARKERS:
            dialect = "ar_eg"
        elif (words & _MSA_MARKERS) and not (words & _EGYPTIAN_MARKERS):
            dialect = "ar_msa"
        elif dialect == "en":
            # Never stay stuck in English once the user writes in Arabic!
            dialect = "ar_eg"
    elif en_chars > ar_chars * 3 and en_chars >= 12 and ar_chars == 0:
        dialect = "en"

    # Mirror the user's live tone — never stay permanently stuck in pampered/hype slang when user writes calmly!
    if any(p in norm for p in _NATURAL_OVERRIDE_PHRASES):
        tone = "natural"
    elif any(m in norm for m in _FORMAL_MARKERS) or "اتكلم رسمي" in norm or "خليك رسمي" in norm:
        tone = "formal"
    elif (words & _PAMPERED_MARKERS) or "يا قلبي" in norm or "يا عسل" in norm:
        tone = "pampered"
    elif words & _BRO_SLANG_MARKERS:
        tone = "casual"
    elif len(norm) >= 12 and tone in ("pampered", "casual"):
        # Normal calm message without pet-names/slang -> gracefully mirror natural grounded tone
        tone = "natural"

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
    return {"dialect": "ar_eg", "verbosity": "brief", "tone": "natural"}


def build_style_prompt_hint(style: dict, target_lang: str | None = None) -> str:
    """Build a compact style directive that mirrors the user's actual tone without forced pet-names/slang."""
    dialect = style.get("dialect", "ar_eg")
    if target_lang == "ar":
        lang_desc = "clear Modern Standard Arabic" if dialect == "ar_msa" else "natural Egyptian Arabic"
    elif target_lang == "en":
        lang_desc = "clear natural English"
    elif target_lang == "en_deliverable":
        lang_desc = "English for the requested deliverable (with brief Arabic framing if needed)"
    elif target_lang == "context_auto":
        lang_desc = "context-appropriate language (English for English exams/questions, Arabic otherwise)"
    else:
        lang_map = {
            "en": "English",
            "ar_msa": "clear Modern Standard Arabic",
            "ar_eg": "natural Egyptian Arabic",
        }
        lang_desc = lang_map.get(dialect, "natural Egyptian Arabic")
    tone_val = style.get("tone", "natural")
    if tone_val == "formal":
        tone_desc = "polite, respectful & formal (NO slang, NO nicknames like يا غالي/يا وحش/يا بطل, minimal or no emojis)"
    elif tone_val == "pampered":
        tone_desc = "warm & lightly playful matching the user's affectionate message (never over-the-top, max 1 fitting emoji)"
    elif tone_val == "casual":
        tone_desc = "relaxed friendly buddy style mirroring the user's own casual slang naturally (don't overdo nicknames)"
    else:
        tone_desc = (
            "completely natural, calm, grounded & direct mirroring the user's own tone "
            "(STRICT: DO NOT use unsolicited nicknames or hype slang like 'يا غالي', 'يا وحش', 'يا بطل', 'يا فنان', 'يا قمر', or 'يا جميل' — "
            "just address them plainly or by their first name with 0-1 subtle emoji)"
        )
    len_desc = "structured & detailed" if style.get("verbosity") == "detailed" else "short & punchy"
    return f"User Style Preference: Reply in {lang_desc}, {tone_desc}, {len_desc}. Always mirror the user's own register."
