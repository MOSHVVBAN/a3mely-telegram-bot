"""Logged-in PC visual browser reader & automatic Secure Login Portal fallback for auth-walled pages."""
from __future__ import annotations

import asyncio
import base64
from urllib.parse import urlparse

from pc.pc_bridge import send_command_to_pc
from pc.pc_inbox_sync import run_pc_screen_copilot


def _is_login_screen_vision_result(res: dict) -> bool:
    """Detect whether Vision Co-Pilot reported that the browser is showing a Login/Sign-in wall."""
    report = str(res.get("report") or "")
    analysis = res.get("analysis") or {}
    summary = str(analysis.get("context_summary") or "")
    extracted = str(analysis.get("extracted_text") or "")
    combined = f"{report}\n{summary}\n{extracted}".upper()
    if "LOGIN_SCREEN_VISIBLE" in combined:
        return True
    low = combined.lower()
    login_wall_markers = (
        "sign in to your account",
        "log in to your account",
        "تسجيل الدخول إلى حسابك",
        "صفحة تسجيل الدخول",
        "أدخل كلمة المرور",
        "enter your password",
        "continue with email",
    )
    return any(m in low for m in login_wall_markers)


def _resolve_auth_login_url(target_url: str) -> tuple[str, str]:
    """Map an authenticated deep URL (e.g. fiverr.com/inbox) to `(site_label, site_login_url)`."""
    from features.browser_agent import resolve_login_target

    host = (urlparse(target_url).hostname or "").strip()
    if host:
        label, login_url = resolve_login_target(host)
        if login_url and login_url.rstrip("/").lower() != f"https://{host}".lower():
            return label or host, login_url
    return resolve_login_target(target_url)


async def handle_auth_wall_read(
    bot,
    user_id: int,
    chat_id: int,
    target_url: str,
    *,
    pc_online: bool,
    find_text: str = "",
    render_wait_sec: float = 4.2,
) -> str:
    """When cookie-less `web_read` hits a login wall:
    1) If the user's PC is online -> open `target_url` in their real logged-in PC browser, wait briefly,
       capture the screen, and read the actual messages/content directly via Vision Co-Pilot.
    2) If the PC is offline OR the PC browser is also logged out -> automatically send our dedicated
       Vercel Secure Login Portal button (`a3mely-telegram-bot-web-secure-logi.vercel.app`) with
       `target_url` queued so the bot reads the page immediately after login!"""
    extra_hint = f" — ابحث وركز تحديداً على: {find_text.strip()}" if find_text.strip() else ""

    if pc_online:
        ok_open, _, _ = await send_command_to_pc(user_id, "web_open", {"url": target_url}, timeout_sec=18.0)
        if ok_open:
            if render_wait_sec > 0:
                await asyncio.sleep(render_wait_sec)
            ok_cap, _, cap_data = await send_command_to_pc(
                user_id,
                "capture_screen",
                {"quality": 74, "max_width": 1600},
                timeout_sec=25.0,
            )
            img_b64 = str((cap_data or {}).get("image_b64") or "")
            win_title = str((cap_data or {}).get("window_title") or "").strip()
            if ok_cap and img_b64:
                try:
                    raw_img = base64.b64decode(img_b64)
                except Exception:
                    raw_img = b""
                if raw_img:
                    goal = (
                        f"افحص الصفحة المفتوحة أمامك في المتصفح (الرابط المطلوب: {target_url}{extra_hint}). "
                        "اقرأ المحتوى الحقيقي الظاهر بدقة (الرسائل الجديدة، أسماء المرسلين، نص آخر رسالة، "
                        "الإشعارات، الطلبات، أو بيانات الحساب) وبلغ المستخدم بكل التفاصيل الظاهرة بوضوح وبالعربية. "
                        "فقط إذا كانت الصفحة الظاهرة هي صفحة تسجيل دخول (Sign In / Log In / خانة إيميل وباسورد) "
                        "وليس الحساب مفتوحاً، اكتب LOGIN_SCREEN_VISIBLE في بداية ردك."
                    )
                    res = await run_pc_screen_copilot(
                        bot,
                        user_id,
                        raw_img,
                        window_title=win_title,
                        custom_goal=goal,
                        auto_copy_to_pc=False,
                        show_pc_popup=False,
                        send_to_telegram=False,
                    )
                    report = str(res.get("report") or "").strip()
                    if report and not _is_login_screen_vision_result(res):
                        return f"[تمت القراءة مباشرة من متصفح الكمبيوتر المسجّل 💻]\n\n{report}"

    # PC offline OR PC browser wasn't logged in -> immediately send dedicated Vercel Secure Login Portal button!
    site_label, login_url = _resolve_auth_login_url(target_url)
    if bot is not None and chat_id:
        from features.browser_agent import (
            build_secure_login_portal_message,
            start_background_secure_login_consumer,
        )

        sid, _, portal_text, portal_kb = build_secure_login_portal_message(user_id, site_label, ttl_sec=180)
        await bot.send_message(chat_id=chat_id, text=portal_text, reply_markup=portal_kb)
        start_background_secure_login_consumer(
            bot, user_id, chat_id, sid, site_label, login_url, target_url=target_url
        )
        return (
            f"AUTH_WALL_PORTAL_SENT: الصفحة ({target_url}) تحتاج تسجيل دخول، وقد تم بالفعل إرسال زر "
            f"بوابة الدخول الآمن المشفّرة الخاصة بـ {site_label} للمستخدم في الشات الآن. "
            "ممنوع تطلب من المستخدم يفتح المتصفح بنفسه — بلّغه باختصار يدوس على الزر المشفّر ويسجل، "
            "وبمجرد ما يدخل هقرأله الصفحة وأبعتله التفاصيل تلقائياً."
        )

    return (
        f"AUTH_REQUIRED: الصفحة ({target_url}) تحتاج تسجيل دخول. "
        f"استدعِ أداة `secure_website_login_and_read(login_url='{login_url}', target_url='{target_url}')` "
        "لإرسال زر بوابة الدخول الآمن للمستخدم."
    )
