-- Add Cloudinary receipt_url to payment_requests and persistent web_upload_refs table (BIGINT user_id).

ALTER TABLE payment_requests
    ADD COLUMN IF NOT EXISTS receipt_url TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS web_upload_refs (
    file_id TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    cloud_url TEXT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_web_upload_refs_user ON web_upload_refs(user_id, expires_at);
