-- Phase 1: Core A3MELY tables migrated from core/db.py to PostgreSQL (Supabase)
-- All Telegram/Web/Guest user_id & chat_id columns use BIGINT (64-bit) to support UIDs >= 800B.

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    first_name TEXT DEFAULT '',
    briefing_enabled INTEGER DEFAULT 1,
    briefing_hour INTEGER DEFAULT 9,
    briefing_pinned INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS global_usage (
    day TEXT PRIMARY KEY,
    ai_calls INTEGER DEFAULT 0,
    local_hits INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS learned_cache (
    id BIGSERIAL PRIMARY KEY,
    norm_query TEXT UNIQUE NOT NULL,
    tokens_str TEXT NOT NULL,
    answer TEXT NOT NULL,
    hits INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_shortcuts (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    trigger_phrase TEXT NOT NULL,
    action_type TEXT NOT NULL,
    action_payload TEXT NOT NULL,
    UNIQUE(user_id, trigger_phrase)
);

CREATE TABLE IF NOT EXISTS messages (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS memories (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    fact TEXT NOT NULL,
    category TEXT DEFAULT 'general',
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tasks (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    title TEXT NOT NULL,
    due_date TEXT DEFAULT '',
    done INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS expenses (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    amount DOUBLE PRECISION NOT NULL,
    currency TEXT DEFAULT 'EGP',
    category TEXT NOT NULL,
    note TEXT DEFAULT '',
    spent_at TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS reminders (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    chat_id BIGINT NOT NULL,
    text TEXT NOT NULL,
    run_at TEXT NOT NULL,
    sent INTEGER DEFAULT 0,
    cron_expr TEXT DEFAULT NULL,
    fired_at TEXT DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_memories_user_id ON memories(user_id);
CREATE INDEX IF NOT EXISTS idx_tasks_user_done ON tasks(user_id, done);
CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, spent_at);
CREATE INDEX IF NOT EXISTS idx_reminders_user_sent ON reminders(user_id, sent);
CREATE INDEX IF NOT EXISTS idx_reminders_pending ON reminders(sent);
CREATE INDEX IF NOT EXISTS idx_users_briefing ON users(briefing_enabled, briefing_hour);
CREATE INDEX IF NOT EXISTS idx_learned_norm ON learned_cache(norm_query);
CREATE INDEX IF NOT EXISTS idx_shortcuts_user ON user_shortcuts(user_id, trigger_phrase);
