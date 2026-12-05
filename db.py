import aiosqlite
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent / "instinct.db"


async def init_db() -> None:
    """Initialize SQLite tables for users, messages, memories, tasks, expenses, and reminders."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                first_name TEXT DEFAULT '',
                briefing_enabled INTEGER DEFAULT 1,
                briefing_hour INTEGER DEFAULT 9,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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
        # Safe migration for existing instinct.db without cron_expr column
        try:
            await db.execute("ALTER TABLE reminders ADD COLUMN cron_expr TEXT DEFAULT NULL")
        except aiosqlite.OperationalError:
            pass
        await db.commit()


# --- Users & Briefing Settings ---

async def upsert_user(user_id: int, chat_id: int, first_name: str = "") -> None:
    """Register or update a user's chat_id and name."""
    async with aiosqlite.connect(DB_PATH) as db:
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


async def update_briefing_settings(user_id: int, enabled: bool, hour: int = 9) -> None:
    """Update proactive daily briefing preferences for a user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET briefing_enabled = ?, briefing_hour = ? WHERE user_id = ?",
            (1 if enabled else 0, hour, user_id),
        )
        await db.commit()


async def get_users_for_briefing(hour: int) -> list[dict]:
    """Return all users who have daily briefing enabled for the given hour."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT user_id, chat_id, first_name FROM users WHERE briefing_enabled = 1 AND briefing_hour = ?",
            (hour,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


# --- Conversation History ---

async def save_message(user_id: int, role: str, content: str) -> None:
    """Save a chat message to short-term history."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO messages (user_id, role, content) VALUES (?, ?, ?)",
            (user_id, role, content),
        )
        await db.commit()


async def get_recent_messages(user_id: int, limit: int = 14) -> list[dict]:
    """Fetch the most recent messages for a user in chronological order."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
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
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
        await db.commit()


# --- Long-Term Memories ---

async def add_memory(user_id: int, fact: str, category: str = "general") -> int:
    """Save a permanent personal fact or preference."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO memories (user_id, fact, category) VALUES (?, ?, ?)",
            (user_id, fact.strip(), category.strip()),
        )
        await db.commit()
        return cursor.lastrowid


async def get_memories(user_id: int) -> list[dict]:
    """Retrieve all stored long-term memories for a user."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, fact, category FROM memories WHERE user_id = ? ORDER BY id ASC",
            (user_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def delete_memory(user_id: int, memory_id: int) -> bool:
    """Delete a specific memory by ID."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "DELETE FROM memories WHERE id = ? AND user_id = ?",
            (memory_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


# --- Tasks (To-Do) ---

async def add_task(user_id: int, title: str, due_date: str = "") -> int:
    """Create a new to-do task."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO tasks (user_id, title, due_date) VALUES (?, ?, ?)",
            (user_id, title.strip(), due_date.strip()),
        )
        await db.commit()
        return cursor.lastrowid


async def get_tasks(user_id: int, include_done: bool = False) -> list[dict]:
    """List tasks for a user."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if include_done:
            cursor = await db.execute(
                "SELECT id, title, due_date, done FROM tasks WHERE user_id = ? ORDER BY done ASC, id DESC LIMIT 30",
                (user_id,),
            )
        else:
            cursor = await db.execute(
                "SELECT id, title, due_date, done FROM tasks WHERE user_id = ? AND done = 0 ORDER BY id ASC",
                (user_id,),
            )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def complete_task(user_id: int, task_id: int) -> bool:
    """Mark a task as completed."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE tasks SET done = 1 WHERE id = ? AND user_id = ?",
            (task_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def delete_task(user_id: int, task_id: int) -> bool:
    """Delete a task permanently."""
    async with aiosqlite.connect(DB_PATH) as db:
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
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            INSERT INTO expenses (user_id, amount, currency, category, note, spent_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, amount, currency.upper().strip(), category.strip(), note.strip(), spent_at),
        )
        await db.commit()
        return cursor.lastrowid


async def get_expenses_summary(user_id: int, days: int = 30) -> dict:
    """Summarize expenses over the given number of days."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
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
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO reminders (user_id, chat_id, text, run_at, cron_expr) VALUES (?, ?, ?, ?, ?)",
            (user_id, chat_id, text.strip(), run_at_iso, cron_expr),
        )
        await db.commit()
        return cursor.lastrowid


async def get_pending_reminders() -> list[dict]:
    """Return all active one-shot and recurring reminders."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, user_id, chat_id, text, run_at, cron_expr FROM reminders WHERE sent = 0"
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_user_active_reminders(user_id: int) -> list[dict]:
    """Return active reminders for a specific user."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, text, run_at, cron_expr FROM reminders WHERE user_id = ? AND sent = 0 ORDER BY id ASC",
            (user_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_reminder_by_id(user_id: int, reminder_id: int) -> dict | None:
    """Fetch a single reminder belonging to user_id."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id, user_id, chat_id, text, run_at, cron_expr FROM reminders WHERE id = ? AND user_id = ?",
            (reminder_id, user_id),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None


async def cancel_reminder(user_id: int, reminder_id: int) -> bool:
    """Cancel/mark sent a reminder belonging to user_id."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE reminders SET sent = 1 WHERE id = ? AND user_id = ? AND sent = 0",
            (reminder_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def mark_reminder_sent(reminder_id: int) -> None:
    """Mark a one-shot reminder as sent."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE reminders SET sent = 1 WHERE id = ?", (reminder_id,))
        await db.commit()
