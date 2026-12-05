import aiosqlite
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent / "instinct.db"

_db_conn: aiosqlite.Connection | None = None


async def get_db() -> aiosqlite.Connection:
    """Return a shared, WAL-optimized SQLite connection for high concurrency."""
    global _db_conn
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
    """Close the shared SQLite connection cleanly on shutdown."""
    global _db_conn
    if _db_conn is not None:
        await _db_conn.close()
        _db_conn = None


async def init_db() -> None:
    """Initialize schema, migrations, and high-concurrency indexes."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            first_name TEXT DEFAULT '',
            plan TEXT DEFAULT 'free',
            daily_date TEXT DEFAULT '',
            daily_ai_count INTEGER DEFAULT 0,
            daily_media_count INTEGER DEFAULT 0,
            briefing_enabled INTEGER DEFAULT 1,
            briefing_hour INTEGER DEFAULT 9,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS global_usage (
            day TEXT PRIMARY KEY,
            ai_calls INTEGER DEFAULT 0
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

    # Safe migrations for pre-existing databases
    migrations = [
        "ALTER TABLE reminders ADD COLUMN cron_expr TEXT DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN plan TEXT DEFAULT 'free'",
        "ALTER TABLE users ADD COLUMN daily_date TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN daily_ai_count INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN daily_media_count INTEGER DEFAULT 0",
    ]
    for sql in migrations:
        try:
            await db.execute(sql)
        except aiosqlite.OperationalError:
            pass

    # Critical indexes for 100k+ user lookups (O(log N) instead of full-table scans)
    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages(user_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_memories_user_id ON memories(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_tasks_user_done ON tasks(user_id, done)",
        "CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, spent_at)",
        "CREATE INDEX IF NOT EXISTS idx_reminders_user_sent ON reminders(user_id, sent)",
        "CREATE INDEX IF NOT EXISTS idx_reminders_pending ON reminders(sent)",
        "CREATE INDEX IF NOT EXISTS idx_users_briefing ON users(briefing_enabled, briefing_hour)",
    ]
    for idx_sql in indexes:
        await db.execute(idx_sql)

    await db.commit()


# --- Users, Plans & Quota Circuit Breaker ---

async def upsert_user(user_id: int, chat_id: int, first_name: str = "") -> None:
    """Register or update a user's chat_id and name."""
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
    await db.commit()


async def check_and_consume_quota(
    user_id: int,
    today_str: str,
    is_media: bool,
    free_ai_limit: int,
    free_media_limit: int,
    pro_ai_limit: int,
    pro_media_limit: int,
    global_daily_cap: int,
    is_admin: bool = False,
) -> tuple[bool, str]:
    """Atomically verify global circuit breaker & per-user daily quota before calling Gemini."""
    db = await get_db()

    # 1. Global wallet circuit breaker
    cursor_g = await db.execute("SELECT ai_calls FROM global_usage WHERE day = ?", (today_str,))
    row_g = await cursor_g.fetchone()
    current_global = row_g["ai_calls"] if row_g else 0

    if not is_admin and current_global >= global_daily_cap:
        return (
            False,
            "⚠️ السيرفر عليه ضغط قياسي حالياً ووصلنا للحد الأقصى اليومي للطلبات الذكية.\n"
            "تقدر تستخدم أوامر /tasks و /reminders و /expenses مجاناً بدون حدود، وهنرجع بكامل الطاقة قريباً!",
        )

    # 2. Per-user daily quota
    cursor_u = await db.execute(
        "SELECT plan, daily_date, daily_ai_count, daily_media_count FROM users WHERE user_id = ?",
        (user_id,),
    )
    row_u = await cursor_u.fetchone()
    plan = (row_u["plan"] if row_u else "free") or "free"
    ai_count = row_u["daily_ai_count"] if (row_u and row_u["daily_date"] == today_str) else 0
    media_count = row_u["daily_media_count"] if (row_u and row_u["daily_date"] == today_str) else 0

    if not is_admin:
        ai_limit = pro_ai_limit if plan == "pro" else free_ai_limit
        media_limit = pro_media_limit if plan == "pro" else free_media_limit

        if ai_count >= ai_limit:
            return (
                False,
                f"🛑 خلصت باقتك اليومية المجانية ({ai_limit} طلب ذكي في اليوم).\n"
                "تقدر تكمل استخدام /tasks و /reminders و /expenses براحتك، وهتتجدد باقتك بكرة تلقائياً! ✨",
            )
        if is_media and media_count >= media_limit:
            return (
                False,
                f"🎙️ خلصت الحد اليومي للرسائل الصوتية والصور ({media_limit} يومياً في الباقة المجانية).\n"
                "تقدر تبعت رسائل نصية عادي لحد ما الباقة تتجدد بكرة!",
            )

    # 3. Increment counters
    new_ai = ai_count + 1
    new_media = media_count + (1 if is_media else 0)
    await db.execute(
        """
        UPDATE users
        SET daily_date = ?, daily_ai_count = ?, daily_media_count = ?
        WHERE user_id = ?
        """,
        (today_str, new_ai, new_media, user_id),
    )
    await db.execute(
        """
        INSERT INTO global_usage (day, ai_calls) VALUES (?, 1)
        ON CONFLICT(day) DO UPDATE SET ai_calls = ai_calls + 1
        """,
        (today_str,),
    )
    await db.commit()
    return True, ""


async def get_user_quota_status(user_id: int, today_str: str) -> dict:
    """Return user's plan and today's consumed quota."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT plan, daily_date, daily_ai_count, daily_media_count FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return {"plan": "free", "ai_used": 0, "media_used": 0}
    same_day = row["daily_date"] == today_str
    return {
        "plan": row["plan"] or "free",
        "ai_used": row["daily_ai_count"] if same_day else 0,
        "media_used": row["daily_media_count"] if same_day else 0,
    }


async def set_user_plan(user_id: int, plan: str) -> bool:
    """Upgrade/downgrade a user's plan ('free' or 'pro')."""
    db = await get_db()
    cursor = await db.execute("UPDATE users SET plan = ? WHERE user_id = ?", (plan, user_id))
    await db.commit()
    return cursor.rowcount > 0


async def update_briefing_settings(user_id: int, enabled: bool, hour: int = 9) -> None:
    """Update proactive daily briefing preferences for a user."""
    db = await get_db()
    await db.execute(
        "UPDATE users SET briefing_enabled = ?, briefing_hour = ? WHERE user_id = ?",
        (1 if enabled else 0, hour, user_id),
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


# --- Conversation History (Auto-Pruned for Scale & Low Token Cost) ---

async def save_message(user_id: int, role: str, content: str, keep_last: int = 10) -> None:
    """Save a chat message and automatically prune older rows per user to keep DB & token context lean."""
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
    """Fetch recent messages (capped at 8 by default to save input tokens)."""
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
    """Clear short-term conversation history for a user."""
    db = await get_db()
    await db.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
    await db.commit()


# --- Long-Term Memories (Capped per user to prevent prompt bloat) ---

async def add_memory(user_id: int, fact: str, category: str = "general") -> int:
    """Save a permanent personal fact (auto-prunes beyond 25 facts per user)."""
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
    """Retrieve stored long-term memories for a user."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, fact, category FROM memories WHERE user_id = ? ORDER BY id ASC LIMIT 25",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def delete_memory(user_id: int, memory_id: int) -> bool:
    """Delete a specific memory by ID."""
    db = await get_db()
    cursor = await db.execute(
        "DELETE FROM memories WHERE id = ? AND user_id = ?",
        (memory_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


# --- Tasks (To-Do) ---

async def add_task(user_id: int, title: str, due_date: str = "") -> int:
    """Create a new to-do task."""
    db = await get_db()
    cursor = await db.execute(
        "INSERT INTO tasks (user_id, title, due_date) VALUES (?, ?, ?)",
        (user_id, title.strip()[:300], due_date.strip()[:50]),
    )
    await db.commit()
    return cursor.lastrowid


async def get_tasks(user_id: int, include_done: bool = False) -> list[dict]:
    """List tasks for a user."""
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
    """Mark a task as completed."""
    db = await get_db()
    cursor = await db.execute(
        "UPDATE tasks SET done = 1 WHERE id = ? AND user_id = ?",
        (task_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def delete_task(user_id: int, task_id: int) -> bool:
    """Delete a task permanently."""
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
    """Log an expense entry."""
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
    """Summarize expenses over the given number of days."""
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
    """Insert a one-time or recurring reminder and return its ID."""
    db = await get_db()
    cursor = await db.execute(
        "INSERT INTO reminders (user_id, chat_id, text, run_at, cron_expr) VALUES (?, ?, ?, ?, ?)",
        (user_id, chat_id, text.strip()[:400], run_at_iso, cron_expr),
    )
    await db.commit()
    return cursor.lastrowid


async def get_pending_reminders() -> list[dict]:
    """Return all active one-shot and recurring reminders."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, user_id, chat_id, text, run_at, cron_expr FROM reminders WHERE sent = 0"
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def get_user_active_reminders(user_id: int) -> list[dict]:
    """Return active reminders for a specific user."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, text, run_at, cron_expr FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY id ASC LIMIT 30",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def get_reminder_by_id(user_id: int, reminder_id: int) -> dict | None:
    """Fetch a single reminder belonging to user_id."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, user_id, chat_id, text, run_at, cron_expr FROM reminders WHERE id = ? AND user_id = ?",
        (reminder_id, user_id),
    )
    row = await cursor.fetchone()
    return dict(row) if row else None


async def cancel_reminder(user_id: int, reminder_id: int) -> bool:
    """Cancel/mark sent a reminder belonging to user_id."""
    db = await get_db()
    cursor = await db.execute(
        "UPDATE reminders SET sent = 1 WHERE id = ? AND user_id = ? AND sent = 0",
        (reminder_id, user_id),
    )
    await db.commit()
    return cursor.rowcount > 0


async def mark_reminder_sent(reminder_id: int) -> None:
    """Mark a one-shot reminder as sent."""
    db = await get_db()
    await db.execute("UPDATE reminders SET sent = 1 WHERE id = ?", (reminder_id,))
    await db.commit()
