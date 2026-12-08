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


async def _run_playwright_login(login_url: str, username: str, password: str, target_url: str = "") -> str:
    try:
        from playwright.async_api import async_playwright
    except Exception:
        # Graceful fallback to lightweight HTTP cookie session if Playwright is unavailable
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
                    await page.wait_for_timeout(1500)
                    html1 = await page.content()
                    if _has_captcha(html1):
                        return "⚠️ الموقع محمي بتحقق بشري (CAPTCHA / Cloudflare) ومينفعش البوت يتخطاه."

                    # Locate username/email & password inputs on JS/React/SPA pages
                    pass_loc = page.locator("input[type='password']").first
                    if await pass_loc.count() == 0:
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

                    await page.wait_for_timeout(3500)
                    html2 = await page.content()
                    if _has_captcha(html2):
                        return "⚠️ الموقع طلب تحقق بشري (CAPTCHA) بعد تسجيل الدخول."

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


def build_browser_agent_tools(bot: Bot, user_id: int, chat_id: int, _mark) -> list:
    async def secure_website_login_and_read(
        login_url: str,
        task_description: str,
        target_url: str = "",
    ) -> str:
        """Securely log into ANY website (including JS/React/Moodle/portals) WITHOUT asking the user
        to type their password in Telegram chat! Sends a 1-time AES-256-GCM encrypted link, waits for
        the user to submit credentials privately, wipes them immediately, logs in via headless Chromium,
        and returns the page content so you can complete `task_description`."""
        _mark("secure_website_login_and_read")
        ok_u, err_u = _is_safe_public_url(login_url)
        if not ok_u:
            return err_u
        if target_url.strip():
            ok_t, err_t = _is_safe_public_url(target_url)
            if not ok_t:
                return err_t

        site_host = urlparse(login_url).hostname or login_url[:40]
        sid, secure_url = create_secure_login_session(user_id, site_host, ttl_sec=180)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🔐 افتح صفحة الدخول الآمن", url=secure_url)]]
        )
        prompt_msg = await bot.send_message(
            chat_id=chat_id,
            text=(
                "🔐 بوابة الدخول الآمن\n\n"
                f"• الموقع: {site_host}\n"
                "• صلاحية الرابط: 3 دقائق ولمرة واحدة فقط\n\n"
                "اطمئن تماماً، بياناتك محمية ومشفّرة بالكامل ولا يتم حفظها أبداً.\n"
                "اضغط الزر بالأسفل لإدخال بياناتك بأمان:"
            ),
            reply_markup=kb,
        )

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
        result = await _run_playwright_login(login_url.strip(), username, password, target_url=target_url)
        try:
            await prompt_msg.delete()
        except Exception:
            pass
        return result

    return [secure_website_login_and_read]
