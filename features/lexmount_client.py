"""Lexmount Cloud Browser integration (zero local Chromium RAM on Hugging Face Spaces).

Uses `LEXMOUNT_API_KEY` from environment (or local `browser-cli` credentials if present)
to render JS/SPA pages and perform authenticated logins cleanly via the `browser-cli` runner.
NEVER hardcode API keys in code.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from html import unescape
from pathlib import Path
from typing import Any

_TMP_CLI_PATH = Path("/tmp/lexmount-bin/browser-cli")
_DEFAULT_CLI_PATHS = (
    os.getenv("LEXMOUNT_CLI_PATH", "").strip(),
    shutil.which("browser-cli") or "",
    str(Path.home() / ".agents" / "skills" / "lexmount-browser" / "bin" / "browser-cli"),
    str(_TMP_CLI_PATH),
)
_LINUX_MUSL_BIN_URL = (
    "https://cli-bin-1377899528.cos.ap-nanjing.myqcloud.com/releases/browser-cli/v1.5.0/"
    "browser-cli-v1.5.0-x86_64-unknown-linux-musl"
)
_DOWNLOAD_LOCK = asyncio.Lock()
_TAG_STRIP_RE = re.compile(r"<(script|style|noscript|svg|template)[^>]*>.*?</\1>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _find_cli() -> str:
    for p in _DEFAULT_CLI_PATHS:
        if p and Path(p).is_file():
            return p
    return ""


def is_lexmount_available() -> bool:
    """Return True if LEXMOUNT_API_KEY + LEXMOUNT_PROJECT_ID are configured or local credentials exist."""
    if os.getenv("LEXMOUNT_API_KEY", "").strip() and os.getenv("LEXMOUNT_PROJECT_ID", "").strip():
        return True
    if _find_cli():
        cred_path = Path.home() / ".config" / "lexmount" / "browser-cli" / "credentials.json"
        return cred_path.is_file()
    return False


async def _ensure_cli() -> str:
    """Return path to `browser-cli`, auto-downloading the static Linux musl binary once if missing on HF."""
    existing = _find_cli()
    if existing:
        return existing
    if not os.getenv("LEXMOUNT_API_KEY", "").strip():
        return ""
    async with _DOWNLOAD_LOCK:
        existing = _find_cli()
        if existing:
            return existing
        try:
            import urllib.request

            def _dl() -> str:
                _TMP_CLI_PATH.parent.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(_LINUX_MUSL_BIN_URL, str(_TMP_CLI_PATH))
                os.chmod(_TMP_CLI_PATH, 0o755)
                return str(_TMP_CLI_PATH)

            return await asyncio.to_thread(_dl)
        except Exception:
            return ""


def _html_to_text(html: str, max_chars: int = 8000) -> str:
    cleaned = _TAG_STRIP_RE.sub(" ", html or "")
    cleaned = re.sub(r"</?(p|div|br|li|h[1-6]|tr|section|article)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return re.sub(r"\n{3,}", "\n\n", text)[:max_chars].strip()


async def _run_cli(*args: str, timeout_sec: float = 35.0) -> dict[str, Any]:
    cli = await _ensure_cli()
    if not cli:
        return {"ok": False, "error": "browser-cli not found"}
    env = os.environ.copy()
    for var in ("LEXMOUNT_API_KEY", "LEXMOUNT_PROJECT_ID", "LEXMOUNT_BASE_URL", "LEXMOUNT_REGION"):
        val = os.getenv(var, "").strip()
        if val:
            env[var] = val
    try:
        proc = await asyncio.create_subprocess_exec(
            cli,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        raw = (stdout or b"").decode("utf-8", errors="ignore").strip()
        if not raw:
            err_txt = (stderr or b"").decode("utf-8", errors="ignore").strip()
            logging.warning("Lexmount CLI %s returned empty output (stderr=%s)", args[:2], err_txt[:200])
            return {"ok": False, "error": err_txt or "empty output"}
        data = json.loads(raw)
        if not data.get("ok"):
            logging.warning("Lexmount CLI %s failed: %s", args[:2], str(data)[:240])
        return data
    except Exception as exc:
        logging.warning("Lexmount CLI %s exception: %s", args[:2], exc)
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
            timeout_sec=16.0,
        )
        # ONE single JS eval round-trip (~0.2s): skip honeypots/search bars, use React-safe value setter & submit!
        js_fill_submit = (
            "(() => {"
            f"const u = {json.dumps(username)}, p = {json.dumps(password)};"
            "const pwd = document.querySelector(\"input[type='password']\");"
            "if (!pwd) return 'NO_PWD';"
            "const form = pwd.closest('form') || document;"
            "const candidates = Array.from(form.querySelectorAll('input')).filter(el => {"
            "  const t = (el.type || 'text').toLowerCase();"
            "  if (el === pwd || el.disabled || el.tabIndex === -1 || el.classList.contains('hidden')) return false;"
            "  if (el.name === 'website' || ['hidden','password','checkbox','radio','submit','button','file','search'].includes(t)) return false;"
            "  return el.offsetParent !== null;"
            "});"
            "const userEl = candidates.find(el => ['email','tel'].includes((el.type||'').toLowerCase())) || candidates[0];"
            "const setVal = (el, v) => {"
            "  const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');"
            "  if (proto && proto.set) proto.set.call(el, v); else el.value = v;"
            "  el.dispatchEvent(new Event('input', {bubbles:true}));"
            "  el.dispatchEvent(new Event('change', {bubbles:true}));"
            "};"
            "if (userEl) setVal(userEl, u);"
            "setVal(pwd, p);"
            "const btn = form.querySelector(\"button[type='submit'], input[type='submit']\") || "
            "  Array.from(form.querySelectorAll('button')).find(b => b.offsetParent !== null);"
            "if (btn) { btn.click(); return 'SUBMITTED'; }"
            "if (form !== document && form.requestSubmit) { form.requestSubmit(); return 'SUBMITTED'; }"
            "return 'FILLED_NO_BTN';"
            "})()"
        )
        ev = await _run_cli("action", "eval", "--session-id", sid, "--expression", js_fill_submit, timeout_sec=15.0)
        if not ev.get("ok"):
            return ""
        await asyncio.sleep(2.5)
        if target_url.strip():
            await _run_cli("action", "open-url", "--session-id", sid, "--url", target_url.strip(), timeout_sec=22.0)
        snap = await _run_cli("action", "snapshot", "--session-id", sid, timeout_sec=18.0)
        data = snap.get("data") or {}
        html = str(data.get("html") or "")
        return _html_to_text(html) if html else ""
    finally:
        try:
            await _run_cli("session", "close", "--session-id", sid, timeout_sec=12.0)
        except Exception:
            pass
