from features.job_apply.constants import *  # noqa: F401,F403

async def init_job_applications_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS job_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            canonical_key TEXT NOT NULL,
            platform TEXT DEFAULT '',
            url TEXT NOT NULL,
            project_title TEXT DEFAULT '',
            proposed_cost TEXT DEFAULT '',
            proposed_days TEXT DEFAULT '',
            match_score INTEGER DEFAULT 0,
            risk_level TEXT DEFAULT 'low',
            status TEXT NOT NULL DEFAULT 'submitted',
            notes TEXT DEFAULT '',
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, canonical_key)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_apps_user_key ON job_applications(user_id, canonical_key)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_apps_user_time ON job_applications(user_id, applied_at DESC)"
    )
    await db.commit()


def canonicalize_project_key(url: str, user_id: int = 0) -> str:
    """Return a stable canonical identifier for a job/project URL (e.g. `mostaql.com/project/1297704`)."""
    u = sanitize_and_repair_url(url, user_id=user_id) if user_id else (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return u.lower().strip()
    canon = build_canonical_short_url(u)
    parsed = urlparse(canon)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    path = (parsed.path or "").rstrip("/")
    # Keep distinguishing query IDs on sites like Indeed/Upwork/LinkedIn when path alone isn't unique
    q_keep = ""
    if parsed.query:
        for param in parsed.query.split("&"):
            k = param.split("=", 1)[0].lower()
            if k in ("jk", "jobid", "job_id", "id", "vjk", "currentjobid"):
                q_keep = f"?{param}"
                break
    return f"{host}{path}{q_keep}".lower()


def detect_platform_name(url: str) -> str:
    host = (urlparse(url or "").netloc or "").lower().removeprefix("www.")
    for dom in _JOB_DOMAINS:
        if dom in host:
            return dom.split(".")[0].capitalize()
    return host or "Web"


def is_job_listing_url(url: str, fields_json: str = "", click_text: str = "") -> bool:
    """Detect whether a URL/form interaction is a freelance bid or job application."""
    low_u = (url or "").lower()
    host = (urlparse(low_u).netloc or "").removeprefix("www.")
    is_job_dom = any(dom in host for dom in _JOB_DOMAINS)
    has_job_path = any(seg in low_u for seg in _JOB_PATH_SEGMENTS)
    if is_job_dom and has_job_path:
        return True
    # Also detect generic company/portal application forms by button/field cues
    norm_btn = normalize_text(click_text or "")
    if any(normalize_text(cue) in norm_btn for cue in _APPLY_BUTTON_CUES):
        return True
    low_fields = (fields_json or "").lower()
    if has_job_path and any(tok in low_fields for tok in ("proposal", "cover_letter", "coverletter", "cost", "period", "details", "resume")):
        return True
    return False


async def check_duplicate_application(user_id: int, url: str) -> dict | None:
    """Return the existing application record if `user_id` already applied to this project/job."""
    await init_job_applications_table()
    ckey = canonicalize_project_key(url, user_id=user_id)
    if not ckey:
        return None
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
                   match_score, risk_level, status, applied_at
            FROM job_applications
            WHERE user_id = ? AND canonical_key = ? AND status IN ('submitted', 'already_on_site')
            LIMIT 1
            """,
            (user_id, ckey),
        )
    ).fetchone()
    return dict(row) if row else None


async def record_job_application(
    user_id: int,
    url: str,
    project_title: str = "",
    proposed_cost: str = "",
    proposed_days: str = "",
    match_score: int = 0,
    risk_level: str = "low",
    status: str = "submitted",
    notes: str = "",
) -> None:
    """Persist a verified job/freelance application in SQLite + trigger async cloud DB backup."""
    await init_job_applications_table()
    clean_url = sanitize_and_repair_url(url, user_id=user_id)
    ckey = canonicalize_project_key(clean_url, user_id=user_id)
    if not ckey:
        return
    platform = detect_platform_name(clean_url)
    db = await get_db()
    await db.execute(
        """
        INSERT INTO job_applications
            (user_id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
             match_score, risk_level, status, notes, applied_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, canonical_key) DO UPDATE SET
            url = excluded.url,
            project_title = CASE WHEN excluded.project_title != '' THEN excluded.project_title ELSE job_applications.project_title END,
            proposed_cost = CASE WHEN excluded.proposed_cost != '' THEN excluded.proposed_cost ELSE job_applications.proposed_cost END,
            proposed_days = CASE WHEN excluded.proposed_days != '' THEN excluded.proposed_days ELSE job_applications.proposed_days END,
            match_score = CASE WHEN excluded.match_score > 0 THEN excluded.match_score ELSE job_applications.match_score END,
            risk_level = excluded.risk_level,
            status = excluded.status,
            notes = excluded.notes,
            applied_at = CURRENT_TIMESTAMP
        """,
        (
            user_id,
            ckey,
            platform,
            clean_url[:400],
            (project_title or "").strip()[:180],
            str(proposed_cost or "").strip()[:40],
            str(proposed_days or "").strip()[:40],
            int(match_score or 0),
            (risk_level or "low").strip()[:20],
            (status or "submitted").strip()[:30],
            (notes or "").strip()[:240],
        ),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass


async def get_user_applied_jobs(user_id: int, limit: int = 20) -> list[dict]:
    await init_job_applications_table()
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
                   match_score, risk_level, status, applied_at
            FROM job_applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, max(1, min(limit, 50))),
        )
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 2. Skills Profile Loader + Skill Extractor

__all__ = ['init_job_applications_table', 'canonicalize_project_key', 'detect_platform_name', 'is_job_listing_url', 'check_duplicate_application', 'record_job_application', 'get_user_applied_jobs']
