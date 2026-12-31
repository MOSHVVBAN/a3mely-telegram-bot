-- Phase 2: Web PWA, Auth (1-to-1 Unified Identity), Threads, Telemetry, Proactive & Distillation tables
-- All user_id / chat_id / source_user_id / epoch integer columns use BIGINT (64-bit) for UIDs >= 800B.

CREATE TABLE IF NOT EXISTS web_accounts (
    email TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    pwd_salt TEXT NOT NULL,
    pwd_hash TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_user_threads (
    user_id BIGINT NOT NULL,
    thread_id TEXT NOT NULL,
    title TEXT NOT NULL,
    messages_json TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    deleted_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, thread_id)
);

CREATE TABLE IF NOT EXISTS web_link_codes (
    code TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL DEFAULT 0,
    user_name TEXT NOT NULL DEFAULT '',
    expires_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_shared_threads (
    share_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    messages_json TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_feature_flags (
    flag_key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_telemetry_events (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL DEFAULT 0,
    event_type TEXT NOT NULL,
    name TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_identities (
    user_id BIGINT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT 'admin',
    source TEXT NOT NULL DEFAULT 'claim',
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS api_usage_logs (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    ok INTEGER NOT NULL DEFAULT 1,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS study_weak_points (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    concept TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    hits INTEGER NOT NULL DEFAULT 1,
    mastered INTEGER NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_sessions (
    user_id BIGINT NOT NULL,
    session_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (user_id, session_type)
);

CREATE TABLE IF NOT EXISTS web_session_state (
    user_id BIGINT PRIMARY KEY,
    last_url TEXT NOT NULL DEFAULT '',
    updated_epoch DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_session_links (
    user_id BIGINT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_epoch DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (user_id, url)
);

CREATE TABLE IF NOT EXISTS web_session_read_pages (
    user_id BIGINT NOT NULL,
    canonical_key TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    body_text TEXT NOT NULL,
    read_epoch DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS site_dom_patterns (
    domain TEXT NOT NULL,
    page_kind TEXT NOT NULL,
    item_selector TEXT NOT NULL DEFAULT '',
    title_selector TEXT NOT NULL DEFAULT '',
    link_selector TEXT NOT NULL DEFAULT '',
    price_selector TEXT NOT NULL DEFAULT '',
    snippet_selector TEXT NOT NULL DEFAULT '',
    xpath_hint TEXT NOT NULL DEFAULT '',
    fail_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    last_repaired_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (domain, page_kind)
);

CREATE TABLE IF NOT EXISTS proactive_alerts (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    action_label TEXT NOT NULL DEFAULT '',
    action_prompt TEXT NOT NULL DEFAULT '',
    dedup_key TEXT NOT NULL DEFAULT '',
    delivered INTEGER NOT NULL DEFAULT 0,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS web_digest_prefs (
    user_id BIGINT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    time_hhmm TEXT NOT NULL DEFAULT '08:00',
    tz_name TEXT NOT NULL DEFAULT 'Africa/Cairo',
    last_sent_date TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS proactive_monitors (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    chat_id BIGINT NOT NULL,
    url TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    condition_text TEXT NOT NULL DEFAULT '',
    click_text TEXT NOT NULL DEFAULT '',
    interval_min INTEGER NOT NULL DEFAULT 15,
    last_hash TEXT NOT NULL DEFAULT '',
    last_snippet TEXT NOT NULL DEFAULT '',
    last_checked DOUBLE PRECISION NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at DOUBLE PRECISION NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS web_session_cookies (
    user_id BIGINT NOT NULL,
    root_host TEXT NOT NULL,
    enc_state TEXT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (user_id, root_host)
);

CREATE TABLE IF NOT EXISTS web_login_creds (
    user_id BIGINT NOT NULL,
    root_host TEXT NOT NULL,
    enc_creds TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (user_id, root_host)
);

CREATE TABLE IF NOT EXISTS lexmount_contexts (
    user_id BIGINT NOT NULL,
    root_host TEXT NOT NULL,
    context_id TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (user_id, root_host)
);

CREATE TABLE IF NOT EXISTS training_traces (
    id BIGSERIAL PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'runtime',
    model_name TEXT NOT NULL DEFAULT '',
    system_hint TEXT NOT NULL DEFAULT '',
    user_prompt TEXT NOT NULL,
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    assistant_reply TEXT NOT NULL,
    quality_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dynamic_eval_cases (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL DEFAULT 'grounding',
    system_context TEXT NOT NULL DEFAULT '',
    user_prompt TEXT NOT NULL,
    expected_tool TEXT DEFAULT NULL,
    required_all_json TEXT NOT NULL DEFAULT '[]',
    required_any_json TEXT NOT NULL DEFAULT '[]',
    forbidden_substrings_json TEXT NOT NULL DEFAULT '[]',
    wrong_reply_sample TEXT NOT NULL DEFAULT '',
    source_user_id BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_web_accounts_user_id ON web_accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_web_threads_user_updated ON web_user_threads(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_web_telemetry_user_time ON web_telemetry_events(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_api_usage_created ON api_usage_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_study_weak_user ON study_weak_points(user_id, mastered);
CREATE INDEX IF NOT EXISTS idx_proactive_alerts_user ON proactive_alerts(user_id, delivered);
CREATE INDEX IF NOT EXISTS idx_proactive_monitors_active ON proactive_monitors(active, last_checked);
