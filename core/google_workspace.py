import asyncio
import base64
import hashlib
import hmac
import os
import time
import uuid
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from urllib.parse import urlencode
import requests

from core.db import get_db

GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "https://www.googleapis.com/auth/gmail.readonly "
    "https://www.googleapis.com/auth/gmail.send "
    "https://www.googleapis.com/auth/userinfo.email"
)


async def init_google_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_google_tokens (
            user_id INTEGER PRIMARY KEY,
            email TEXT DEFAULT '',
            access_token TEXT NOT NULL,
            refresh_token TEXT DEFAULT '',
            expires_at INTEGER NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _public_base_url() -> str:
    """Public URL used for the OAuth redirect (OAUTH_BASE_URL on HF Spaces, else WEBHOOK_URL)."""
    return (os.getenv("OAUTH_BASE_URL", "") or os.getenv("WEBHOOK_URL", "")).strip().rstrip("/")


def is_google_oauth_configured() -> bool:
    return bool(
        os.getenv("GOOGLE_CLIENT_ID", "").strip()
        and os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        and _public_base_url()
    )


def _sign_state(user_id: int, ts: int) -> str:
    secret = os.getenv("WEBHOOK_SECRET", os.getenv("TELEGRAM_BOT_TOKEN", "a3mely-secret"))
    msg = f"{user_id}:{ts}".encode()
    sig = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:20]
    return f"{user_id}:{ts}:{sig}"


def verify_oauth_state(state: str) -> int | None:
    parts = state.split(":")
    if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    uid, ts = int(parts[0]), int(parts[1])
    if abs(int(time.time()) - ts) > 1800:
        return None
    expected = _sign_state(uid, ts)
    return uid if hmac.compare_digest(state, expected) else None


def build_google_oauth_url(user_id: int) -> str | None:
    if not is_google_oauth_configured():
        return None
    redirect_uri = f"{_public_base_url()}/oauth/google/callback"
    params = {
        "client_id": os.environ["GOOGLE_CLIENT_ID"].strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": _sign_state(user_id, int(time.time())),
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


async def exchange_google_code(user_id: int, code: str) -> str | None:
    """Exchange OAuth2 authorization code for tokens and store securely per user."""
    redirect_uri = f"{_public_base_url()}/oauth/google/callback"

    def _sync_exchange():
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": os.environ["GOOGLE_CLIENT_ID"].strip(),
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"].strip(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        r.raise_for_status()
        tokens = r.json()
        info = requests.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
            timeout=8,
        ).json()
        return tokens, info.get("email", "")

    tokens, email = await asyncio.to_thread(_sync_exchange)
    expires_at = int(time.time()) + int(tokens.get("expires_in", 3500)) - 60
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_google_tokens (user_id, email, access_token, refresh_token, expires_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            email = excluded.email,
            access_token = excluded.access_token,
            refresh_token = CASE WHEN excluded.refresh_token != '' THEN excluded.refresh_token ELSE user_google_tokens.refresh_token END,
            expires_at = excluded.expires_at,
            updated_at = CURRENT_TIMESTAMP
        """,
        (user_id, email, tokens["access_token"], tokens.get("refresh_token", ""), expires_at),
    )
    await db.commit()
    return email


async def get_connected_google_email(user_id: int) -> str | None:
    db = await get_db()
    row = await (
        await db.execute("SELECT email FROM user_google_tokens WHERE user_id = ?", (user_id,))
    ).fetchone()
    return (row["email"] or "متصل ✅") if row else None


async def _get_valid_access_token(user_id: int) -> str | None:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT access_token, refresh_token, expires_at FROM user_google_tokens WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return None
    if int(time.time()) < row["expires_at"]:
        return row["access_token"]
    if not row["refresh_token"] or not is_google_oauth_configured():
        return None

    def _sync_refresh():
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": os.environ["GOOGLE_CLIENT_ID"].strip(),
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"].strip(),
                "refresh_token": row["refresh_token"],
                "grant_type": "refresh_token",
            },
            timeout=10,
        )
        r.raise_for_status()
        return r.json()

    try:
        refreshed = await asyncio.to_thread(_sync_refresh)
        new_exp = int(time.time()) + int(refreshed.get("expires_in", 3500)) - 60
        await db.execute(
            "UPDATE user_google_tokens SET access_token = ?, expires_at = ? WHERE user_id = ?",
            (refreshed["access_token"], new_exp, user_id),
        )
        await db.commit()
        return refreshed["access_token"]
    except Exception:
        return None


async def get_valid_google_access_token(user_id: int) -> str | None:
    """Public check for whether the user has a valid connected Google OAuth access token."""
    return await _get_valid_access_token(user_id)


async def create_google_calendar_or_meet_event(
    user_id: int,
    title: str,
    start_dt: datetime,
    duration_minutes: int = 30,
    with_meet: bool = False,
) -> dict | None:
    """Create an event (and optional live Google Meet link) directly in user's Google Calendar."""
    token = await _get_valid_access_token(user_id)
    if not token:
        return None

    end_dt = start_dt + timedelta(minutes=max(10, duration_minutes))
    body: dict = {
        "summary": title,
        "start": {"dateTime": start_dt.isoformat()},
        "end": {"dateTime": end_dt.isoformat()},
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 5}]},
    }
    params = {}
    if with_meet:
        body["conferenceData"] = {
            "createRequest": {
                "requestId": str(uuid.uuid4()),
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
        params["conferenceDataVersion"] = 1

    def _sync_create():
        r = requests.post(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            json=body,
            timeout=10,
        )
        r.raise_for_status()
        return r.json()

    try:
        data = await asyncio.to_thread(_sync_create)
        return {
            "htmlLink": data.get("htmlLink", ""),
            "hangoutLink": data.get("hangoutLink", ""),
        }
    except Exception:
        return None


async def fetch_unread_gmail_summary(user_id: int, max_results: int = 5) -> list[dict] | None:
    """Fetch recent unread Gmail message headers if user connected Google OAuth."""
    token = await _get_valid_access_token(user_id)
    if not token:
        return None

    def _sync_list():
        r = requests.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers={"Authorization": f"Bearer {token}"},
            params={"q": "is:unread", "maxResults": max_results},
            timeout=10,
        )
        r.raise_for_status()
        msgs = r.json().get("messages", [])
        summaries = []
        for m in msgs:
            mr = requests.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{m['id']}",
                headers={"Authorization": f"Bearer {token}"},
                params={"format": "metadata", "metadataHeaders": ["From", "Subject"]},
                timeout=8,
            ).json()
            headers = {h["name"]: h["value"] for h in mr.get("payload", {}).get("headers", [])}
            summaries.append(
                {
                    "from": headers.get("From", ""),
                    "subject": headers.get("Subject", "(بدون عنوان)"),
                    "snippet": mr.get("snippet", "")[:120],
                }
            )
        return summaries

    try:
        return await asyncio.to_thread(_sync_list)
    except Exception:
        return None


async def send_gmail_direct(user_id: int, to_email: str, subject: str, body_text: str) -> bool:
    """Send an email directly via Gmail API if user connected Google OAuth."""
    token = await _get_valid_access_token(user_id)
    if not token:
        return False

    mime_msg = MIMEText(body_text, _charset="utf-8")
    mime_msg["to"] = to_email
    mime_msg["subject"] = subject
    raw_b64 = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")

    def _sync_send():
        r = requests.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {token}"},
            json={"raw": raw_b64},
            timeout=10,
        )
        r.raise_for_status()
        return True

    try:
        return await asyncio.to_thread(_sync_send)
    except Exception:
        return False
