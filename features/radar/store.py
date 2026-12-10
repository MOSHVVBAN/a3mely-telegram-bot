"""Storage, caching, constants, and subscription management for the Universal Freelance Radar."""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlparse

from core.brain_backup import backup_db_snapshot
from core.db import get_db

_MOSTAQL_URL = "https://mostaql.com/projects"
_KHAMSAT_URL = "https://khamsat.com/community/requests"
_KAFIIL_URL = "https://kafiil.com/projects"
_NAFEZLY_URL = "https://nafezly.com/projects"
_REMOTEOK_API_URL = "https://remoteok.com/api"
_DEFAULT_PLATFORMS = "all"

_PLATFORM_DOMAINS: dict[str, str] = {
    "mostaql": "mostaql.com",
    "khamsat": "khamsat.com",
    "kafiil": "kafiil.com",
    "nafezly": "nafezly.com",
    "wuzzuf": "wuzzuf.net",
    "upwork": "upwork.com",
    "linkedin": "linkedin.com/jobs",
    "indeed": "indeed.com",
    "fiverr": "fiverr.com",
    "freelancer": "freelancer.com",
    "bayt": "bayt.com",
    "bahr": "bahr.sa",
    "forasna": "forasna.com",
    "glassdoor": "glassdoor.com",
    "wellfound": "wellfound.com",
    "remoteok": "remoteok.com",
    "tanqeeb": "tanqeeb.com",
    "peopleperhour": "peopleperhour.com",
}

_PLATFORM_AR_NAMES: dict[str, str] = {
    "mostaql": "مستقل",
    "khamsat": "خمسات",
    "kafiil": "كفيل",
    "nafezly": "نفذلي",
    "wuzzuf": "وظف",
    "upwork": "أبوورك",
    "linkedin": "لينكدإن",
    "indeed": "إنديد",
    "fiverr": "فايفر",
    "freelancer": "فريلانسر",
    "bayt": "بيت.كوم",
    "bahr": "بحر",
    "forasna": "فرصنا",
    "glassdoor": "جلاسدور",
    "wellfound": "ويلفاوند",
    "remoteok": "ريموت أوك",
    "tanqeeb": "تنقيب",
    "peopleperhour": "بيبول بير أور",
}

_LISTING_HREF_CUES = (
    "/project/",
    "/projects/",
    "/community/requests/",
    "/job/",
    "/jobs/",
    "/vacancy/",
    "/vacancies/",
    "/opportunity/",
    "/opportunities/",
    "/career/",
    "/careers/",
    "/position/",
    "/opening/",
    "/openings/",
    "/apply",
    "/gig/",
    "/bid/",
    "/work/",
    "jobid=",
    "job_id=",
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_PROJECT_CACHE: dict[str, dict[str, Any]] = {}


async def init_freelance_radar_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_subs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            last_seen_ids TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            platforms TEXT DEFAULT 'all',
            auto_apply INTEGER DEFAULT 0,
            min_match_score INTEGER DEFAULT 70,
            custom_urls TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_ddl in (
        "ALTER TABLE freelance_radar_subs ADD COLUMN platforms TEXT DEFAULT 'all'",
        "ALTER TABLE freelance_radar_subs ADD COLUMN auto_apply INTEGER DEFAULT 0",
        "ALTER TABLE freelance_radar_subs ADD COLUMN min_match_score INTEGER DEFAULT 70",
        "ALTER TABLE freelance_radar_subs ADD COLUMN custom_urls TEXT DEFAULT ''",
    ):
        try:
            await db.execute(col_ddl)
        except Exception:
            pass

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_items (
            item_id TEXT PRIMARY KEY,
            platform TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            body_text TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _cache_project_item(item: dict[str, Any]) -> None:
    pid = str(item["id"])
    _PROJECT_CACHE[pid] = item
    bare = pid.split(":", 1)[-1]
    if bare and bare not in _PROJECT_CACHE:
        _PROJECT_CACHE[bare] = item


async def _persist_radar_item(item: dict[str, Any], body_text: str = "") -> None:
    _cache_project_item(item)
    try:
        await init_freelance_radar_table()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO freelance_radar_items (item_id, platform, url, title, body_text)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                body_text = CASE WHEN excluded.body_text != '' THEN excluded.body_text ELSE freelance_radar_items.body_text END,
                title = excluded.title
            """,
            (
                str(item["id"])[:64],
                str(item.get("platform") or "Web")[:48],
                str(item["url"])[:500],
                str(item["title"])[:200],
                (body_text or item.get("snippet") or "")[:6000],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed saving radar item", exc_info=True)


async def _load_radar_item(pid: str) -> dict[str, Any] | None:
    if pid in _PROJECT_CACHE:
        return _PROJECT_CACHE[pid]
    try:
        await init_freelance_radar_table()
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT item_id, platform, url, title, body_text FROM freelance_radar_items WHERE item_id = ? OR item_id LIKE ? LIMIT 1",
                (pid, f"%:{pid}"),
            )
        ).fetchone()
        if row:
            item = {
                "id": str(row["item_id"]),
                "platform": str(row["platform"]),
                "url": str(row["url"]),
                "title": str(row["title"]),
                "snippet": str(row["body_text"] or row["title"])[:350],
                "full_text": str(row["body_text"] or row["title"]),
            }
            _cache_project_item(item)
            return item
    except Exception:
        pass
    return None


def _friendly_platform_label(url_or_name: str) -> tuple[str, str]:
    low = (url_or_name or "").lower().strip()
    for key, ar_lbl in _PLATFORM_AR_NAMES.items():
        if key in low or _PLATFORM_DOMAINS.get(key, key) in low:
            return key.capitalize(), ar_lbl
    if low.startswith(("http://", "https://")):
        host = (urlparse(low).netloc or "Web").removeprefix("www.")
        return host, host
    clean = (url_or_name or "Web").strip()
    return clean.capitalize(), clean


async def subscribe_radar(
    user_id: int,
    chat_id: int,
    keywords: str = "",
    platforms: str = "all",
    auto_apply: bool = False,
    min_match_score: int = 70,
    custom_urls: str = "",
) -> None:
    await init_freelance_radar_table()
    clean_kw = keywords.strip()
    if not clean_kw:
        from features.job_apply_engine import load_user_skills_profile

        prof = await load_user_skills_profile(user_id)
        if prof.get("known_skills"):
            clean_kw = ", ".join(sorted(prof["known_skills"])[:8])
    db = await get_db()
    await db.execute(
        """
        INSERT INTO freelance_radar_subs
            (user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score, custom_urls)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id=excluded.chat_id,
            keywords=CASE WHEN excluded.keywords != '' THEN excluded.keywords ELSE freelance_radar_subs.keywords END,
            active=1,
            platforms=excluded.platforms,
            auto_apply=excluded.auto_apply,
            min_match_score=excluded.min_match_score,
            custom_urls=CASE WHEN excluded.custom_urls != '' THEN excluded.custom_urls ELSE freelance_radar_subs.custom_urls END
        """,
        (
            user_id,
            chat_id,
            clean_kw,
            (platforms or "all").strip(),
            1 if auto_apply else 0,
            int(min_match_score),
            (custom_urls or "").strip()[:1000],
        ),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass


async def set_radar_auto_apply(user_id: int, enabled: bool) -> bool:
    await init_freelance_radar_table()
    db = await get_db()
    cur = await db.execute(
        "UPDATE freelance_radar_subs SET auto_apply = ?, active = 1 WHERE user_id = ?",
        (1 if enabled else 0, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def get_radar_status(user_id: int) -> dict[str, Any] | None:
    await init_freelance_radar_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score, custom_urls "
            "FROM freelance_radar_subs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    return dict(row) if row else None


async def stop_radar(user_id: int) -> None:
    await init_freelance_radar_table()
    db = await get_db()
    await db.execute("UPDATE freelance_radar_subs SET active=0 WHERE user_id=?", (user_id,))
    await db.commit()