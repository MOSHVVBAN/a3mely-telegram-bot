import aiosqlite
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.db_pg import (
    AsyncPGConnectionAdapter,
    create_pg_adapter,
    get_database_url,
    is_postgres_enabled,
    is_postgres_url,
)

DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"

_db_conn: aiosqlite.Connection | AsyncPGConnectionAdapter | None = None
# asyncpg pools are bound to the event loop that created them; app.py runs FastAPI and
# the Telegram bot on separate event loops, so keep one PG pool per active event loop.
_pg_conns_by_loop: dict[int, tuple[asyncio.AbstractEventLoop, AsyncPGConnectionAdapter]] = {}


def is_postgres() -> bool:
    """Return True when the active backend is PostgreSQL (DATABASE_URL configured)."""
    if _pg_conns_by_loop or isinstance(_db_conn, AsyncPGConnectionAdapter):
        return True
    return is_postgres_enabled()


async def get_db() -> Any:
    """Return a loop-bound asyncpg pool adapter (when DATABASE_URL is set) or WAL SQLite connection."""
    global _db_conn
    dsn = get_database_url()
    if is_postgres_url(dsn):
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
        # Prune any stale entries from closed event loops
        for dead_id in [k for k, (lp, _) in list(_pg_conns_by_loop.items()) if lp.is_closed()]:
            _pg_conns_by_loop.pop(dead_id, None)
        entry = _pg_conns_by_loop.get(loop_id)
        if entry is not None and not entry[0].is_closed():
            return entry[1]
        adapter = await create_pg_adapter(dsn)
        _pg_conns_by_loop[loop_id] = (loop, adapter)
        return adapter

    if _db_conn is None:
        _db_conn = await aiosqlite.connect(DB_PATH, timeout=15.0)
        _db_conn.row_factory = aiosqlite.Row
        await _db_conn.execute("PRAGMA journal_mode=WAL")
        await _db_conn.execute("PRAGMA synchronous=NORMAL")
        await _db_conn.execute("PRAGMA busy_timeout=10000")
        await _db_conn.execute("PRAGMA temp_store=MEMORY")
        await _db_conn.execute("PRAGMA cache_size=-64000")
    return _db_conn


async def close_db() -> None:
    """Close the current loop's database connection/pool cleanly on shutdown."""
    global _db_conn
    try:
        loop_id = id(asyncio.get_running_loop())
        entry = _pg_conns_by_loop.pop(loop_id, None)
        if entry is not None:
            await entry[1].close()
    except RuntimeError:
        pass
    if _db_conn is not None:
        await _db_conn.close()
        _db_conn = None
    try:
        from core.db_pg_sync import close_sync_db
        close_sync_db()
    except Exception:
        pass


async def init_db() -> None:
    """Initialize schema, self-learning tables, and high-concurrency indexes."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            first_name TEXT DEFAULT '',
            briefing_enabled INTEGER DEFAULT 1,
            briefing_hour INTEGER DEFAULT 9,
            briefing_pinned INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS global_usage (
            day TEXT PRIMARY KEY,
            ai_calls INTEGER DEFAULT 0,
            local_hits INTEGER DEFAULT 0
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS learned_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            norm_query TEXT UNIQUE NOT NULL,
            tokens_str TEXT NOT NULL,
            answer TEXT NOT NULL,
            hits INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_shortcuts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            trigger_phrase TEXT NOT NULL,
            action_type TEXT NOT NULL,
            action_payload TEXT NOT NULL,
            UNIQUE(user_id, trigger_phrase)
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            fact TEXT NOT NULL,
            category TEXT DEFAULT 'general',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            due_date TEXT DEFAULT '',
            done INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            currency TEXT DEFAULT 'EGP',
            category TEXT NOT NULL,
            note TEXT DEFAULT '',
            spent_at TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            run_at TEXT NOT NULL,
            sent INTEGER DEFAULT 0,
            cron_expr TEXT DEFAULT NULL
        )
        """
    )

    migrations = [
        "ALTER TABLE reminders ADD COLUMN cron_expr TEXT DEFAULT NULL",
        "ALTER TABLE reminders ADD COLUMN fired_at TEXT DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN briefing_pinned INTEGER DEFAULT 0",
        "ALTER TABLE global_usage ADD COLUMN local_hits INTEGER DEFAULT 0",
    ]
    for sql in migrations:
        try:
            await db.execute(sql)
        except Exception:
            pass

    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages(user_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_memories_user_id ON memories(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_tasks_user_done ON tasks(user_id, done)",
        "CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, spent_at)",
        "CREATE INDEX IF NOT EXISTS idx_reminders_user_sent ON reminders(user_id, sent)",
        "CREATE INDEX IF NOT EXISTS idx_reminders_pending ON reminders(sent)",
        "CREATE INDEX IF NOT EXISTS idx_users_briefing ON users(briefing_enabled, briefing_hour)",
        "CREATE INDEX IF NOT EXISTS idx_learned_norm ON learned_cache(norm_query)",
        "CREATE INDEX IF NOT EXISTS idx_shortcuts_user ON user_shortcuts(user_id, trigger_phrase)",
    ]
    for idx_sql in indexes:
        await db.execute(idx_sql)

    await db.commit()


# --- Users & Adaptive Habit Learning ---

async def upsert_user(user_id: int, chat_id: int, first_name: str = "", current_hour: int | None = None) -> None:
    """Register/update user, and adaptively learn their morning wake-up hour (6..11 AM) unless pinned."""
    db = await get_db()
    await db.execute(
        """
        INSERT INTO users (user_id, chat_id, first_name)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id = excluded.chat_id,
            first_name = CASE WHEN excluded.first_name != '' THEN excluded.first_name ELSE users.first_name END
        """,
        (user_id, chat_id, first_name or ""),
    )
    if current_hour is not None and 6 <= current_hour <= 11:
        await db.execute(
            "UPDATE users SET briefing_hour = ? WHERE user_id = ? AND briefing_pinned = 0",
            (current_hour, user_id),
        )
    await db.commit()


async def check_and_record_ai_call(today_str: str, global_daily_cap: int) -> tuple[bool, str]:
    """Verify emergency global safety cap (no paywall for users) and record an AI call."""
    db = await get_db()
    cursor = await db.execute("SELECT ai_calls FROM global_usage WHERE day = ?", (today_str,))
    row = await cursor.fetchone()
    current_global = row["ai_calls"] if row else 0

    if current_global >= global_daily_cap:
        return (
            False,
            "⚠️ السيرفر عليه ضغط قياسي حالياً! تقدر تكمل استخدام المهام والتذكيرات والمصاريف فوراً (شغالة محلياً بذكاء ذاتي)، وجرب سؤالك تاني بعد شوية.",
        )

    await db.execute(
        """
        INSERT INTO global_usage (day, ai_calls, local_hits) VALUES (?, 1, 0)
        ON CONFLICT(day) DO UPDATE SET ai_calls = global_usage.ai_calls + 1
        """,
        (today_str,),
    )
    await db.commit()
    return True, ""


async def record_local_brain_hit(today_str: str) -> None:
    """Increment counter of requests answered locally for $0 API cost."""
    db = await get_db()
    await db.execute(
        """
        INSERT INTO global_usage (day, ai_calls, local_hits) VALUES (?, 0, 1)
        ON CONFLICT(day) DO UPDATE SET local_hits = global_usage.local_hits + 1
        """,
        (today_str,),
    )
    await db.commit()


# (Knowledge Base & FTS5 queries live in modular package `knowledge/fts_store.py`)


# --- Personal Learned Shortcuts ---

async def save_user_shortcut(user_id: int, trigger_phrase: str, action_type: str, action_payload: str) -> None:
    """Save a custom personal rule/shortcut for a user."""
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_shortcuts (user_id, trigger_phrase, action_type, action_payload)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, trigger_phrase) DO UPDATE SET
            action_type = excluded.action_type,
            action_payload = excluded.action_payload
        """,
        (user_id, trigger_phrase, action_type, action_payload),
    )
    await db.commit()


async def get_user_shortcut(user_id: int, trigger_phrase: str) -> dict | None:
    db = await get_db()
    cursor = await db.execute(
        "SELECT action_type, action_payload FROM user_shortcuts WHERE user_id = ? AND trigger_phrase = ?",
        (user_id, trigger_phrase),
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


async def update_briefing_settings(user_id: int, enabled: bool, hour: int = 9, pinned: bool = True) -> None:
    """Update proactive daily briefing preferences for a user."""
    db = await get_db()
    await db.execute(
        "UPDATE users SET briefing_enabled = ?, briefing_hour = ?, briefing_pinned = ? WHERE user_id = ?",
        (1 if enabled else 0, hour, 1 if pinned else 0, user_id),
    )
    await db.commit()


async def get_users_for_briefing(hour: int) -> list[dict]:
    """Return all users who have daily briefing enabled for the given hour."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT user_id, chat_id, first_name FROM users WHERE briefing_enabled = 1 AND briefing_hour = ?",
        (hour,),
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


# --- Conversation History ---

async def save_message(user_id: int, role: str, content: str, keep_last: int = 10) -> None:
    db = await get_db()
    trimmed = content[:1500]
    await db.execute(
        "INSERT INTO messages (user_id, role, content) VALUES (?, ?, ?)",
        (user_id, role, trimmed),
    )
    await db.execute(
        """
        DELETE FROM messages
        WHERE user_id = ? AND id NOT IN (
            SELECT id FROM messages WHERE user_id = ? ORDER BY id DESC LIMIT ?
        )
        """,
        (user_id, user_id, keep_last),
    )
    await db.commit()


async def get_recent_messages(user_id: int, limit: int = 8) -> list[dict]:
    db = await get_db()
    cursor = await db.execute(
        """
        SELECT role, content FROM messages
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]


async def clear_messages(user_id: int) -> None:
    db = await get_db()
    await db.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
    await db.commit()


# --- Long-Term Memories ---

async def add_memory(user_id: int, fact: str, category: str = "general") -> int:
    db = await get_db()
    cursor = await db.execute(
        "INSERT INTO memories (user_id, fact, category) VALUES (?, ?, ?)",
        (user_id, fact.strip()[:300], category.strip()[:30]),
    )
    last_id = cursor.lastrowid
    await db.execute(
        """
        DELETE FROM memories
        WHERE user_id = ? AND id NOT IN (
            SELECT id FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT 25
        )
        """,
        (user_id, user_id),
    )
    await db.commit()
    return last_id


async def get_memories(user_id: int) -> list[dict]:
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, fact, category FROM memories WHERE user_id = ? ORDER BY id ASC LIMIT 25",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def delete_memory(user_id: int, memory_id: int) -> bool:
    db = await get_db()
    cursor = await db.execute(
        "DELETE FROM memories WHERE id = ? AND user_id = ?",
        (memory_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


# --- Tasks ---

async def add_task(user_id: int, title: str, due_date: str = "") -> int:
    db = await get_db()
    cursor = await db.execute(
        "INSERT INTO tasks (user_id, title, due_date) VALUES (?, ?, ?)",
        (user_id, title.strip()[:300], due_date.strip()[:50]),
    )
    await db.commit()
    return cursor.lastrowid


async def get_tasks(user_id: int, include_done: bool = False) -> list[dict]:
    db = await get_db()
    if include_done:
        cursor = await db.execute(
            "SELECT id, title, due_date, done FROM tasks WHERE user_id = ? ORDER BY done ASC, id DESC LIMIT 30",
            (user_id,),
        )
    else:
        cursor = await db.execute(
            "SELECT id, title, due_date, done FROM tasks WHERE user_id = ? AND done = 0 ORDER BY id ASC LIMIT 30",
            (user_id,),
        )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def complete_task(user_id: int, task_id: int) -> bool:
    db = await get_db()
    cursor = await db.execute(
        "UPDATE tasks SET done = 1 WHERE id = ? AND user_id = ?",
        (task_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def delete_task(user_id: int, task_id: int) -> bool:
    db = await get_db()
    cursor = await db.execute(
        "DELETE FROM tasks WHERE id = ? AND user_id = ?",
        (task_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


# --- Expenses ---

async def add_expense(
    user_id: int, amount: float, category: str, note: str, currency: str, spent_at: str
) -> int:
    db = await get_db()
    cursor = await db.execute(
        """
        INSERT INTO expenses (user_id, amount, currency, category, note, spent_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, amount, currency.upper().strip()[:10], category.strip()[:50], note.strip()[:200], spent_at),
    )
    await db.commit()
    return cursor.lastrowid


async def get_expenses_summary(user_id: int, days: int = 30) -> dict:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    db = await get_db()
    cursor = await db.execute(
        """
        SELECT currency, category, SUM(amount) as total, COUNT(*) as count
        FROM expenses
        WHERE user_id = ? AND spent_at >= ?
        GROUP BY currency, category
        ORDER BY total DESC
        """,
        (user_id, cutoff),
    )
    by_category = [dict(r) for r in await cursor.fetchall()]

    cursor_recent = await db.execute(
        """
        SELECT id, amount, currency, category, note, spent_at
        FROM expenses
        WHERE user_id = ? AND spent_at >= ?
        ORDER BY id DESC LIMIT 10
        """,
        (user_id, cutoff),
    )
    recent = [dict(r) for r in await cursor_recent.fetchall()]
    return {"by_category": by_category, "recent": recent, "days": days}


# --- Reminders ---

async def add_reminder(
    user_id: int, chat_id: int, text: str, run_at_iso: str, cron_expr: str | None = None
) -> int:
    from knowledge.text_utils import normalize_text

    clean_text = text.strip()[:400]
    norm_new = normalize_text(clean_text)
    db = await get_db()

    # Deduplicate accidental identical active reminders (same text + same cron or run_at within 2 min)
    existing_rows = await (
        await db.execute(
            "SELECT id, text, run_at, cron_expr FROM reminders WHERE user_id = ? AND sent = 0",
            (user_id,),
        )
    ).fetchall()
    for row in existing_rows:
        if normalize_text(row["text"] or "") != norm_new:
            continue
        if (row["cron_expr"] or None) != (cron_expr or None):
            continue
        if cron_expr:
            return int(row["id"])
        try:
            dt_old = datetime.fromisoformat(str(row["run_at"]))
            dt_new = datetime.fromisoformat(str(run_at_iso))
            if dt_old.tzinfo is None and dt_new.tzinfo is not None:
                dt_old = dt_old.replace(tzinfo=dt_new.tzinfo)
            elif dt_new.tzinfo is None and dt_old.tzinfo is not None:
                dt_new = dt_new.replace(tzinfo=dt_old.tzinfo)
            if abs((dt_new - dt_old).total_seconds()) <= 120:
                await db.execute(
                    "UPDATE reminders SET run_at = ?, chat_id = ? WHERE id = ?",
                    (run_at_iso, chat_id, int(row["id"])),
                )
                await db.commit()
                return int(row["id"])
        except Exception:
            pass

    cursor = await db.execute(
        "INSERT INTO reminders (user_id, chat_id, text, run_at, cron_expr) VALUES (?, ?, ?, ?, ?)",
        (user_id, chat_id, clean_text, run_at_iso, cron_expr),
    )
    await db.commit()
    return cursor.lastrowid


async def get_pending_reminders() -> list[dict]:
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, user_id, chat_id, text, run_at, cron_expr FROM reminders WHERE sent = 0"
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def get_user_active_reminders(user_id: int) -> list[dict]:
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, text, run_at, cron_expr FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY id ASC LIMIT 30",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def get_reminder_by_id(user_id: int, reminder_id: int) -> dict | None:
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, user_id, chat_id, text, run_at, sent, cron_expr, fired_at FROM reminders WHERE id = ? AND user_id = ?",
        (reminder_id, user_id),
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


async def cancel_reminder(user_id: int, reminder_id: int) -> bool:
    db = await get_db()
    cursor = await db.execute(
        "UPDATE reminders SET sent = 1 WHERE id = ? AND user_id = ? AND sent = 0",
        (reminder_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def mark_reminder_sent(reminder_id: int) -> None:
    db = await get_db()
    await db.execute("UPDATE reminders SET sent = 1 WHERE id = ?", (reminder_id,))
    await db.commit()


async def claim_reminder_for_sending(reminder_id: int, fired_at_iso: str) -> bool:
    """Atomically claim an unsent one-time reminder so duplicate triggers can NEVER fire it twice."""
    db = await get_db()
    cursor = await db.execute(
        "UPDATE reminders SET sent = 1, fired_at = ? WHERE id = ? AND sent = 0",
        (fired_at_iso, reminder_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def mark_reminder_fired(reminder_id: int, fired_at_iso: str) -> None:
    """Record the latest fire timestamp for a recurring reminder."""
    db = await get_db()
    await db.execute("UPDATE reminders SET fired_at = ? WHERE id = ?", (fired_at_iso, reminder_id))
    await db.commit()


async def get_recent_fired_reminders(
    user_id: int, within_minutes: int = 20, limit: int = 5
) -> list[dict]:
    """Return reminders that actually fired within the last `within_minutes` so follow-ups have full context."""
    db = await get_db()
    cursor = await db.execute(
        """
        SELECT id, text, run_at, sent, cron_expr, fired_at
        FROM reminders
        WHERE user_id = ? AND fired_at IS NOT NULL
        ORDER BY fired_at DESC, id DESC
        LIMIT ?
        """,
        (user_id, max(1, min(limit * 3, 30))),
    )
    rows = [dict(r) for r in await cursor.fetchall()]
    if not rows:
        return []
    now_utc = datetime.now(timezone.utc)
    cutoff_sec = max(60, int(within_minutes) * 60)
    recent: list[dict] = []
    for r in rows:
        raw_ts = str(r.get("fired_at") or "").strip()
        if not raw_ts:
            continue
        try:
            dt = datetime.fromisoformat(raw_ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_sec = (now_utc - dt.astimezone(timezone.utc)).total_seconds()
            if -60 <= age_sec <= cutoff_sec:
                recent.append(r)
                if len(recent) >= limit:
                    break
        except Exception:
            continue
    return recent
