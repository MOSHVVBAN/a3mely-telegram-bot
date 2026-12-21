"""RAM-safe Playwright Chromium Browser Agent with SSRF guard, CAPTCHA detection, and Zero-Knowledge Login."""
import time
import asyncio
import logging
from urllib.parse import urlparse

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from features.secure_login_vault import create_secure_login_session, wait_and_consume_credentials
from features.web_session_agent import _has_captcha, _is_safe_public_url, login_and_read_webpage

# Strict concurrency cap: max 2 Chromium instances at once so RAM stays safe on HF Space
_BROWSER_SEM = asyncio.Semaphore(2)
_CHROMIUM_READY = False


async def _ensure_chromium_installed() -> bool:
    global _CHROMIUM_READY
    if _CHROMIUM_READY:
        return True
    try:
        proc = await asyncio.create_subprocess_exec(
            "playwright", "install", "chromium",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=120)
        _CHROMIUM_READY = (proc.returncode == 0)
        return _CHROMIUM_READY
    except Exception:
        return False


async def _collect_page_error_banners(page) -> list[str]:
    selectors = (
        "[role='alert']",
        "[aria-live='assertive']",
        "[aria-live='polite']",
        ".error",
        ".error-message",
        ".alert-danger",
        ".invalid-feedback",
        ".form-error",
        "[data-testid*='error' i]",
        "[class*='error' i]",
    )
    found: list[str] = []
    for sel in selectors:
        try:
            locs = page.locator(sel)
            cnt = min(await locs.count(), 4)
            for idx in range(cnt):
                if await locs.nth(idx).is_visible():
                    txt = " ".join((await locs.nth(idx).inner_text()).split()).strip()
                    if 2 <= len(txt) <= 220 and txt not in found:
                        found.append(txt)
        except Exception:
            continue
        if len(found) >= 5:
            break
    return found


_PLAYWRIGHT_BROKEN = False


async def _fallback_login_without_playwright(
    login_url: str, username: str, password: str, target_url: str = "", *, user_id: int = 0
) -> str:
    """Try Lexmount Cloud Browser first; only fall back to static HTTP requests if unavailable."""
    try:
        from features.lexmount_client import is_lexmount_available, lexmount_login_and_read

        if is_lexmount_available():
            lm_res = await lexmount_login_and_read(
                login_url, username, password, target_url=target_url, user_id=user_id
            )
            if lm_res:
                return lm_res
    except Exception as exc:
        logging.warning("Lexmount login fallback failed: %s", exc)
    return await login_and_read_webpage(login_url, username, password, target_url=target_url)


async def _run_playwright_login(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
    *,
    user_id: int = 0,
) -> str:
    from features.login_diagnostics import diagnose_login_outcome, save_web_session_cookies

    global _PLAYWRIGHT_BROKEN
    if _PLAYWRIGHT_BROKEN:
        return await _fallback_login_without_playwright(
            login_url, username, password, target_url=target_url, user_id=user_id
        )

    try:
        from playwright.async_api import async_playwright
    except Exception:
        return await _fallback_login_without_playwright(
            login_url, username, password, target_url=target_url, user_id=user_id
        )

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
                        return await _fallback_login_without_playwright(
                            login_url, username, password, target_url=target_url, user_id=user_id
                        )
                    browser = await pw.chromium.launch(
                        headless=True,
                        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                    )
                try:
                    ctx = await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        locale="ar-EG",
                    )
                    page = await ctx.new_page()
                    page.set_default_timeout(15000)

                    await page.goto(login_url, wait_until="domcontentloaded")
                    await page.wait_for_timeout(1800)

                    pass_loc = page.locator("input[type='password']").first
                    has_pwd_1 = await pass_loc.count() > 0
                    html1 = await page.content()
                    vis1 = await page.inner_text("body")
                    if _has_captcha(html1, vis1, has_password_input=has_pwd_1):
                        return "LOGIN_BLOCKED_CAPTCHA: الموقع عرض صفحة تحقق بشري (CAPTCHA / Cloudflare) قبل ظهور خانة الدخول."

                    from features.playwright_navigator import (
                        discover_and_open_login_form,
                        extract_structured_page_from_playwright,
                    )

                    if not has_pwd_1:
                        disc = await discover_and_open_login_form(page, login_url)
                        has_pwd_1 = bool(disc.get("found"))
                        if not has_pwd_1 and disc.get("oauth_only"):
                            return (
                                "LOGIN_OAUTH_ONLY: الموقع يعتمد على تسجيل الدخول بحساب Google أو مزود خارجي "
                                "(بدون خانة كلمة سر تقليدية)."
                            )
                    if not has_pwd_1:
                        return "⚠️ ملقتش خانة كلمة السر في الصفحة دي حتى بعد فحص أزرار وصفحات الدخول."

                    user_loc = page.locator(
                        "input[type='email'], input[name*='email' i], input[name*='user' i], "
                        "input[name*='login' i], input[name*='phone' i], input[type='tel'], input[type='text']"
                    ).first
                    if await user_loc.count() > 0:
                        await user_loc.fill(username)
                    await pass_loc.fill(password)

                    submit_loc = page.locator("button[type='submit'], input[type='submit']").first
                    if await submit_loc.count() > 0:
                        await submit_loc.click()
                    else:
                        await pass_loc.press("Enter")

                    await page.wait_for_timeout(3800)
                    html2 = await page.content()
                    vis2 = await page.inner_text("body")
                    has_pwd_2 = await page.locator("input[type='password']").count() > 0
                    banners = await _collect_page_error_banners(page)
                    diag = diagnose_login_outcome(
                        final_url=page.url,
                        login_url=login_url,
                        html_text=html2,
                        visible_text=vis2,
                        error_banners=banners,
                        has_password_input=has_pwd_2,
                    )
                    if diag["status"] == "wrong_credentials":
                        return f"LOGIN_FAILED: {diag['reason']} — الرسالة الظاهرة من الموقع: «{diag['site_message']}»"
                    if diag["status"] == "needs_2fa":
                        return f"LOGIN_NEEDS_2FA: {diag['reason']} — «{diag['site_message']}»"
                    if diag["status"] == "captcha_blocked":
                        return f"LOGIN_BLOCKED_CAPTCHA: {diag['reason']} — «{diag['site_message']}»"

                    if user_id:
                        try:
                            state = await ctx.storage_state()
                            save_web_session_cookies(user_id, page.url or login_url, state)
                        except Exception:
                            pass

                    if target_url.strip():
                        ok_t, err_t = _is_safe_public_url(target_url)
                        if not ok_t:
                            return err_t
                        await page.goto(target_url.strip(), wait_until="domcontentloaded")
                        await page.wait_for_timeout(2000)

                    snap = await extract_structured_page_from_playwright(page)
                    return str(snap.get("formatted") or f"URL: {page.url}")[:5500]
                finally:
                    await browser.close()
        except Exception as exc:
            if "libnspr4" in str(exc) or "shared libraries" in str(exc):
                _PLAYWRIGHT_BROKEN = True
            logging.warning("Playwright login failed, falling back to Lexmount/HTTP session: %s", exc)
            return await _fallback_login_without_playwright(
                login_url, username, password, target_url=target_url, user_id=user_id
            )


async def read_with_saved_web_session(user_id: int, target_url: str) -> str | None:
    """Read `target_url` using RAM-only ephemeral session cookies from a recent Secure Login (if available)."""
    from features.login_diagnostics import get_web_session_cookies, is_login_redirect_or_auth_wall

    state = get_web_session_cookies(user_id, target_url)
    if not state:
        return None
    ok_t, _ = _is_safe_public_url(target_url)
    if not ok_t:
        return None
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return None

    async with _BROWSER_SEM:
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                )
                try:
                    ctx = await browser.new_context(
                        storage_state=state,
                        viewport={"width": 1280, "height": 800},
                        locale="ar-EG",
                    )
                    page = await ctx.new_page()
                    page.set_default_timeout(15000)
                    from features.playwright_navigator import extract_structured_page_from_playwright

                    await page.goto(target_url, wait_until="domcontentloaded")
                    await page.wait_for_timeout(2200)
                    snap = await extract_structured_page_from_playwright(page)
                    out = str(snap.get("formatted") or "")[:5500]
                    if is_login_redirect_or_auth_wall(target_url, out):
                        return None
                    return out
                finally:
                    await browser.close()
        except Exception:
            return None


def resolve_login_target(site_or_url: str) -> tuple[str, str]:
    """Resolve an Arabic/English site name or raw URL to `(site_label, full_login_url)`."""
    raw = (site_or_url or "").strip()
    if not raw:
        return "", ""
    try:
        from phone.tools.apps_and_sites import resolve_website_login_url

        resolved = resolve_website_login_url(raw)
        if resolved:
            return resolved
    except Exception:
        pass
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    host = urlparse(raw).hostname or raw[:40]
    return host, raw


def build_secure_login_portal_message(
    user_id: int,
    site_label: str,
    ttl_sec: int = 180,
    *,
    is_retry: bool = False,
    error_detail: str = "",
) -> tuple[str, str, str, InlineKeyboardMarkup]:
    """Generate a 1-time AES-256-GCM Secure Login Portal link (`a3mely-telegram-bot-web-secure-logi.vercel.app`) + Telegram button."""
    clean_label = (site_label or "الموقع").strip()[:60]
    sid, secure_url = create_secure_login_session(user_id, clean_label, ttl_sec=ttl_sec)
    btn_label = "🔄 إعادة المحاولة — افتح صفحة الدخول الآمن" if is_retry else "🔐 افتح صفحة الدخول الآمن"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=btn_label, url=secure_url)]])
    if is_retry and error_detail:
        text = (
            f"❌ فشل تسجيل الدخول إلى {clean_label}\n"
            f"📌 {error_detail}\n\n"
            "جهزتلك رابط جديد مشفّر لمرة واحدة عشان تجرّب تاني بأمان (صالح 3 دقائق):"
        )
    else:
        text = (
            "🔐 بوابة الدخول الآمن\n\n"
            f"• الموقع: {clean_label}\n"
            "• صلاحية الرابط: 3 دقائق ولمرة واحدة فقط\n\n"
            "اكتب الإيميل والباسورد هنا مرة واحدة بأمان (بياناتك مشفّرة بالكامل ولا تُحفظ أبداً)، "
            "وأنا هدخل بنفسي على الموقع وأسجّل دخول وأنفّذ طلبك تلقائياً:"
        )
    return sid, secure_url, text, kb


def _record_logged_in_page(user_id: int, login_url: str, result_text: str) -> None:
    try:
        from core.web_session_memory import record_browsed_output

        if result_text and not result_text.startswith(("⚠️", "LOGIN_FAILED:", "LOGIN_NEEDS_2FA:", "LOGIN_BLOCKED_CAPTCHA:")):
            record_browsed_output(user_id, login_url, result_text)
    except Exception:
        pass


def start_background_secure_login_consumer(
    bot: Bot,
    user_id: int,
    chat_id: int,
    sid: str,
    site_label: str,
    login_url: str,
    target_url: str = "",
    *,
    retry_depth: int = 0,
) -> asyncio.Task:
    """Await user credentials from the Vercel Secure Login Portal in background, wipe immediately, and log in."""

    async def _worker() -> None:
        from features.pending_login_store import delete_pending_secure_login, save_pending_secure_login
        from features.secure_login_vault import _PENDING_SESSIONS, _b64u_encode

        meta = _PENDING_SESSIONS.get(sid)
        if meta and isinstance(meta.get("key"), (bytes, bytearray)):
            await save_pending_secure_login(
                sid=sid,
                user_id=user_id,
                chat_id=chat_id,
                site_label=site_label,
                login_url=login_url,
                target_url=target_url,
                key_b64=_b64u_encode(bytes(meta["key"])),
                expires_at=float(meta.get("expires") or (time.time() + 180)),
                retry_depth=retry_depth,
            )
        try:
            creds = await wait_and_consume_credentials(sid, timeout_sec=175.0)
        finally:
            await delete_pending_secure_login(sid)
        if not creds:
            return
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=f"⚙️ استلمت بياناتك بأمان — جاري تسجيل الدخول إلى {site_label}...",
            )
        except Exception:
            pass
        username, password = creds
        result = await _run_playwright_login(
            login_url.strip(), username, password, target_url=target_url, user_id=user_id
        )
        _record_logged_in_page(user_id, target_url or login_url, result)
        try:
            from features.login_diagnostics import _root_host
            from features.web_cookie_store import delete_encrypted_credentials, save_encrypted_credentials

            cred_host = _root_host(target_url or login_url)
            if result.startswith("LOGIN_FAILED:"):
                delete_encrypted_credentials(user_id, cred_host)
            elif not result.startswith(("LOGIN_BLOCKED_CAPTCHA:", "LOGIN_OAUTH_ONLY:", "LOGIN_NEEDS_2FA:", "⚠️")):
                save_encrypted_credentials(user_id, cred_host, username, password)
        except Exception:
            pass
        try:
            if result.startswith("LOGIN_FAILED:"):
                detail = result.split(":", 1)[1].strip()
                if retry_depth < 3:
                    next_sid, _, retry_txt, retry_kb = build_secure_login_portal_message(
                        user_id, site_label, ttl_sec=180, is_retry=True, error_detail=detail
                    )
                    await bot.send_message(chat_id=chat_id, text=retry_txt, reply_markup=retry_kb)
                    start_background_secure_login_consumer(
                        bot, user_id, chat_id, next_sid, site_label, login_url, target_url=target_url, retry_depth=retry_depth + 1
                    )
                else:
                    await bot.send_message(chat_id=chat_id, text=f"❌ فشل تسجيل الدخول إلى {site_label}:\n{detail}"[:3800])
                return
            if result.startswith(("LOGIN_BLOCKED_CAPTCHA:", "LOGIN_OAUTH_ONLY:")):
                from features.web_hitl_handoff import trigger_human_handoff

                handoff_res = await trigger_human_handoff(
                    bot, user_id, chat_id, target_url or login_url, action_kind="read"
                )
                if not handoff_res.startswith("HITL_HANDOFF_OPENED"):
                    clean_err = result.split(":", 1)[1].strip()
                    await bot.send_message(chat_id=chat_id, text=f"⚠️ {clean_err}"[:3800])
                return
            if result.startswith(("LOGIN_NEEDS_2FA:", "⚠️")):
                clean_err = result.split(":", 1)[1].strip() if ":" in result and result.startswith("LOGIN_") else result.lstrip("⚠️ ").strip()
                await bot.send_message(chat_id=chat_id, text=f"⚠️ {clean_err}"[:3800])
                return
            preview = result[:1400]
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"✅ تم تسجيل الدخول إلى {site_label} بنجاح!\n"
                    f"قولي دلوقتي عايزني أعمل إيه على {site_label}.\n\n{preview}"
                )[:3900],
            )
        except Exception as exc:
            logging.error("Secure login worker failed for %s: %s", site_label, exc, exc_info=True)
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"⚠️ حصل خطأ مؤقت أثناء تسجيل الدخول إلى {site_label}. جرب تبعت الرابط تاني.",
                )
            except Exception:
                pass

    return asyncio.create_task(_worker())


def build_browser_agent_tools(bot: Bot, user_id: int, chat_id: int, _mark) -> list:
    async def secure_website_login_and_read(
        login_url: str,
        task_description: str = "",
        target_url: str = "",
    ) -> str:
        """Securely log into ANY website (Mostaql, Khamsat, Fiverr, Upwork, Wuzzuf, LinkedIn, GitHub, e-commerce/admin panels, or ANY domain/name)
        by sending a 1-time encrypted Telegram Secure Login button so the user enters credentials safely and A3MELY logs in autonomously!
        NEVER paste or fabricate any login URL in your text reply — ALWAYS call this tool so the real tokenized Telegram button is sent!"""
        _mark("secure_website_login_and_read", login_url=login_url[:80])
        site_label, resolved_url = resolve_login_target(login_url)
        ok_u, err_u = _is_safe_public_url(resolved_url)
        if not ok_u:
            return err_u
        if target_url.strip():
            ok_t, err_t = _is_safe_public_url(target_url)
            if not ok_t:
                return err_t

        # If we already have a valid active saved session for this site, read directly without asking for credentials again!
        dest_url = target_url.strip() or resolved_url
        existing_out = await read_with_saved_web_session(user_id, dest_url)
        if existing_out:
            _record_logged_in_page(user_id, dest_url, existing_out)
            return f"[أنت مسجّل دخول بالفعل في {site_label} — تمت القراءة مباشرة 🔐]\n\n{existing_out}"

        # If cookies expired/missing but encrypted credentials are already saved for this site, log in directly!
        try:
            from features.login_diagnostics import _root_host
            from features.web_cookie_store import delete_encrypted_credentials, load_encrypted_credentials

            cred_host = _root_host(dest_url)
            saved_creds = load_encrypted_credentials(user_id, cred_host)
            if saved_creds:
                saved_u, saved_p = saved_creds
                auto_res = await asyncio.wait_for(
                    _run_playwright_login(
                        resolved_url, saved_u, saved_p, target_url=target_url.strip(), user_id=user_id
                    ),
                    timeout=25.0,
                )
                if auto_res.startswith("LOGIN_FAILED:"):
                    delete_encrypted_credentials(user_id, cred_host)
                elif not auto_res.startswith(("LOGIN_BLOCKED_CAPTCHA:", "LOGIN_OAUTH_ONLY:", "LOGIN_NEEDS_2FA:", "⚠️")):
                    _record_logged_in_page(user_id, dest_url, auto_res)
                    return f"[تم تسجيل الدخول تلقائياً ببياناتك المحفوظة في {site_label} 🔐]\n\n{auto_res}"
        except asyncio.TimeoutError:
            logging.warning("Auto-login timed out for %s", site_label)
        except Exception:
            pass

        site_host = site_label or urlparse(resolved_url).hostname or resolved_url[:40]
        sid, _, portal_text, kb = build_secure_login_portal_message(user_id, site_host, ttl_sec=300)
        await bot.send_message(chat_id=chat_id, text=portal_text, reply_markup=kb)
        start_background_secure_login_consumer(
            bot, user_id, chat_id, sid, site_host, resolved_url, target_url=target_url.strip()
        )
        return (
            f"PORTAL_BUTTON_ALREADY_SENT: تم إرسال زر بوابة الدخول الآمن المشفّر لـ {site_host} للمستخدم في الشات الآن. "
            "رد بجملة واحدة قصيرة فقط بلّغه يكتب الإيميل والباسورد في الزر اللي فوق وأنت هتدخل بنفسك وتكمل تلقائياً. "
            "ممنوع تماماً تكتب أي رابط URL أو Markdown link في ردك وممنوع تسأله تحب أفتحلك المتصفح!"
        )

    return [secure_website_login_and_read]


async def resume_pending_secure_logins(bot: Bot) -> int:
    """Restore any unexpired Secure Login Portal sessions after a server restart."""
    from features.pending_login_store import load_active_pending_secure_logins
    from features.secure_login_vault import _PENDING_SESSIONS, _b64u_decode

    rows = await load_active_pending_secure_logins()
    resumed = 0
    for r in rows:
        try:
            sid = str(r["sid"])
            _PENDING_SESSIONS[sid] = {
                "key": _b64u_decode(str(r["key_b64"])),
                "expires": float(r["expires_at"]),
                "user_id": int(r["user_id"]),
            }
            start_background_secure_login_consumer(
                bot,
                int(r["user_id"]),
                int(r["chat_id"]),
                sid,
                str(r["site_label"]),
                str(r["login_url"]),
                target_url=str(r.get("target_url") or ""),
                retry_depth=int(r.get("retry_depth") or 0),
            )
            resumed += 1
        except Exception:
            logging.debug("Failed resuming pending secure login %s", r.get("sid"), exc_info=True)
    if resumed:
        logging.info("Resumed %d pending secure login session(s) after restart.", resumed)
    return resumed
