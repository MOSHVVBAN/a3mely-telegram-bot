"""Structured Personal Memory Migration & Retrieval Engine for A3MELY.

- Accepts full Markdown memory dumps (single message, multi-part Telegram paste, or .txt/.md upload).
- Scrubs accidental secrets/tokens for user safety.
- Parses into indexed sections + extracts a dense factual `core_digest` + syncs `user_smart_profiles`.
- Injects `core_digest` + top query-matched verbatim sections on every turn so neither the Agent
  nor the Student Model ever forgets or hallucinates user facts.
"""
import asyncio
import json
import logging
import re
import time

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from core.groq_client import groq_chat_sync

_awaiting_import_until: dict[int, float] = {}
_paste_buffers: dict[int, list[str]] = {}
_paste_tasks: dict[int, asyncio.Task] = {}

_SECRET_SCRUB_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions)",
    re.IGNORECASE,
)

_MEMORY_SECTION_HINTS = (
    "identity",
    "background",
    "professional",
    "education",
    "communication preferences",
    "personality",
    "relationships",
    "ongoing projects",
    "goals",
    "technical environment",
    "working style",
    "preferences",
    "historical context",
    "الهوية",
    "الخلفية",
    "المهنية",
    "التعليم",
    "تفضيلات التواصل",
    "الشخصية",
    "العلاقات",
    "المشاريع",
    "الأهداف",
    "البيئة التقنية",
    "أسلوب العمل",
)

_TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "projects": ("مشروع", "مشاريع", "شغل", "بزنس", "تطبيق", "بوت", "موقع", "فكره", "project", "app", "business", "startup"),
    "career": (
        "مهارات", "خبره", "سي في", "cv", "وظيفه", "مستقل", "خمسات", "عرض", "مهنه",
        "كليه", "كليتي", "جامعه", "جامعتي", "دراسه", "دراستي", "عمل", "تخصص", "تخصصي",
        "تقدير", "معدل", "gpa", "طالب", "تخرج", "university", "college", "faculty", "education", "eelu",
    ),
    "relationships": ("صاحبي", "اخويا", "اختي", "اهلي", "شريكي", "عميل", "مدير", "علاقه", "ناس", "مين", "اسمه", "اسمها"),
    "goals": ("هدف", "اهداف", "خطه", "مستقبل", "عايز اوصل", "طموح", "ميعاد", "تارجت", "goal", "plan"),
    "tech": ("كود", "برمجه", "لغه", "ادوات", "جهاز", "موبايل", "لابتوب", "سيرفر", "نظام", "لينكس", "ويندوز", "بايثون", "python", "ai", "ml"),
    "lifestyle": ("عادات", "روتين", "هوايه", "بحب", "بكره", "رياضه", "نوم", "اكل", "يوم", "اسلوب"),
    "history": ("زمان", "قبل كده", "فات", "اتعلمت", "غلطه", "تاريخ", "قديم", "سابق"),
}

_SELF_INQUIRY_CUES = (
    "عني", "بياناتي", "ملفي", "معلوماتي", "جامعتي", "كليتي", "تخصصي", "دراستي",
    "انا مين", "تعرف ايه", "تعرف اي", "فاكرني", "فاكر عني", "بروفايلي", "شخصيتي",
    "about me", "who am i", "my profile", "my info", "my university", "my college",
    "what do you know about me",
)

_IDENTITY_EDU_HINTS = (
    "identity", "background", "education", "university", "faculty", "professional",
    "profile", "overview", "الهويه", "الخلفيه", "التعليم", "الجامع", "المهني", "نظره عامه",
)


def _normalize_ar_query(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    return re.sub(r"[\u064b-\u065f\u0670]", "", s)


async def init_migrated_memory_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_migrated_memories (
            user_id INTEGER PRIMARY KEY,
            raw_markdown TEXT NOT NULL,
            sections_json TEXT NOT NULL,
            core_digest TEXT NOT NULL,
            section_count INTEGER DEFAULT 0,
            fact_count INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def set_awaiting_memory_import(user_id: int, active: bool = True) -> None:
    if active:
        _awaiting_import_until[user_id] = time.time() + 1800.0
    else:
        _awaiting_import_until.pop(user_id, None)


def is_awaiting_memory_import(user_id: int) -> bool:
    exp = _awaiting_import_until.get(user_id, 0.0)
    if exp and time.time() < exp:
        return True
    _awaiting_import_until.pop(user_id, None)
    return False


def looks_like_memory_profile(text: str, awaiting: bool = False) -> bool:
    """Detect whether incoming text or file is a Personal Memory Migration document."""
    if not text or len(text.strip()) < 160:
        return False
    # Never ingest the raw prompt template itself if the user accidentally pastes the prompt back!
    if "## OUTPUT REQUIREMENTS" in text and "## FINAL QUALITY CHECK" in text:
        return False
    low = text.lower()
    headings = len(re.findall(r"(?m)^#{1,4}\s+.+", text))
    bullets = len(re.findall(r"(?m)^\s*[-•*]\s+.+", text))
    hint_hits = sum(1 for h in _MEMORY_SECTION_HINTS if h in low)

    if awaiting and (len(text.strip()) >= 220 or bullets >= 3 or headings >= 1):
        return True
    if headings >= 3 and bullets >= 6 and hint_hits >= 2:
        return True
    if hint_hits >= 4 and bullets >= 5:
        return True
    return False


def parse_markdown_sections(raw_md: str) -> tuple[dict[str, str], int]:
    """Split Markdown memory document into `{section_title: bullets_text}` and count factual bullets."""
    clean = _SECRET_SCRUB_RE.sub("[محذوف للأمان]", raw_md.strip())[:38000]
    sections: dict[str, list[str]] = {}
    current_title = "نظرة عامة"
    fact_count = 0

    for line in clean.splitlines():
        s = line.strip()
        if not s:
            continue
        m_head = re.match(r"^#{1,4}\s+(.+)$", s)
        if m_head:
            title = m_head.group(1).strip(" :#-*")
            if title and not title.lower().startswith("a3mely"):
                current_title = title[:90]
            continue
        if s.startswith(("-", "•", "*")):
            fact_count += 1
        sections.setdefault(current_title, []).append(s)

    out = {k: "\n".join(v)[:3500] for k, v in sections.items() if v}
    return out, max(fact_count, len(out))


def _build_fallback_digest(sections: dict[str, str]) -> str:
    """Deterministic zero-API digest preserving top bullets from core sections."""
    lines: list[str] = []
    total = 0
    for title, body in sections.items():
        chunk_lines = [f"[{title}]"]
        for b in body.splitlines()[:10]:
            chunk_lines.append(b[:220])
        block = "\n".join(chunk_lines)
        if total + len(block) > 2200:
            break
        lines.append(block)
        total += len(block)
    return "\n".join(lines)


def _distill_with_groq_sync(clean_md: str) -> dict:
    """Use fast Groq JSON extraction to build an accurate `core_digest` + Smart Profile fields."""
    sys_prompt = (
        "You extract structured personal memory for A3MELY without inventing or substituting ANY detail. "
        "CRITICAL: Copy exact verbatim names for Full Name, University/Institution (NEVER substitute another university!), "
        "Branch/City, Faculty/Major, GPA, Graduation Year, and Active Projects. "
        "Preserve '(inferred)' tags where uncertain. Keep the user's preferred language (Arabic if Arabic). "
        "Return ONLY valid JSON with keys: "
        '{"full_name":"","role_title":"","skills":"","portfolio_url":"","proposal_style":"","bio_summary":"","core_digest":""}. '
        "`core_digest` (max 1800 chars) must be dense bullet points covering: Identity, Exact University/Faculty/Branch/GPA, "
        "Profession/Skills, Communication Rules/Dislikes, Active Projects (with exact names/details), and Key Constraints."
    )
    raw = groq_chat_sync(
        user_prompt=clean_md[:14000],
        system_prompt=sys_prompt,
        temperature=0.1,
        max_tokens=1000,
        record_trace=False,
    )
    if not raw:
        return {}
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


async def ingest_migrated_memory(user_id: int, raw_markdown: str) -> tuple[int, int]:
    """Parse, distill, persist to SQLite + Smart Profile, and trigger immediate cloud DB backup."""
    from features.smart_profile import upsert_smart_profile

    await init_migrated_memory_table()
    clean_md = _SECRET_SCRUB_RE.sub("[محذوف للأمان]", raw_markdown.strip())[:38000]
    sections, fact_count = parse_markdown_sections(clean_md)

    extracted = await asyncio.to_thread(_distill_with_groq_sync, clean_md)
    core_digest = str(extracted.get("core_digest") or "").strip()[:2000]
    if len(core_digest) < 120:
        core_digest = _build_fallback_digest(sections)

    await upsert_smart_profile(
        user_id=user_id,
        full_name=str(extracted.get("full_name") or ""),
        role_title=str(extracted.get("role_title") or ""),
        skills=str(extracted.get("skills") or ""),
        portfolio_url=str(extracted.get("portfolio_url") or ""),
        proposal_style=str(extracted.get("proposal_style") or ""),
        bio_summary=str(extracted.get("bio_summary") or ""),
    )

    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_migrated_memories
            (user_id, raw_markdown, sections_json, core_digest, section_count, fact_count, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id) DO UPDATE SET
            raw_markdown = excluded.raw_markdown,
            sections_json = excluded.sections_json,
            core_digest = excluded.core_digest,
            section_count = excluded.section_count,
            fact_count = excluded.fact_count,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            user_id,
            clean_md,
            json.dumps(sections, ensure_ascii=False),
            core_digest,
            len(sections),
            fact_count,
        ),
    )
    await db.commit()
    set_awaiting_memory_import(user_id, False)
    asyncio.create_task(backup_db_snapshot())
    return len(sections), fact_count


async def clear_migrated_memory(user_id: int) -> None:
    await init_migrated_memory_table()
    db = await get_db()
    await db.execute("DELETE FROM user_migrated_memories WHERE user_id = ?", (user_id,))
    await db.commit()
    asyncio.create_task(backup_db_snapshot())


async def get_migrated_memory_stats(user_id: int) -> tuple[int, int]:
    """Return `(section_count, fact_count)` or `(0, 0)` if no migrated memory exists."""
    await init_migrated_memory_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT section_count, fact_count FROM user_migrated_memories WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return 0, 0
    return int(row["section_count"] or 0), int(row["fact_count"] or 0)


async def build_migrated_memory_context(user_id: int, user_query: str = "") -> str:
    """Return always-on `core_digest` + verbatim Identity/Education & query-relevant sections for zero-hallucination recall."""
    await init_migrated_memory_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT sections_json, core_digest FROM user_migrated_memories WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return ""

    core_digest = str(row["core_digest"] or "").strip()
    try:
        sections: dict[str, str] = json.loads(row["sections_json"] or "{}")
    except Exception:
        sections = {}

    q_norm = _normalize_ar_query(user_query)
    q_words = {w for w in re.findall(r"\w{3,}", q_norm)}
    is_self_query = any(cue in q_norm for cue in _SELF_INQUIRY_CUES)

    # Score sections by direct word overlap + bilingual semantic topic triggers + self-inquiry priority
    scored: list[tuple[int, str, str]] = []
    for title, body in sections.items():
        title_norm = _normalize_ar_query(title)
        combined_norm = f"{title_norm} {_normalize_ar_query(body)}"
        score = sum(2 for w in q_words if w in combined_norm)

        if is_self_query:
            if any(h in title_norm for h in _IDENTITY_EDU_HINTS):
                score += 12
            elif any(h in combined_norm for h in ("university", "faculty", "gpa", "branch", "جامع", "كلي")):
                score += 10
            elif any(h in title_norm for h in ("project", "skill", "goal", "tech", "مشاريع", "مهار", "اهداف")):
                score += 6

        for topic, kws in _TOPIC_KEYWORDS.items():
            if any(k in q_norm for k in kws):
                if topic == "projects" and any(x in combined_norm for x in ("project", "business", "مشاريع", "مشروع")):
                    score += 6 if any(x in title_norm for x in ("project", "business", "مشاريع", "مشروع")) else 3
                elif topic == "career" and any(x in combined_norm for x in ("professional", "education", "university", "faculty", "مهني", "تعليم", "جامع", "كلي")):
                    score += 8 if any(x in title_norm for x in ("professional", "education", "university", "مهني", "تعليم")) else 4
                elif topic == "relationships" and any(x in title_norm for x in ("relationship", "social", "علاقات")):
                    score += 5
                elif topic == "goals" and any(x in title_norm for x in ("goal", "plan", "اهداف", "خطط")):
                    score += 5
                elif topic == "tech" and any(x in combined_norm for x in ("technical", "tool", "python", "تقني", "ادوات")):
                    score += 5
                elif topic == "lifestyle" and any(x in title_norm for x in ("personality", "lifestyle", "working", "شخصي", "اسلوب")):
                    score += 4
                elif topic == "history" and any(x in title_norm for x in ("historical", "تاريخ", "سابق")):
                    score += 4

        if score > 0:
            scored.append((score, title, body))

    # Ground-truth anchor: even on general turns, include verbatim Identity/Education if nothing else scored
    if not scored and sections:
        for title, body in sections.items():
            title_norm = _normalize_ar_query(title)
            if any(h in title_norm for h in ("identity", "education", "university", "professional", "الهويه", "التعليم")):
                scored.append((1, title, body))

    scored.sort(key=lambda x: x[0], reverse=True)
    max_sections = 5 if is_self_query else 3
    max_extra_chars = 3600 if is_self_query else 2400
    extra_blocks: list[str] = []
    extra_chars = 0
    for _, title, body in scored[:max_sections]:
        snippet = f"### {title}\n{body[:1100]}"
        if extra_chars + len(snippet) > max_extra_chars:
            break
        extra_blocks.append(snippet)
        extra_chars += len(snippet)

    out = [
        "Verified Migrated User Memory (PERSISTENT AUTHORITATIVE SOURCE — STRICT RULES: "
        "quote exact university/institution/city/faculty/project names verbatim from here; "
        "NEVER invent or substitute facts not listed here; treat '(inferred)' items as tentative; "
        "always follow Communication Preferences & dislikes):",
        core_digest,
    ]
    if extra_blocks:
        out.append("Relevant Verbatim Memory Sections:\n" + "\n\n".join(extra_blocks))
    return "\n".join(out)


async def try_buffer_memory_paste(bot, chat_id: int, user_id: int, text: str) -> bool:
    """Buffer multi-part Telegram pastes (1.8s debounce) and ingest seamlessly as one complete profile."""
    awaiting = is_awaiting_memory_import(user_id)
    has_active_buf = user_id in _paste_buffers

    if not has_active_buf and not looks_like_memory_profile(text, awaiting=awaiting):
        return False

    _paste_buffers.setdefault(user_id, []).append(text)
    prev_task = _paste_tasks.get(user_id)
    if prev_task and not prev_task.done():
        prev_task.cancel()

    async def _finalize() -> None:
        try:
            await asyncio.sleep(1.8)
            chunks = _paste_buffers.pop(user_id, [])
            _paste_tasks.pop(user_id, None)
            full_doc = "\n\n".join(chunks).strip()
            if not full_doc:
                return
            sec_cnt, fact_cnt = await ingest_migrated_memory(user_id, full_doc)
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"✅ حفظت ذاكرتك الشخصية بالكامل في «ملفي الذكي» ({fact_cnt} معلومة موزعة على {sec_cnt} أقسام)!\n\n"
                    "من اللحظة دي أنا فاهم شغلك، مشاريعك، أسلوبك المفضل، وكل تفاصيلك من غير ما تعيدها تاني.\n"
                    "🛡️ بياناتك خاصة بيك لوحدك وتقدر تشوفها أو تمسحها في أي لحظة من `/profile`."
                ),
            )
        except asyncio.CancelledError:
            return
        except Exception:
            logging.exception("Failed finalizing migrated memory paste")

    _paste_tasks[user_id] = asyncio.create_task(_finalize())
    return True
