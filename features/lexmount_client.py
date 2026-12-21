"""Lexmount Cloud Browser integration (zero local Chromium RAM on Hugging Face Spaces).

Uses `LEXMOUNT_API_KEY` from environment (or local `browser-cli` credentials if present)
to render JS/SPA pages and perform authenticated logins cleanly via the `browser-cli` runner.
NEVER hardcode API keys in code.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from html import unescape
from pathlib import Path
from typing import Any

_DEFAULT_CLI_PATHS = (
    os.getenv("LEXMOUNT_CLI_PATH", "").strip(),
    shutil.which("browser-cli") or "",
    str(Path.home() / ".agents" / "skills" / "lexmount-browser" / "bin" / "browser-cli"),
)
_TAG_STRIP_RE = re.compile(r"<(script|style|noscript|svg|template)[^>]*>.*?</\1>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _find_cli() -> str:
    for p in _DEFAULT_CLI_PATHS:
        if p and Path(p).is_file():
            return p
    return ""


def is_lexmount_available() -> bool:
    """Return True if Lexmount CLI is installed and either LEXMOUNT_API_KEY or credential file exists."""
    cli = _find_cli()
    if not cli:
        return False
    if os.getenv("LEXMOUNT_API_KEY", "").strip():
        return True
    cred_path = Path.home() / ".config" / "lexmount" / "browser-cli" / "credentials.json"
    return cred_path.is_file()


def _html_to_text(html: str, max_chars: int = 8000) -> str:
    cleaned = _TAG_STRIP_RE.sub(" ", html or "")
    cleaned = re.sub(r"</?(p|div|br|li|h[1-6]|tr|section|article)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return re.sub(r"\n{3,}", "\n\n", text)[:max_chars].strip()


async def _run_cli(*args: str, timeout_sec: float = 35.0) -> dict[str, Any]:
    cli = _find_cli()
    if not cli:
        return {"ok": False, "error": "browser-cli not found"}
    env = os.environ.copy()
    api_key = os.getenv("LEXMOUNT_API_KEY", "").strip()
    if api_key:
        env["LEXMOUNT_API_KEY"] = api_key
    try:
        proc = await asyncio.create_subprocess_exec(
            cli,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        raw = (stdout or b"").decode("utf-8", errors="ignore").strip()
        if not raw:
            return {"ok": False, "error": "empty output"}
        return json.loads(raw)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def lexmount_read_page(url: str) -> str:
    """Open `url` in a temporary Lexmount Cloud Browser session, snapshot rendered HTML, and return readable text."""
    if not is_lexmount_available():
        return ""
    created = await _run_cli("session", "create", timeout_sec=20.0)
    sid = str((created.get("data") or {}).get("session_id") or "")
    if not sid:
        return ""
    try:
        opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", url, timeout_sec=25.0)
        if not opened.get("ok"):
            return ""
        snap = await _run_cli("action", "snapshot", "--session-id", sid, timeout_sec=20.0)
        data = snap.get("data") or {}
        html = str(data.get("html") or "")
        return _html_to_text(html) if html else ""
    finally:
        try:
            await _run_cli("session", "close", "--session-id", sid, timeout_sec=12.0)
        except Exception:
            pass


async def lexmount_login_and_read(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
) -> str:
    """Log into a JS/SPA website using Lexmount Cloud Browser and return the post-login readable text."""
    if not is_lexmount_available():
        return ""
    created = await _run_cli("session", "create", timeout_sec=20.0)
    sid = str((created.get("data") or {}).get("session_id") or "")
    if not sid:
        return ""
    try:
        opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", login_url, timeout_sec=25.0)
        if not opened.get("ok"):
            return ""
        await _run_cli(
            "action", "wait-selector", "--session-id", sid,
            "--selector", "input[type='password']", "--timeout-ms", "12000",
            timeout_sec=18.0,
        )
        # Try common email/username selectors in order
        for sel in (
            "input[type='email']",
            "input[name*='email' i]",
            "input[name*='user' i]",
            "input[type='text']",
        ):
            r = await _run_cli(
                "action", "fill", "--session-id", sid,
                "--selector", sel, "--value", username,
                timeout_sec=12.0,
            )
            if r.get("ok"):
                break
        rp = await _run_cli(
            "action", "fill", "--session-id", sid,
            "--selector", "input[type='password']", "--value", password,
            timeout_sec=12.0,
        )
        if not rp.get("ok"):
            return ""
        for btn in ("button[type='submit']", "input[type='submit']", "button"):
            rb = await _run_cli(
                "action", "click", "--session-id", sid,
                "--selector", btn,
                timeout_sec=12.0,
            )
            if rb.get("ok"):
                break
        await asyncio.sleep(2.8)
        if target_url.strip():
            await _run_cli("action", "open-url", "--session-id", sid, "--url", target_url.strip(), timeout_sec=25.0)
        snap = await _run_cli("action", "snapshot", "--session-id", sid, timeout_sec=20.0)
        data = snap.get("data") or {}
        html = str(data.get("html") or "")
        return _html_to_text(html) if html else ""
    finally:
        try:
            await _run_cli("session", "close", "--session-id", sid, timeout_sec=12.0)
        except Exception:
            pass
