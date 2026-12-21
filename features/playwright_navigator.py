"""Universal Autonomous JS/SPA Browser Reader, In-Page Click Navigator & Smart Login Form Finder.

Solves modern React/Vite/Next/Vue/Angular SPAs (Vercel, Netlify, Shopify, custom web apps) where plain
HTTP (`urllib`/`requests`) only sees `<div id="root"></div>` and JSON-LD metadata:
- Renders full JavaScript in headless Playwright Chromium with per-user saved session cookies.
- Extracts clean visible `TEXT:`, `LINKS:`, `BUTTONS:`, and `FORM_FIELDS:` (never JSON-LD noise).
- Autonomously clicks in-page SPA buttons/tabs/menus (`click_text`, e.g., "لوحة التحكم", "المنتجات", "تسجيل الدخول")
  with Arabic/English semantic matching and smart route probing (while rejecting SPA catch-all false positives).
- Automatically discovers hidden/modal/sub-route login forms & detects OAuth-only (Google/Apple) login walls.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

_SPA_HTML_MARKERS = (
    'id="root"', "id='root'", 'id="app"', "id='app'", 'id="__next"', "id='__next'",
    'id="__nuxt"', 'type="module"', "/assets/index-", "enable javascript", "you need to enable javascript",
)

# Universal semantic synonyms for common Arabic/English in-page navigation targets
_NAV_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("لوحة التحكم", "لوحه التحكم", "الإدارة", "الادارة", "ادمن", "أدمن", "admin", "dashboard", "panel", "control panel", "cpanel"),
    ("تسجيل الدخول", "تسجيل دخول", "دخول", "حسابي", "حساب", "login", "log in", "sign in", "signin", "account", "profile"),
    ("المنتجات", "منتجات", "المتجر", "المعرض", "الأقسام", "الاقسام", "products", "shop", "store", "catalog", "categories"),
    ("الطلبات", "طلباتي", "مشترياتي", "orders", "my orders"),
    ("السلة", "سلة المشتريات", "العربة", "cart", "bag", "checkout"),
    ("الرسائل", "الرسايل", "الوارد", "messages", "inbox", "chat"),
    ("الإعدادات", "الاعدادات", "settings", "preferences"),
)

_LOGIN_TRIGGERS = (
    "تسجيل الدخول", "تسجيل دخول", "دخول", "حسابي", "الحساب", "لوحة التحكم",
    "sign in", "log in", "login", "account", "my account", "admin", "continue with email",
)

_LOGIN_PROBE_PATHS = ("/login", "/signin", "/sign-in", "/admin", "/admin/login", "/auth/login", "/account")
_ADMIN_PROBE_PATHS = ("/admin", "/dashboard", "/panel", "/control-panel", "/admin/login")


def _norm_ar(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
        .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    )
    return re.sub(r"\s+", " ", s)


def _expand_nav_terms(query: str) -> list[str]:
    q_norm = _norm_ar(query)
    if not q_norm:
        return []
    terms = [q_norm]
    for grp in _NAV_SYNONYM_GROUPS:
        norm_grp = [_norm_ar(x) for x in grp]
        if any(tok in q_norm or q_norm in tok for tok in norm_grp):
            for tok in norm_grp:
                if tok not in terms:
                    terms.append(tok)
    for word in q_norm.split():
        if len(word) >= 3 and word not in terms:
            terms.append(word)
    return terms


def is_js_spa_empty_shell(content_or_html: str) -> bool:
    """Return True if fetched output is an empty/unrendered JS SPA shell (e.g. `<div id='root'></div>`)."""
    raw = (content_or_html or "").strip()
    if not raw:
        return True
    upper = raw.upper()
    if "JS_SPA_REQUIRES_BROWSER" in upper:
        return True
    if "CAPTCHA_CHALLENGE_DETECTED" in upper or "LOGIN_BLOCKED_CAPTCHA" in upper:
        return False

    low = raw.lower()
    # Structured reader output (`URL: ...\nTITLE: ...\nTEXT:\n...`)
    if "text:\n" in low or "\ntext:" in low:
        m = re.search(r"(?:^|\n)TEXT:\s*(.*?)(?:\n(?:FORM_FIELDS|BUTTONS|LINKS):|\Z)", raw, re.S | re.I)
        body = (m.group(1) if m else "").strip()
        has_links = "\nLINKS:\n" in raw or "\nBUTTONS:\n" in raw or "\nFORM_FIELDS:\n" in raw
        if len(body) < 55 and not has_links:
            return True
        if len(body) < 25:
            return True
        return False

    # Plain `read_webpage` output (`URL: ...\nTitle: ...\n\n...`)
    if raw.startswith("URL:"):
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        non_meta = [ln for ln in lines if not ln.startswith(("URL:", "Title:", "TITLE:"))]
        joined = " ".join(non_meta).strip()
        if len(joined) < 85:
            return True
        return False

    # Raw HTML check
    if "<html" in low or "<!doctype" in low:
        if any(mk in low for mk in _SPA_HTML_MARKERS):
            stripped = re.sub(r"<(script|style|noscript|svg|head)\b[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
            stripped = re.sub(r"<[^>]+>", " ", stripped)
            visible = re.sub(r"\s+", " ", stripped).strip()
            if len(visible) < 120:
                return True
    return False


_EXTRACT_DOM_JS = """() => {
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const isVis = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  const bodyText = clean(document.body ? document.body.innerText : '').slice(0, 6500);
  const links = [];
  const seenHref = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    if (!isVis(a)) continue;
    const href = a.href || '';
    if (!href || !href.startsWith('http') || seenHref.has(href)) continue;
    const lbl = clean(a.innerText || a.getAttribute('aria-label') || a.getAttribute('title') || '');
    if (lbl.length >= 2) {
      seenHref.add(href);
      links.push([lbl.slice(0, 90), href]);
    }
    if (links.length >= 45) break;
  }
  const buttons = [];
  const seenBtn = new Set();
  for (const el of document.querySelectorAll('button, [role="button"], [role="tab"], [role="menuitem"], input[type="submit"], input[type="button"]')) {
    if (!isVis(el)) continue;
    const lbl = clean(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title') || '');
    if (lbl && lbl.length <= 70 && !seenBtn.has(lbl)) {
      seenBtn.add(lbl);
      buttons.push(lbl);
    }
    if (buttons.length >= 30) break;
  }
  const fields = [];
  for (const inp of document.querySelectorAll('input, textarea, select')) {
    if (!isVis(inp)) continue;
    const tp = (inp.type || inp.tagName || 'text').toLowerCase();
    if (tp === 'hidden' || tp === 'submit' || tp === 'button') continue;
    const name = inp.name || inp.id || '';
    const ph = clean(inp.placeholder || inp.getAttribute('aria-label') || '');
    const sel = inp.name ? `${inp.tagName.toLowerCase()}[name="${inp.name}"]` : (inp.id ? `#${inp.id}` : inp.tagName.toLowerCase());
    fields.push(`[${sel}] (${tp}) ${ph}`.trim());
    if (fields.length >= 20) break;
  }
  const hasGoogleGsi = !!document.querySelector('iframe[src*="accounts.google.com"], [id*="g_id"], [class*="google"], script[src*="accounts.google.com/gsi"]');
  const hasPassword = !!document.querySelector('input[type="password"]');
  return { url: location.href, title: document.title || '', text: bodyText, links, buttons, fields, hasGoogleGsi, hasPassword };
}"""


async def extract_structured_page_from_playwright(page) -> dict[str, Any]:
    """Extract structured visible DOM (`URL`, `TITLE`, `TEXT`, `FORM_FIELDS`, `BUTTONS`, `LINKS`) from a Playwright page."""
    try:
        snap = await page.evaluate(_EXTRACT_DOM_JS)
    except Exception:
        txt = ""
        try:
            txt = await page.inner_text("body")
        except Exception:
            pass
        snap = {"url": page.url, "title": "", "text": (txt or "")[:5500], "links": [], "buttons": [], "fields": [], "hasGoogleGsi": False, "hasPassword": False}

    parts = [f"URL: {snap.get('url') or page.url}"]
    if snap.get("title"):
        parts.append(f"TITLE: {str(snap['title'])[:160]}")
    parts.append(f"TEXT:\n{str(snap.get('text') or '')[:5500]}")
    if snap.get("fields"):
        parts.append("FORM_FIELDS:\n" + "\n".join(snap["fields"][:20]))
    if snap.get("buttons"):
        parts.append("BUTTONS:\n" + "\n".join(snap["buttons"][:25]))
    if snap.get("links"):
        parts.append("LINKS:\n" + "\n".join(f"{t} -> {u}" for t, u in snap["links"][:40]))
    snap["formatted"] = "\n\n".join(parts)
    return snap


async def _try_click_matching_element(page, terms: list[str]) -> str | None:
    """Find and click the best visible link/button/nav item matching any of `terms` (Arabic/English)."""
    if not terms:
        return None
    click_js = """(terms) => {
      const norm = (s) => (s || '').toLowerCase()
        .replace(/[أإآ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي')
        .replace(/\\s+/g, ' ').trim();
      const isVis = (el) => {
        const st = window.getComputedStyle(el);
        if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 2 && r.height > 2;
      };
      const candidates = Array.from(document.querySelectorAll(
        'a, button, [role="button"], [role="tab"], [role="menuitem"], nav li, header span, header div'
      ));
      let best = null;
      let bestScore = 0;
      for (const el of candidates) {
        if (!isVis(el)) continue;
        const raw = el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '';
        const txt = norm(raw);
        if (!txt || txt.length > 75) continue;
        for (let i = 0; i < terms.length; i++) {
          const t = terms[i];
          if (!t) continue;
          let score = 0;
          if (txt === t) score = 100 - i;
          else if (txt.includes(t)) score = 70 - i;
          else if (t.length >= 4 && t.includes(txt) && txt.length >= 3) score = 45 - i;
          if (score > bestScore) {
            bestScore = score;
            best = { el, label: raw.trim().slice(0, 60) };
          }
        }
      }
      if (best && bestScore >= 40) {
        best.el.scrollIntoView({ block: 'center' });
        best.el.click();
        return best.label;
      }
      return null;
    }"""
    try:
        return await page.evaluate(click_js, terms)
    except Exception:
        return None


async def _wait_spa_settle(page, ms: int = 2000) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=min(4500, ms + 2000))
    except Exception:
        pass
    try:
        await page.wait_for_timeout(ms)
    except Exception:
        pass


async def discover_and_open_login_form(page, start_url: str) -> dict[str, Any]:
    """Ensure a login form (`input[type='password']`) is visible on ANY site/SPA, clicking nav buttons or probing routes."""
    if await page.locator("input[type='password']").count() > 0:
        return {"found": True, "oauth_only": False, "clicked": ""}

    # 1. Try clicking visible Login / Account / Admin buttons on the loaded SPA page
    clicked = await _try_click_matching_element(page, [_norm_ar(t) for t in _LOGIN_TRIGGERS])
    if clicked:
        await _wait_spa_settle(page, 1800)
        if await page.locator("input[type='password']").count() > 0:
            return {"found": True, "oauth_only": False, "clicked": clicked}

    # 2. Check if an email/phone field exists in a 2-step login modal (without password yet)
    snap_now = await extract_structured_page_from_playwright(page)
    has_google = bool(snap_now.get("hasGoogleGsi"))

    # 3. Probe common login routes on same origin ONLY if we haven't found a password box yet
    parsed = urlparse(start_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    if origin:
        base_text = str(snap_now.get("text") or "")[:400]
        for path in _LOGIN_PROBE_PATHS:
            cand = urljoin(origin, path)
            if cand.rstrip("/") == page.url.rstrip("/"):
                continue
            try:
                await page.goto(cand, wait_until="domcontentloaded")
                await _wait_spa_settle(page, 1300)
                if await page.locator("input[type='password']").count() > 0:
                    return {"found": True, "oauth_only": False, "clicked": path}
                cur_snap = await extract_structured_page_from_playwright(page)
                if cur_snap.get("hasGoogleGsi") and str(cur_snap.get("text") or "")[:400] != base_text:
                    has_google = True
            except Exception:
                continue

    return {"found": False, "oauth_only": has_google, "clicked": clicked or ""}


async def read_and_navigate_with_playwright(
    url: str,
    *,
    user_id: int = 0,
    click_text: str = "",
    find_text: str = "",
) -> str | None:
    """Render ANY website/SPA with full JavaScript via Playwright Chromium, optionally clicking `click_text`!"""
    from features.browser_agent import _BROWSER_SEM, _ensure_chromium_installed
    from features.login_diagnostics import get_web_session_cookies, save_web_session_cookies
    from features.web_session_agent import _is_safe_public_url

    ok_u, _ = _is_safe_public_url(url)
    if not ok_u:
        return None
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return None

    state = get_web_session_cookies(user_id, url) if user_id else None

    async with _BROWSER_SEM:
        try:
            async with async_playwright() as pw:
                try:
                    browser = await pw.chromium.launch(
                        headless=True,
                        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                    )
                except Exception:
                    if not await _ensure_chromium_installed():
                        return None
                    browser = await pw.chromium.launch(
                        headless=True,
                        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                    )
                try:
                    ctx_kwargs: dict[str, Any] = {"viewport": {"width": 1280, "height": 840}, "locale": "ar-EG"}
                    if state:
                        ctx_kwargs["storage_state"] = state
                    ctx = await browser.new_context(**ctx_kwargs)
                    page = await ctx.new_page()
                    page.set_default_timeout(16000)

                    # Save RAM & bandwidth on Hugging Face Spaces by skipping heavy non-DOM assets
                    async def _abort_heavy_assets(route):
                        if route.request.resource_type in ("image", "media", "font"):
                            await route.abort()
                        else:
                            await route.continue_()

                    try:
                        await page.route("**/*", _abort_heavy_assets)
                    except Exception:
                        pass

                    await page.goto(url, wait_until="domcontentloaded")
                    await _wait_spa_settle(page, 2200)
                    base_snap = await extract_structured_page_from_playwright(page)

                    nav_target = (click_text or "").strip()
                    nav_note = ""
                    if nav_target:
                        terms = _expand_nav_terms(nav_target)
                        clicked = await _try_click_matching_element(page, terms)
                        if not clicked:
                            # Try opening hamburger/user menu first, then click target
                            menu_hit = await _try_click_matching_element(
                                page, [_norm_ar(x) for x in ("القائمه", "menu", "حسابي", "حساب", "account", "المستخدم", "profile")]
                            )
                            if menu_hit:
                                await _wait_spa_settle(page, 1000)
                                clicked = await _try_click_matching_element(page, terms)
                        if clicked:
                            await _wait_spa_settle(page, 2000)
                            nav_note = f"[تم الضغط تلقائياً على «{clicked}»]"
                        else:
                            # Probe standard SPA sub-routes if target looks like dashboard/admin/login
                            is_admin_req = any(k in _norm_ar(nav_target) for k in ("لوحه", "تحكم", "ادار", "ادمن", "admin", "dashboard", "panel"))
                            is_login_req = any(k in _norm_ar(nav_target) for k in ("دخول", "تسجيل", "login", "sign"))
                            probe_paths = _ADMIN_PROBE_PATHS if is_admin_req else (_LOGIN_PROBE_PATHS if is_login_req else ())
                            parsed = urlparse(url)
                            origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
                            base_sig = _norm_ar(str(base_snap.get("text") or ""))[:350]
                            for p_path in probe_paths:
                                if not origin:
                                    break
                                try:
                                    cand_u = urljoin(origin, p_path)
                                    await page.goto(cand_u, wait_until="domcontentloaded")
                                    await _wait_spa_settle(page, 1400)
                                    cand_snap = await extract_structured_page_from_playwright(page)
                                    cand_sig = _norm_ar(str(cand_snap.get("text") or ""))[:350]
                                    if cand_sig and cand_sig != base_sig:
                                        nav_note = f"[تم فتح المسار تلقائياً: {p_path}]"
                                        break
                                except Exception:
                                    continue

                    final_snap = await extract_structured_page_from_playwright(page)
                    if user_id and state:
                        try:
                            save_web_session_cookies(user_id, page.url or url, await ctx.storage_state())
                        except Exception:
                            pass

                    out = str(final_snap.get("formatted") or "")
                    if nav_note:
                        out = f"{nav_note}\n\n{out}"
                    return out if len(out.strip()) >= 30 else None
                finally:
                    await browser.close()
        except Exception as exc:
            logging.debug("Playwright SPA navigation unavailable for %s: %s", url[:80], exc)
            try:
                from features.lexmount_client import is_lexmount_available, lexmount_read_page

                if is_lexmount_available():
                    lm_out = await lexmount_read_page(
                        url, user_id=user_id, click_text=click_text, find_text=find_text
                    )
                    if lm_out and len(lm_out.strip()) >= 30:
                        return lm_out
            except Exception:
                pass
            return None
