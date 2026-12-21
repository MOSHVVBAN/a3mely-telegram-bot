"""Safe, cookie-persisting HTTP Web Login & Read Agent (with SSRF protection, CAPTCHA detection & zero password storage)."""
import asyncio
import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
_BLOCKED_HOSTS = frozenset({"localhost", "device-api.zero", "metadata.google.internal"})
_CAPTCHA_HINTS = ("g-recaptcha", "h-captcha", "cf-turnstile", "challenges.cloudflare.com", "verify you are human")


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    """Block SSRF probes against localhost, private LAN, link-local, or cloud metadata endpoints."""
    try:
        parsed = urlparse(url.strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False, "الرابط غير صالح (لازم يبدأ بـ http أو https)."
        host = parsed.hostname.lower()
        if host in _BLOCKED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
            return False, "🛡️ تم رفض الرابط لحماية الأمان."
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return False, "🛡️ تم رفض الرابط (عنوان شبكة داخلية غير مسموح به)."
        return True, ""
    except Exception:
        return False, "تعذر التحقق من عنوان الموقع — تأكد إن الرابط مكتوب صح."


def _has_captcha(html_text: str, visible_text: str = "", has_password_input: bool = False) -> bool:
    from features.login_diagnostics import is_blocking_captcha_interstitial

    return is_blocking_captcha_interstitial(html_text, visible_text, has_password_input=has_password_input)


def _extract_readable_text(html_text: str, max_chars: int = 4500) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
    return "\n".join(lines)[:max_chars]


def _extract_html_error_banners(html_text: str) -> list[str]:
    soup = BeautifulSoup(html_text or "", "html.parser")
    banners: list[str] = []
    for el in soup.select("[role='alert'], .alert-danger, .error, .error-message, .invalid-feedback, .form-error"):
        txt = " ".join(el.get_text(" ").split()).strip()
        if txt and txt not in banners:
            banners.append(txt[:200])
    return banners[:5]


_COMMON_LOGIN_PATHS = (
    "/login",
    "/signin",
    "/sign-in",
    "/auth",
    "/auth/login",
    "/account",
    "/account/login",
    "/user/login",
    "/users/sign_in",
    "/admin",
    "/admin/login",
    "/dashboard",
)
_LOGIN_LINK_HINTS = ("login", "sign-in", "signin", "auth", "account", "دخول", "تسجيل", "حساب")


def _find_password_form(soup: BeautifulSoup):
    for f in soup.find_all("form"):
        if f.find("input", {"type": "password"}):
            return f
    return None


def _discover_login_page_and_form(sess, start_url: str, r1) -> tuple[object, BeautifulSoup, object | None]:
    """Scan current page, discovered login/account `<a href>` links, and common SPA/auth routes for a password form."""
    soup = BeautifulSoup(r1.text, "html.parser")
    form = _find_password_form(soup)
    if form is not None:
        return r1, soup, form

    parsed = urlparse(r1.url or start_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    origin_host = (parsed.hostname or "").lower()
    seen = {str(r1.url or start_url).rstrip("/").lower()}
    candidates: list[str] = []

    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        label = " ".join(a.get_text(" ").split()).lower()
        cand_url = urljoin(r1.url, href)
        c_parsed = urlparse(cand_url)
        if (c_parsed.hostname or "").lower() != origin_host:
            continue
        if any(h in href.lower() or h in label for h in _LOGIN_LINK_HINTS):
            key = cand_url.rstrip("/").lower()
            if key not in seen:
                seen.add(key)
                candidates.append(cand_url)

    if origin:
        for p in _COMMON_LOGIN_PATHS:
            cand_url = urljoin(origin, p)
            key = cand_url.rstrip("/").lower()
            if key not in seen:
                seen.add(key)
                candidates.append(cand_url)

    for cand_url in candidates[:12]:
        ok_c, _ = _is_safe_public_url(cand_url)
        if not ok_c:
            continue
        try:
            rc = sess.get(cand_url, timeout=8, allow_redirects=True)
            if rc.status_code != 200:
                continue
            sc = BeautifulSoup(rc.text, "html.parser")
            fc = _find_password_form(sc)
            if fc is not None:
                return rc, sc, fc
        except Exception:
            continue

    return r1, soup, None


def _login_and_read_sync(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
) -> str:
    from features.login_diagnostics import diagnose_login_outcome

    ok_u, err_u = _is_safe_public_url(login_url)
    if not ok_u:
        return err_u
    if target_url.strip():
        ok_t, err_t = _is_safe_public_url(target_url)
        if not ok_t:
            return err_t

    try:
        sess = requests.Session()
        sess.headers.update({"User-Agent": _UA})
        r1 = sess.get(login_url.strip(), timeout=18, allow_redirects=True)
        r1, soup, login_form = _discover_login_page_and_form(sess, login_url.strip(), r1)
        has_pwd_1 = login_form is not None or bool(soup.find("input", {"type": "password"}))
        vis1 = _extract_readable_text(r1.text, max_chars=2500)
        if _has_captcha(r1.text, vis1, has_password_input=has_pwd_1):
            return "LOGIN_BLOCKED_CAPTCHA: الموقع عرض صفحة تحقق بشري (CAPTCHA / Cloudflare) قبل تسجيل الدخول."

        if login_form is None:
            return "⚠️ ملقتش نموذج تسجيل دخول (Login Form) مباشر في الصفحة دي (ممكن الموقع بيحتاج متصفح JavaScript كامل)."
        action_attr = login_form.get("action") or ""
        post_url = urljoin(r1.url, action_attr) if action_attr else r1.url
        ok_p, err_p = _is_safe_public_url(post_url)
        if not ok_p:
            return err_p

        form_data: dict[str, str] = {}
        user_filled = False
        pass_filled = False
        for inp in login_form.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            itype = (inp.get("type") or "text").lower()
            val = inp.get("value") or ""
            if itype == "password" and not pass_filled:
                form_data[name] = password
                pass_filled = True
            elif itype in ("text", "email", "tel", "number") and not user_filled:
                form_data[name] = username
                user_filled = True
            elif itype not in ("submit", "button", "image", "reset", "file"):
                form_data[name] = val

        if not pass_filled:
            return "⚠️ الصفحة دي مش ظاهرة فيها خانة باسورد مباشرة (ممكن بتتحمّل بـ JavaScript)."

        method = (login_form.get("method") or "post").lower()
        r2 = (
            sess.post(post_url, data=form_data, timeout=18, allow_redirects=True)
            if method == "post"
            else sess.get(post_url, params=form_data, timeout=18, allow_redirects=True)
        )
        soup2 = BeautifulSoup(r2.text, "html.parser")
        has_pwd_2 = bool(soup2.find("input", {"type": "password"}))
        vis2 = _extract_readable_text(r2.text, max_chars=3000)
        diag = diagnose_login_outcome(
            final_url=r2.url,
            login_url=login_url,
            html_text=r2.text,
            visible_text=vis2,
            error_banners=_extract_html_error_banners(r2.text),
            has_password_input=has_pwd_2,
        )
        if diag["status"] == "wrong_credentials":
            return f"LOGIN_FAILED: {diag['reason']} — الرسالة الظاهرة من الموقع: «{diag['site_message']}»"
        if diag["status"] == "needs_2fa":
            return f"LOGIN_NEEDS_2FA: {diag['reason']} — «{diag['site_message']}»"
        if diag["status"] == "captcha_blocked":
            return f"LOGIN_BLOCKED_CAPTCHA: {diag['reason']} — «{diag['site_message']}»"

        final_resp = r2
        if target_url.strip():
            final_resp = sess.get(target_url.strip(), timeout=18, allow_redirects=True)

        readable = _extract_readable_text(final_resp.text)
        if not readable:
            return "⚠️ تم الاتصال بالموقع لكن الصفحة فاضية أو محتاجة JavaScript."
        return f"URL: {final_resp.url}\n\n{readable}"
    except Exception as exc:
        logging.debug("Web login session failed: %s", exc)
        return "⚠️ تعذر تسجيل الدخول للموقع حالياً (تأكد من الرابط أو إن الموقع متاح)."


async def login_and_read_webpage(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
) -> str:
    """Log into a standard HTML/Moodle/Portal website using session cookies, then read the resulting or target page.
    NEVER stores credentials anywhere. Stops cleanly if CAPTCHA is detected."""
    return await asyncio.to_thread(_login_and_read_sync, login_url, username, password, target_url)


def build_web_session_agent_tools(_mark) -> list:
    async def login_and_browse_website(
        login_url: str,
        username: str,
        password: str,
        target_url: str = "",
    ) -> str:
        """Log into a website (university portal, Moodle, standard web login) using the user's provided
        username/email and password (with session cookies & CSRF tokens), then read the resulting page
        or optional `target_url`. NEVER store or repeat the user's password in your final reply!"""
        _mark("login_and_browse_website")
        return await login_and_read_webpage(login_url, username, password, target_url=target_url)

    return [login_and_browse_website]
