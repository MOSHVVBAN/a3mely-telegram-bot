"""Optional async bridge to Instinct AI via its official Email gateway (SMTP/IMAP).

Design & Safety Notes:
- Strictly ZERO hardcoded credentials or personal email addresses; reads from env vars only.
- Uses the official Email channel instead of automating a personal Telegram account
  (userbot automation risks account bans and violates platform ToS).
- Because email is asynchronous, this tool is ideal for deep/background research or
  cross-checking tasks — NOT real-time voice calls or sub-second chat turns.

Required environment variables:
    INSTINCT_EMAIL          # Dedicated Instinct inbox address (e.g. from Instinct settings)
    INSTINCT_SMTP_HOST      # e.g. smtp.gmail.com
    INSTINCT_SMTP_USER      # Sender email address
    INSTINCT_SMTP_PASS      # App password / SMTP password
    INSTINCT_IMAP_HOST      # e.g. imap.gmail.com

Optional environment variables:
    INSTINCT_SMTP_PORT      # Default: 465 (SSL) or 587 (STARTTLS)
    INSTINCT_IMAP_PORT      # Default: 993 (SSL)
    INSTINCT_IMAP_USER      # Defaults to INSTINCT_SMTP_USER
    INSTINCT_IMAP_PASS      # Defaults to INSTINCT_SMTP_PASS
    INSTINCT_POLL_TIMEOUT_SEC   # Default: 90
    INSTINCT_POLL_INTERVAL_SEC  # Default: 4
"""
from __future__ import annotations

import asyncio
import email
import imaplib
import logging
import os
import re
import smtplib
import time
import uuid
from email.header import decode_header
from email.message import EmailMessage
from typing import Any

logger = logging.getLogger("a3mely.instinct_bridge")

_QUOTED_BREAK_RE = re.compile(
    r"(?m)^(?:On .+wrote:|في .+ كتب:|---+ ?Original Message ?---+|From:\s)",
    re.IGNORECASE,
)


def _cfg() -> dict[str, Any]:
    smtp_user = os.getenv("INSTINCT_SMTP_USER", "").strip()
    smtp_pass = os.getenv("INSTINCT_SMTP_PASS", "").strip()
    return {
        "to_email": os.getenv("INSTINCT_EMAIL", "").strip(),
        "smtp_host": os.getenv("INSTINCT_SMTP_HOST", "").strip(),
        "smtp_port": int(os.getenv("INSTINCT_SMTP_PORT", "465")),
        "smtp_user": smtp_user,
        "smtp_pass": smtp_pass,
        "imap_host": os.getenv("INSTINCT_IMAP_HOST", "").strip(),
        "imap_port": int(os.getenv("INSTINCT_IMAP_PORT", "993")),
        "imap_user": os.getenv("INSTINCT_IMAP_USER", smtp_user).strip(),
        "imap_pass": os.getenv("INSTINCT_IMAP_PASS", smtp_pass).strip(),
        "timeout_sec": max(15, int(os.getenv("INSTINCT_POLL_TIMEOUT_SEC", "90"))),
        "interval_sec": max(2, int(os.getenv("INSTINCT_POLL_INTERVAL_SEC", "4"))),
    }


def is_instinct_configured() -> bool:
    """Return True only when all required SMTP/IMAP + Instinct env vars are present."""
    c = _cfg()
    return bool(
        c["to_email"]
        and c["smtp_host"]
        and c["smtp_user"]
        and c["smtp_pass"]
        and c["imap_host"]
        and c["imap_user"]
        and c["imap_pass"]
    )


def _decode_mime_header(raw_val: str | None) -> str:
    if not raw_val:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw_val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts)


def _extract_plain_text(msg: email.message.Message) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(
                part.get("Content-Disposition", "")
            ):
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    body = payload.decode(charset, errors="replace")
                    break
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            body = payload.decode(charset, errors="replace")

    if not body:
        return ""
    match = _QUOTED_BREAK_RE.search(body)
    if match:
        body = body[: match.start()]
    lines = [ln for ln in body.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(lines).strip()


def _send_email(c: dict[str, Any], subject: str, prompt: str) -> None:
    msg = EmailMessage()
    msg["From"] = c["smtp_user"]
    msg["To"] = c["to_email"]
    msg["Subject"] = subject
    msg.set_content(prompt)

    if c["smtp_port"] == 465:
        with smtplib.SMTP_SSL(c["smtp_host"], c["smtp_port"], timeout=20) as smtp:
            smtp.login(c["smtp_user"], c["smtp_pass"])
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(c["smtp_host"], c["smtp_port"], timeout=20) as smtp:
            smtp.starttls()
            smtp.login(c["smtp_user"], c["smtp_pass"])
            smtp.send_message(msg)


def _poll_imap_reply(c: dict[str, Any], token: str, deadline: float) -> str | None:
    while time.monotonic() < deadline:
        try:
            with imaplib.IMAP4_SSL(c["imap_host"], c["imap_port"], timeout=20) as imap:
                imap.login(c["imap_user"], c["imap_pass"])
                imap.select("INBOX")
                status, data = imap.search(None, "UNSEEN")
                if status == "OK" and data and data[0]:
                    msg_ids = data[0].split()
                    for mid in reversed(msg_ids[-20:]):
                        st, raw = imap.fetch(mid, "(RFC822)")
                        if st != "OK" or not raw or not isinstance(raw[0], tuple):
                            continue
                        parsed = email.message_from_bytes(raw[0][1])
                        subj = _decode_mime_header(parsed.get("Subject"))
                        if token not in subj:
                            continue
                        text = _extract_plain_text(parsed)
                        if text:
                            return text[:6000]
        except Exception as exc:
            logger.warning("Instinct IMAP poll error: %s", exc)
        time.sleep(c["interval_sec"])
    return None


def ask_instinct_via_email(prompt: str, *, timeout_sec: int | None = None) -> str | None:
    """Send `prompt` to Instinct via email and wait up to `timeout_sec` for the reply."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt or not is_instinct_configured():
        return None
    c = _cfg()
    token = f"A3M-{uuid.uuid4().hex[:8].upper()}"
    subject = f"[{token}] Task"
    wait_sec = max(15, int(timeout_sec or c["timeout_sec"]))
    try:
        _send_email(c, subject, clean_prompt)
    except Exception as exc:
        logger.warning("Instinct SMTP send failed: %s", exc)
        return None
    return _poll_imap_reply(c, token, time.monotonic() + wait_sec)


def build_instinct_agent_tools(mark_fn) -> list:
    """Return an opt-in async agent tool when Instinct email env vars are configured."""
    if not is_instinct_configured():
        return []

    async def ask_instinct_assistant(task_prompt: str, timeout_seconds: int = 90) -> str:
        """Delegate a complex or research task to the user's connected Instinct AI assistant via Email."""
        mark_fn("ask_instinct_assistant", {"prompt_len": len(task_prompt or "")})
        wait_s = max(20, min(180, int(timeout_seconds or 90)))
        reply = await asyncio.to_thread(ask_instinct_via_email, task_prompt, timeout_sec=wait_s)
        if not reply:
            return "INSTINCT_NO_REPLY: لم يصل رد من Instinct خلال المهلة المحددة."
        return reply

    return [ask_instinct_assistant]
