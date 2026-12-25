"""Honest Web Login Error Diagnostics, Real CAPTCHA Detection & RAM-Only Ephemeral Cookie Cache."""
from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlparse

# ONLY true blocking challenge screens — NEVER passive reCAPTCHA/Turnstile script tags on normal login forms!
_HARD_BLOCK_TEXT_HINTS = (
    "just a moment...",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "verify you are human",
    "press & hold",
    "press and hold",
    "human touch",
    "confirm you are human",
    "please verify you are a human",
    "access to this page has been denied",
    "px-captcha",
    "perimeterx",
    "sorry, you have been blocked",
    "enable javascript and cookies to continue",
)

_WRONG_CRED_HINTS = (
    "wrong email",
    "wrong password",
    "wrong username",
    "incorrect password",
    "incorrect email",
    "incorrect username",
    "invalid password",
    "invalid email",
    "invalid credentials",
    "invalid username",
    "invalid login",
    "email or password is incorrect",
    "username or password is incorrect",
    "password you entered is incorrect",
    "doesn't match",
    "do not match",
    "couldn't find your account",
    "account not found",
    "authentication failed",
    "login failed",
    "sign in failed",
    "كلمة المرور غير صحيحة",
    "كلمة السر غير صحيحة",
    "كلمة المرور خاطئة",
    "البريد الإلكتروني أو كلمة المرور",
    "البريد الالكتروني او كلمة المرور",
    "بيانات الدخول غير صحيحة",
    "بيانات تسجيل الدخول غير صحيحة",
    "خطأ في اسم المستخدم",
    "خطأ في كلمة المرور",
    "الحساب غير موجود",
    "تأكد من البريد",
)

_TWO_FA_HINTS = (
    "verification code",
    "enter the code",
    "two-factor",
    "2fa",
    "one-time code",
    "otp",
    "authenticator app",
    "sent a code",
    "check your email for a code",
    "رمز التحقق",
    "كود التحقق",
    "التحقق بخطوتين",
    "أدخل الرمز",
)

# RAM cache + Encrypted SQLite persistence for Playwright storage_state cookies per (user_id, root_host) — ZERO passwords stored!
_COOKIE_SESSIONS: dict[tuple[int, str], dict[str, Any]] = {}
_COOKIE_TTL_SEC = 7 * 24 * 3600


_MULTI_TENANT_SUFFIXES = (
    "vercel.app",
    "netlify.app",
    "hf.space",
    "github.io",
    "pages.dev",
    "onrender.com",
    "railway.app",
    "web.app",
    "firebaseapp.com",
    "herokuapp.com",
    "appspot.com",
    "azurewebsites.net",
    "workers.dev",
    "fly.dev",
    "ngrok-free.app",
    "trycloudflare.com",
)
_SECOND_LEVEL_CC_TLDS = (
    "com.eg", "edu.eg", "gov.eg", "org.eg", "net.eg", "sci.eg",
    "co.uk", "ac.uk", "org.uk", "gov.uk",
    "com.sa", "edu.sa", "gov.sa", "net.sa",
    "com.au", "edu.au", "co.in", "com.tr", "com.br", "co.jp",
)


def _root_host(url: str) -> str:
    """Return a stable, distinct site key without collapsing distinct sites on shared hosts/ccTLDs."""
    raw = (url or "").strip()
    if raw and "://" not in raw:
        raw = "https://" + raw
    host = (urlparse(raw).hostname or "").lower().strip().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    tail2 = ".".join(parts[-2:])
    if tail2 in _MULTI_TENANT_SUFFIXES or tail2 in _SECOND_LEVEL_CC_TLDS:
        return host
    return tail2


def save_web_session_cookies(user_id: int, url: str, storage_state: dict[str, Any]) -> None:
    rh = _root_host(url)
    if not rh or not isinstance(storage_state, dict):
        return
    expires = time.time() + _COOKIE_TTL_SEC
    _COOKIE_SESSIONS[(int(user_id), rh)] = {
        "state": storage_state,
        "expires": expires,
    }
    if len(_COOKIE_SESSIONS) > 100:
        oldest = min(_COOKIE_SESSIONS, key=lambda k: _COOKIE_SESSIONS[k]["expires"])
        _COOKIE_SESSIONS.pop(oldest, None)
    try:
        from features.web_cookie_store import save_encrypted_cookie_state

        save_encrypted_cookie_state(int(user_id), rh, storage_state, expires)
    except Exception:
        pass


def get_web_session_cookies(user_id: int, url: str) -> dict[str, Any] | None:
    rh = _root_host(url)
    key = (int(user_id), rh)
    rec = _COOKIE_SESSIONS.get(key)
    if rec:
        if time.time() <= float(rec.get("expires") or 0):
            return rec.get("state")
        _COOKIE_SESSIONS.pop(key, None)
    try:
        from features.web_cookie_store import load_encrypted_cookie_state

        loaded = load_encrypted_cookie_state(int(user_id), rh)
        if loaded:
            state, expires = loaded
            _COOKIE_SESSIONS[key] = {"state": state, "expires": expires}
            return state
    except Exception:
        pass
    return None


def clear_web_session_cookies(user_id: int, url: str = "") -> None:
    uid = int(user_id)
    rh = _root_host(url) if url else ""
    if rh:
        _COOKIE_SESSIONS.pop((uid, rh), None)
    else:
        for key in [k for k in _COOKIE_SESSIONS if k[0] == uid]:
            _COOKIE_SESSIONS.pop(key, None)
    try:
        from features.web_cookie_store import delete_encrypted_cookie_state

        delete_encrypted_cookie_state(uid, rh)
    except Exception:
        pass


def is_blocking_captcha_interstitial(
    html_text: str,
    visible_text: str = "",
    *,
    has_password_input: bool = False,
) -> bool:
    """Return True ONLY when a genuine CAPTCHA/Cloudflare wall blocks access (NEVER on passive recaptcha scripts)."""
    if has_password_input:
        # If the real login form is visible, passive recaptcha/turnstile scripts in HTML are NOT a block!
        low_vis = (visible_text or "").lower()
        return any(
            phrase in low_vis
            for phrase in ("press & hold", "press and hold", "verify you are human", "complete the captcha", "أثبت أنك إنسان")
        )

    low_html = (html_text or "").lower()
    low_vis = (visible_text or "").lower()
    combined = low_vis if low_vis else low_html
    if any(h in combined for h in _HARD_BLOCK_TEXT_HINTS):
        return True
    if "challenges.cloudflare.com" in low_html and ("cf-challenge" in low_html or "just a moment" in low_html):
        return True
    return False


def _clean_snippet(text: str, limit: int = 240) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()[:limit]


def diagnose_login_outcome(
    *,
    final_url: str,
    login_url: str,
    html_text: str,
    visible_text: str,
    error_banners: list[str] | None = None,
    has_password_input: bool = False,
) -> dict[str, str]:
    """Classify the exact real post-submit login state without hallucinating Cloudflare/CAPTCHA excuses."""
    banners = [_clean_snippet(b, 200) for b in (error_banners or []) if _clean_snippet(b, 200)]
    banner_blob = " | ".join(banners)
    low_banners = banner_blob.lower()
    low_vis = (visible_text or "").lower()
    check_text = f"{low_banners}\n{low_vis}"

    # 1. Explicit wrong password / invalid credentials error from the site ALWAYS takes top priority!
    for hint in _WRONG_CRED_HINTS:
        if hint in check_text:
            site_msg = banner_blob or _extract_matching_line(visible_text, hint)
            return {
                "status": "wrong_credentials",
                "site_message": site_msg,
                "reason": "البريد الإلكتروني أو كلمة المرور غير صحيحة",
            }

    # 2. Site asked for 2FA / OTP / Email verification code
    if any(h in check_text for h in _TWO_FA_HINTS) and not has_password_input:
        site_msg = banner_blob or _extract_matching_line(visible_text, "code") or _extract_matching_line(visible_text, "التحقق")
        return {
            "status": "needs_2fa",
            "site_message": site_msg,
            "reason": "الموقع طلب كود تحقق (2FA / إيميل)",
        }

    # 3. Still on login page with password box still visible -> login did NOT succeed!
    final_low = (final_url or "").lower()
    login_path = (urlparse(login_url).path or "").lower().rstrip("/")
    on_login_page = has_password_input and (
        any(tok in final_low for tok in ("/login", "/signin", "/sign-in", "/auth", "/session"))
        or (login_path and login_path in final_low)
    )
    if on_login_page:
        if is_blocking_captcha_interstitial(html_text, visible_text, has_password_input=True):
            return {
                "status": "captcha_blocked",
                "site_message": banner_blob or "الموقع طلب تأكيد بشري (CAPTCHA) على صفحة الدخول.",
                "reason": "الموقع طلب تحقق بشري (CAPTCHA)",
            }
        site_msg = banner_blob or "صفحة تسجيل الدخول لم تقبل البيانات — تأكد من البريد الإلكتروني وكلمة المرور."
        return {
            "status": "wrong_credentials",
            "site_message": site_msg,
            "reason": "لم يتم قبول بيانات الدخول — تأكد من البريد الإلكتروني وكلمة المرور",
        }

    # 4. Genuine blocking Cloudflare / PerimeterX / CAPTCHA wall (no login form, blocked screen)
    if is_blocking_captcha_interstitial(html_text, visible_text, has_password_input=False):
        return {
            "status": "captcha_blocked",
            "site_message": banner_blob or _clean_snippet(visible_text, 180) or "حماية تحقق بشري من الموقع.",
            "reason": "الموقع عرض صفحة تحقق بشري (CAPTCHA / Cloudflare)",
        }

    return {"status": "ok", "site_message": "", "reason": ""}


def _extract_matching_line(visible_text: str, needle: str) -> str:
    n_low = needle.lower()
    for line in (visible_text or "").splitlines():
        clean = _clean_snippet(line, 200)
        if clean and n_low in clean.lower():
            return clean
    return ""


def is_login_redirect_or_auth_wall(requested_url: str, returned_content: str) -> bool:
    """Detect when a cookie-less page fetch got redirected to login or blocked by a real auth wall
    (NOT merely a public storefront/page that has a 'تسجيل الدخول' / 'Sign in' button in its header!)."""
    low = (returned_content or "").lower()
    if not low.strip():
        return True
    req_low = (requested_url or "").lower()
    first_lines = low.splitlines()[:8]
    url_line = next((ln for ln in first_lines if ln.startswith("url:")), "")
    if any(tok in url_line for tok in ("/login", "/signin", "/sign-in", "/join", "/auth")) and "/login" not in req_low:
        return True
    if any(h in low for h in ("just a moment...", "verify you are human", "press & hold", "access to this page has been denied", "px-captcha")):
        return True

    # Inspect actual body TEXT (excluding BUTTONS:/LINKS: nav menus!) for a genuine login wall
    body_match = re.search(r"(?:^|\n)text:\s*(.*?)(?:\n(?:form_fields|buttons|links):|\Z)", low, re.S)
    body_only = (body_match.group(1) if body_match else low).strip()
    has_pwd_field = "(password)" in low or 'type="password"' in low or "type='password'" in low
    explicit_wall_phrases = (
        "sign in to your account",
        "log in to your account",
        "sign in to continue",
        "log in to continue",
        "please sign in",
        "please log in",
        "أدخل كلمة المرور",
        "يرجى تسجيل الدخول",
        "يجب تسجيل الدخول",
        "سجل الدخول للمتابعة",
        "تسجيل الدخول إلى حسابك",
    )
    if len(body_only) < 900 and any(tok in body_only for tok in explicit_wall_phrases):
        return True
    if has_pwd_field and len(body_only) < 1200:
        return True
    return False
