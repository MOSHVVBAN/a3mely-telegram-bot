"""RAM-safe Playwright Chromium Browser Agent with SSRF guard, CAPTCHA detection, and Zero-Knowledge Login."""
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


async def _run_playwright_login(
    login_url: str,
    username: str,
    password: str,
    target_url: str = "",
    *,
    user_id: int = 0,
) -> str:
    from features.login_diagnostics import diagnose_login_outcome, save_web_session_cookies

    try:
        from playwright.async_api import async_playwright
    except Exception:
        return await login_and_read_webpage(login_url, username, password, target_url=target_url)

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
                        return await login_and_read_webpage(login_url, username, password, target_url=target_url)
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

                    if not has_pwd_1:
                        # Some sites (e.g., Fiverr/Upwork) have a button "Continue with email/username" first
                        email_btn = page.locator(
                            "button:has-text('email'), button:has-text('Email'), button:has-text('البريد')"
                        ).first
                        if await email_btn.count() > 0:
                            try:
                                await email_btn.click()
                                await page.wait_for_timeout(1200)
                                has_pwd_1 = await pass_loc.count() > 0
                            except Exception:
                                pass
                    if not has_pwd_1:
                        return "⚠️ ملقتش خانة كلمة السر في الصفحة دي."

                    user_loc = page.locator(
                        "input[type='email'], input[name*='email' i], input[name*='user' i], "
                        "input[name*='login' i], input[type='text']"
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

                    text = await page.inner_text("body")
                    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
                    return f"URL: {page.url}\n\n" + "\n".join(lines)[:4500]
                finally:
                    await browser.close()
        except Exception as exc:
            logging.debug("Playwright login failed, falling back to HTTP session: %s", exc)
            return await login_and_read_webpage(login_url, username, password, target_url=target_url)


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
                    await page.goto(target_url, wait_until="domcontentloaded")
                    await page.wait_for_timeout(2200)
                    text = await page.inner_text("body")
                    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
                    out = f"URL: {page.url}\n\n" + "\n".join(lines)[:5500]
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
            "اطمئن تماماً، بياناتك محمية ومشفّرة بالكامل ولا يتم حفظها أبداً.\n"
            "اضغط الزر بالأسفل لإدخال بياناتك بأمان:"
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
        creds = await wait_and_consume_credentials(sid, timeout_sec=175.0)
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
            if result.startswith("LOGIN_BLOCKED_CAPTCHA:"):
                from features.web_hitl_handoff import trigger_human_handoff

                handoff_res = await trigger_human_handoff(
                    bot, user_id, chat_id, target_url or login_url, action_kind="read"
                )
                if not handoff_res.startswith("HITL_HANDOFF_OPENED"):
                    clean_err = result.split(":", 1)[1].strip()
                    await bot.send_message(chat_id=chat_id, text=f"⚠️ {clean_err}"[:3800])
                return
            if result.startswith(("LOGIN_NEEDS_2FA:", "⚠️")):
                clean_err = result.split(":", 1)[1].strip() if ":" in result and result.startswith("LOGIN_") else result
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
        except Exception:
            pass

    return asyncio.create_task(_worker())


def build_browser_agent_tools(bot: Bot, user_id: int, chat_id: int, _mark) -> list:
    async def secure_website_login_and_read(
        login_url: str,
        task_description: str = "",
        target_url: str = "",
    ) -> str:
        """Securely log into ANY website (Mostaql, Khamsat, Fiverr, Upwork, Wuzzuf, LinkedIn, GitHub, university portals, or ANY domain/name)
        via the dedicated A3MELY Secure Login Portal (`https://a3mely-telegram-bot-web-secure-logi.vercel.app/`).
        NEVER send a raw website login link directly to the user — ALWAYS call this tool so the user gets a 1-time encrypted login button!"""
        _mark("secure_website_login_and_read", login_url=login_url[:80])
        site_label, resolved_url = resolve_login_target(login_url)
        ok_u, err_u = _is_safe_public_url(resolved_url)
        if not ok_u:
            return err_u
        if target_url.strip():
            ok_t, err_t = _is_safe_public_url(target_url)
            if not ok_t:
                return err_t

        site_host = site_label or urlparse(resolved_url).hostname or resolved_url[:40]
        sid, _, portal_text, kb = build_secure_login_portal_message(user_id, site_host, ttl_sec=180)
        prompt_msg = await bot.send_message(chat_id=chat_id, text=portal_text, reply_markup=kb)

        creds = await wait_and_consume_credentials(sid, timeout_sec=175.0)
        if not creds:
            try:
                await prompt_msg.edit_text("⏱️ انتهت صلاحية رابط الدخول الآمن وتم مسح الجلسة.")
            except Exception:
                pass
            return "انتهت مهلة رابط الدخول الآمن ولم يتم إدخال البيانات."

        try:
            await prompt_msg.edit_text(f"⚙️ جاري تسجيل الدخول إلى {site_host} وتنفيذ طلبك...")
        except Exception:
            pass

        username, password = creds
        result = await _run_playwright_login(
            resolved_url.strip(), username, password, target_url=target_url, user_id=user_id
        )
        _record_logged_in_page(user_id, target_url or resolved_url, result)
        try:
            await prompt_msg.delete()
        except Exception:
            pass

        if result.startswith("LOGIN_FAILED:"):
            detail = result.split(":", 1)[1].strip()
            next_sid, _, retry_txt, retry_kb = build_secure_login_portal_message(
                user_id, site_host, ttl_sec=180, is_retry=True, error_detail=detail
            )
            await bot.send_message(chat_id=chat_id, text=retry_txt, reply_markup=retry_kb)
            start_background_secure_login_consumer(
                bot, user_id, chat_id, next_sid, site_host, resolved_url, target_url=target_url, retry_depth=1
            )
            return (
                f"LOGIN_FAILED (REAL SITE ERROR — DO NOT CLAIM CAPTCHA/CLOUDFLARE): {detail}. "
                f"A fresh 1-time retry Secure Login Portal button was already sent to the user in chat."
            )
        if result.startswith("LOGIN_BLOCKED_CAPTCHA:"):
            from features.web_hitl_handoff import trigger_human_handoff

            return await trigger_human_handoff(
                bot, user_id, chat_id, target_url or resolved_url, action_kind="read"
            )
        return result

    return [secure_website_login_and_read]
