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


def _is_captcha_screen_vision_result(res: dict) -> bool:
    """Detect whether Vision Co-Pilot reported a REAL blocking CAPTCHA / WAF screen (no footer/negation false positives)."""
    report = str(res.get("report") or "")
    analysis = res.get("analysis") or {}
    summary = str(analysis.get("context_summary") or "")
    extracted = str(analysis.get("extracted_text") or "")
    combined = f"{report}\n{summary}\n{extracted}"
    upper = combined.upper()
    if "CAPTCHA_SCREEN_VISIBLE" in upper or "CAPTCHA_CHALLENGE_DETECTED" in upper:
        return True
    low = combined.lower()
    # Never trigger on explicit negations (e.g. "لا يوجد كابتشا" / "no captcha")
    if any(neg in low for neg in ("لا يوجد كابتشا", "لا توجد كابتشا", "بدون كابتشا", "لا يوجد تحقق أمني", "no captcha", "not a captcha")):
        return False
    # Only genuine blocking challenge phrases — NEVER bare footer/script words like "cloudflare"/"recaptcha"/"turnstile"!
    captcha_markers = (
        "press & hold",
        "press and hold",
        "verify you are human",
        "confirm you are human",
        "i'm not a robot",
        "i am not a robot",
        "just a moment...",
        "checking your browser before accessing",
        "complete the captcha",
        "px-captcha",
        "attention required! | cloudflare",
        "اضغط مع الاستمرار",
        "لست روبوت",
        "أثبت أنك إنسان",
        "تحقق أنك إنسان",
    )
    return any(m in low for m in captcha_markers)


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
    reopen_tab: bool = True,
) -> str:
    """When cookie-less `web_read` hits a login wall or WAF:
    1) If the user's PC is online -> open `target_url` in their real logged-in PC browser (unless `reopen_tab=False`
       when resuming a solved HITL tab!), capture the screen, and read the real content via Vision Co-Pilot.
    2) If Vision sees a CAPTCHA / Cloudflare / PerimeterX screen -> IMMEDIATELY trigger Interactive HITL Handoff
       (persistent 3-min PC popup + 1-tap Telegram resume button) instead of giving up!
    3) If the PC is offline OR the PC browser is logged out -> automatically send our dedicated
       Vercel Secure Login Portal button (`a3mely-telegram-bot-web-secure-logi.vercel.app`) with
       `target_url` queued so the bot reads the page immediately after login!"""
    extra_hint = f" — ابحث وركز تحديداً على: {find_text.strip()}" if find_text.strip() else ""

    if pc_online:
        ok_open = True
        if reopen_tab:
            ok_open, _, _ = await send_command_to_pc(user_id, "web_open", {"url": target_url}, timeout_sec=16.0)
        if ok_open:
            if render_wait_sec > 0:
                await asyncio.sleep(render_wait_sec)
            ok_cap, _, cap_data = await send_command_to_pc(
                user_id,
                "capture_screen",
                {"quality": 74, "max_width": 1600},
                timeout_sec=22.0,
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
                        "1) إذا كانت الصفحة الظاهرة عبارة عن تحقق أمني / كابتشا / Press & Hold / Cloudflare / Verify you are human "
                        "يمنع عرض المحتوى، اكتب CAPTCHA_SCREEN_VISIBLE في بداية ردك فقط وصف الشاشة بجملة واحدة. "
                        "2) إذا كانت الصفحة الظاهرة هي صفحة تسجيل دخول (Sign In / Log In / خانة إيميل وباسورد) وليس الحساب مفتوحاً، "
                        "اكتب LOGIN_SCREEN_VISIBLE في بداية ردك. "
                        "3) غير ذلك، اقرأ المحتوى الحقيقي الظاهر بدقة (الرسائل الجديدة، أسماء المرسلين، نص آخر رسالة، "
                        "الإشعارات، الطلبات، أو بيانات الحساب) وبلغ المستخدم بكل التفاصيل الظاهرة بوضوح وبالعربية."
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
                    if report and _is_captcha_screen_vision_result(res):
                        from features.web_hitl_handoff import trigger_human_handoff

                        return await trigger_human_handoff(
                            bot,
                            user_id,
                            chat_id,
                            target_url,
                            action_kind="read",
                            find_text=find_text,
                            preferred_device="pc",
                            already_opened_on_pc=True,
                        )
                    if report and not _is_login_screen_vision_result(res):
                        return f"[تمت القراءة مباشرة من متصفح الكمبيوتر المسجّل 💻]\n\n{report}"

    # PC offline OR PC browser wasn't logged in -> FIRST try saved encrypted credentials via Lexmount auto-login!
    site_label, login_url = _resolve_auth_login_url(target_url)
    try:
        from features.lexmount_client import is_lexmount_available, lexmount_login_and_read
        from features.login_diagnostics import _root_host
        from features.web_cookie_store import load_encrypted_credentials

        cred_host = _root_host(target_url or login_url)
        saved_creds = load_encrypted_credentials(user_id, cred_host)
        if saved_creds and is_lexmount_available():
            saved_u, saved_p = saved_creds
            auto_txt = await lexmount_login_and_read(
                login_url, saved_u, saved_p, target_url=target_url, user_id=user_id
            )
            if auto_txt and len(auto_txt.strip()) >= 40:
                return f"[تم الدخول تلقائياً ببياناتك المحفوظة إلى {site_label} 🔐]\n\n{auto_txt}"
    except Exception:
        pass

    # No saved credentials (or auto-login didn't succeed) -> send dedicated Vercel Secure Login Portal button!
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


async def execute_smart_web_read(
    bot,
    user_id: int,
    chat_id: int,
    clean_url: str,
    decision: dict,
    *,
    mode: str = "read",
    device: str = "auto",
    find_text: str = "",
    click_text: str = "",
    send_pc_fn=None,
    send_phone_fn=None,
) -> str:
    """Unified smart reader: saved sessions -> click SPA nav -> PC/Phone edge read -> JS Playwright upgrade -> HITL/Auth."""
    from core.web_hygiene import looks_like_captcha_output
    from core.web_session_memory import record_browsed_output, score_links_against_query
    from features.browser_agent import read_with_saved_web_session
    from features.job_apply_engine import evaluate_project_for_user, format_evaluation_for_agent, is_job_listing_url
    from features.login_diagnostics import is_login_redirect_or_auth_wall
    from features.playwright_navigator import is_js_spa_empty_shell, read_and_navigate_with_playwright
    from features.web_hitl_handoff import trigger_human_handoff
    from phone.android_bridge import send_command_to_phone

    pc_sender = send_pc_fn or send_command_to_pc
    phone_sender = send_phone_fn or send_command_to_phone

    if mode == "read_visual":
        return await handle_auth_wall_read(
            bot, user_id, chat_id, clean_url, pc_online=bool(decision.get("pc_online")), find_text=find_text
        )

    content, used_label, raw_err = "", "", ""
    pw_attempted = False
    if click_text.strip():
        pw_attempted = True
        pw_nav = await read_and_navigate_with_playwright(
            clean_url, user_id=user_id, click_text=click_text.strip(), find_text=find_text
        )
        if pw_nav:
            content, used_label = pw_nav, "🌐 عبر المتصفح الذكي التفاعلي"
    else:
        saved_out = await read_with_saved_web_session(user_id, clean_url)
        if saved_out and not is_js_spa_empty_shell(saved_out):
            record_browsed_output(user_id, clean_url, saved_out)
            return f"[تمت القراءة عبر جلستك المسجّلة 🔐]\n\n{saved_out}"

    chosen = decision.get("chosen", "none")
    if not content and chosen != "none":
        if chosen == "pc":
            ok, msg, data = await pc_sender(user_id, "web_read", {"url": clean_url}, timeout_sec=18.0)
            pc_txt = str((data or {}).get("content") or "") if ok else ""
            if pc_txt and not is_js_spa_empty_shell(pc_txt):
                content, used_label = pc_txt, "💻 عبر الكمبيوتر"
            elif decision.get("phone_online"):
                ok_ph, ph_msg = await phone_sender(user_id, "web_read", {"url": clean_url}, timeout_sec=18.0)
                content, used_label, raw_err = (ph_msg, "📱 عبر الموبايل", "") if (ok_ph and ph_msg) else ("", "", msg)
            else:
                raw_err = msg
        else:
            ok_ph, ph_msg = await phone_sender(user_id, "web_read", {"url": clean_url}, timeout_sec=18.0)
            if ok_ph and ph_msg and not is_js_spa_empty_shell(ph_msg):
                content, used_label = ph_msg, "📱 عبر الموبايل"
            elif decision.get("pc_online"):
                ok, msg, data = await pc_sender(user_id, "web_read", {"url": clean_url}, timeout_sec=18.0)
                pc_txt = str((data or {}).get("content") or "") if ok else ""
                content, used_label, raw_err = (
                    (pc_txt, "💻 عبر الكمبيوتر", "") if (pc_txt and not is_js_spa_empty_shell(pc_txt)) else ("", "", ph_msg)
                )
            else:
                raw_err = ph_msg

    if not content and chosen == "none" and not click_text.strip():
        from features.cloud_web_reader import fetch_public_cloud_page

        cloud_txt, cloud_label = await fetch_public_cloud_page(clean_url)
        if cloud_txt and not is_js_spa_empty_shell(cloud_txt):
            content, used_label = cloud_txt, cloud_label

    if not pw_attempted and (not content or is_js_spa_empty_shell(content)):
        pw_out = await read_and_navigate_with_playwright(
            clean_url, user_id=user_id, click_text=click_text.strip(), find_text=find_text
        )
        if pw_out and not is_js_spa_empty_shell(pw_out):
            content, used_label = pw_out, "🌐 عبر المتصفح التفاعلي (JS)"

    if content and looks_like_captcha_output(content):
        return await trigger_human_handoff(
            bot, user_id, chat_id, clean_url, action_kind="read", find_text=find_text, preferred_device=device
        )

    if content and is_login_redirect_or_auth_wall(clean_url, content):
        return await handle_auth_wall_read(
            bot, user_id, chat_id, clean_url, pc_online=bool(decision.get("pc_online")), find_text=find_text
        )
    if not content:
        if decision.get("pc_online"):
            return await handle_auth_wall_read(
                bot, user_id, chat_id, clean_url, pc_online=True, find_text=find_text
            )
        return raw_err or "ACTION_FEEDBACK: تعذر قراءة الصفحة بهذا المسار — جرب `browser_interact(action='open', url=...)` أو `web_search` في نفس الدور."

    found_links = record_browsed_output(user_id, clean_url, content)
    prefixes: list[str] = [f"[تمت القراءة {used_label}]"]
    if is_job_listing_url(clean_url):
        ev = await evaluate_project_for_user(user_id, clean_url, content)
        prefixes.append(format_evaluation_for_agent(ev))
    if find_text.strip() and found_links:
        top = score_links_against_query(found_links, find_text.strip(), limit=8)
        if top:
            prefixes.append("MATCHED_LINKS:\n" + "\n".join(f"- {t} -> {u}" for t, u in top))
    return "\n\n".join(prefixes) + "\n\n" + content

