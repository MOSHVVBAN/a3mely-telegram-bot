"""Semantic Memory & Proactive Associative Graph (Lightweight Local Vector Embeddings + SQLite FTS5 + Graph Edges).

Connects chats, photos/screenshots, PDFs, and web links into a unified personal semantic graph:
1. Pure-Python 64-dim L2-normalized local Vector Embeddings (bilingual Arabic/English token + char-ngram +
   cross-lingual semantic concept projections) alongside SQLite FTS5 full-text indexing at $0 latency/API cost.
2. Implicit Event & Timeline Extractor: captures dates/times mentioned inside uploaded PDFs, screenshots, links,
   or casual chats even when the user never formally added them to the calendar/exams table.
3. Proactive Conflict & Bridge Engine: detects associative cross-event links (e.g., exam PDF/screenshot from
   last week + casual message "أنا خارج مع صحابي بالليل" today -> creates a `potential_conflict` graph edge
   and surfaces a natural proactive reminder + quick 5-point revision offer).
"""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import logging
import math
import re
from typing import Any
from zoneinfo import ZoneInfo

from core.db import get_db
from knowledge.text_utils import normalize_text

EMBEDDING_DIMS = 64

# Cross-lingual semantic concept clusters mapping Arabic & English cues into shared latent concepts
_CONCEPT_CLUSTERS: dict[str, tuple[str, ...]] = {
    "academic_exam": (
        "امتحان", "امتحانات", "اختبار", "كويز", "ميدتيرم", "ميدترم", "فاينال", "فاينل", "عملي",
        "شفوي", "درجه", "جدول امتحانات", "exam", "quiz", "midterm", "final", "test", "assessment",
    ),
    "study_prep": (
        "مذاكر", "مذاكره", "مراجع", "مراجعه", "محاضر", "محاضره", "شيت", "تلخيص", "ملخص", "كتاب",
        "درس", "كورس", "ماده", "algorithms", "database", "study", "revision", "lecture", "notes", "pdf",
    ),
    "social_outing_night": (
        "خارج", "خروجه", "هخرج", "خرجت", "صحابي", "اصحابي", "زميلي", "سهره", "هسهر", "بالليل",
        "بليل", "الليل", "قهوه", "كافيه", "سينما", "النادي", "معزوم", "فرح", "عزومه",
        "going out", "hang out", "friends", "party", "tonight", "night out", "dinner",
    ),
    "sleep_rest": (
        "هنام", "نايم", "تعبان", "مرهق", "ارهاق", "نوم", "انام", "محتاج راحه", "sleep", "tired", "exhausted",
    ),
    "travel_trip": (
        "سفر", "مسافر", "هسافر", "رحله", "طياره", "قطار", "اتوبيس", "مطار", "شنطه", "travel", "flight", "trip",
    ),
    "work_deadline": (
        "ديدلاين", "تسليم", "مشروع", "مقابله", "انترفيو", "ميتنج", "اجتماع", "شغل", "فريلانس", "تقديم",
        "بروبوزال", "عميل", "interview", "deadline", "meeting", "submission", "deliverable", "client",
    ),
    "health_meds": (
        "دوا", "علاج", "روشته", "دكتور", "عياده", "كشف", "مريض", "صداع", "حراره", "medicine", "doctor", "prescription",
    ),
    "finance_shopping": (
        "سعر", "خصم", "اشتري", "فاتوره", "ميزانيه", "فلوس", "مصاريف", "منتج", "price", "buy", "budget", "invoice",
    ),
    "projects_portfolio": (
        "بورتفوليو", "معرض الاعمال", "تطبيق", "موقع", "نظام", "بوت", "كود", "برمجه", "برمجيات", "مشروعي", "مشاريعي",
        "شركتي", "ستارت اب", "منتج", "فورا", "اعملي", "جيت هاب", "اندرويد", "ويب", "بايثون", "ذكاء اصطناعي",
        "portfolio", "project", "projects", "github", "vercel", "deploy", "backend", "frontend", "fullstack",
        "nextjs", "react", "python", "fastapi", "flutter", "android", "java", "typescript", "ai", "vora", "a3mely", "saas",
    ),
    "career_skills": (
        "خبره", "خبراتي", "مهاره", "مهاراتي", "تخصص", "مجالي", "وظيفه", "وظائف", "فريلانس", "مستقل", "خمسات", "فايفر",
        "سيره ذاتيه", "سي في", "راتب", "تسعير", "عملاء", "بروبوزال", "تقديم",
        "skills", "experience", "resume", "cv", "career", "freelance", "upwork", "fiverr", "mostaql", "linkedin", "role",
    ),
    "personal_identity": (
        "اسمي", "جامعتي", "كليتي", "تخصصي", "ساكن", "هدفي", "خطتي", "اسلوبي", "طريقتي", "تفضيلاتي", "بفضل", "برفض", "بحب",
        "profile", "persona", "about me", "university", "faculty", "style", "preference", "habit",
    ),
    "research_knowledge": (
        "بحث", "مقال", "دراسه", "مقارنه", "تقرير", "احصائيه", "سوق", "تحليل", "ترند", "مراجعه", "مصادر",
        "research", "article", "paper", "benchmark", "comparison", "market", "analysis", "report", "trends",
    ),
}

# Pairs of active user context concept -> stored high-stakes concept that warrant proactive warning
_CONFLICT_PAIRS: dict[str, set[str]] = {
    "social_outing_night": {"academic_exam", "work_deadline", "travel_trip"},
    "sleep_rest": {"academic_exam", "work_deadline", "study_prep"},
    "travel_trip": {"academic_exam", "work_deadline", "health_meds"},
}

_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "يناير": 1,
    "feb": 2, "february": 2, "فبراير": 2,
    "mar": 3, "march": 3, "مارس": 3,
    "apr": 4, "april": 4, "ابريل": 4, "أبريل": 4,
    "may": 5, "مايو": 5,
    "jun": 6, "june": 6, "يونيو": 6, "يونيه": 6,
    "jul": 7, "july": 7, "يوليو": 7,
    "aug": 8, "august": 8, "اغسطس": 8, "أغسطس": 8,
    "sep": 9, "september": 9, "سبتمبر": 9,
    "oct": 10, "october": 10, "اكتوبر": 10, "أكتوبر": 10,
    "nov": 11, "november": 11, "نوفمبر": 11,
    "dec": 12, "december": 12, "ديسمبر": 12,
}


async def init_semantic_memory_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS semantic_memory_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'chat',
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            topics_json TEXT NOT NULL DEFAULT '[]',
            event_date TEXT NOT NULL DEFAULT '',
            event_time TEXT NOT NULL DEFAULT '',
            importance INTEGER NOT NULL DEFAULT 2,
            embedding_json TEXT NOT NULL DEFAULT '[]',
            source_ref TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS semantic_memory_fts USING fts5(
            title,
            summary,
            topics_str
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS semantic_memory_edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            src_node_id INTEGER NOT NULL,
            dst_node_id INTEGER NOT NULL,
            relation_type TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, src_node_id, dst_node_id, relation_type)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_sem_nodes_user_date ON semantic_memory_nodes(user_id, event_date, id DESC)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_sem_edges_user ON semantic_memory_edges(user_id, dst_node_id)"
    )
    await db.commit()


def detect_semantic_concepts(text: str) -> list[str]:
    norm = normalize_text(text or "")
    low = (text or "").lower()
    hay = f"{norm} {low}"
    found: list[str] = []
    for concept, cues in _CONCEPT_CLUSTERS.items():
        if any(c in hay for c in cues):
            found.append(concept)
    return found


def compute_local_embedding(text: str, extra_concepts: list[str] | None = None, dims: int = EMBEDDING_DIMS) -> list[float]:
    """Compute a fast, deterministic 64-dim L2-normalized local embedding ($0, offline-safe).

    Combines:
    - Normalized bilingual word tokens (weight 1.2)
    - Character 3-grams for Arabic morphological stem tolerance (weight 0.45)
    - Semantic concept projections (weight 2.5) so bilingual/associative concepts align tightly
    """
    vec = [0.0] * dims
    norm = normalize_text(text or "")
    tokens = [t for t in re.findall(r"[a-zA-Z0-9\u0600-\u06ff_]{2,}", norm) if t]

    def _add_feature(feat: str, weight: float) -> None:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    for tok in tokens[:80]:
        _add_feature(f"w:{tok}", 1.2)
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                _add_feature(f"c3:{tok[i:i+3]}", 0.45)

    concepts = list(extra_concepts or []) or detect_semantic_concepts(text)
    for idx_c, c in enumerate(concepts):
        # Project each high-level concept cleanly onto dedicated structural harmonics too
        _add_feature(f"concept:{c}", 2.6)
        _add_feature(f"concept_harmonic:{c}:{idx_c}", 1.4)

    mag = math.sqrt(sum(v * v for v in vec))
    if mag <= 1e-9:
        return [0.0] * dims
    return [round(v / mag, 5) for v in vec]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    # Clamp tiny floating-point overshoot
    return max(-1.0, min(1.0, float(dot)))


def extract_event_date_and_time(text: str, ref_dt: datetime | None = None) -> tuple[str, str]:
    """Infer structured `(YYYY-MM-DD, HH:MM)` if a chat/screenshot/PDF/link mentions an upcoming date/time."""
    raw = text or ""
    norm = normalize_text(raw)
    base_dt = ref_dt or datetime.now()
    found_date = ""
    found_time = ""

    # 1) Explicit ISO YYYY-MM-DD
    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", raw)
    if m_iso:
        try:
            dt = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            found_date = dt.strftime("%Y-%m-%d")
        except ValueError:
            pass

    # 2) DD/MM or DD/MM/YYYY
    if not found_date:
        m_dmy = re.search(r"\b(\d{1,2})[/\-](\d{1,2})(?:[/\-](20\d{2}))?\b", raw)
        if m_dmy:
            d, m_num = int(m_dmy.group(1)), int(m_dmy.group(2))
            y = int(m_dmy.group(3)) if m_dmy.group(3) else base_dt.year
            if 1 <= m_num <= 12 and 1 <= d <= 31:
                try:
                    cand = datetime(y, m_num, d)
                    found_date = cand.strftime("%Y-%m-%d")
                except ValueError:
                    pass

    # 3) Named month ("10 ديسمبر", "Dec 10", "10 Dec")
    if not found_date:
        m_mon_d = re.search(r"\b([a-zA-Z\u0600-\u06ff]+)\s+(\d{1,2})\b", norm)
        m_d_mon = re.search(r"\b(\d{1,2})\s+([a-zA-Z\u0600-\u06ff]+)\b", norm)
        for day_s, mon_s in (
            ((m_d_mon.group(1), m_d_mon.group(2)) if m_d_mon else ("", "")),
            ((m_mon_d.group(2), m_mon_d.group(1)) if m_mon_d else ("", "")),
        ):
            if day_s and mon_s in _MONTH_MAP:
                try:
                    cand = datetime(base_dt.year, _MONTH_MAP[mon_s], int(day_s))
                    found_date = cand.strftime("%Y-%m-%d")
                    break
                except ValueError:
                    pass

    # 4) Relative dates ("بعد بكرة", "بكرة", "غدا", "tomorrow", "النهارده")
    if not found_date:
        if any(k in norm for k in ("بعد بكره", "بعد بكرة", "day after tomorrow")):
            found_date = (base_dt + timedelta(days=2)).strftime("%Y-%m-%d")
        elif any(k in norm for k in ("بكره", "بكرة", "غدا", "tomorrow")):
            found_date = (base_dt + timedelta(days=1)).strftime("%Y-%m-%d")
        elif any(k in norm for k in ("النهارده", "النهاردة", "اليوم", "tonight", "today")):
            found_date = base_dt.strftime("%Y-%m-%d")

    # 5) Time ("9:00 AM", "الساعة 9 الصبح", "14:30", "7:30 بالليل")
    m_tm = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm|ص|م|صباحا|مساء)?\b", raw, flags=re.IGNORECASE)
    if m_tm:
        hh, mm = int(m_tm.group(1)), int(m_tm.group(2))
        ampm = (m_tm.group(3) or "").lower()
        if ampm in ("pm", "م", "مساء") and hh < 12:
            hh += 12
        elif ampm in ("am", "ص", "صباحا") and hh == 12:
            hh = 0
        elif not ampm and 1 <= hh <= 11:
            if any(k in norm for k in ("بالليل", "بليل", "مساء", "العشا", "المغرب", "tonight", "evening")):
                hh += 12
            elif not any(k in norm for k in ("الصبح", "صباحا", "فجر", "morning")) and base_dt.hour >= 12:
                # Afternoon/evening context without explicit AM: prefer PM if today so "7:30" at 5 PM means 19:30, not 07:30!
                if not found_date or found_date == base_dt.strftime("%Y-%m-%d"):
                    hh += 12
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            found_time = f"{hh:02d}:{mm:02d}"
    elif any(k in norm for k in ("الصبح", "صباحا", "morning")):
        m_hr = re.search(r"(?:الساعه|الساعة|at)\s*(\d{1,2})", norm)
        hh = int(m_hr.group(1)) if m_hr else 9
        if hh == 12:
            hh = 0
        found_time = f"{min(11, hh):02d}:00"
    elif any(k in norm for k in ("بالليل", "بليل", "مساء", "tonight", "evening")):
        found_time = "21:00"

    return found_date, found_time


def _infer_importance(source_type: str, concepts: list[str], event_date: str) -> int:
    if source_type in ("profile", "persona_rule", "project"):
        return 3
    if any(c in ("academic_exam", "work_deadline", "health_meds", "travel_trip", "projects_portfolio", "personal_identity") for c in concepts):
        return 3
    if event_date or source_type in ("pdf", "photo", "doc", "link", "exam_clue", "research"):
        return 2
    return 1


async def ingest_semantic_memory_event(
    user_id: int,
    source_type: str,
    raw_text: str,
    assistant_reply: str = "",
    title: str = "",
    ref: str = "",
    tz: ZoneInfo | None = None,
    ref_dt: datetime | None = None,
    concepts_override: list[str] | None = None,
) -> int | None:
    """Distill and index a chat/photo/PDF/link event into SQLite Semantic Graph + Vector + FTS5 + Edges."""
    clean_u = re.sub(r"\s+", " ", (raw_text or "").strip())
    clean_a = re.sub(r"\s+", " ", (assistant_reply or "").strip())
    combined = f"{clean_u}\n{clean_a}".strip()
    if len(combined) < 8:
        return None
    if source_type == "chat" and normalize_text(clean_u) in {"تمام", "شكرا", "ماشي", "اوك", "ok", "thanks", "yes", "لا"}:
        return None

    await init_semantic_memory_tables()
    now_dt = ref_dt or (datetime.now(tz) if tz else datetime.now())
    concepts = list(concepts_override or []) or detect_semantic_concepts(combined)
    ev_date, ev_time = extract_event_date_and_time(combined, ref_dt=now_dt)

    # Skip low-value casual chat that has neither concepts nor event dates nor concrete length
    if source_type == "chat" and not concepts and not ev_date and len(clean_u) < 28:
        return None

    summary_txt = f"{clean_u[:360]}"
    if clean_a and source_type in ("photo", "pdf", "doc", "link", "research", "profile"):
        summary_txt = f"{clean_u[:180]} | {clean_a[:360]}".strip(" |")
    elif clean_a and ev_date:
        summary_txt = f"{clean_u[:220]} | {clean_a[:220]}".strip(" |")

    final_title = (title or "").strip()[:120]
    if not final_title:
        lead = clean_u[:80] if len(clean_u) >= 10 else clean_a[:80]
        tag_lbl = f"[{source_type}]"
        final_title = f"{tag_lbl} {lead}".strip()[:120]

    importance = _infer_importance(source_type, concepts, ev_date)
    emb = compute_local_embedding(f"{final_title} {summary_txt}", extra_concepts=concepts)
    topics_str = " ".join(concepts)

    db = await get_db()
    # Deduplicate identical recent summary within last 10 nodes for the same user
    recent_rows = await (
        await db.execute(
            "SELECT id, summary, topics_json, event_date, embedding_json FROM semantic_memory_nodes "
            "WHERE user_id = ? ORDER BY id DESC LIMIT 30",
            (user_id,),
        )
    ).fetchall()
    for rr in recent_rows:
        if str(rr["summary"] or "")[:120] == summary_txt[:120] and str(rr["event_date"] or "") == ev_date:
            return int(rr["id"])

    cur = await db.execute(
        """
        INSERT INTO semantic_memory_nodes
            (user_id, source_type, title, summary, topics_json, event_date, event_time, importance, embedding_json, source_ref)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            source_type[:24],
            final_title,
            summary_txt[:700],
            json.dumps(concepts, ensure_ascii=False),
            ev_date,
            ev_time,
            importance,
            json.dumps(emb),
            (ref or "")[:300],
        ),
    )
    node_id = int(cur.lastrowid)
    from core.db import is_postgres_enabled
    if not is_postgres_enabled():
        await db.execute(
            "INSERT INTO semantic_memory_fts(rowid, title, summary, topics_str) VALUES (?, ?, ?, ?)",
            (node_id, final_title, summary_txt[:700], topics_str),
        )

    # Link semantic & temporal graph edges to existing user memory nodes
    concepts_set = set(concepts)
    for rr in recent_rows:
        other_id = int(rr["id"])
        try:
            other_topics = set(json.loads(rr["topics_json"] or "[]"))
        except Exception:
            other_topics = set()
        try:
            other_emb = json.loads(rr["embedding_json"] or "[]")
        except Exception:
            other_emb = []

        sim = cosine_similarity(emb, other_emb)
        shared = concepts_set & other_topics
        rel_type = ""
        edge_w = sim

        for c_cur in concepts_set:
            if other_topics & _CONFLICT_PAIRS.get(c_cur, set()):
                rel_type = "potential_conflict"
                edge_w = max(0.85, sim)
                break
        if not rel_type and shared:
            rel_type = "related_topic"
            edge_w = max(0.65, sim)
        elif not rel_type and ev_date and str(rr["event_date"] or "") == ev_date:
            rel_type = "temporal_link"
            edge_w = max(0.7, sim)
        elif not rel_type and sim >= 0.42:
            rel_type = "related_topic"

        if rel_type:
            await db.execute(
                """
                INSERT OR IGNORE INTO semantic_memory_edges (user_id, src_node_id, dst_node_id, relation_type, weight)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, node_id, other_id, rel_type, round(float(edge_w), 4)),
            )

    await db.commit()
    return node_id


async def query_semantic_memory_graph(
    user_id: int,
    query: str,
    tz: ZoneInfo | None = None,
    ref_dt: datetime | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Retrieve relevant semantic nodes + 1-hop graph links + proactive conflict alerts using cosine + FTS5 + dates."""
    await init_semantic_memory_tables()
    now_dt = ref_dt or (datetime.now(tz) if tz else datetime.now())
    today_d = now_dt.date()
    q_clean = (query or "").strip()
    if not q_clean:
        return {"memories": [], "proactive_alerts": []}

    q_concepts = detect_semantic_concepts(q_clean)
    q_emb = compute_local_embedding(q_clean, extra_concepts=q_concepts)
    q_tokens = [t for t in normalize_text(q_clean).split() if len(t) >= 2 and t.isalnum()]

    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, source_type, title, summary, topics_json, event_date, event_time, importance, embedding_json, created_at
            FROM semantic_memory_nodes
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 120
            """,
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return {"memories": [], "proactive_alerts": []}

    # Lexical FTS5 boost set (SQLite only)
    from core.db import is_postgres_enabled
    fts_ids: set[int] = set()
    if q_tokens and not is_postgres_enabled():
        fts_expr = " OR ".join(f'"{t}"' for t in q_tokens[:8])
        try:
            fts_rows = await (
                await db.execute(
                    """
                    SELECT n.id
                    FROM semantic_memory_fts f
                    JOIN semantic_memory_nodes n ON n.id = f.rowid
                    WHERE semantic_memory_fts MATCH ? AND n.user_id = ?
                    ORDER BY bm25(semantic_memory_fts) LIMIT 20
                    """,
                    (fts_expr, user_id),
                )
            ).fetchall()
            fts_ids = {int(r["id"]) for r in fts_rows}
        except Exception:
            fts_ids = set()

    # Check if active query represents an outing/sleep/trip/action that can conflict with upcoming stakes
    conflict_targets: set[str] = set()
    for c in q_concepts:
        conflict_targets |= _CONFLICT_PAIRS.get(c, set())

    scored_memories: list[tuple[float, dict[str, Any]]] = []
    proactive_alerts: list[dict[str, Any]] = []

    for r in rows:
        nid = int(r["id"])
        try:
            topics = json.loads(r["topics_json"] or "[]")
        except Exception:
            topics = []
        try:
            emb = json.loads(r["embedding_json"] or "[]")
        except Exception:
            emb = []

        sim = cosine_similarity(q_emb, emb)
        lexical_bonus = 0.25 if nid in fts_ids else 0.0
        concept_overlap = len(set(q_concepts) & set(topics)) * 0.14
        ev_date_str = str(r["event_date"] or "").strip()
        ev_time_str = str(r["event_time"] or "").strip()
        days_away: int | None = None
        is_past_event = False
        if ev_date_str:
            try:
                ev_d = datetime.strptime(ev_date_str, "%Y-%m-%d").date()
                days_away = (ev_d - today_d).days
                if days_away < 0:
                    is_past_event = True
                elif days_away == 0 and ev_time_str and ":" in ev_time_str:
                    eh, em = ev_time_str.split(":", 1)
                    ev_dt = datetime(ev_d.year, ev_d.month, ev_d.day, int(eh), int(em), tzinfo=now_dt.tzinfo)
                    if ev_dt <= now_dt:
                        is_past_event = True
            except (ValueError, TypeError):
                days_away = None

        # Check Proactive Associative Conflict (e.g. exam PDF tomorrow + user going out tonight!)
        # STRICT TEMPORAL GUARD: NEVER fire proactive alerts for events that ALREADY PASSED!
        is_conflict = bool(conflict_targets & set(topics))
        if is_conflict and not is_past_event and days_away is not None and 0 <= days_away <= 2:
            urgency_boost = 0.75 if days_away <= 1 else 0.45
            proactive_alerts.append(
                {
                    "id": nid,
                    "source_type": str(r["source_type"]),
                    "title": str(r["title"]),
                    "summary": str(r["summary"]),
                    "topics": topics,
                    "event_date": ev_date_str,
                    "event_time": ev_time_str,
                    "days_away": days_away,
                    "is_past": False,
                    "reason": "proactive_conflict",
                    "score": round(sim + urgency_boost, 4),
                }
            )
            sim += urgency_boost

        total_score = sim + lexical_bonus + concept_overlap + (0.04 * int(r["importance"] or 1))
        if total_score >= 0.28 or nid in fts_ids or (is_conflict and not is_past_event and days_away is not None and 0 <= days_away <= 2):
            scored_memories.append(
                (
                    total_score,
                    {
                        "id": nid,
                        "source_type": str(r["source_type"]),
                        "title": str(r["title"]),
                        "summary": str(r["summary"]),
                        "topics": topics,
                        "event_date": ev_date_str,
                        "event_time": ev_time_str,
                        "is_past": is_past_event,
                        "score": round(total_score, 4),
                    },
                )
            )

    scored_memories.sort(key=lambda x: x[0], reverse=True)
    proactive_alerts.sort(key=lambda x: (x["days_away"], -x["score"]))

    top_memories = [m for _, m in scored_memories[:limit]]

    # 1-hop associative graph expansion across `semantic_memory_edges`
    # Connects related projects, skills, persona rules, PDFs, or past work even when exact words differ!
    if top_memories:
        seed_ids = [int(m["id"]) for m in top_memories[:3]]
        seen_ids = {int(m["id"]) for m in top_memories} | {int(a["id"]) for a in proactive_alerts}
        placeholders = ",".join("?" for _ in seed_ids)
        try:
            edge_rows = await (
                await db.execute(
                    f"""
                    SELECT src_node_id, dst_node_id, relation_type, weight
                    FROM semantic_memory_edges
                    WHERE user_id = ?
                      AND (src_node_id IN ({placeholders}) OR dst_node_id IN ({placeholders}))
                    ORDER BY weight DESC, id DESC
                    LIMIT 12
                    """,
                    (user_id, *seed_ids, *seed_ids),
                )
            ).fetchall()
            neighbor_weights: dict[int, tuple[float, str]] = {}
            for er in edge_rows:
                s_id, d_id = int(er["src_node_id"]), int(er["dst_node_id"])
                other_id = d_id if s_id in seed_ids else s_id
                if other_id in seen_ids:
                    continue
                rel = str(er["relation_type"] or "related_topic")
                w = float(er["weight"] or 0.5)
                if other_id not in neighbor_weights or w > neighbor_weights[other_id][0]:
                    neighbor_weights[other_id] = (w, rel)
            if neighbor_weights:
                n_ids = list(neighbor_weights.keys())[:4]
                n_ph = ",".join("?" for _ in n_ids)
                n_rows = await (
                    await db.execute(
                        f"""
                        SELECT id, source_type, title, summary, topics_json, event_date, event_time, importance
                        FROM semantic_memory_nodes
                        WHERE user_id = ? AND id IN ({n_ph})
                        """,
                        (user_id, *n_ids),
                    )
                ).fetchall()
                linked_items: list[dict[str, Any]] = []
                for nr in n_rows:
                    nid = int(nr["id"])
                    w, rel = neighbor_weights.get(nid, (0.5, "related_topic"))
                    try:
                        n_topics = json.loads(nr["topics_json"] or "[]")
                    except Exception:
                        n_topics = []
                    linked_items.append(
                        {
                            "id": nid,
                            "source_type": str(nr["source_type"]),
                            "title": str(nr["title"]),
                            "summary": str(nr["summary"]),
                            "topics": n_topics,
                            "event_date": str(nr["event_date"] or ""),
                            "event_time": str(nr["event_time"] or ""),
                            "is_past": False,
                            "via_graph_edge": rel,
                            "score": round(w, 4),
                        }
                    )
                linked_items.sort(key=lambda x: x["score"], reverse=True)
                # Append up to 2 high-signal 1-hop neighbors without overflowing limit+2
                top_memories.extend(linked_items[:2])
        except Exception:
            logging.debug("1-hop semantic graph expansion skipped", exc_info=True)

    return {
        "memories": top_memories,
        "proactive_alerts": proactive_alerts[:3],
    }


async def build_semantic_proactive_context(
    user_id: int,
    user_query: str,
    tz: ZoneInfo | None = None,
    ref_dt: datetime | None = None,
) -> str:
    """Format associative memory hits + proactive graph alerts cleanly for the Agent system prompt."""
    res = await query_semantic_memory_graph(user_id, user_query, tz=tz, ref_dt=ref_dt, limit=4)
    alerts = res.get("proactive_alerts") or []
    memories = res.get("memories") or []
    if not alerts and not memories:
        return ""

    lines: list[str] = [
        "Semantic Memory & Proactive Associative Graph (auto-connected across past chats, screenshots, PDFs & links):"
    ]
    alert_ids: set[int] = set()
    for al in alerts:
        alert_ids.add(al["id"])
        when_tag = (
            "Today" if al["days_away"] == 0 else ("Tomorrow" if al["days_away"] == 1 else f"in {al['days_away']} days")
        )
        t_part = f" {al['event_time']}" if al.get("event_time") else ""
        lines.append(
            f"- [PROACTIVE_ASSOCIATIVE_ALERT | from earlier {al['source_type']} | {when_tag}: {al['event_date']}{t_part}] "
            f"{al['title']} — {al['summary'][:240]}\n"
            "  * PROACTIVE INSTRUCTION: Connect this naturally with what the user just said! "
            "Warn/remind them warmly in 1 natural sentence and offer a concrete helpful action (like a quick 5-point revision before heading out) WITHOUT sounding robotic."
        )
    for mem in memories:
        if mem["id"] in alert_ids:
            continue
        dt_part = f" | date={mem['event_date']}" if mem.get("event_date") else ""
        tm_part = f" {mem['event_time']}" if mem.get("event_time") else ""
        edge_tag = f" | linked:{mem['via_graph_edge']}" if mem.get("via_graph_edge") else ""
        past_tag = " | ALREADY_PASSED_ENDED (DO NOT treat as upcoming or wish luck!)" if mem.get("is_past") else ""
        lines.append(f"- [{mem['source_type']}{dt_part}{tm_part}{edge_tag}{past_tag}] {mem['title']}: {mem['summary'][:220]}")
    return "\n".join(lines)


def build_semantic_memory_agent_tools(user_id: int, tz: ZoneInfo, _mark) -> list:
    async def recall_semantic_memory(query: str) -> str:
        """Search associative semantic memories across past chats, uploaded photos/screenshots, PDFs, and web links."""
        _mark("recall_semantic_memory", query=query[:80])
        res = await query_semantic_memory_graph(user_id, query, tz=tz, limit=6)
        alerts = res.get("proactive_alerts") or []
        mems = res.get("memories") or []
        if not alerts and not mems:
            return "لا توجد ذكريات أو ملفات مرتبطة بهذا الموضوع في الذاكرة الدلالية حتى الآن."
        out: list[str] = []
        for al in alerts:
            out.append(f"⚠️ تنبيه استباقي ({al['event_date']} {al['event_time']}): {al['title']} — {al['summary']}")
        for m in mems:
            out.append(f"• [{m['source_type']}] {m['title']} — {m['summary']}")
        return "\n".join(out)

    return [recall_semantic_memory]
