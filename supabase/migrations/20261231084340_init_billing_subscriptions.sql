-- Billing & Subscriptions (Free / Pro) for A3MELY
-- Note: named `billing_subscriptions` to avoid colliding with `features/bills_splitter.py`'s `user_subscriptions` table.
-- All user_id / reviewed_by / request_id columns use BIGINT (64-bit) to support Telegram/Web/Guest UIDs >= 800B.

CREATE TABLE IF NOT EXISTS billing_subscriptions (
    user_id BIGINT PRIMARY KEY,
    plan TEXT NOT NULL DEFAULT 'free',
    status TEXT NOT NULL DEFAULT 'active',
    started_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ,
    source TEXT NOT NULL DEFAULT 'manual',
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS payment_requests (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'pro',
    amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    method TEXT NOT NULL DEFAULT 'instapay',
    sender_ref TEXT NOT NULL DEFAULT '',
    extracted_ref TEXT NOT NULL DEFAULT '',
    extracted_amount DOUBLE PRECISION,
    receipt_hash TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewed_by BIGINT,
    review_note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS subscription_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    action TEXT NOT NULL,
    plan TEXT NOT NULL,
    duration_days INTEGER NOT NULL DEFAULT 30,
    request_id BIGINT,
    detail TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_payment_requests_user_status ON payment_requests(user_id, status);
CREATE INDEX IF NOT EXISTS idx_payment_requests_status_created ON payment_requests(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_subscription_logs_user ON subscription_logs(user_id, created_at DESC);
