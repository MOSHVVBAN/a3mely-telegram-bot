"""Interactive ReAct Cloud Browser tool (`browser_interact`) over warm Lexmount sessions.

Lets the AI agent operate ANY live website step-by-step inside a single turn:
`open` -> `snapshot` -> `click` -> `fill` -> `submit` -> `scroll` -> `back`,
returning structured DOM state (`URL`, `TITLE`, `TEXT`, `BUTTONS`, `LINKS`, `FORM_FIELDS`)
and actionable self-correction hints when a target element isn't found yet.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

_LAST_SCREENSHOT_TS: dict[int, float] = {}
_FALLBACK_SESSION_TS: dict[int, float] = {}
_URL_RE = re.compile(r"https?://[^\s<>'\"()]+", re.I)
_SHOT_CUES = (
    "اسكرين شوت", "سكرين شوت", "اسكرين", "سكرين",
    "لقطة شاشة", "لقطه شاشه", "صور الموقع", "صور الصفحه", "صور الصفحة", "screenshot",
)
_DEVICE_SHOT_CUES = ("موبايل", "فون", "تليفون", "لاب", "لابتوب", "كمبيوتر", "الكمبيوتر", "phone", "laptop")


async def _extract_react_snapshot(sid: str, run_cli_fn, *, max_chars: int = 6000) -> str:
    """Extract live URL, title, readable text, visible buttons, links, and form inputs."""
    js = (
        "(() => {"
        "const txt = (document.body && document.body.innerText || '').trim();"
        "const btns = Array.from(document.querySelectorAll('button, [role=\"button\"], [role=\"tab\"], input[type=\"submit\"]'))"
        "  .filter(el => el.offsetParent !== null)"
        "  .map(el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim())"
        "  .filter(t => t && t.length <= 60).slice(0, 22);"
        "const links = Array.from(document.querySelectorAll('a[href]'))"
        "  .filter(a => a.offsetParent !== null)"
        "  .map(a => ((a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 50) + ' -> ' + a.href))"
        "  .filter(s => !s.startsWith(' -> ')).slice(0, 22);"
        "const fields = Array.from(document.querySelectorAll('input, textarea, select'))"
        "  .filter(el => el.offsetParent !== null && !el.disabled && el.tabIndex !== -1 && !el.classList.contains('hidden'))"
        "  .filter(el => !['hidden','submit','button','image','reset'].includes((el.type || '').toLowerCase()))"
        "  .map(el => {"
        "    const lbl = el.getAttribute('placeholder') || el.getAttribute('aria-label') || el.name || el.id || el.type || 'field';"
        "    return `${lbl.slice(0, 40)} (${(el.type || el.tagName).toLowerCase()})`;"
        "  }).slice(0, 15);"
        "return JSON.stringify({url: location.href, title: document.title, text: txt, buttons: btns, links, fields});"
        "})()"
    )
    ev = await run_cli_fn("action", "eval", "--session-id", sid, "--expression", js, timeout_sec=15.0)
    raw = (ev.get("data") or "") if ev.get("ok") else ""
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            d = json.loads(raw)
            parts = [f"URL: {d.get('url', '')}"]
            if d.get("title"):
                parts.append(f"Title: {d['title']}")
            body = str(d.get("text") or "").strip()[:max_chars]
            if body:
                parts.append("TEXT:\n" + body)
            if d.get("fields"):
                parts.append("FORM_FIELDS:\n" + "\n".join(f"• {f}" for f in d["fields"]))
            if d.get("buttons"):
                parts.append("BUTTONS:\n" + "\n".join(f"• {b}" for b in d["buttons"]))
            if d.get("links"):
                parts.append("LINKS:\n" + "\n".join(d["links"]))
            return "\n\n".join(parts)[: max_chars + 1800]
        except Exception:
            pass
    return ""


async def _eval_fill_field(sid: str, run_cli_fn, target: str, value: str, selector: str = "") -> str:
    js = (
        "(() => {"
        f"const target = {json.dumps(target or '')}, val = {json.dumps(value or '')}, sel = {json.dumps(selector or '')};"
        "const norm = s => (s || '').toLowerCase().replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي').replace(/\\s+/g,' ').trim();"
        "const lblOf = x => {"
        "  const f = x.id ? document.querySelector(`label[for=\"${x.id}\"]`) : null;"
        "  const p = x.closest ? x.closest('label') : null;"
        "  return (f && f.innerText) || (p && p.innerText) || '';"
        "};"
        "let el = sel ? document.querySelector(sel) : null;"
        "if (!el) {"
        "  const q = norm(target);"
        "  const els = Array.from(document.querySelectorAll('input, textarea, select')).filter(x => "
        "    x.offsetParent !== null && !x.disabled && x.tabIndex !== -1 && !x.classList.contains('hidden')"
        "    && x.name !== 'website' && !['hidden','submit','button','image','reset'].includes((x.type||'').toLowerCase()));"
        "  el = els.find(x => q && (norm(x.name) === q || norm(x.id) === q))"
        "    || els.find(x => q && norm([x.name, x.id, x.placeholder, x.getAttribute('aria-label'), lblOf(x), x.type].filter(Boolean).join(' ')).includes(q))"
        "    || els[0];"
        "}"
        "if (!el) return 'NOT_FOUND';"
        "if (el.type === 'checkbox' || el.type === 'radio') {"
        "  const want = !['0','false','no','off',''].includes(String(val).toLowerCase());"
        "  el.checked = want;"
        "  el.dispatchEvent(new Event('input', {bubbles:true}));"
        "  el.dispatchEvent(new Event('change', {bubbles:true}));"
        "  return 'FILLED:' + (el.name || el.id || el.type);"
        "}"
        "if (el.tagName === 'SELECT') {"
        "  const nv = norm(val);"
        "  const opts = Array.from(el.options || []);"
        "  const hit = opts.find(o => o.value === val || norm(o.value) === nv || norm(o.text) === nv || (nv && norm(o.text).includes(nv)));"
        "  if (hit) el.value = hit.value; else el.value = val;"
        "  el.dispatchEvent(new Event('input', {bubbles:true}));"
        "  el.dispatchEvent(new Event('change', {bubbles:true}));"
        "  return 'FILLED:' + (el.name || el.id || 'select') + '=' + el.value;"
        "}"
        "try {"
        "  const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;"
        "  const desc = Object.getOwnPropertyDescriptor(proto, 'value');"
        "  if (desc && desc.set) desc.set.call(el, val); else el.value = val;"
        "} catch (e) { el.value = val; }"
        "el.dispatchEvent(new Event('input', {bubbles:true}));"
        "el.dispatchEvent(new Event('change', {bubbles:true}));"
        "return 'FILLED:' + (el.name || el.placeholder || el.type || 'field');"
        "})()"
    )
    ev = await run_cli_fn("action", "eval", "--session-id", sid, "--expression", js, timeout_sec=14.0)
    return str(ev.get("data") or "NOT_FOUND") if ev.get("ok") else "NOT_FOUND"


async def execute_browser_interact(
    user_id: int,
    *,
    action: str,
    url: str = "",
    target: str = "",
    value: str = "",
    selector: str = "",
    bot: Any = None,
    chat_id: int = 0,
) -> str:
    """Execute one interactive ReAct step on the user's warm Lexmount browser session."""
    from core.web_session_memory import get_last_web_url, record_browsed_output
    from features.lexmount_client import _click_in_page_text, _run_cli, is_lexmount_available
    from features.lexmount_context_store import (
        acquire_user_lexmount_session,
        get_active_warm_host_for_user,
        touch_or_close_session,
    )
    from features.web_session_agent import _is_safe_public_url

    if not is_lexmount_available():
        _FALLBACK_SESSION_TS[user_id] = time.time()
        from features.playwright_interactive import run_playwright_interactive_action

        return await run_playwright_interactive_action(
            user_id,
            (action or "snapshot").strip().lower(),
            url=(url or get_last_web_url(user_id) or "").strip(),
            target=target,
            value=value,
            selector=selector,
        )

    act = (action or "snapshot").strip().lower()
    active_url = (url or "").strip()
    if not active_url:
        active_url = get_last_web_url(user_id) or ""
        if not active_url:
            warm_host = get_active_warm_host_for_user(user_id)
            if warm_host:
                active_url = f"https://{warm_host}"
    if active_url and not active_url.startswith(("http://", "https://")):
        active_url = "https://" + active_url
    if not active_url:
        return "NEED_URL: حدد رابط الموقع `url` أولاً لفتح الجلسة."

    ok_u, err_u = _is_safe_public_url(active_url)
    if not ok_u:
        return err_u

    # If a previous `open` in this session fell back to Playwright/HTTP, route follow-up actions there directly
    if act != "open" and (time.time() - _FALLBACK_SESSION_TS.get(user_id, 0.0)) < 180.0:
        from features.playwright_interactive import run_playwright_interactive_action

        return await run_playwright_interactive_action(
            user_id, act, url=active_url, target=target, value=value, selector=selector
        )

    try:
        sid, reused = await asyncio.wait_for(
            acquire_user_lexmount_session(user_id, active_url, _run_cli),
            timeout=14.0 if act != "screenshot" else 22.0,
        )
    except Exception:
        sid, reused = "", False
    if not sid:
        _FALLBACK_SESSION_TS[user_id] = time.time()
        from features.playwright_interactive import run_playwright_interactive_action

        return await run_playwright_interactive_action(
            user_id,
            act,
            url=active_url,
            target=target,
            value=value,
            selector=selector,
        )

    note = ""
    try:
        if act == "open" or not reused or (act == "screenshot" and (url or "").strip()):
            opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", active_url, timeout_sec=14.0)
            if not opened.get("ok") and reused:
                await touch_or_close_session(user_id, active_url, sid, _run_cli, force_close=True)
                sid, _ = await asyncio.wait_for(
                    acquire_user_lexmount_session(user_id, active_url, _run_cli),
                    timeout=12.0,
                )
                if sid:
                    opened = await _run_cli("action", "open-url", "--session-id", sid, "--url", active_url, timeout_sec=14.0)
            if not opened.get("ok"):
                _FALLBACK_SESSION_TS[user_id] = time.time()
                from features.playwright_interactive import run_playwright_interactive_action

                return await run_playwright_interactive_action(
                    user_id,
                    act,
                    url=active_url,
                    target=target,
                    value=value,
                    selector=selector,
                )
            _FALLBACK_SESSION_TS.pop(user_id, None)
            await asyncio.sleep(2.2)
            note = f"[تم فتح {active_url}]"

        if act == "click":
            if selector.strip():
                r = await _run_cli("action", "click", "--session-id", sid, "--selector", selector.strip(), timeout_sec=14.0)
                if r.get("ok"):
                    await asyncio.sleep(1.8)
                    note = f"[تم الضغط على {selector.strip()}]"
                else:
                    note = f"ACTION_FEEDBACK: لم أجد العنصر `{selector}` — راجع BUTTONS وLINKS أدناه وجرب البديل المناسب في نفس الدور."
            else:
                hit = await _click_in_page_text(sid, target)
                if hit:
                    note = f"[تم الضغط على «{hit}»]"
                else:
                    note = f"ACTION_FEEDBACK: لم أجد زر/رابط «{target}» في الصفحة الحالية — راجع BUTTONS وLINKS أدناه وجرب فتح الرابط أو القائمة الأقرب في نفس الدور."
        elif act == "fill":
            res = await _eval_fill_field(sid, _run_cli, target, value, selector)
            if res.startswith("FILLED:"):
                note = f"[تم ملء الحقل «{res.split(':', 1)[1]}»]"
            else:
                note = f"ACTION_FEEDBACK: لم أجد حقل الإدخال «{target or selector}» — راجع FORM_FIELDS أدناه وجرب اسم الحقل الظاهر."
        elif act == "fill_form":
            try:
                fields_dict = json.loads(value or "{}")
                if not isinstance(fields_dict, dict):
                    fields_dict = {}
            except Exception:
                fields_dict = {}
            filled_names: list[str] = []
            for k, v in fields_dict.items():
                r_f = await _eval_fill_field(sid, _run_cli, str(k), str(v), "")
                if r_f.startswith("FILLED:"):
                    filled_names.append(str(k))
            note = f"[تم ملء {len(filled_names)} حقول: {', '.join(filled_names)}]"
            if target.strip():
                hit = await _click_in_page_text(sid, target.strip())
                if hit:
                    await asyncio.sleep(1.8)
                    note += f" [تم الإرسال: {hit}]"
        elif act == "submit":
            hit = await _click_in_page_text(sid, target or "حفظ")
            if not hit:
                js_sub = "(() => { const b = document.querySelector(\"button[type='submit'], input[type='submit']\"); if (b) { b.click(); return 'SUBMITTED'; } return ''; })()"
                ev = await _run_cli("action", "eval", "--session-id", sid, "--expression", js_sub, timeout_sec=14.0)
                hit = str(ev.get("data") or "") if ev.get("ok") else ""
            await asyncio.sleep(2.0)
            note = f"[تم الإرسال ({hit or 'submit'})]" if hit else "ACTION_FEEDBACK: لم أجد زر إرسال مباشر — راجع BUTTONS أدناه واضغط على الزر بالاسم."
        elif act == "scroll":
            await _run_cli("action", "eval", "--session-id", sid, "--expression", "window.scrollBy(0, 750); 'SCROLLED'", timeout_sec=10.0)
            await asyncio.sleep(1.0)
            note = "[تم التمرير للأسفل]"
        elif act == "back":
            await _run_cli("action", "eval", "--session-id", sid, "--expression", "history.back(); 'BACK'", timeout_sec=10.0)
            await asyncio.sleep(1.5)
            note = "[تم الرجوع للصفحة السابقة]"
        elif act == "screenshot":
            shot_path = Path(tempfile.gettempdir()) / f"a3mely_shot_{user_id}_{int(time.time() * 1000)}.png"
            try:
                sh = await _run_cli(
                    "action", "screenshot", "--session-id", sid, "--path", str(shot_path), timeout_sec=20.0
                )
                if (not sh.get("ok") or not shot_path.is_file()) and reused:
                    await touch_or_close_session(user_id, active_url, sid, _run_cli, force_close=True)
                    sid, _ = await acquire_user_lexmount_session(user_id, active_url, _run_cli)
                    if sid:
                        await _run_cli("action", "open-url", "--session-id", sid, "--url", active_url, timeout_sec=25.0)
                        await asyncio.sleep(1.8)
                        sh = await _run_cli(
                            "action", "screenshot", "--session-id", sid, "--path", str(shot_path), timeout_sec=20.0
                        )
                if sh.get("ok") and shot_path.is_file():
                    img_bytes = shot_path.read_bytes()
                    try:
                        from features.vision_screen_agent import remember_last_screen_image

                        remember_last_screen_image(user_id, img_bytes, "image/png")
                    except Exception:
                        pass
                    if bot is not None and chat_id:
                        from aiogram.types import BufferedInputFile

                        cap = f"📸 لقطة شاشة حية من {active_url[:90]}"
                        await bot.send_photo(
                            chat_id=chat_id,
                            photo=BufferedInputFile(img_bytes, filename="page_screenshot.png"),
                            caption=cap,
                        )
                        _LAST_SCREENSHOT_TS[user_id] = time.time()
                        return (
                            "SCREENSHOT_SENT_TO_USER_DONE: تم التقاط وإرسال لقطة الشاشة الحية من "
                            f"{active_url[:90]} للمستخدم في الشات بنجاح ✅ — "
                            "توقف هنا ورد بجملة قصيرة جداً فقط بدون استدعاء أي أدوات أخرى!"
                        )
                    else:
                        note = "[📸 تم التقاط لقطة شاشة حية من الصفحة بنجاح]"
                else:
                    note = "ACTION_FEEDBACK: تعذر التقاط لقطة شاشة حالياً — اقرأ النص والروابط أدناه."
            finally:
                try:
                    if shot_path.exists():
                        shot_path.unlink()
                except Exception:
                    pass

        snap = await _extract_react_snapshot(sid, _run_cli)
        if snap:
            record_browsed_output(user_id, active_url, snap)
            return f"{note}\n\n{snap}".strip()
        return note or "⚠️ الصفحة لم تُرجع محتوى مقروءاً بعد — جرب `action='snapshot'` أو افتح رابطاً مباشراً."
    finally:
        await touch_or_close_session(user_id, active_url, sid, _run_cli)


def build_lexmount_interact_tools(user_id: int, _mark, *, bot: Any = None, chat_id: int = 0) -> list:
    async def browser_interact(
        action: str = "snapshot",
        url: str = "",
        target: str = "",
        value: str = "",
        selector: str = "",
    ) -> str:
        """Interactive step-by-step cloud browser (ReAct loop) on the user's live logged-in session!
        Use this to navigate dashboards, click tabs/buttons, fill forms, add/edit items, capture screenshots, or inspect live DOM:
        - action='open': open `url` and see TEXT, FORM_FIELDS, BUTTONS, LINKS.
        - action='snapshot': inspect the current open tab without reloading.
        - action='click': click a button/tab/link by visible Arabic/English text (`target`) or CSS `selector`.
        - action='fill': fill a single input/textarea by label/placeholder/name (`target`) or `selector` with `value`.
        - action='fill_form': FAST batch fill! Pass ALL form fields at once as a JSON object in `value` (e.g. `{"الاسم": "...", "email": "...", "password": "..."}`) and optional submit button text in `target` (e.g. `"تسجيل"`) to fill & submit in ONE call!
        - action='submit': click submit/save button (optional `target`) and see the updated page.
        - action='screenshot': capture a live PNG screenshot of the open page and send it directly to the user in Telegram!
        - action='scroll' | 'back': scroll down or go back.
        If an element isn't found, inspect the returned BUTTONS/LINKS/FORM_FIELDS and retry immediately in the same turn!"""
        _mark("browser_interact", action=action, url=url[:80], target=target[:60])
        return await execute_browser_interact(
            user_id,
            action=action,
            url=url,
            target=target,
            value=value,
            selector=selector,
            bot=bot,
            chat_id=chat_id,
        )

    return [browser_interact]


async def maybe_fulfill_missed_screenshot(
    user_id: int,
    user_message: str,
    turn_started_at: float,
    *,
    bot: Any = None,
    chat_id: int = 0,
    history: list[dict[str, Any]] | None = None,
) -> bool:
    """Deterministic safety net: if the user explicitly asked for a website screenshot
    and the LLM forgot to call `browser_interact(action='screenshot')`, capture & send it now."""
    if bot is None or not chat_id:
        return False
    if _LAST_SCREENSHOT_TS.get(user_id, 0.0) >= turn_started_at:
        return False
    low = (user_message or "").strip().lower()
    if not low or not any(c in low for c in _SHOT_CUES):
        return False
    if any(d in low for d in _DEVICE_SHOT_CUES) and "http" not in low:
        return False

    target_url = ""
    m = _URL_RE.search(user_message or "")
    if m:
        target_url = m.group(0).rstrip(".,!?)»]\"'")
    if not target_url:
        try:
            from core.web_session_memory import get_last_web_url

            target_url = get_last_web_url(user_id) or ""
        except Exception:
            pass
    if not target_url:
        try:
            from features.lexmount_context_store import get_active_warm_host_for_user

            host = get_active_warm_host_for_user(user_id)
            if host:
                target_url = f"https://{host}"
        except Exception:
            pass
    if not target_url and history:
        for item in reversed(history[-8:]):
            hm = _URL_RE.search(str(item.get("content") or ""))
            if hm:
                target_url = hm.group(0).rstrip(".,!?)»]\"'")
                break
    if not target_url:
        return False

    res = await execute_browser_interact(
        user_id,
        action="screenshot",
        url=target_url,
        bot=bot,
        chat_id=chat_id,
    )
    return res.startswith("SCREENSHOT_SENT_TO_USER_DONE")
