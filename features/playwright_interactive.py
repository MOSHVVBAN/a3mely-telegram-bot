"""Persistent per-user interactive Playwright Chromium fallback for `browser_interact`.

When Lexmount cloud browser is unavailable or busy, this module provides a real
stateful Playwright page per user (with 90s idle auto-cleanup to keep HF RAM low)
supporting `open`, `snapshot`, `click`, `fill`, `submit`, `scroll`, and `back`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger("a3mely.playwright_interactive")

_SESSIONS: dict[int, dict[str, Any]] = {}
_IDLE_TTL_SEC = 90.0

_SNAPSHOT_JS = """
() => {
  const txt = (document.body && document.body.innerText || '').trim();
  const btns = Array.from(document.querySelectorAll('button, [role="button"], [role="tab"], input[type="submit"]'))
    .filter(el => el.offsetParent !== null)
    .map(el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim())
    .filter(t => t && t.length <= 60).slice(0, 22);
  const links = Array.from(document.querySelectorAll('a[href]'))
    .filter(a => a.offsetParent !== null)
    .map(a => ((a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 50) + ' -> ' + a.href))
    .filter(s => !s.startsWith(' -> ')).slice(0, 22);
  const fields = Array.from(document.querySelectorAll('input, textarea, select'))
    .filter(el => el.offsetParent !== null && !el.disabled && el.tabIndex !== -1 && !el.classList.contains('hidden'))
    .filter(el => !['hidden','submit','button','image','reset'].includes((el.type || '').toLowerCase()))
    .map(el => {
      const parentLbl = (el.closest('label') && el.closest('label').innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 40);
      const key = el.name || el.id || el.getAttribute('placeholder') || el.getAttribute('aria-label') || el.type || 'field';
      const lbl = parentLbl && parentLbl !== key ? `${key} [${parentLbl}]` : key;
      return `${lbl} (${(el.type || el.tagName).toLowerCase()})`;
    }).slice(0, 22);
  return { url: location.href, title: document.title, text: txt, buttons: btns, links, fields };
}
"""


async def _close_user_session(user_id: int) -> None:
    sess = _SESSIONS.pop(int(user_id), None)
    if not sess:
        return
    for key in ("page", "context", "browser", "pw"):
        obj = sess.get(key)
        if not obj:
            continue
        try:
            if key == "pw":
                await obj.stop()
            else:
                await obj.close()
        except Exception:
            pass


async def _cleanup_stale_sessions() -> None:
    now = time.monotonic()
    stale = [uid for uid, s in list(_SESSIONS.items()) if now - float(s.get("ts", 0)) > _IDLE_TTL_SEC]
    for uid in stale:
        await _close_user_session(uid)


async def _get_or_create_page(user_id: int):
    await _cleanup_stale_sessions()
    uid = int(user_id)
    sess = _SESSIONS.get(uid)
    if sess and sess.get("page") and not sess["page"].is_closed():
        sess["ts"] = time.monotonic()
        return sess["page"]

    await _close_user_session(uid)
    from playwright.async_api import async_playwright

    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        headless=True,
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
    )
    context = await browser.new_context(
        viewport={"width": 1280, "height": 820},
        locale="ar-EG",
        ignore_https_errors=True,
    )
    page = await context.new_page()

    async def _abort_heavy(route):
        if route.request.resource_type in ("image", "media", "font"):
            await route.abort()
        else:
            await route.continue_()

    await page.route("**/*", _abort_heavy)
    _SESSIONS[uid] = {"pw": pw, "browser": browser, "context": context, "page": page, "ts": time.monotonic()}
    return page


async def _format_snapshot(page, *, max_chars: int = 5500) -> str:
    d = await page.evaluate(_SNAPSHOT_JS)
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


async def run_playwright_interactive_action(
    user_id: int,
    action: str,
    *,
    url: str = "",
    target: str = "",
    value: str = "",
    selector: str = "",
) -> str:
    """Execute an interactive ReAct browser action on a stateful local Playwright page."""
    try:
        page = await _get_or_create_page(user_id)
    except Exception as exc:
        logger.warning("Playwright interactive launch failed (%s); falling back to HTTP Form Engine", exc)
        from features.http_form_engine import run_http_form_action

        return await run_http_form_action(user_id, action, url=url, target=target, value=value)

    note = ""
    try:
        cur_url = page.url or ""
        if action == "open" or (url and (not cur_url or cur_url == "about:blank")):
            await page.goto(url, wait_until="domcontentloaded", timeout=12000)
            await asyncio.sleep(0.8)
            note = f"[تم فتح {url}]"

        if action == "click":
            if selector.strip():
                await page.locator(selector.strip()).first.click(timeout=8000)
                await asyncio.sleep(1.4)
                note = f"[تم الضغط على {selector.strip()}]"
            else:
                clicked = await page.evaluate(
                    """(q) => {
                      const norm = s => (s||'').toLowerCase().replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي').trim();
                      const nq = norm(q);
                      const els = Array.from(document.querySelectorAll('a, button, [role="button"], input[type="submit"]'))
                        .filter(el => el.offsetParent !== null);
                      const hit = els.find(el => norm(el.innerText || el.value || el.getAttribute('aria-label')).includes(nq));
                      if (!hit) return '';
                      hit.click();
                      return (hit.innerText || hit.value || q).trim().slice(0, 50);
                    }""",
                    target,
                )
                await asyncio.sleep(1.5)
                note = f"[تم الضغط على «{clicked}»]" if clicked else f"ACTION_FEEDBACK: لم أجد زر/رابط «{target}» — راجع BUTTONS وLINKS أدناه."
        elif action == "fill":
            filled = await page.evaluate(
                """([target, val, sel]) => {
                  const norm = s => (s||'').toLowerCase().replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي').trim();
                  const getMeta = x => norm([x.name, x.id, x.placeholder, x.getAttribute('aria-label'), x.closest('label') && x.closest('label').innerText, x.type].filter(Boolean).join(' '));
                  let el = sel ? document.querySelector(sel) : null;
                  if (!el) {
                    const q = norm(target);
                    const els = Array.from(document.querySelectorAll('input, textarea, select')).filter(x =>
                      x.offsetParent !== null && !x.disabled && !['hidden','submit','button'].includes((x.type||'').toLowerCase()));
                    el = els.find(x => q && norm(x.name || '') === q) || els.find(x => q && getMeta(x).includes(q)) || els[0];
                  }
                  if (!el) return 'NOT_FOUND';
                  el.focus();
                  if (el.type === 'checkbox' || el.type === 'radio') {
                    const want = !['0','false','no','off'].includes(String(val).toLowerCase());
                    if (el.checked !== want) el.click();
                    el.checked = want;
                  } else if (el.tagName === 'SELECT') {
                    const opt = Array.from(el.options).find(o => norm(o.text).includes(norm(val)) || norm(o.value).includes(norm(val)));
                    if (opt) el.value = opt.value;
                  } else {
                    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                    if (desc && desc.set) desc.set.call(el, val); else el.value = val;
                  }
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  el.dispatchEvent(new Event('change', { bubbles: true }));
                  return 'FILLED:' + (el.placeholder || el.name || el.id || el.type || 'field');
                }""",
                [target, value, selector],
            )
            note = f"[تم ملء الحقل «{filled.split(':', 1)[1]}»]" if str(filled).startswith("FILLED:") else f"ACTION_FEEDBACK: لم أجد حقل «{target or selector}» — راجع FORM_FIELDS أدناه."
        elif action == "fill_form":
            try:
                fields_dict = json.loads(value or "{}")
                if not isinstance(fields_dict, dict):
                    fields_dict = {}
            except Exception:
                fields_dict = {}
            if not fields_dict:
                note = "ACTION_FEEDBACK: مرر `value` كـ JSON object فيه الحقول والقيم، مثل `{\"الاسم\": \"...\", \"البريد\": \"...\"}`."
            else:
                res = await page.evaluate(
                    """([pairs, submitLabel]) => {
                      const norm = s => (s||'').toLowerCase().replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي').trim();
                      const els = Array.from(document.querySelectorAll('input, textarea, select')).filter(x =>
                        x.offsetParent !== null && !x.disabled && !['hidden','submit','button'].includes((x.type||'').toLowerCase()));
                      const getMeta = x => norm([x.name, x.id, x.placeholder, x.getAttribute('aria-label'), x.closest('label') && x.closest('label').innerText, x.type].filter(Boolean).join(' '));
                      const filled = [];
                      for (const [k, v] of pairs) {
                        const q = norm(k);
                        const el = els.find(x => q && norm(x.name || '') === q) || els.find(x => q && getMeta(x).includes(q));
                        if (!el) continue;
                        el.focus();
                        if (el.type === 'checkbox' || el.type === 'radio') {
                          const want = !['0','false','no','off'].includes(String(v).toLowerCase());
                          if (el.checked !== want) el.click();
                          el.checked = want;
                        } else if (el.tagName === 'SELECT') {
                          const opt = Array.from(el.options).find(o => norm(o.text).includes(norm(v)) || norm(o.value).includes(norm(v)));
                          if (opt) el.value = opt.value;
                        } else {
                          const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                          const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                          if (desc && desc.set) desc.set.call(el, String(v)); else el.value = String(v);
                        }
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        filled.push(k);
                      }
                      let submitted = '';
                      if (submitLabel) {
                        const btns = Array.from(document.querySelectorAll('button[type="submit"], input[type="submit"], button')).filter(b => b.offsetParent !== null);
                        const hit = btns.find(b => norm(b.innerText || b.value).includes(norm(submitLabel))) || btns.find(b => b.type === 'submit');
                        if (hit) { hit.click(); submitted = (hit.innerText || hit.value || 'submit').trim().slice(0, 40); }
                      }
                      return { filled, submitted };
                    }""",
                    [list(fields_dict.items()), target or ""],
                )
                await asyncio.sleep(1.8 if res.get("submitted") else 0.5)
                note = f"[تم ملء {len(res.get('filled') or [])} حقول: {', '.join(res.get('filled') or [])}]"
                if res.get("submitted"):
                    note += f" [تم الإرسال: {res['submitted']}]"
        elif action == "submit":
            sub = await page.evaluate(
                """(q) => {
                  const norm = s => (s||'').toLowerCase().replace(/[أإآ]/g,'ا').replace(/ة/g,'ه').replace(/ى/g,'ي').trim();
                  const btns = Array.from(document.querySelectorAll('button[type="submit"], input[type="submit"], button')).filter(b => b.offsetParent !== null);
                  const hit = (q && btns.find(b => norm(b.innerText || b.value).includes(norm(q)))) || btns.find(b => b.type === 'submit') || btns[0];
                  if (!hit) return '';
                  hit.click();
                  return (hit.innerText || hit.value || 'submit').trim().slice(0, 40);
                }""",
                target or "تسجيل",
            )
            await asyncio.sleep(2.0)
            note = f"[تم الإرسال ({sub})]" if sub else "ACTION_FEEDBACK: لم أجد زر إرسال مباشر — راجع BUTTONS أدناه."
        elif action == "scroll":
            await page.evaluate("window.scrollBy(0, 750)")
            await asyncio.sleep(0.8)
            note = "[تم التمرير للأسفل]"
        elif action == "back":
            await page.go_back(wait_until="domcontentloaded", timeout=12000)
            await asyncio.sleep(1.0)
            note = "[تم الرجوع للصفحة السابقة]"

        snap = await _format_snapshot(page)
        return f"{note}\n\n{snap}".strip() if snap else (note or "OK")
    except Exception as exc:
        logger.warning("Playwright interactive action '%s' failed: %s", action, exc)
        return f"ACTION_FEEDBACK: تعذر تنفيذ {action} ({str(exc)[:140]})"
