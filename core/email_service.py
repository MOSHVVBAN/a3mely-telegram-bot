"""Backend Email Service via EmailJS REST API with silent non-blocking fallback."""
from __future__ import annotations

import logging
import os
import threading
from typing import Any

import requests

_EMAILJS_ENDPOINT = "https://api.emailjs.com/api/v1.0/email/send"


def _get_emailjs_config() -> tuple[str, str, str, str]:
    return (
        os.getenv("EMAILJS_SERVICE_ID", "").strip(),
        os.getenv("EMAILJS_TEMPLATE_ID", "").strip(),
        os.getenv("EMAILJS_PUBLIC_KEY", "").strip(),
        os.getenv("EMAILJS_PRIVATE_KEY", "").strip(),
    )


def is_email_configured() -> bool:
    service_id, template_id, public_key, private_key = _get_emailjs_config()
    return bool(service_id and template_id and public_key and private_key)


def send_email(
    to_email: str,
    *,
    to_name: str = "",
    subject: str = "",
    title: str = "",
    message: str = "",
    extra_params: dict[str, Any] | None = None,
) -> bool:
    """Send a transactional email via EmailJS REST API. Never raises on failure."""
    dest = (to_email or "").strip().lower()
    if not dest or "@" not in dest:
        return False

    service_id, template_id, public_key, private_key = _get_emailjs_config()
    if not (service_id and template_id and public_key and private_key):
        logging.debug("EmailJS not configured; skipping email to %s", dest)
        return False

    clean_name = (to_name or "").strip()[:60] or dest.split("@")[0]
    clean_subject = (subject or title or "إشعار من A3MELY").strip()[:140]
    clean_title = (title or clean_subject).strip()[:140]

    params: dict[str, Any] = {
        "to_email": dest,
        "email": dest,
        "to_name": clean_name,
        "name": clean_name,
        "subject": clean_subject,
        "title": clean_title,
        "message": (message or "").strip()[:2000],
        "app_name": "A3MELY",
    }
    if extra_params:
        params.update(extra_params)

    payload = {
        "service_id": service_id,
        "template_id": template_id,
        "user_id": public_key,
        "accessToken": private_key,
        "template_params": params,
    }
    try:
        resp = requests.post(_EMAILJS_ENDPOINT, json=payload, timeout=12)
        if resp.ok:
            return True
        logging.warning("EmailJS send failed (%s): %s", resp.status_code, resp.text[:200])
        return False
    except Exception as exc:
        logging.warning("EmailJS send error: %s", exc)
        return False


def send_email_bg(
    to_email: str,
    *,
    to_name: str = "",
    subject: str = "",
    title: str = "",
    message: str = "",
    extra_params: dict[str, Any] | None = None,
) -> None:
    """Fire-and-forget email delivery in a daemon thread so requests are never blocked."""
    if not to_email or not is_email_configured():
        return
    threading.Thread(
        target=send_email,
        kwargs={
            "to_email": to_email,
            "to_name": to_name,
            "subject": subject,
            "title": title,
            "message": message,
            "extra_params": extra_params,
        },
        daemon=True,
    ).start()
