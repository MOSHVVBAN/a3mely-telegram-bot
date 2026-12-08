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


def _has_captcha(html_text: str) -> bool:
    low = (html_text or "").lower()
    return any(h in low for h in _CAPTCHA_HINTS)


def _extract_readable_text(html_text: str, max_chars: int = 4500) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
    return "\n".join(lines)[:max_chars]


def _login_and_read_sync(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
) -> str:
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
        if _has_captcha(r1.text):
            return "⚠️ الموقع ده عليه تحقق بشري (CAPTCHA / Cloudflare) ومينفعش البوت يتخطاه."

        soup = BeautifulSoup(r1.text, "html.parser")
        forms = soup.find_all("form")
        if not forms:
            return "⚠️ ملقتش نموذج تسجيل دخول (Login Form) مباشر في الصفحة دي (ممكن الموقع بيحتاج متصفح JavaScript كامل)."

        login_form = next((f for f in forms if f.find("input", {"type": "password"})), forms[0])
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
        if _has_captcha(r2.text):
            return "⚠️ الموقع طلب تحقق بشري (CAPTCHA) بعد تسجيل الدخول."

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
