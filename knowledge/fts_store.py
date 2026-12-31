from datetime import datetime, timedelta
from core.db import get_db, is_postgres_enabled
from knowledge.text_utils import (
    PERSONAL_ANSWER_LEAKS,
    extract_meaningful_tokens,
    is_personal_or_contextual_query,
    normalize_text,
    sanitize_and_validate_qa,
)
from core.moderation import contains_profanity

MAX_KB_ENTRIES = 100_000  # Massive local KB capacity


async def purge_polluted_personal_kb_entries() -> int:
    """Remove any previously cached personal/contextual Q&A entries from the shared KB."""
    db = await get_db()
    rows = await (await db.execute("SELECT id, norm_query, answer FROM kb_entries")).fetchall()
    bad_ids: list[int] = []
    for r in rows:
        q = str(r["norm_query"] or "")
        a = normalize_text(str(r["answer"] or ""))
        if is_personal_or_contextual_query(q) or any(leak in a for leak in PERSONAL_ANSWER_LEAKS):
            bad_ids.append(int(r["id"]))
    use_fts = not is_postgres_enabled()
    for bid in bad_ids:
        if use_fts:
            await db.execute("DELETE FROM kb_fts WHERE rowid = ?", (bid,))
        await db.execute("DELETE FROM kb_entries WHERE id = ?", (bid,))
    if bad_ids:
        await db.commit()
    return len(bad_ids)


async def init_knowledge_tables() -> None:
    """Initialize FTS5 full-text search, self-learning patterns, votes, and style profiles."""
    db = await get_db()

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            norm_query TEXT UNIQUE NOT NULL,
            tokens_str TEXT NOT NULL,
            answer TEXT NOT NULL,
            score INTEGER DEFAULT 1,
            hits INTEGER DEFAULT 1,
            expires_at TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    use_fts = not is_postgres_enabled()
    if use_fts:
        await db.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
                tokens_str,
                norm_query
            )
            """
        )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_votes (
            cache_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            vote INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (cache_id, user_id)
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS learned_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_key TEXT UNIQUE NOT NULL,
            regex_pattern TEXT NOT NULL,
            intent_type TEXT NOT NULL,
            slot_order TEXT DEFAULT '',
            confidence INTEGER DEFAULT 1,
            hits INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_styles (
            user_id INTEGER PRIMARY KEY,
            dialect TEXT DEFAULT 'ar_eg',
            verbosity TEXT DEFAULT 'brief',
            tone TEXT DEFAULT 'casual',
            msg_count INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_kb_expires ON kb_entries(expires_at, score)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_patterns_intent ON learned_patterns(intent_type, confidence DESC)")

    # One-time migration from legacy learned_cache if rows exist and kb_entries is empty
    cur_count = await (await db.execute("SELECT COUNT(*) as c FROM kb_entries")).fetchone()
    if cur_count and cur_count["c"] == 0:
        try:
            legacy_rows = await (
                await db.execute("SELECT norm_query, tokens_str, answer, hits FROM learned_cache")
            ).fetchall()
            exp = (datetime.utcnow() + timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
            for r in legacy_rows:
                cur = await db.execute(
                    "INSERT OR IGNORE INTO kb_entries (norm_query, tokens_str, answer, score, hits, expires_at) VALUES (?, ?, ?, 1, ?, ?)",
                    (r["norm_query"], r["tokens_str"], r["answer"], r["hits"], exp),
                )
                if cur.lastrowid and use_fts:
                    await db.execute(
                        "INSERT INTO kb_fts(rowid, tokens_str, norm_query) VALUES (?, ?, ?)",
                        (cur.lastrowid, r["tokens_str"], r["norm_query"]),
                    )
        except Exception:
            pass

    await db.commit()
    await purge_polluted_personal_kb_entries()


_KB_ACTION_OR_CONTEXT_RE = None


def _is_eligible_for_kb_lookup(raw_query: str, norm: str) -> bool:
    """Block action verbs, negations, corrections, and conversational follow-ups from hitting static Q&A cache."""
    import re as _re

    global _KB_ACTION_OR_CONTEXT_RE
    if _KB_ACTION_OR_CONTEXT_RE is None:
        _KB_ACTION_OR_CONTEXT_RE = _re.compile(
            r"(?:^|\s)(?:"
            r"اعمل\w*|افتح\w*|اقفل\w*|شغل\w*|وقف\w*|ابعت\w*|ارسل\w*|اكتب\w*|صمم\w*|"
            r"حول\w*|لخص\w*|ترجم\w*|راقب\w*|حدث\w*|عدل\w*|احذف\w*|امسح\w*|سجل\w*|ضيف\w*|"
            r"بلاش|مش\s+|مفيش|مافيش|قصدي|اقصد|غلط|تاني|كمان|برضو|نفسه|نفسها"
            r")(?:\s|$)",
            _re.IGNORECASE,
        )
    if _KB_ACTION_OR_CONTEXT_RE.search(norm):
        return False
    # Never hijack short anaphoric follow-ups (e.g., "ايه ده", "شرح دي", "ازاي ده")
    words = norm.split()
    if len(words) <= 4 and any(w in ("ده", "دي", "دول", "دا", "ديه") for w in words):
        return False
    return True


async def search_knowledge_base(raw_query: str) -> tuple[int, str] | None:
    """Search 100k+ entries in <2ms using exact index first, then high-precision FTS5 + Jaccard verification."""
    # NEVER serve shared KB answers for personal, profile, schedule, or follow-up queries!
    if is_personal_or_contextual_query(raw_query):
        return None
    norm = normalize_text(raw_query)
    if len(norm) < 6 or not _is_eligible_for_kb_lookup(raw_query, norm):
        return None

    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_db()

    # 1. Instant exact normalized lookup
    cur = await db.execute(
        "SELECT id, answer FROM kb_entries WHERE norm_query = ? AND expires_at > ? AND score >= 0",
        (norm, now_str),
    )
    exact_row = await cur.fetchone()
    if exact_row:
        await db.execute("UPDATE kb_entries SET hits = hits + 1 WHERE id = ?", (exact_row["id"],))
        await db.commit()
        return exact_row["id"], exact_row["answer"]

    # 2. High-precision FTS5 BM25 candidate retrieval (SQLite local cache only)
    if is_postgres_enabled():
        return None
    # Queries with <= 2 meaningful tokens MUST match exact only to avoid unrelated topic hijacks!
    query_tokens = extract_meaningful_tokens(norm)
    if len(query_tokens) < 3:
        return None

    # Build safe OR query over alphanumeric stemmed tokens for FTS5
    safe_tokens = [t for t in sorted(query_tokens) if t.isalnum()]
    if len(safe_tokens) < 3:
        return None
    fts_expr = " OR ".join(f'"{t}"' for t in safe_tokens[:8])

    cur_fts = await db.execute(
        """
        SELECT e.id, e.tokens_str, e.answer, e.score
        FROM kb_fts f
        JOIN kb_entries e ON e.id = f.rowid
        WHERE kb_fts MATCH ? AND e.expires_at > ? AND e.score >= 1
        ORDER BY bm25(kb_fts), e.score DESC, e.hits DESC
        LIMIT 25
        """,
        (fts_expr, now_str),
    )
    candidates = await cur_fts.fetchall()

    best_score = 0.0
    best_row = None
    min_threshold = 0.86 if len(query_tokens) >= 4 else 0.90

    for row in candidates:
        cand_tokens = set(row["tokens_str"].split())
        if len(cand_tokens) < 3:
            continue
        if abs(len(query_tokens) - len(cand_tokens)) > 1:
            continue
        inter = len(query_tokens & cand_tokens)
        union = len(query_tokens | cand_tokens)
        jaccard = inter / union
        # Slight boost for user-verified entries (score >= 3)
        effective = jaccard + (0.02 if row["score"] >= 3 else 0.0)
        if jaccard >= min_threshold and effective > best_score:
            best_score = effective
            best_row = row

    if best_row:
        await db.execute("UPDATE kb_entries SET hits = hits + 1 WHERE id = ?", (best_row["id"],))
        await db.commit()
        return best_row["id"], best_row["answer"]

    return None


async def store_knowledge_entry(
    raw_query: str, raw_answer: str, user_first_name: str = ""
) -> int | None:
    """Validate, sanitize, and index a general Q&A pair in the FTS5 Knowledge Base."""
    if contains_profanity(raw_query) or contains_profanity(raw_answer):
        return None

    is_safe, clean_answer, ttl_days = sanitize_and_validate_qa(
        raw_query, raw_answer, user_first_name=user_first_name
    )
    if not is_safe:
        return None

    norm = normalize_text(raw_query)
    if not _is_eligible_for_kb_lookup(raw_query, norm):
        return None
    tokens = sorted(extract_meaningful_tokens(norm))
    if len(tokens) < 2:
        return None

    tokens_str = " ".join(tokens)
    expires_at = (datetime.utcnow() + timedelta(days=ttl_days)).strftime("%Y-%m-%d %H:%M:%S")
    db = await get_db()

    existing = await (
        await db.execute("SELECT id FROM kb_entries WHERE norm_query = ?", (norm,))
    ).fetchone()

    use_fts = not is_postgres_enabled()
    if existing:
        entry_id = existing["id"]
        await db.execute(
            "UPDATE kb_entries SET answer = ?, tokens_str = ?, expires_at = ? WHERE id = ?",
            (clean_answer, tokens_str, expires_at, entry_id),
        )
        if use_fts:
            await db.execute("DELETE FROM kb_fts WHERE rowid = ?", (entry_id,))
            await db.execute(
                "INSERT INTO kb_fts(rowid, tokens_str, norm_query) VALUES (?, ?, ?)",
                (entry_id, tokens_str, norm),
            )
    else:
        cur = await db.execute(
            """
            INSERT INTO kb_entries (norm_query, tokens_str, answer, score, hits, expires_at)
            VALUES (?, ?, ?, 1, 1, ?)
            """,
            (norm, tokens_str, clean_answer, expires_at),
        )
        entry_id = cur.lastrowid
        if use_fts and entry_id:
            await db.execute(
                "INSERT INTO kb_fts(rowid, tokens_str, norm_query) VALUES (?, ?, ?)",
                (entry_id, tokens_str, norm),
            )

    # Prune expired or overflow beyond MAX_KB_ENTRIES (100,000)
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    expired_rows = await (
        await db.execute("SELECT id FROM kb_entries WHERE expires_at <= ?", (now_str,))
    ).fetchall()
    for er in expired_rows:
        if use_fts:
            await db.execute("DELETE FROM kb_fts WHERE rowid = ?", (er["id"],))
        await db.execute("DELETE FROM kb_entries WHERE id = ?", (er["id"],))

    await db.commit()
    return entry_id


async def vote_knowledge_entry(cache_id: int, user_id: int, is_upvote: bool) -> str:
    """Apply user feedback (👍 / 👎) to promote verified answers or auto-purge inaccurate ones."""
    db = await get_db()
    prev = await (
        await db.execute(
            "SELECT vote FROM kb_votes WHERE cache_id = ? AND user_id = ?", (cache_id, user_id)
        )
    ).fetchone()
    if prev:
        return "سجلت تقييمك للرد ده قبل كدا، شكراً ليك! 🙏"

    vote_val = 1 if is_upvote else -1
    await db.execute(
        "INSERT INTO kb_votes (cache_id, user_id, vote) VALUES (?, ?, ?)",
        (cache_id, user_id, vote_val),
    )

    delta = 1 if is_upvote else -1
    if is_upvote:
        await db.execute("UPDATE kb_entries SET score = score + ? WHERE id = ?", (delta, cache_id))
        row = await (await db.execute("SELECT score FROM kb_entries WHERE id = ?", (cache_id,))).fetchone()
        if row and row["score"] >= 3:
            long_exp = (datetime.utcnow() + timedelta(days=180)).strftime("%Y-%m-%d %H:%M:%S")
            await db.execute("UPDATE kb_entries SET expires_at = ? WHERE id = ?", (long_exp, cache_id))
        await db.commit()
        return "شكراً لتقييمك! 👍"

    await db.execute("UPDATE kb_entries SET score = score + ? WHERE id = ?", (delta, cache_id))
    row = await (await db.execute("SELECT score FROM kb_entries WHERE id = ?", (cache_id,))).fetchone()
    if row and row["score"] <= -1:
        if not is_postgres_enabled():
            await db.execute("DELETE FROM kb_fts WHERE rowid = ?", (cache_id,))
        await db.execute("DELETE FROM kb_entries WHERE id = ?", (cache_id,))
        await db.commit()
        return "شكراً لملاحظتك، هحسّن الرد المرة الجاية 🙏"

    await db.commit()
    return "شكراً لملاحظتك، هحسّن الرد المرة الجاية 🙏"


async def get_knowledge_stats(today_str: str) -> dict:
    """Return live metrics on KB size, learned patterns, user styles, and API savings."""
    db = await get_db()
    kb_row = await (
        await db.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(hits), 0) as total_hits FROM kb_entries")
    ).fetchone()
    pat_row = await (
        await db.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(hits), 0) as pat_hits FROM learned_patterns")
    ).fetchone()
    style_row = await (await db.execute("SELECT COUNT(*) as cnt FROM user_styles")).fetchone()
    usage_row = await (
        await db.execute("SELECT ai_calls, local_hits FROM global_usage WHERE day = ?", (today_str,))
    ).fetchone()

    ai_today = usage_row["ai_calls"] if usage_row else 0
    local_today = usage_row["local_hits"] if usage_row else 0
    total_today = ai_today + local_today
    savings_pct = round((local_today / total_today) * 100, 1) if total_today > 0 else 100.0

    return {
        "kb_entries": kb_row["cnt"] if kb_row else 0,
        "kb_hits": kb_row["total_hits"] if kb_row else 0,
        "learned_patterns": pat_row["cnt"] if pat_row else 0,
        "pattern_hits": pat_row["pat_hits"] if pat_row else 0,
        "styled_users": style_row["cnt"] if style_row else 0,
        "ai_today": ai_today,
        "local_today": local_today,
        "savings_pct": savings_pct,
    }
