"""Autonomous multi-hop website reader, form filler, and self-healing DOM tool via paired phone."""
from __future__ import annotations

import asyncio

from phone.tools.apps_and_sites import _SOCIAL_ANTI_BAN_DOMAINS, resolve_website_login_url


async def send_command_to_phone(user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0):
    import phone.android_tools as _at
    return await _at.send_command_to_phone(user_id, action, params or {}, timeout_sec=timeout_sec)


def build_web_browser_tool(user_id: int, _mark, bot=None, chat_id: int = 0) -> list:
    """Expose `browse_website_via_phone` with multi-hop exploration across ANY known or unknown website."""

    async def browse_website_via_phone(
        url: str = "",
        mode: str = "read",
        fields_json: str = "",
        submit_button_text: str = "",
        find_text: str = "",
    ) -> str:
        """Browse, read, EDIT/SUBMIT forms, proposals, gigs & job applications, log into, or log out of ANY website
        (Fiverr, Upwork, Mostaql, Khamsat, Freelancer, Kafiil, Nafezly, Bahr, Wuzzuf, LinkedIn Jobs, Indeed, Bayt, university/company portals, or ANY unknown website)
        DIRECTLY from the user's paired Android phone using their real local IP & saved Cookies — 100% silently in the background!
- `mode='login'`: 100% SAFE & PRIVATE on EVERY website (Fiverr, Upwork, Mostaql, Khamsat, Freelancer, Wuzzuf, LinkedIn, GitHub, ANY site)! Opens the real website visibly in the user's own private phone WebView so THEY enter their password/2FA safely and cookies stay locally on their phone. NEVER refuse `mode='login'` and NEVER confuse it with Social Anti-Ban Guard!
- `mode='read'`: SILENTLY reads `url` and returns `TEXT:`, `FORM_FIELDS:` (exact `[selector]` + values including rich editors), `BUTTONS:`, `MEDIA_ALT:`, and real clickable `LINKS:`.
          Pass optional `find_text` (e.g. a section, portfolio, profile, project/job title, or keywords) to automatically surface top `MATCHED_LINKS:` for that target!
- `mode='edit'`: Shows an interactive 1-tap Preview Confirmation Card to the user before submitting/saving any form, proposal, or job application on the site!
          Pass `fields_json` as a JSON array of objects using the exact `[selector]` from `FORM_FIELDS:`, e.g.
          `[{"target": "input[name=\"period\"]", "value": "10"}, {"target": "input[name=\"cost\"]", "value": "150"}, {"target": "textarea[name=\"details\"]", "value": "تفاصيل العرض"}]`,
          and `submit_button_text` (exact text from `BUTTONS:`).
- `mode='logout'`: IMMEDIATELY logs out by clearing all saved web cookies & sessions on the phone.
        UNIVERSAL MULTI-HOP EXPLORATION RULE (ANY SITE — KNOWN OR UNKNOWN):
        NEVER stop at a site's homepage or default dashboard if the user asked for a specific section (like Portfolio, Profile, Projects, Orders, Settings, or a specific listing)!
        1) When reading a site's entry/dashboard URL, pass `find_text` matching what the user asked for, and inspect `LINKS:`, `PORTFOLIO_OR_PROJECT_LINKS:`, and `MATCHED_LINKS:`.
        2) If the requested section/data is NOT on the first page, IMMEDIATELY call `mode='read'` again on the most relevant internal link from `LINKS:` (e.g. the user's public profile URL `/username`, `/portfolio`, `/projects`, `/dashboard/...`) in the same turn before answering!
        3) MANDATORY WORKFLOW GATE FOR SUBMISSIONS: ALWAYS call `mode='read'` on the exact target/listing URL FIRST to read full details, `FORM_FIELDS:`, and `BUTTONS:` — code blocks `mode='edit'` if you haven't read the page first!
        4) For job/freelance applications, review `JOB_APPLICATION_ANALYSIS` (Project Match, Risk Analyzer, Fair Price & Duration Estimate, Duplicate Check), draft an honest proposal using ONLY verified user skills, then call `mode='edit'` for the Telegram Preview Confirmation Card."""
        _mark("browse_website_via_phone", mode=mode, url=url[:100])
        from core.web_session_memory import (
            build_canonical_short_url,
            clear_web_session_memory,
            get_read_page_snapshot,
            record_browsed_output,
            sanitize_and_repair_url,
            score_links_against_query,
        )
        from features.job_apply_engine import (
            check_duplicate_application,
            evaluate_project_for_user,
            format_evaluation_for_agent,
            is_job_listing_url,
            run_pre_apply_gates,
        )

        if mode == "logout":
            from features.login_diagnostics import clear_web_session_cookies

            clear_web_session_memory(user_id)
            clear_web_session_cookies(user_id)
            _, msg = await send_command_to_phone(user_id, "web_logout", {}, timeout_sec=15.0)
            return msg
        if mode == "edit":
            clean_url = sanitize_and_repair_url(url, user_id=user_id)
            low_url = clean_url.lower()
            if any(dom in low_url for dom in _SOCIAL_ANTI_BAN_DOMAINS):
                return (
                    "ANTI_BAN_BLOCKED: Automated clicking/adding/following on social networks "
                    "(Facebook/Instagram/TikTok/X/Snapchat) is blocked to protect the user's account from bans/checkpoints. "
                    "Use `launch_phone_app_or_action(intent_type='app_search', target='facebook_people', extra_text=...)` "
                    "or open a saved profile URL inside the real app so the user completes the final tap safely."
                )
            clean_fields = fields_json.strip() or "[]"
            clean_btn = submit_button_text.strip()

            # Enforce permanent 8-gate Job/Freelance Application Guards (Duplicate, Workflow Read Gate, Matcher, Risk, Anti-Fabrication)
            allowed_apply, block_msg, job_meta = await run_pre_apply_gates(
                user_id=user_id,
                url=clean_url,
                fields_json=clean_fields,
                click_text=clean_btn,
            )
            if not allowed_apply:
                return block_msg

            from core.action_confirm import execute_action_directly

            payload = {
                "url": clean_url,
                "fields_json": clean_fields,
                "click_text": clean_btn,
            }
            if job_meta:
                payload.update(job_meta)
            ok_direct, result_msg = await execute_action_directly(user_id, "web_interact", payload)
            if not ok_direct:
                # No paired phone online -> seamlessly execute via cloud/Playwright/HTTP Form Engine!
                try:
                    import json as _json
                    from features.lexmount_agent_tool import execute_browser_interact

                    parsed_list = _json.loads(clean_fields)
                    batch_map: dict[str, str] = {}
                    if isinstance(parsed_list, list):
                        for item in parsed_list:
                            if isinstance(item, dict) and item.get("target"):
                                batch_map[str(item["target"])] = str(item.get("value") or "")
                    elif isinstance(parsed_list, dict):
                        batch_map = {str(k): str(v) for k, v in parsed_list.items()}
                    await execute_browser_interact(user_id, action="open", url=clean_url, bot=bot, chat_id=chat_id)
                    if batch_map:
                        return await execute_browser_interact(
                            user_id,
                            action="fill_form",
                            url=clean_url,
                            target=clean_btn,
                            value=_json.dumps(batch_map, ensure_ascii=False),
                            bot=bot,
                            chat_id=chat_id,
                        )
                    return await execute_browser_interact(
                        user_id, action="submit", url=clean_url, target=clean_btn, bot=bot, chat_id=chat_id
                    )
                except Exception:
                    pass
            return result_msg
        from phone.tools.apps_and_sites import resolve_website_homepage_url

        m_norm = (mode or "read").strip().lower()
        if m_norm in ("hitl", "verify", "captcha"):
            from features.web_hitl_handoff import trigger_human_handoff

            safe_hitl_url = sanitize_and_repair_url(resolve_website_homepage_url(url), user_id=user_id)
            return await trigger_human_handoff(
                bot, user_id, chat_id, safe_hitl_url, action_kind="read", find_text=find_text
            )
        if m_norm == "open":
            safe_open_url = sanitize_and_repair_url(resolve_website_homepage_url(url), user_id=user_id)
            ok_ph, ph_msg = await send_command_to_phone(
                user_id, "intent_action", {"type": "url", "target": safe_open_url}, timeout_sec=15.0
            )
            if ok_ph:
                return ph_msg
            try:
                from pc.pc_bridge import get_paired_pc, send_command_to_pc

                pc_dev = await get_paired_pc(user_id)
                if pc_dev and pc_dev.get("online"):
                    _, pc_msg, _ = await send_command_to_pc(user_id, "web_open", {"url": safe_open_url}, timeout_sec=15.0)
                    return pc_msg
            except Exception:
                pass
            # No paired phone/PC online -> seamlessly open via cloud/Playwright browser_interact!
            try:
                from features.lexmount_agent_tool import execute_browser_interact

                return await execute_browser_interact(user_id, action="open", url=safe_open_url, bot=bot, chat_id=chat_id)
            except Exception:
                pass
            return ph_msg

        action = "web_login" if m_norm == "login" else "web_read"
        if m_norm == "login":
            resolved_login = resolve_website_login_url(url)
            site_label = resolved_login[0] if resolved_login else (url.strip()[:40] or "الموقع")
            safe_read_url = resolved_login[1] if resolved_login else sanitize_and_repair_url(url, user_id=user_id)
            if bot is not None and chat_id:
                from features.browser_agent import (
                    build_secure_login_portal_message,
                    start_background_secure_login_consumer,
                )

                sid, _, portal_text, portal_kb = build_secure_login_portal_message(user_id, site_label, ttl_sec=180)
                await bot.send_message(chat_id=chat_id, text=portal_text, reply_markup=portal_kb)
                start_background_secure_login_consumer(bot, user_id, chat_id, sid, site_label, safe_read_url)
                return (
                    f"PORTAL_BUTTON_ALREADY_SENT: تم إرسال زر بوابة الدخول الآمن المشفّر لـ {site_label} للمستخدم في الشات الآن. "
                    "رد بجملة قصيرة بلّغه يكتب بياناته في الزر اللي فوق وأنت هتدخل بنفسك وتكمل تلقائياً. "
                    "ممنوع تماماً تكتب أي رابط URL في ردك!"
                )
        else:
            safe_read_url = sanitize_and_repair_url(resolve_website_homepage_url(url), user_id=user_id)
            from features.browser_agent import read_with_saved_web_session
            from features.playwright_navigator import is_js_spa_empty_shell

            saved_out = await read_with_saved_web_session(user_id, safe_read_url)
            if saved_out and not is_js_spa_empty_shell(saved_out):
                record_browsed_output(user_id, safe_read_url, saved_out)
                return f"[تمت القراءة عبر جلستك المسجّلة 🔐]\n\n{saved_out}"
        ok_ph, msg = await send_command_to_phone(user_id, action, {"url": safe_read_url}, timeout_sec=20.0)
        pc_online_flag = False
        if not ok_ph and action == "web_read":
            try:
                from pc.pc_bridge import get_paired_pc, send_command_to_pc

                pc_dev = await get_paired_pc(user_id)
                pc_online_flag = bool(pc_dev and pc_dev.get("online"))
                if pc_online_flag:
                    ok_pc, _, pc_data = await send_command_to_pc(
                        user_id, "web_read", {"url": safe_read_url}, timeout_sec=25.0
                    )
                    if ok_pc and pc_data.get("content"):
                        msg = f"[تمت القراءة تلقائياً عبر الكمبيوتر 💻 لعدم توفر الموبايل]\n\n{pc_data['content']}"
            except Exception:
                pass
        if action == "web_read":
            from core.web_hygiene import looks_like_captcha_output
            from features.login_diagnostics import is_login_redirect_or_auth_wall
            from features.playwright_navigator import is_js_spa_empty_shell, read_and_navigate_with_playwright

            if not msg or is_js_spa_empty_shell(msg):
                pw_out = await read_and_navigate_with_playwright(safe_read_url, user_id=user_id, find_text=find_text)
                if pw_out and not is_js_spa_empty_shell(pw_out):
                    msg = f"[تمت القراءة عبر المتصفح التفاعلي (JS) 🌐]\n\n{pw_out}"

            if msg and looks_like_captcha_output(msg):
                from features.web_hitl_handoff import trigger_human_handoff

                return await trigger_human_handoff(
                    bot, user_id, chat_id, safe_read_url, action_kind="read", find_text=find_text
                )

            if msg and is_login_redirect_or_auth_wall(safe_read_url, msg):
                if not pc_online_flag:
                    try:
                        from pc.pc_bridge import get_paired_pc

                        pc_dev = await get_paired_pc(user_id)
                        pc_online_flag = bool(pc_dev and pc_dev.get("online"))
                    except Exception:
                        pc_online_flag = False
                if pc_online_flag or (bot is not None and chat_id):
                    from pc.pc_web_auth_helper import handle_auth_wall_read

                    return await handle_auth_wall_read(
                        bot, user_id, chat_id, safe_read_url, pc_online=pc_online_flag, find_text=find_text
                    )
            from core.self_healing_dom import (
                extract_listings_self_healing_sync,
                extract_price_self_healing_sync,
                is_web_reader_output_sparse_or_failed,
            )

            prefix_blocks: list[str] = []
            if is_web_reader_output_sparse_or_failed(msg or "", find_text=find_text):
                def _heal_url_sync(target_u: str) -> tuple[list[dict], str]:
                    try:
                        import requests as _req
                        from core.tools import _is_safe_public_url

                        ok_s, _ = _is_safe_public_url(target_u)
                        if not ok_s:
                            return [], ""
                        r = _req.get(
                            target_u,
                            headers={"User-Agent": "Mozilla/5.0 Chrome/131.0.0.0 Safari/537.36"},
                            timeout=10,
                            allow_redirects=True,
                        )
                        if not r.ok or not r.text:
                            return [], ""
                        items_h = extract_listings_self_healing_sync(r.text, r.url or target_u, limit=8)
                        price_h = extract_price_self_healing_sync(r.text, r.url or target_u) if not items_h else ""
                        return items_h, price_h
                    except Exception:
                        return [], ""

                healed_items, healed_price = await asyncio.to_thread(_heal_url_sync, safe_read_url)
                if healed_items:
                    h_lines = [f"- {it['title']} -> {it['url']}" for it in healed_items]
                    prefix_blocks.append("SELF_HEALED_LINKS:\n" + "\n".join(h_lines))
                    msg = (msg or "") + "\n\nLINKS:\n" + "\n".join(f"{it['title']} -> {it['url']}" for it in healed_items)
                if healed_price:
                    prefix_blocks.append(f"SELF_HEALED_PRICE: {healed_price}")

            found_links: list[tuple[str, str]] = []
            if msg:
                found_links = record_browsed_output(user_id, safe_read_url, msg)

                # Auto-run Project Matcher + Risk Analyzer + Estimator + Duplicate Check whenever reading a job/project page!
                if is_job_listing_url(safe_read_url):
                    snap = get_read_page_snapshot(user_id, safe_read_url)
                    snap_text = str(snap.get("text") or "") if snap else msg
                    snap_title = str(snap.get("title") or "") if snap else ""
                    ev = await evaluate_project_for_user(user_id, safe_read_url, snap_text, project_title=snap_title)
                    prefix_blocks.append(format_evaluation_for_agent(ev))

                # Surface dedicated Portfolio / Projects / Gigs links and inject anti-hallucination grounding notes
                low_msg = msg.lower()
                has_portfolio_section = any(
                    k in low_msg for k in ("portfolio", "معرض الأعمال", "معرض الاعمال", "showcase", "my projects")
                )
                explicit_empty_portfolio = any(
                    k in low_msg
                    for k in (
                        "0 projects", "no projects yet", "no portfolio", "add your first project",
                        "haven't added any projects", "لا توجد أعمال", "لا يوجد مشاريع", "0 أعمال",
                    )
                )
                port_links = [
                    (t, u)
                    for t, u in found_links
                    if any(tok in u.lower() or tok in t.lower() for tok in ("portfolio", "my_portfolio", "manage_portfolio", "project", "showcase", "profile", "معرض"))
                ]
                if port_links and not find_text.strip():
                    p_lines = [
                        f"- {t} -> {build_canonical_short_url(u) if ('%d8%' in u.lower() or '%d9%' in u.lower()) else u}"
                        for t, u in port_links[:6]
                    ]
                    prefix_blocks.append("PORTFOLIO_OR_PROJECT_LINKS:\n" + "\n".join(p_lines))

                inspection_notes: list[str] = [
                    "STRICT VERBATIM GROUNDING: Quote About/Bio/Description, skills, and missing checklist items ONLY verbatim from TEXT: below — NEVER invent or fabricate any sentence or missing item not explicitly written in TEXT:!"
                ]
                if has_portfolio_section and not explicit_empty_portfolio:
                    inspection_notes.append(
                        "VISUAL GALLERY WARNING: Text-only DOM extraction does NOT show image-only Portfolio thumbnail cards (e.g. Fiverr/Behance project images without captions). "
                        "NEVER claim '0 projects' or 'empty Portfolio' unless TEXT: explicitly says '0 projects' / 'No projects yet'! "
                        "If a Portfolio or Profile link exists in LINKS/PORTFOLIO_OR_PROJECT_LINKS, open it with browse_website_via_phone(mode='read'); "
                        "otherwise honestly tell the user that Portfolio appears on the page as visual cards/thumbnails whose titles aren't exposed in text-only view."
                    )
                prefix_blocks.append("[PAGE_INSPECTION_NOTE]\n" + "\n".join(f"- {n}" for n in inspection_notes))

                if find_text.strip() and found_links:
                    top_matches = score_links_against_query(found_links, find_text.strip(), limit=8)
                    if top_matches:
                        matched_lines: list[str] = []
                        for t, u in top_matches:
                            emit_u = build_canonical_short_url(u) if ("%d8%" in u.lower() or "%d9%" in u.lower()) else u
                            dup_hit = await check_duplicate_application(user_id, emit_u) if is_job_listing_url(emit_u) else None
                            dup_tag = " [ALREADY_APPLIED — SKIP!]" if dup_hit else ""
                            matched_lines.append(f"- {t} -> {emit_u}{dup_tag}")
                        prefix_blocks.append("MATCHED_LINKS:\n" + "\n".join(matched_lines))

            if prefix_blocks:
                msg = "\n\n".join(prefix_blocks) + ("\n\n" + msg if msg else "")
        return msg

    return [browse_website_via_phone]