"""SQLite persistence & semantic/lexical matching for Synthesized Reusable Skills."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from core.db import get_db
from knowledge.text_utils import normalize_text

_STOPWORDS = frozenset({
    "في", "من", "على", "علي", "الى", "إلى", "عن", "مع", "هذا", "هذه", "اللي", "عشان",
    "علشان", "عايز", "عايزك", "محتاج", "ممكن", "لو", "سمحت", "اعمل", "اعملي", "هات", "هاتلي",
    "شوف", "شوفلي", "يا", "انا", "انت", "ده", "دي", "كده", "the", "and", "for", "with", "please",
    "can", "you", "get", "me", "from", "into", "that", "this",
})


async def init_synthesized_skills_tables() -> None:
    """Create `synthesized_skills` and `skill_execution_runs` tables in SQLite."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS synthesized_skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            skill_key TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            trigger_keywords_json TEXT NOT NULL DEFAULT '[]',
            steps_json TEXT NOT NULL DEFAULT '[]',
            selectors_json TEXT NOT NULL DEFAULT '{}',
            aggregator TEXT NOT NULL DEFAULT 'summary',
            sample_query TEXT NOT NULL DEFAULT '',
            success_count INTEGER NOT NULL DEFAULT 1,
            fail_count INTEGER NOT NULL DEFAULT 0,
            avg_latency_ms REAL NOT NULL DEFAULT 0.0,
            active INTEGER NOT NULL DEFAULT 1,
            last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, skill_key)
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS skill_execution_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            skill_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            query_text TEXT NOT NULL DEFAULT '',
            succeeded INTEGER NOT NULL DEFAULT 1,
            latency_ms REAL NOT NULL DEFAULT 0.0,
            tokens_saved_est INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_synth_skills_user_active ON synthesized_skills(user_id, active, success_count DESC)"
    )
    await db.commit()


def extract_skill_tokens(text: str) -> list[str]:
    """Extract normalized Arabic/English/domain tokens for lightweight $0 skill matching."""
    raw = (text or "").strip()
    if not raw:
        return []
    # Extract domain hostnames explicitly (e.g. amazon.eg, mostaql.com, fiverr.com)
    hosts = re.findall(r"(?:https?://)?(?:www\.)?([a-zA-Z0-9-]+\.[a-zA-Z]{2,})", raw.lower())
    norm = normalize_text(raw)
    words = re.findall(r"[a-z0-9_.-]{3,}|[\u0621-\u064a]{3,}", norm)
    out: list[str] = []
    seen: set[str] = set()
    for tok in hosts + words:
        t = tok.strip(".,;:!?/()[]\"'")
        if len(t) < 3 or t in _STOPWORDS or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out[:24]


def build_skill_key(name: str, steps: list[dict[str, Any]], trigger_keywords: list[str]) -> str:
    """Create a deterministic deduplication key from tool chain + primary intent keywords."""
    tool_chain = ">".join(str(s.get("tool") or "") for s in steps if isinstance(s, dict))
    kw_part = ",".join(sorted(set(normalize_text(k) for k in trigger_keywords if k))[:5])
    sig = f"{tool_chain}|{kw_part or normalize_text(name)[:60]}"
    return hashlib.sha1(sig.encode("utf-8")).hexdigest()[:20]


def _hydrate_skill_row(row) -> dict[str, Any]:
    d = dict(row)
    for src_col, dst_key, default_val in (
        ("trigger_keywords_json", "trigger_keywords", []),
        ("steps_json", "steps", []),
        ("selectors_json", "selectors", {}),
    ):
        try:
            d[dst_key] = json.loads(d.get(src_col) or json.dumps(default_val))
        except Exception:
            d[dst_key] = default_val
    return d


async def upsert_synthesized_skill(
    user_id: int,
    name: str,
    description: str,
    trigger_keywords: list[str],
    steps: list[dict[str, Any]],
    *,
    selectors: dict[str, Any] | None = None,
    aggregator: str = "summary",
    sample_query: str = "",
) -> tuple[int, bool]:
    """Save or reinforce a synthesized skill in SQLite. Returns `(skill_id, is_new)`."""
    if not user_id or not steps:
        return 0, False
    await init_synthesized_skills_tables()
    clean_name = re.sub(r"\s+", " ", (name or "مهارة محفوظة").strip())[:120]
    clean_kws = []
    seen_kw: set[str] = set()
    for kw in trigger_keywords or []:
        k_norm = normalize_text(str(kw or "").strip())
        if len(k_norm) >= 2 and k_norm not in seen_kw:
            seen_kw.add(k_norm)
            clean_kws.append(k_norm)
    skill_key = build_skill_key(clean_name, steps, clean_kws)

    db = await get_db()
    existing = await (
        await db.execute(
            "SELECT id, success_count FROM synthesized_skills WHERE user_id = ? AND skill_key = ?",
            (int(user_id), skill_key),
        )
    ).fetchone()
    if existing:
        await db.execute(
            """
            UPDATE synthesized_skills
            SET name = ?, description = ?, trigger_keywords_json = ?, steps_json = ?,
                selectors_json = ?, aggregator = ?, sample_query = ?,
                success_count = success_count + 1, active = 1, last_used_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (
                clean_name,
                (description or "")[:300],
                json.dumps(clean_kws[:20], ensure_ascii=False),
                json.dumps(steps[:8], ensure_ascii=False),
                json.dumps(selectors or {}, ensure_ascii=False),
                (aggregator or "summary")[:32],
                (sample_query or "")[:400],
                int(existing["id"]),
                int(user_id),
            ),
        )
        await db.commit()
        return int(existing["id"]), False

    cur = await db.execute(
        """
        INSERT INTO synthesized_skills
            (user_id, skill_key, name, description, trigger_keywords_json, steps_json,
             selectors_json, aggregator, sample_query, success_count, active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1)
        """,
        (
            int(user_id),
            skill_key,
            clean_name,
            (description or "")[:300],
            json.dumps(clean_kws[:20], ensure_ascii=False),
            json.dumps(steps[:8], ensure_ascii=False),
            json.dumps(selectors or {}, ensure_ascii=False),
            (aggregator or "summary")[:32],
            (sample_query or "")[:400],
        ),
    )
    await db.commit()
    return int(cur.lastrowid), True


async def list_user_skills(user_id: int, active_only: bool = True, limit: int = 20) -> list[dict[str, Any]]:
    await init_synthesized_skills_tables()
    db = await get_db()
    where = "WHERE user_id = ? AND active = 1" if active_only else "WHERE user_id = ?"
    rows = await (
        await db.execute(
            f"""
            SELECT * FROM synthesized_skills
            {where}
            ORDER BY success_count DESC, last_used_at DESC
            LIMIT ?
            """,
            (int(user_id), int(limit)),
        )
    ).fetchall()
    return [_hydrate_skill_row(r) for r in rows]


async def get_skill_by_id(user_id: int, skill_id: int) -> dict[str, Any] | None:
    await init_synthesized_skills_tables()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT * FROM synthesized_skills WHERE id = ? AND user_id = ? AND active = 1",
            (int(skill_id), int(user_id)),
        )
    ).fetchone()
    return _hydrate_skill_row(row) if row else None


async def delete_synthesized_skill(user_id: int, skill_id: int) -> bool:
    await init_synthesized_skills_tables()
    db = await get_db()
    cur = await db.execute(
        "UPDATE synthesized_skills SET active = 0 WHERE id = ? AND user_id = ?",
        (int(skill_id), int(user_id)),
    )
    await db.commit()
    return cur.rowcount > 0


async def find_matching_skill(
    user_id: int,
    user_query: str,
    *,
    min_score: float = 0.56,
) -> tuple[dict[str, Any] | None, float]:
    """Find the best matching reusable synthesized skill for `user_query` at $0 API cost."""
    skills = await list_user_skills(user_id, active_only=True, limit=30)
    if not skills:
        return None, 0.0

    q_norm = normalize_text(user_query or "")
    q_tokens = set(extract_skill_tokens(user_query))
    if not q_tokens:
        return None, 0.0

    best_skill: dict[str, Any] | None = None
    best_score = 0.0

    for sk in skills:
        # Skip flaky skills that repeatedly failed
        if int(sk.get("fail_count") or 0) >= 3 and int(sk.get("fail_count") or 0) > int(sk.get("success_count") or 0):
            continue
        kws = [normalize_text(k) for k in (sk.get("trigger_keywords") or []) if k]
        sample_toks = set(extract_skill_tokens(sk.get("sample_query") or ""))
        name_toks = set(extract_skill_tokens(sk.get("name") or ""))
        sk_toks = set(kws) | name_toks | sample_toks
        if not sk_toks:
            continue

        # Exact URL host bonus when query targets the same website as the saved skill
        q_hosts = set(re.findall(r"(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z]{2,})", (user_query or "").lower()))
        sk_hosts = set(
            re.findall(
                r"(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z]{2,})",
                json.dumps(sk.get("steps") or [], ensure_ascii=False).lower() + " " + (sk.get("sample_query") or "").lower(),
            )
        )
        # If both specify a domain and domains conflict -> never falsely match across unrelated sites!
        if q_hosts and sk_hosts and not (q_hosts & sk_hosts):
            continue

        kw_hits = sum(1 for k in kws if k in q_norm or k in q_tokens)
        kw_cov = (kw_hits / max(1, min(len(kws), 6))) if kws else 0.0
        overlap = len(q_tokens & sk_toks)
        tok_cov = overlap / max(1, min(len(q_tokens), len(sk_toks), 6))
        host_bonus = 0.18 if (q_hosts and sk_hosts and (q_hosts & sk_hosts)) else 0.0
        score = min(1.0, (0.58 * kw_cov) + (0.42 * tok_cov) + host_bonus)

        if score > best_score and overlap >= 2:
            best_score = score
            best_skill = sk

    if best_skill and best_score >= min_score:
        return best_skill, round(best_score, 3)
    return None, round(best_score, 3)


async def record_skill_run(
    skill_id: int,
    user_id: int,
    query_text: str,
    *,
    succeeded: bool,
    latency_ms: float,
    tokens_saved_est: int = 1800,
) -> None:
    await init_synthesized_skills_tables()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO skill_execution_runs (skill_id, user_id, query_text, succeeded, latency_ms, tokens_saved_est)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (int(skill_id), int(user_id), (query_text or "")[:300], 1 if succeeded else 0, round(latency_ms, 1), int(tokens_saved_est)),
    )
    if succeeded:
        await db.execute(
            """
            UPDATE synthesized_skills
            SET success_count = success_count + 1,
                avg_latency_ms = CASE WHEN avg_latency_ms <= 0 THEN ? ELSE (avg_latency_ms * 0.7 + ? * 0.3) END,
                last_used_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (round(latency_ms, 1), round(latency_ms, 1), int(skill_id), int(user_id)),
        )
    else:
        await db.execute(
            "UPDATE synthesized_skills SET fail_count = fail_count + 1 WHERE id = ? AND user_id = ?",
            (int(skill_id), int(user_id)),
        )
    await db.commit()


async def get_skill_stats(user_id: int | None = None) -> dict[str, Any]:
    await init_synthesized_skills_tables()
    db = await get_db()
    if user_id:
        row = await (
            await db.execute(
                "SELECT COUNT(*) AS cnt, SUM(success_count) AS uses FROM synthesized_skills WHERE user_id = ? AND active = 1",
                (int(user_id),),
            )
        ).fetchone()
        r2 = await (
            await db.execute(
                "SELECT COUNT(*) AS runs, SUM(tokens_saved_est) AS saved FROM skill_execution_runs WHERE user_id = ? AND succeeded = 1",
                (int(user_id),),
            )
        ).fetchone()
    else:
        row = await (
            await db.execute("SELECT COUNT(*) AS cnt, SUM(success_count) AS uses FROM synthesized_skills WHERE active = 1")
        ).fetchone()
        r2 = await (
            await db.execute("SELECT COUNT(*) AS runs, SUM(tokens_saved_est) AS saved FROM skill_execution_runs WHERE succeeded = 1")
        ).fetchone()
    return {
        "active_skills": int((row["cnt"] if row else 0) or 0),
        "total_uses": int((row["uses"] if row else 0) or 0),
        "replayed_runs": int((r2["runs"] if r2 else 0) or 0),
        "tokens_saved_est": int((r2["saved"] if r2 else 0) or 0),
    }
