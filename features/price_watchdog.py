"""Background URL, Price-Threshold, Event-Condition & Job Watchdog:
monitors product prices (exact drop below target price), webpage keyword/event triggers,
and job boards (with 8-gate evaluation + optional Autopilot submission), alerting
immediately on Telegram + paired Android phone only when the real condition triggers.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Any

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger
from bs4 import BeautifulSoup
import requests

from core.brain_backup import backup_db_snapshot
from core.db import get_db, record_local_brain_hit
from core.tools import _is_safe_public_url
from phone.android_bridge import get_paired_device, send_command_to_phone

_PRICE_RE = re.compile(
    r"(?:egp|ج\.?م|جنيه|sar|ريال|\$|usd|eur|€)\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:egp|ج\.?م|جنيه|sar|ريال|\$|usd|eur|€)",
    re.IGNORECASE,
)

# Transient cache keyed by URL -> (sig, body_text, links) populated by _fetch_page_snapshot
_PAGE_BODY_CACHE: dict[str, tuple[str, str, list[tuple[str, str]]]] = {}


def _parse_price_num(price_str: str | float | int | None) -> float | None:
    if price_str is None:
        return None
    if isinstance(price_str, (int, float)):
        return float(price_str)
    s = re.sub(r"[^\d.]", "", str(price_str).replace(",", ""))
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


async def init_watchdog_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS web_watchdogs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            url TEXT NOT NULL,
            label TEXT NOT NULL,
            target_keyword TEXT DEFAULT '',
            last_signature TEXT DEFAULT '',
            last_price TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            target_price REAL DEFAULT NULL,
            watch_mode TEXT DEFAULT 'general',
            last_keyword_hit INTEGER DEFAULT 0,
            auto_apply INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_ddl in (
        "ALTER TABLE web_watchdogs ADD COLUMN target_price REAL DEFAULT NULL",
        "ALTER TABLE web_watchdogs ADD COLUMN watch_mode TEXT DEFAULT 'general'",
        "ALTER TABLE web_watchdogs ADD COLUMN last_keyword_hit INTEGER DEFAULT 0",
        "ALTER TABLE web_watchdogs ADD COLUMN auto_apply INTEGER DEFAULT 0",
    ):
        try:
            await db.execute(col_ddl)
        except Exception:
            pass
    await db.commit()


def _fetch_page_snapshot(url: str) -> tuple[str, str, str]:
    """Return (title, signature_hash, detected_price_str) safely for public HTTP/HTTPS pages."""
    safe, reason = _is_safe_public_url(url)
    if not safe:
        raise ValueError(reason)
    resp = requests.get(
        url.strip(),
        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131.0.0.0 Mobile Safari/537.36"},
        timeout=10,
        allow_redirects=True,
    )
    resp.raise_for_status()
    safe_final, reason_f = _is_safe_public_url(resp.url)
    if not safe_final:
        raise ValueError(reason_f)

    raw_html = resp.text[:250_000]
    from core.self_healing_dom import (
        _parse_dom,
        extract_listings_self_healing_sync,
        extract_price_self_healing_sync,
        extract_price_with_pattern,
        get_cached_dom_pattern_sync,
    )

    soup = _parse_dom(raw_html)
    links: list[tuple[str, str]] = []
    if hasattr(soup, "select"):
        for a in soup.select("a[href]")[:80]:
            href = (a.get("href") or "").strip() if hasattr(a, "get") else str((getattr(a, "attrs", {}) or {}).get("href") or "").strip()
            txt = a.get_text(" ", strip=True)
            if href.startswith("http") and len(txt) >= 4:
                links.append((txt[:140], href[:500]))

    # $0 cached price_selector first (avoids false price matches from nav/banners)
    cached_price_pat = get_cached_dom_pattern_sync(resp.url, "price")
    price_str = extract_price_with_pattern(soup, cached_price_pat) if cached_price_pat else ""

    if callable(soup):
        try:
            for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
                tag.decompose()
        except Exception:
            pass
    title_el = soup.select_one("title") if hasattr(soup, "select_one") else None
    title = (title_el.get_text(" ", strip=True) if title_el else url)[:120]
    body_text = " ".join(soup.get_text(separator=" ").split())[:15_000]

    if not price_str:
        m_price = _PRICE_RE.search(body_text)
        price_str = (m_price.group(1) or m_price.group(2) or "").strip() if m_price else ""
    if not price_str:
        price_str = extract_price_self_healing_sync(raw_html, resp.url)

    if not links and "<a " in raw_html.lower():
        healed_items = extract_listings_self_healing_sync(raw_html, resp.url, limit=12)
        links = [(it["title"][:140], it["url"][:500]) for it in healed_items]

    sig = hashlib.sha256(body_text.encode("utf-8")).hexdigest()[:24]
    _PAGE_BODY_CACHE[url.strip()] = (sig, body_text, links)
    return title[:80], sig, price_str


def _fetch_page_snapshot_detailed(url: str) -> tuple[str, str, str, str, list[tuple[str, str]]]:
    """Return `(title, sig, price_str, body_text, links)` while staying 100% compatible with mocked `_fetch_page_snapshot`."""
    title, sig, price_str = _fetch_page_snapshot(url)
    cached = _PAGE_BODY_CACHE.get(url.strip())
    if cached and cached[0] == sig:
        return title, sig, price_str, cached[1], cached[2]
    fallback_body = f"{title} {price_str}".strip()
    return title, sig, price_str, fallback_body, []


def _split_keyword_terms(target_keyword: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,،|;]+", target_keyword or "") if len(t.strip()) >= 2]


def _extract_job_candidates(
    row: dict[str, Any],
    title: str,
    body_text: str,
    links: list[tuple[str, str]],
    kw_terms: list[str],
    limit: int = 5,
) -> list[dict[str, Any]]:
    from features.freelance_radar import _LISTING_HREF_CUES, _friendly_platform_label

    candidates: list[dict[str, Any]] = []
    seen_u: set[str] = set()
    base_clean = (row.get("url") or "").rstrip("/")

    for link_txt, link_href in links:
        if not link_href or link_href.rstrip("/") == base_clean or link_href in seen_u:
            continue
        low_u = link_href.lower()
        hay = f"{link_txt} {link_href}".lower()
        has_kw = bool(kw_terms and any(k.lower() in hay for k in kw_terms))
        has_job_path = any(seg in low_u for seg in _LISTING_HREF_CUES)
        if not (has_kw or has_job_path):
            continue
        seen_u.add(link_href)
        plat, plat_ar = _friendly_platform_label(link_href)
        pid = "wd_" + hashlib.sha256(link_href.encode("utf-8")).hexdigest()[:12]
        candidates.append(
            {
                "id": pid,
                "raw_id": pid,
                "platform": plat,
                "platform_ar": plat_ar,
                "title": link_txt or title or row["label"],
                "url": link_href,
                "snippet": body_text[:350],
            }
        )
        if len(candidates) >= limit:
            break

    if not candidates:
        u = row["url"]
        plat, plat_ar = _friendly_platform_label(u)
        pid = "wd_" + hashlib.sha256(u.encode("utf-8")).hexdigest()[:12]
        candidates.append(
            {
                "id": pid,
                "raw_id": pid,
                "platform": plat,
                "platform_ar": plat_ar,
                "title": title or row["label"],
                "url": u,
                "snippet": body_text[:350],
                "full_text": body_text[:4500],
            }
        )
    return candidates


def _extract_job_candidate(
    row: dict[str, Any],
    title: str,
    body_text: str,
    links: list[tuple[str, str]],
    kw_terms: list[str],
) -> dict[str, Any]:
    return _extract_job_candidates(row, title, body_text, links, kw_terms, limit=1)[0]


def _parse_edge_web_read_output(url: str, raw: str) -> tuple[str, str, str, str, list[tuple[str, str]]]:
    title = url[:80]
    m_t = re.search(r"^TITLE:\s*(.+)$", raw, flags=re.MULTILINE)
    if m_t:
        title = m_t.group(1).strip()[:80]
    body = raw.split("TEXT:", 1)[1].split("LINKS:", 1)[0].strip() if "TEXT:" in raw else raw[:12_000]
    parsed_links: list[tuple[str, str]] = []
    if "LINKS:" in raw:
        for ln in raw.split("LINKS:", 1)[1].splitlines():
            m_l = re.search(r"(https?://\S+)", ln)
            if m_l:
                u_found = m_l.group(1).rstrip(").,;")
                t_found = ln.replace(m_l.group(1), "").strip(" -•|[]()")[:120]
                parsed_links.append((t_found or u_found, u_found))
    m_p = _PRICE_RE.search(body)
    p_str = (m_p.group(1) or m_p.group(2) or "").strip() if m_p else ""
    sig = hashlib.sha256(body.encode("utf-8")).hexdigest()[:24]
    return title, sig, p_str, body[:15_000], parsed_links


async def _fetch_page_with_phone_fallback(
    user_id: int, url: str
) -> tuple[str, str, str, str, list[tuple[str, str]]]:
    """Edge-First fetch: prefer the user's own residential IP (online Phone or Windows PC with persistent cookies)
    to avoid cloud datacenter CAPTCHAs, falling back cleanly to paced cloud HTTP if no edge device is online."""
    from core.web_hygiene import (
        enforce_domain_pacing_async,
        fetch_via_user_edge_first,
        looks_like_captcha_output,
        mark_domain_challenge_cooldown,
    )

    edge_raw, edge_src = await fetch_via_user_edge_first(user_id, url, timeout_sec=16.0)
    if edge_raw and not looks_like_captcha_output(edge_raw):
        return _parse_edge_web_read_output(url, edge_raw)

    cached_res: tuple[str, str, str, str, list[tuple[str, str]]] | None = None
    try:
        await enforce_domain_pacing_async(url, min_gap_sec=1.0, jitter_sec=0.5)
        cached_res = await asyncio.to_thread(_fetch_page_snapshot_detailed, url)
        if len(cached_res[3] or "") >= 45 and not looks_like_captcha_output(cached_res[3] or ""):
            return cached_res
        if looks_like_captcha_output(cached_res[3] or ""):
            mark_domain_challenge_cooldown(url, cooldown_sec=600.0)
    except Exception:
        pass

    if not edge_src and await get_paired_device(user_id):
        ok_ph, ph_raw = await send_command_to_phone(user_id, "web_read", {"url": url}, timeout_sec=16.0)
        if ok_ph and ph_raw:
            return _parse_edge_web_read_output(url, str(ph_raw))

    if cached_res is not None:
        return cached_res
    return await asyncio.to_thread(_fetch_page_snapshot_detailed, url)


async def add_watch_item(
    user_id: int,
    chat_id: int,
    url: str,
    label: str = "",
    target_keyword: str = "",
    target_max_price: float | None = None,
    watch_mode: str = "general",
    auto_apply: bool = False,
) -> tuple[bool, str]:
    await init_watchdog_table()
    try:
        title, sig, price_str, body_text, _ = await asyncio.to_thread(_fetch_page_snapshot_detailed, url)
    except Exception as exc:
        return False, f"تعذر فتح الرابط للمراقبة: {exc}"

    final_label = (label.strip() or title)[:80]
    mode = (watch_mode or "general").strip().lower()
    if mode not in ("general", "price", "job", "event"):
        mode = "general"
    max_p = float(target_max_price) if target_max_price and float(target_max_price) > 0 else None
    if max_p is not None and mode == "general":
        mode = "price"
    elif target_keyword.strip() and mode == "general":
        mode = "event"

    kw_terms = _split_keyword_terms(target_keyword)
    hay = f"{title}\n{body_text}".lower()
    initial_kw_hit = 1 if (kw_terms and any(t.lower() in hay for t in kw_terms)) else 0

    db = await get_db()
    cnt_row = await (
        await db.execute("SELECT COUNT(*) as c FROM web_watchdogs WHERE user_id = ? AND active = 1", (user_id,))
    ).fetchone()
    if cnt_row and cnt_row["c"] >= 10:
        return False, "وصلت للحد الأقصى (10 مراقبات نشطة في نفس الوقت) — احذف واحد قديم عبر «مراقباتي»"

    cur = await db.execute(
        """
        INSERT INTO web_watchdogs
            (user_id, chat_id, url, label, target_keyword, last_signature, last_price, target_price, watch_mode, last_keyword_hit, auto_apply)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            chat_id,
            url.strip(),
            final_label,
            target_keyword.strip()[:120],
            sig,
            price_str,
            max_p,
            mode,
            initial_kw_hit,
            1 if auto_apply else 0,
        ),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass

    notes = []
    if price_str:
        notes.append(f"💰 السعر المرصود حالياً: {price_str}")
    if max_p is not None:
        notes.append(f"🎯 حد التنبيه المستهدف: ≤ {int(max_p) if max_p.is_integer() else max_p}")
    if target_keyword.strip():
        notes.append(f"🔎 الشرط/الكلمة المنتظرة: «{target_keyword.strip()}»")
    if mode == "job":
        notes.append(
            "⚡ التقديم التلقائي مفعل لو الفرصة مطابقة ومضمونة!"
            if auto_apply
            else "🛡️ مع التقييم بالـ 8 بوابات قبل التنبيه"
        )
    extra = ("\n" + "\n".join(notes)) if notes else ""
    return (
        True,
        f"🔔 بدأت أراقبلك «{final_label}» (#{cur.lastrowid}) في الخلفية كل 15 دقيقة!{extra}\n"
        "أول ما الشرط يتحقق فعلاً هبعتلك فوراً وأنبهك ع الموبايل 🚀",
    )


async def list_watch_items(user_id: int) -> str:
    await init_watchdog_table()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, label, url, last_price, target_keyword, target_price, watch_mode, auto_apply "
            "FROM web_watchdogs WHERE user_id = ? AND active = 1",
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return "🔕 مفيش روابط أو أسعار تحت المراقبة حالياً.\nابعت مثلاً: «راقبلي سعر ايفون 16 تحت 45000» أو «راقب اللينك ده https://...»"
    lines = ["🔔 المراقبات النشطة حالياً:\n"]
    for r in rows:
        pr = f" | الحالي: {r['last_price']}" if r["last_price"] else ""
        tp = f" | الهدف: ≤{r['target_price']:g}" if r["target_price"] is not None else ""
        kw = f" | الشرط: {r['target_keyword']}" if r["target_keyword"] else ""
        auto = " | ⚡تقديم تلقائي" if r["auto_apply"] else ""
        lines.append(f"• [#{r['id']}] ({r['watch_mode'] or 'general'}) {r['label']}{pr}{tp}{kw}{auto}\n  {r['url']}")
    lines.append("\nلإيقاف مراقبة اكتب: «الغي مراقبة 1»")
    return "\n".join(lines)


async def cancel_watch_item(user_id: int, watch_id: int) -> str:
    await init_watchdog_table()
    db = await get_db()
    cur = await db.execute(
        "UPDATE web_watchdogs SET active = 0 WHERE id = ? AND user_id = ? AND active = 1",
        (watch_id, user_id),
    )
    await db.commit()
    return f"تم إيقاف المراقبة #{watch_id} ✅" if cur.rowcount > 0 else f"المراقبة #{watch_id} غير موجودة"


async def add_watch_item_by_name(
    user_id: int,
    chat_id: int,
    product_name: str,
    target_keyword: str = "",
    target_max_price: float | None = None,
) -> tuple[bool, str]:
    """Automatically search Egyptian stores for `product_name`, pick the cheapest/best URL, and watch it."""
    from features.price_hunter import _sync_hunt_prices

    clean_name = product_name.strip()
    if len(clean_name) < 2:
        return False, "اكتب اسم المنتج اللي عايزني أراقب سعره."
    try:
        offers = await asyncio.to_thread(_sync_hunt_prices, clean_name)
    except Exception as exc:
        return False, f"تعذر البحث عن المنتج للمراقبة: {exc}"
    if not offers:
        return False, f"ملقتش صفحة منتج واضحة لـ «{clean_name}» في المتاجر المصرية عشان أراقبها."
    best = offers[0]
    return await add_watch_item(
        user_id,
        chat_id,
        best["url"],
        label=f"{clean_name} ({best['store']})",
        target_keyword=target_keyword,
        target_max_price=target_max_price,
        watch_mode="price",
    )


_COMPLEX_GOAL_CUES: tuple[str, ...] = (
    "ملقتش",
    "ملقيتش",
    "محصلش",
    "غير كده",
    "الا لو",
    "إلا لو",
    "بلاش ",
    "متبعتش",
    "ماتبعتش",
    "ميزاني",
    "تقييم",
    "دولار",
    "$",
    "usd",
    "حضرلي",
    "حضّرلي",
    "عرض",
    "بروبوزال",
    "كارت الموافق",
    "بطاقه التاكيد",
    "خبراتي",
    "ملخص",
    "السوق",
    "تقرير",
    "تنبيهات فاضي",
    "لحد بكر",
    "لحد النهار",
    "الساعه",
    "الساعة",
)


def _is_complex_autonomous_goal_request(norm: str, clean_raw: str) -> bool:
    """Return True when a monitoring request has conditional/budget/rating/proposal/deadline clauses
    that MUST be understood by the full LLM + `manage_autonomous_goal`, NOT hijacked by regex fast-paths.
    Simple product price-drop watchdogs like 'راقب سعر ساعة سامسونج لو نزل تحت 10000' remain allowed."""
    low = (clean_raw or "").lower()
    if any(k in norm or k in low for k in _COMPLEX_GOAL_CUES):
        return True
    # Conditional 'لو ' / 'إذا ' on job/freelance monitoring (not simple price-drop 'لو نزل/وصل')
    is_simple_price_drop = any(k in norm for k in ("راقب سعر", "راقبلي سعر", "تابع سعر")) and any(
        p in norm for p in ("لو نزل", "لو سعره نزل", "لو وصل")
    )
    if not is_simple_price_drop and any(k in norm for k in ("لو ", "اذا ", "إذا ")):
        return True
    if len(clean_raw.strip()) > 95:
        return True
    if ("،" in clean_raw or "," in clean_raw) and len(clean_raw.split()) >= 11:
        return True
    return False


async def try_local_watchdog_command(
    user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    if norm in ("مراقباتي", "الروابط المراقبه", "وريني المراقبات"):
        await record_local_brain_hit(today_str)
        return await list_watch_items(user_id)

    m_cancel = re.match(r"^(?:الغي|وقف|امسح|احذف)\s+مراقبه\s+#?(\d+)$", norm)
    if m_cancel:
        await record_local_brain_hit(today_str)
        return await cancel_watch_item(user_id, int(m_cancel.group(1)))

    if any(clean_raw.strip().startswith(p) for p in ("راقب ", "راقبلي ", "تابع سعر ", "راقب سعر ", "تابع ")) or any(
        k in norm for k in ("راقبلي سعر", "راقب سعر", "تابع سعر")
    ):
        # Extract optional max price threshold like "تحت 45000" / "اقل من 1200"
        target_max_price: float | None = None
        m_max_p = re.search(
            r"(?:تحت|اقل من|أقل من|لحد|بحد اقصى|بحد أقصى|below|under)\s*(\d[\d,]*(?:\.\d+)?)",
            clean_raw,
            flags=re.IGNORECASE,
        )
        if m_max_p:
            target_max_price = _parse_price_num(m_max_p.group(1))

        # Extract optional event/availability trigger like "اول ما يتوفر ..." / "لو ظهر ..."
        target_kw = ""
        m_kw = re.search(
            r"(?:اول ما\s+(?:يتوفر|يظهر|ينزل|تظهر|يتاح)|أول ما\s+(?:يتوفر|يظهر|ينزل|تظهر|يتاح)|لما\s+(?:يتوفر|يظهر|ينزل))\s+(.+)$",
            clean_raw,
            flags=re.IGNORECASE,
        )
        if m_kw and target_max_price is None:
            target_kw = m_kw.group(1).strip(" .،")

        m_url = re.search(r"https?://\S+", clean_raw)
        if m_url:
            if _is_complex_autonomous_goal_request(norm, clean_raw):
                return None
            await record_local_brain_hit(today_str)
            is_job = any(w in norm for w in ("وظيف", "وظايف", "شغل", "فرص", "مستقل", "خمسات"))
            auto_flag = any(k in norm for k in ("من غير ما ترجعلي", "تلقائي", "تلقائيا", "قدم"))
            _, msg = await add_watch_item(
                user_id,
                chat_id,
                m_url.group(0),
                target_keyword=target_kw,
                target_max_price=target_max_price,
                watch_mode="job" if is_job else ("price" if target_max_price else "general"),
                auto_apply=auto_flag,
            )
            return msg

        # NEVER hijack nuanced/conditional/filtered autonomous goals into a canned simple radar reply!
        # Let the full LLM read the whole sentence and invoke `manage_autonomous_goal(action='create', ...)`.
        if _is_complex_autonomous_goal_request(norm, clean_raw):
            return None

        # If asking to monitor matching jobs WITHOUT URL (simple one-line radar toggle) -> Smart 8-Gate Radar
        if any(w in norm for w in ("وظيف", "وظايف", "شغل", "فرص", "مستقل", "خمسات", "ابوورك", "لينكدان", "انديد", "كفيل", "نفذلي", "فايفر")):
            from features.freelance_radar import _detect_platforms_from_text, subscribe_radar

            auto_flag = any(k in norm for k in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي", "تلقائيا", "قدم تلقائي", "ميرجعليش"))
            plats = _detect_platforms_from_text(norm, clean_raw)
            kws = re.sub(
                r"^(?:راقبلي|راقب|تابع)\s+(?:وظايف|وظائف|فرص|شغل)?\s*(?:مناسبه|مناسبة)?\s*(?:في|على|عن|لـ?)?\s*",
                "",
                clean_raw.strip(),
                flags=re.IGNORECASE,
            ).strip()
            for tok in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي", "تلقائيا", "ميرجعليش"):
                kws = kws.replace(tok, "").strip(" ،,-")
            await subscribe_radar(user_id, chat_id, keywords=kws, platforms=plats, auto_apply=auto_flag)
            await record_local_brain_hit(today_str)
            scope_txt = "على كل المواقع المناسبة" if plats == "all" else f"على ({plats})"
            mode_txt = "⚡ والتقديم التلقائي مفعل بدون رجوع إليك!" if auto_flag else "وسأبلغك فور وجود فرصة قوية مطابقة للـ 8 بوابات!"
            return f"🎯 فعلتلك رادار الفرص والوظائف الذكي {scope_txt} {mode_txt}"

        # No URL provided -> extract product name cleanly (stripping price clause)
        prod = re.sub(r"^(?:راقبلي|راقب|تابع)\s+(?:سعر\s+)?", "", clean_raw.strip(), flags=re.IGNORECASE)
        prod = re.sub(
            r"(?:لو|لما|عندما)\s+(?:نزل|ينزل|سعره\s+نزل|وصل).*$",
            "",
            prod,
            flags=re.IGNORECASE,
        )
        prod = re.sub(
            r"(?:تحت|اقل من|أقل من|لحد|below|under)\s*\d[\d,]*(?:\.\d+)?.*$",
            "",
            prod,
            flags=re.IGNORECASE,
        ).strip(" ،,-")
        if len(prod) >= 2:
            await record_local_brain_hit(today_str)
            _, msg = await add_watch_item_by_name(
                user_id,
                chat_id,
                prod,
                target_keyword=target_kw,
                target_max_price=target_max_price,
            )
            return msg
    return None


async def _run_watchdog_checks(bot: Bot) -> None:
    await init_watchdog_table()
    db = await get_db()
    rows = await (await db.execute("SELECT * FROM web_watchdogs WHERE active = 1 LIMIT 100")).fetchall()
    for raw_r in rows:
        r = dict(raw_r)
        try:
            title, new_sig, new_price, body_text, links = await _fetch_page_with_phone_fallback(
                int(r["user_id"]), r["url"]
            )
            kw = (r.get("target_keyword") or "").strip()
            kw_terms = _split_keyword_terms(kw)
            target_price = r.get("target_price")
            watch_mode = (r.get("watch_mode") or "general").strip().lower()
            auto_apply = bool(r.get("auto_apply"))
            prev_kw_hit = bool(r.get("last_keyword_hit"))

            hay = f"{title}\n{body_text}".lower()
            matched_terms = [t for t in kw_terms if t.lower() in hay]
            kw_hit_now = bool(matched_terms) if kw_terms else False

            old_val = _parse_price_num(r.get("last_price"))
            new_val = _parse_price_num(new_price)

            triggered = False
            detail = ""
            job_pkgs: list[dict[str, Any]] = []

            # 1) Exact Target Max Price threshold check
            if target_price is not None:
                tp = float(target_price)
                if new_val is not None and new_val <= tp:
                    already_under = old_val is not None and old_val <= tp
                    if not already_under or (old_val is not None and new_val < old_val):
                        triggered = True
                        detail = (
                            f"🔥 السعر نزل للهدف المطلوب ({new_price} ≤ {tp:g})!"
                            + (f" (كان {r['last_price']})" if r.get("last_price") else "")
                        )

            # 2) Specific Keyword / Event / Job condition trigger
            elif kw_terms:
                if kw_hit_now and (not prev_kw_hit or new_sig != r["last_signature"]):
                    if watch_mode == "job":
                        from features.freelance_radar import prepare_validated_radar_package

                        for proj in _extract_job_candidates(r, title, body_text, links, kw_terms, limit=4):
                            pkg = await prepare_validated_radar_package(
                                int(r["user_id"]),
                                proj,
                                keywords=kw_terms,
                                min_score=65,
                                for_auto_apply=auto_apply,
                            )
                            if pkg is None and auto_apply:
                                pkg = await prepare_validated_radar_package(
                                    int(r["user_id"]), proj, keywords=kw_terms, min_score=65, for_auto_apply=False
                                )
                            if pkg is not None:
                                job_pkgs.append(pkg)
                                if len(job_pkgs) >= 2:
                                    break
                        if job_pkgs:
                            triggered = True
                            detail = f"🎯 ظهرت وظيفة/فرصة مطابقة للشرط ({', '.join(matched_terms[:3])}) واجتازت الـ 8 بوابات!"
                    else:
                        triggered = True
                        detail = f"🎯 الشرط المنتظر اتحقق على الصفحة! تم رصد: «{', '.join(matched_terms[:3])}»"

            # 3) Job-board monitoring mode without fixed keyword
            elif watch_mode == "job":
                if new_sig != r["last_signature"]:
                    from features.freelance_radar import prepare_validated_radar_package

                    for proj in _extract_job_candidates(r, title, body_text, links, [], limit=4):
                        pkg = await prepare_validated_radar_package(
                            int(r["user_id"]),
                            proj,
                            keywords=[],
                            min_score=70,
                            for_auto_apply=auto_apply,
                        )
                        if pkg is not None:
                            job_pkgs.append(pkg)
                            if len(job_pkgs) >= 2:
                                break
                    if job_pkgs:
                        triggered = True
                        detail = "🎯 ظهرت فرصة/وظيفة جديدة متوافقة مع مهاراتك واجتازت الـ 8 بوابات!"

            # 4) General price or page-change monitoring
            else:
                if r.get("last_price") and new_price and new_price != r["last_price"]:
                    triggered = True
                    detail = f"💰 السعر اتغير من {r['last_price']} إلى {new_price}!"
                elif not r.get("last_price") and new_sig != r["last_signature"]:
                    triggered = True
                    detail = "📄 محتوى الصفحة اتحدث دلوقتي!"

            # Always persist latest state (even if keyword disappeared or content updated quietly)
            new_kw_flag = 1 if kw_hit_now else 0
            if (
                new_sig != r["last_signature"]
                or (new_price and new_price != r.get("last_price"))
                or new_kw_flag != int(r.get("last_keyword_hit") or 0)
            ):
                await db.execute(
                    "UPDATE web_watchdogs SET last_signature = ?, last_price = ?, last_keyword_hit = ? WHERE id = ?",
                    (new_sig, new_price or r.get("last_price") or "", new_kw_flag, r["id"]),
                )
                await db.commit()

            if triggered:
                if job_pkgs:
                    from features.freelance_radar import _format_radar_opportunity_text, _try_autopilot_submit

                    for job_pkg in job_pkgs:
                        if auto_apply:
                            auto_ok, reason = await _try_autopilot_submit(bot, int(r["user_id"]), int(r["chat_id"]), job_pkg)
                            if auto_ok:
                                continue
                            extra_note = f"⚠️ تعذر التقديم التلقائي ({reason[:80]}) — جهزتهالك للمراجعة بضغطة واحدة:"
                        else:
                            extra_note = f"🔔 تنبيه مراقبة #{r['id']}: {detail}"

                        pid = job_pkg["project"]["id"]
                        kb = InlineKeyboardMarkup(
                            inline_keyboard=[
                                [InlineKeyboardButton(text="🚀 راجع وقدّم بضغطة واحدة", callback_data=f"fr_apply:{pid}")],
                                [
                                    InlineKeyboardButton(text="✍️ نص العرض", callback_data=f"fr_prop:{pid}"),
                                    InlineKeyboardButton(text="🔗 فتح الفرصة", url=job_pkg["project"]["url"]),
                                ],
                            ]
                        )
                        await bot.send_message(
                            chat_id=r["chat_id"],
                            text=_format_radar_opportunity_text(job_pkg, autopilot_note=extra_note),
                            reply_markup=kb,
                        )
                else:
                    alert_txt = (
                        f"🚨 تحقق شرط المراقبة اللي طلبته (#{r['id']}):\n"
                        f"«{r['label']}»\n"
                        f"{detail}\n"
                        f"🔗 {r['url']}"
                    )
                    await bot.send_message(chat_id=r["chat_id"], text=alert_txt)

                if await get_paired_device(r["user_id"]):
                    await send_command_to_phone(
                        r["user_id"],
                        "tts",
                        {"text": f"تنبيه من اعملي: تحقق شرط مراقبة {r['label']}"},
                        timeout_sec=5.0,
                    )
        except Exception:
            logging.debug("Watchdog check skipped for #%s", r.get("id"))
        from core.web_hygiene import compute_jittered_delay

        await asyncio.sleep(compute_jittered_delay(0.8, 0.35))


def register_watchdog_job(scheduler, bot: Bot) -> None:
    scheduler.add_job(
        _run_watchdog_checks,
        trigger=IntervalTrigger(minutes=15, jitter=180),
        args=[bot],
        id="web_price_watchdog",
        replace_existing=True,
    )
