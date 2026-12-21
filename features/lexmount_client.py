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


async def _extract_page_summary(sid: str, *, max_chars: int = 7500) -> str:
    """Extract live URL, title, readable text, buttons, and links from the active Lexmount tab."""
    js_extract = (
        "(() => {"
        "const txt = (document.body && document.body.innerText || '').trim();"
        "const btns = Array.from(document.querySelectorAll('button, [role=\"button\"], input[type=\"submit\"]'))"
        "  .filter(el => el.offsetParent !== null)"
        "  .map(el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim())"
        "  .filter(t => t && t.length <= 60).slice(0, 20);"
        "const links = Array.from(document.querySelectorAll('a[href]'))"
        "  .filter(a => a.offsetParent !== null)"
        "  .map(a => ((a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 50) + ' -> ' + a.href))"
        "  .filter(s => !s.startsWith(' -> ')).slice(0, 25);"
        "return JSON.stringify({url: location.href, title: document.title, text: txt, buttons: btns, links});"
        "})()"
    )
    ev = await _run_cli("action", "eval", "--session-id", sid, "--expression", js_extract, timeout_sec=16.0)
    raw_val = (ev.get("data") or "") if ev.get("ok") else ""
    if isinstance(raw_val, str) and raw_val.startswith("{"):
        try:
            parsed = json.loads(raw_val)
            parts = [f"URL: {parsed.get('url', '')}"]
            if parsed.get("title"):
                parts.append(f"Title: {parsed['title']}")
            body_txt = re.sub(r"\n{3,}", "\n\n", str(parsed.get("text") or "")).strip()
            if body_txt:
                parts.append(body_txt[:max_chars])
            if parsed.get("buttons"):
                parts.append("BUTTONS:\n" + "\n".join(f"• {b}" for b in parsed["buttons"]))
            if parsed.get("links"):
                parts.append("LINKS:\n" + "\n".join(parsed["links"]))
            return "\n\n".join(parts)[: max_chars + 1500]
        except Exception:
            pass
    snap = await _run_cli("action", "snapshot", "--session-id", sid, timeout_sec=18.0)
    html = str((snap.get("data") or {}).get("html") or "")
    return _html_to_text(html, max_chars=max_chars) if html else ""


async def _click_in_page_text(sid: str, click_text: str) -> str:
    """Click a matching button/link/tab inside the live Lexmount tab (with Arabic/English normalization)."""
    target = (click_text or "").strip()
    if not target:
        return ""
    js_click = (
        "(() => {"
        f"const raw = {json.dumps(target)};"
        "const norm = s => (s || '').toLowerCase()"
        "  .replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي')"
        "  .replace(/[\\u064b-\\u065f]/g,'').replace(/\\s+/g,' ').trim();"
        "const q = norm(raw);"
        "const syn = q.includes('لوحه التحكم') || q.includes('ادار') || q.includes('ادمن')"
        "  ? [q, 'لوحة التحكم', 'لوحه التحكم', 'الادارة', 'ادارة', 'admin', 'dashboard', 'panel']"
        "  : [q];"
        "const els = Array.from(document.querySelectorAll('a, button, [role=\"button\"], [role=\"menuitem\"], [role=\"tab\"]'));"
        "const hit = els.find(el => {"
        "  if (el.offsetParent === null) return false;"
        "  const t = norm(el.innerText || el.textContent || el.getAttribute('aria-label') || '');"
        "  const h = norm(el.getAttribute('href') || '');"
        "  return syn.some(k => t.includes(k) || (h && h.includes(k)));"
        "});"
        "if (!hit) return '';"
        "hit.click();"
        "return (hit.innerText || hit.textContent || '').trim().slice(0, 60);"
        "})()"
    )
    ev = await _run_cli("action", "eval", "--session-id", sid, "--expression", js_click, timeout_sec=14.0)
    if ev.get("ok") and isinstance(ev.get("data"), str) and ev["data"].strip():
        await asyncio.sleep(2.0)
        return ev["data"].strip()
    return ""


async def lexmount_read_page(
    url: str,
    *,
    user_id: int = 0,
    click_text: str = "",
    find_text: str = "",
) -> str:
    """Open `url` in a warm persistent Lexmount session, optionally click `click_text`, and extract live text/links."""
    if not is_lexmount_available():
        return ""
    from features.lexmount_context_store import acquire_user_lexmount_session, touch_or_close_session

    sid, reused = await acquire_user_lexmount_session(user_id, url, _run_cli)
    if not sid:
        return ""
    try:
        # Check if already on the target origin when reusing a warm logged-in session with click_text
        need_open = True
        if reused and click_text.strip():
            cur_ev = await _run_cli("action", "eval", "--session-id", sid, "--expression", "location.href", timeout_sec=8.0)
            cur_href = str(cur_ev.get("data") or "") if cur_ev.get("ok") else ""
            if cur_href and url.rstrip("/") in cur_href:
                need_open = False

        if need_open:
            opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", url, timeout_sec=25.0)
            if not opened.get("ok"):
                if reused:
                    await touch_or_close_session(user_id, url, sid, _run_cli, force_close=True)
                    sid, _ = await acquire_user_lexmount_session(user_id, url, _run_cli)
                    if not sid:
                        return ""
                    opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", url, timeout_sec=25.0)
                if not opened.get("ok"):
                    return ""
            await asyncio.sleep(1.8)

        clicked_lbl = ""
        if click_text.strip():
            clicked_lbl = await _click_in_page_text(sid, click_text.strip())

        out = await _extract_page_summary(sid)
        if clicked_lbl and out:
            out = f"[تم الضغط تلقائياً على «{clicked_lbl}»]\n\n{out}"
        return out
    finally:
        await touch_or_close_session(user_id, url, sid, _run_cli)


async def lexmount_login_and_read(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
    *,
    user_id: int = 0,
) -> str:
    """Log into a JS/SPA website using a persistent warm Lexmount session and return post-login text/links."""
    if not is_lexmount_available():
        return ""
    from features.lexmount_context_store import acquire_user_lexmount_session, touch_or_close_session

    sid, reused = await acquire_user_lexmount_session(user_id, target_url or login_url, _run_cli)
    if not sid:
        return ""
    try:
        opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", login_url, timeout_sec=25.0)
        if not opened.get("ok"):
            if reused:
                await touch_or_close_session(user_id, target_url or login_url, sid, _run_cli, force_close=True)
                sid, _ = await acquire_user_lexmount_session(user_id, target_url or login_url, _run_cli)
                if not sid:
                    return ""
                opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", login_url, timeout_sec=25.0)
            if not opened.get("ok"):
                return ""
        await _run_cli(
            "action", "wait-selector", "--session-id", sid,
            "--selector", "input[type='password']", "--timeout-ms", "10000",
            timeout_sec=14.0,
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
        await asyncio.sleep(2.6)
        if target_url.strip():
            await _run_cli("action", "open-url", "--session-id", sid, "--url", target_url.strip(), timeout_sec=22.0)
            await asyncio.sleep(1.5)
        return await _extract_page_summary(sid)
    finally:
        await touch_or_close_session(user_id, target_url or login_url, sid, _run_cli)
