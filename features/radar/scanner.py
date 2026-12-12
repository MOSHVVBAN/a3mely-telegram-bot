"""Background radar scan job, local NLU shortcut router, and AI Agent tool builders."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlparse

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger

from core.db import get_db, record_local_brain_hit
from features.radar.evaluator import (
    _format_radar_opportunity_text,
    _try_autopilot_submit,
    prepare_validated_radar_package,
)
from features.radar.fetcher import (
    _extract_query_keywords_from_text,
    _fetch_all_platform_feeds_sync,
)
from features.radar.store import (
    _PLATFORM_DOMAINS,
    get_radar_status,
    init_freelance_radar_table,
    set_radar_auto_apply,
    stop_radar,
    subscribe_radar,
)


async def run_freelance_radar_scan(
    bot: Bot,
    *,
    target_user_id: int | None = None,
    send_empty_notice: bool = False,
) -> int:
    """Scan all configured platforms & custom URLs, run 8-gate evaluation on unseen projects, and alert/auto-apply."""
    await init_freelance_radar_table()
    db = await get_db()
    cols = "user_id, chat_id, keywords, last_seen_ids, platforms, auto_apply, min_match_score, custom_urls"
    if target_user_id is not None:
        cur = await db.execute(f"SELECT {cols} FROM freelance_radar_subs WHERE user_id = ?", (target_user_id,))
    else:
        cur = await db.execute(f"SELECT {cols} FROM freelance_radar_subs WHERE active = 1")
    subs = await cur.fetchall()
    if not subs:
        return 0

    total_notified = 0
    feed_cache: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    for s in subs:
        uid = int(s["user_id"])
        chat_id = int(s["chat_id"])
        plat_spec = str(s["platforms"] or "all").strip()
        custom_urls = str(s["custom_urls"] or "").strip()
        kw_raw = str(s["keywords"] or "").strip()
        cache_key = (plat_spec, kw_raw[:60], custom_urls)

        import features.freelance_radar as _fr_mod
        from core.web_hygiene import get_cached_web_response, set_cached_web_response

        if cache_key not in feed_cache:
            ram_key = f"radar_feed:{plat_spec}:{kw_raw[:60]}:{custom_urls}"
            cached_batch = get_cached_web_response(ram_key) if target_user_id is None else None
            if cached_batch is not None:
                feed_cache[cache_key] = cached_batch
            else:
                fetched_batch = await asyncio.to_thread(
                    _fr_mod._fetch_all_platform_feeds_sync,
                    plat_spec,
                    8,
                    kw_raw,
                    custom_urls,
                )
                feed_cache[cache_key] = fetched_batch
                if fetched_batch:
                    set_cached_web_response(ram_key, fetched_batch, ttl_sec=240.0)
        all_projects = feed_cache[cache_key]
        if not all_projects:
            continue

        raw_plats = {p.strip().lower() for p in re.split(r"[,،\s]+", plat_spec) if p.strip()}
        is_all = not raw_plats or "all" in raw_plats or "any" in raw_plats or "الكل" in raw_plats
        custom_hosts = {urlparse(u.strip()).netloc.removeprefix("www.").lower() for u in re.split(r"[,،\s\n]+", custom_urls) if u.strip().startswith("http")}

        auto_apply = bool(s["auto_apply"])
        min_score = int(s["min_match_score"] or 70)
        kws = [k.strip() for k in re.split(r"[,،\s]+", kw_raw) if len(k.strip()) >= 2]
        seen = {x for x in str(s["last_seen_ids"] or "").split(",") if x}
        new_seen = set(seen)
        sent_count = 0

        for p in all_projects:
            p_plat_low = str(p.get("platform") or "").lower()
            p_host = urlparse(str(p.get("url") or "")).netloc.removeprefix("www.").lower()
            if not is_all:
                in_custom = p_host in custom_hosts
                in_plats = any(req in p_plat_low or req in p_host or _PLATFORM_DOMAINS.get(req, req) in p_host for req in raw_plats)
                if not in_custom and not in_plats:
                    continue

            if p["id"] in seen or p.get("raw_id") in seen:
                continue
            new_seen.add(p["id"])

            pkg = await _fr_mod.prepare_validated_radar_package(
                uid,
                p,
                keywords=kws,
                min_score=min_score,
                for_auto_apply=auto_apply,
            )
            if pkg is None and auto_apply:
                pkg = await _fr_mod.prepare_validated_radar_package(
                    uid, p, keywords=kws, min_score=min_score, for_auto_apply=False
                )
                allow_auto_this = False
            else:
                allow_auto_this = auto_apply

            if pkg is None:
                continue

            if allow_auto_this:
                auto_ok, fallback_reason = await _try_autopilot_submit(bot, uid, chat_id, pkg)
                if auto_ok:
                    sent_count += 1
                    total_notified += 1
                    if sent_count >= 2:
                        break
                    continue
                extra_note = f"⚠️ مقدرتش أكمّل التقديم التلقائي ({fallback_reason[:90]}) — جهزتهالك للمراجعة بضغطة واحدة:"
            else:
                extra_note = ""

            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🚀 راجع وقدّم بضغطة واحدة", callback_data=f"fr_apply:{p['id']}")],
                    [
                        InlineKeyboardButton(text="✍️ نص العرض", callback_data=f"fr_prop:{p['id']}"),
                        InlineKeyboardButton(text="🔗 فتح الفرصة", url=p["url"]),
                    ],
                ]
            )
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=_format_radar_opportunity_text(pkg, autopilot_note=extra_note),
                    reply_markup=kb,
                )
                # Speculative Execution: pre-warm proposal + Critic check + DOM selectors in background (15-min cache)!
                try:
                    from core.speculative_cache import schedule_speculative_lead_prep

                    schedule_speculative_lead_prep(uid, pkg)
                except Exception:
                    pass
                sent_count += 1
                total_notified += 1
                if sent_count >= 2:
                    break
            except Exception:
                logging.debug("Radar alert failed for %s", chat_id)

        if new_seen != seen:
            trimmed = ",".join(list(new_seen)[-80:])
            await db.execute("UPDATE freelance_radar_subs SET last_seen_ids=? WHERE user_id=?", (trimmed, uid))

    await db.commit()
    if send_empty_notice and target_user_id is not None and total_notified == 0:
        await bot.send_message(
            chat_id=int(subs[0]["chat_id"]),
            text="🔎 فحصت أحدث الفرص على المواقع المطلوبة بالـ 8 بوابات، ومفيش فرص جديدة قوية تطابق مهاراتك دلوقتي (استبعدت الضعيف والمكرر وعالي المخاطرة).",
        )
    return total_notified


def register_freelance_radar_job(scheduler, bot: Bot) -> None:
    """Check subscribed platforms & custom URLs every ~10 minutes (with ±2.5m human-like jitter) & 8-gate filtering."""

    async def _radar_tick() -> None:
        await run_freelance_radar_scan(bot)

    scheduler.add_job(
        _radar_tick,
        trigger=IntervalTrigger(minutes=10, jitter=150),
        id="mostaql_radar_tick",
        replace_existing=True,
    )


def _detect_platforms_from_text(norm: str, raw: str = "") -> str:
    aliases = (
        ("mostaql", ("مستقل", "mostaql")),
        ("khamsat", ("خمسات", "khamsat")),
        ("kafiil", ("كفيل", "kafiil")),
        ("nafezly", ("نفذلي", "nafezly")),
        ("wuzzuf", ("وظف", "wuzzuf")),
        ("upwork", ("ابوورك", "اب وورك", "ابورك", "upwork")),
        ("linkedin", ("لينكدان", "لينكد", "linkedin")),
        ("indeed", ("انديد", "indeed")),
        ("fiverr", ("فايفر", "fiverr")),
        ("freelancer", ("فريلانسر", "freelancer")),
        ("bayt", ("بيت", "bayt")),
        ("forasna", ("فرصنا", "forasna")),
        ("remoteok", ("remoteok", "ريموت")),
        ("glassdoor", ("جلاسدور", "glassdoor")),
    )
    found = []
    low = (raw or "").lower()
    for key, cues in aliases:
        if any(c in norm or c in low for c in cues):
            found.append(key)
    return ",".join(found) if found else "all"


async def try_local_freelance_radar(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    if any(k in norm for k in ("وقف رادار مستقل", "ايقاف رادار مستقل", "الغي رادار مستقل", "وقف رادار الفريلانس", "ايقاف رادار الفريلانس", "الغي رادار الفريلانس", "وقف رادار الوظايف", "وقف رادار الوظائف")):
        await stop_radar(user_id)
        await record_local_brain_hit(today_str)
        return "🛑 تم إيقاف رادار الفرص والوظائف بنجاح."

    if any(k in norm for k in ("وقف التقديم التلقائي", "الغي التقديم التلقائي", "ارجعلي قبل التقديم")):
        updated = await set_radar_auto_apply(user_id, False)
        await record_local_brain_hit(today_str)
        return (
            "🛑 تم إيقاف التقديم التلقائي — هبعتلك الفرص القوية تراجعها بضغطة واحدة الأول."
            if updated
            else "ℹ️ الرادار غير مفعل حالياً — تقدر تشغله عبر «شغل رادار الوظائف» أو بإضافة أي رابط موقع."
        )

    auto_flag = any(
        k in norm
        for k in ("من غير ما ترجعلي", "بدون ما ترجعلي", "متسألنيش", "تقديم تلقائي", "قدم تلقائي", "تلقائيا", "ميرجعليش")
    )

    m = re.search(r"رادار\s+(?:مستقل(?:\s+وخمسات)?|خمسات|الفريلانس|الوظايف|الوظائف|الفرص|عام)\s*[:،,-]?\s*(.*)", clean_raw.strip())
    if m or any(k in norm for k in ("شغل رادار الفريلانس", "فعل رادار الفريلانس", "شغل رادار مستقل", "فعل رادار مستقل", "فعل رادار خمسات", "شغل رادار الوظايف", "فعل رادار الوظائف")):
        kws = (m.group(1).strip() if m else "")
        urls = re.findall(r"https?://\S+", clean_raw)
        for u in urls:
            kws = kws.replace(u, "").strip()
        for strip_tok in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي", "تلقائيا"):
            kws = kws.replace(strip_tok, "").strip(" ،,-")
        plats = _detect_platforms_from_text(norm, clean_raw)
        await subscribe_radar(
            user_id,
            chat_id,
            keywords=kws,
            platforms=plats,
            auto_apply=auto_flag,
            custom_urls=",".join(urls),
        )
        await record_local_brain_hit(today_str)
        scope_label = "كل مواقع الفريلانس والوظائف المناسبة" if plats == "all" else plats
        mode_msg = (
            "⚡ التقديم التلقائي مفعل: لو لقيت فرصة مناسبة (>=75٪) ومخاطرتها منخفضة هقدم عليها تلقائي بدون ما أرجعلك!"
            if auto_flag
            else "🚀 نظام الفحص بالـ 8 بوابات مفعل: هبعتلك الفرص القوية فقط جاهزة للمراجعة والتقديم بضغطة واحدة!"
        )
        return f"🎯 تم تفعيل رادار الفرص الذكي ({scope_label})!\n{mode_msg}"

    if any(k in norm for k in ("مشاريع مستقل", "هات مشاريع مستقل", "شغل مستقل", "فرص الفريلانس", "طلبات خمسات")) or (
        any(site in norm for site in ("مستقل", "خمسات", "فريلانس", "كفيل", "نفذلي", "وظف", "ابوورك", "لينكدان"))
        and any(w in norm for w in ("وظايف", "وظائف", "مشاريع", "فرص", "شغل"))
    ):
        await record_local_brain_hit(today_str)
        plats = _detect_platforms_from_text(norm, clean_raw)
        extracted_kw = _extract_query_keywords_from_text(clean_raw)
        projects = await asyncio.to_thread(_fetch_all_platform_feeds_sync, plats, 8, extracted_kw)
        if not projects:
            return "⚠️ تعذر جلب الفرص حالياً، جرب تاني بعد لحظة."
        if bot is not None:
            buttons = []
            lines = ["🎯 أحدث الفرص المتاحة:\n"]
            for i, p in enumerate(projects[:5], 1):
                b_txt = f" — 💰 {p['budget']}" if p.get("budget") else ""
                lines.append(f"{i}. [{p['platform_ar']}] {p['title']}{b_txt}")
                buttons.append(
                    [
                        InlineKeyboardButton(text=f"🚀 راجع وقدّم #{i}", callback_data=f"fr_apply:{p['id']}"),
                        InlineKeyboardButton(text=f"✍️ عرض #{i}", callback_data=f"fr_prop:{p['id']}"),
                        InlineKeyboardButton(text=f"🔗 #{i}", url=p["url"]),
                    ]
                )
            await bot.send_message(
                chat_id=chat_id,
                text="\n".join(lines),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            )
            return "__QR_SENT__"
    return None


def build_freelance_radar_agent_tools(bot: Bot, user_id: int, chat_id: int, _mark) -> list:
    """Expose Smart 8-Gate Universal Job/Freelance Radar & Autopilot configuration to the AI Agent."""

    async def manage_freelance_radar(
        action: str = "enable",
        keywords: str = "",
        platforms: str = "all",
        auto_apply: bool = False,
        min_match_score: int = 70,
        custom_urls: str = "",
    ) -> str:
        """Control A3MELY's simple continuous 8-Gate Freelance & Job Radar across ANY site!
        ONLY use for simple open-ended radar toggles ('شغل الرادار', 'وقف الرادار', 'افحص الفرص دلوقتي', 'حالة الرادار')
        OR explicit background Autopilot ('تقديم تلقائي بدون ما تسألني').
        CRITICAL: DO NOT call this tool if the user gives ANY budget minimum, client rating filter,
        approval-card proposal drafting, deadline ('لحد بكره الساعة 9'), market summary ('ملخص السوق'),
        or silence-if-none condition ('لو ملقتش حاجة بلاش تبعتلي') — call `manage_autonomous_goal(action='create', ...)` instead!
        `action`: 'enable' (activate/update radar), 'scan' (scan & filter right now),
        'auto_apply_on', 'auto_apply_off', 'status', or 'disable'.
        `platforms`: 'all' (default — scans across platforms) or comma-separated names/domains (e.g. 'wuzzuf,linkedin,upwork').
        `custom_urls`: optional comma-separated custom job-board/careers URLs on ANY site to monitor too."""
        _mark(
            "manage_freelance_radar",
            action=action,
            auto_apply=auto_apply,
            platforms=platforms,
            custom_urls=custom_urls[:120],
        )
        act = (action or "enable").strip().lower()
        if act == "disable":
            await stop_radar(user_id)
            return "🛑 تم إيقاف رادار الفرص بنجاح."
        if act == "auto_apply_on":
            st = await get_radar_status(user_id)
            if not st:
                await subscribe_radar(
                    user_id,
                    chat_id,
                    keywords=keywords,
                    platforms=platforms or "all",
                    auto_apply=True,
                    min_match_score=max(75, int(min_match_score)),
                    custom_urls=custom_urls,
                )
            else:
                await set_radar_auto_apply(user_id, True)
            return "⚡ تم تفعيل التقديم التلقائي بدون الرجوع إليك لأي فرصة مناسبة (>=75%) ومضمونة بعد اجتياز الـ 8 بوابات!"
        if act == "auto_apply_off":
            await set_radar_auto_apply(user_id, False)
            return "👍 تم التحويل لوضع المراجعة بضغطة واحدة قبل التقديم."
        if act == "status":
            st = await get_radar_status(user_id)
            if not st or not st.get("active"):
                return "رادار الفرص غير مفعّل حالياً."
            mode_ar = "تقديم تلقائي بدون رجوع إليك (Autopilot)" if st.get("auto_apply") else "إشعار بالفرص القوية فقط + مراجعة بضغطة واحدة"
            return (
                f"🎯 حالة الرادار الذكي: مفعل\n"
                f"• المواقع/المنصات: {st.get('platforms')}\n"
                f"• روابط مخصصة: {st.get('custom_urls') or 'لا يوجد'}\n"
                f"• الكلمات/المهارات: {st.get('keywords') or 'حسب ملف مهاراتك'}\n"
                f"• الحد الأدنى للتوافق: {st.get('min_match_score')}%\n"
                f"• الوضع: {mode_ar}"
            )

        await subscribe_radar(
            user_id,
            chat_id,
            keywords=keywords,
            platforms=(platforms or "all").strip(),
            auto_apply=bool(auto_apply),
            min_match_score=max(60, min(95, int(min_match_score or (75 if auto_apply else 70)))),
            custom_urls=custom_urls,
        )
        if act == "scan" and bot is not None:
            found_n = await run_freelance_radar_scan(bot, target_user_id=user_id, send_empty_notice=True)
            return f"✅ تم تشغيل الرادار وفحص أحدث الفرص الآن (تمت معالجة {found_n} فرصة قوية مطابقة للـ 8 بوابات)."
        scope_desc = "جميع المنصات والمواقع المتاحة" if (platforms or "all").strip().lower() == "all" else platforms
        extra_u = f" + الروابط المخصصة ({custom_urls[:80]})" if custom_urls else ""
        mode_desc = (
            "التقديم التلقائي بدون رجوع إليك (للفرص >=75% ومنخفضة المخاطر فقط)"
            if auto_apply
            else "تنبيه بالفرص القوية فقط وجاهزة للمراجعة بضغطة واحدة"
        )
        return (
            f"🎯 تم تفعيل رادار الفرص الذكي على ({scope_desc}{extra_u}) بنظام الـ 8 بوابات!\n"
            f"• الوضع: {mode_desc}."
        )

    async def fetch_live_opportunities(
        platforms: str = "all",
        keywords: str = "",
        custom_urls: str = "",
        limit: int = 8,
    ) -> str:
        """Fetch live freelance projects or jobs with extracted budgets/prices from ANY platform
        (Mostaql, Khamsat, Kafiil, Nafezly, Wuzzuf, RemoteOK, Upwork, LinkedIn, or any custom URL)
        filtered by category/keywords. Use this when the user asks to browse, filter, compare,
        or compute budget statistics/averages across live projects."""
        _mark("fetch_live_opportunities", platforms=platforms, keywords=keywords, limit=limit)
        items = await asyncio.to_thread(
            _fetch_all_platform_feeds_sync,
            platforms or "all",
            max(3, min(int(limit or 8), 15)),
            keywords or "",
            custom_urls or "",
        )
        if not items:
            return "لم يتم العثور على فرص حية مطابقة حالياً."
        out_lines = []
        for idx, it in enumerate(items, 1):
            b_str = it.get("budget") or "غير محدد"
            out_lines.append(
                f"{idx}. [{it.get('platform_ar') or it.get('platform')}] {it['title']} | الميزانية: {b_str} | الرابط: {it['url']}"
            )
        return "\n".join(out_lines)

    return [manage_freelance_radar, fetch_live_opportunities]