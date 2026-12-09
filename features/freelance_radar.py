"""Smart 8-Gate Mostaql & Khamsat Freelance Project Radar + Optional Auto-Apply Autopilot.

Monitors public Mostaql projects and Khamsat service requests in the background,
runs every candidate through A3MELY's 8 permanent quality gates (Workflow Read Gate,
Duplicate Prevention, Project Matcher against real Skills Profile, Risk Analyzer,
Fair Price & Duration Estimator, and Anti-Fabrication Proposal Validator), and:
- In default Alert Mode (`auto_apply=0`): notifies ONLY for strong viable opportunities,
  ready for 1-Tap Confirmation Card review (`fr_apply:<id>`) or 1-tap copyable draft (`fr_prop:<id>`).
- In explicit Autopilot Mode (`auto_apply=1`): when ALL 8 gates pass with a strong match (>=75%)
  and low risk on a paired phone, submits directly in the background without asking first!
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

import requests
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger
from bs4 import BeautifulSoup

from core.brain_backup import backup_db_snapshot
from core.db import get_db, record_local_brain_hit
from core.groq_client import groq_chat_sync
from core.web_session_memory import record_browsed_output, record_read_page_snapshot

_MOSTAQL_URL = "https://mostaql.com/projects"
_KHAMSAT_URL = "https://khamsat.com/community/requests"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_PROJECT_CACHE: dict[str, dict[str, Any]] = {}


async def init_freelance_radar_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_subs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            last_seen_ids TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            platforms TEXT DEFAULT 'mostaql,khamsat',
            auto_apply INTEGER DEFAULT 0,
            min_match_score INTEGER DEFAULT 70,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_ddl in (
        "ALTER TABLE freelance_radar_subs ADD COLUMN platforms TEXT DEFAULT 'mostaql,khamsat'",
        "ALTER TABLE freelance_radar_subs ADD COLUMN auto_apply INTEGER DEFAULT 0",
        "ALTER TABLE freelance_radar_subs ADD COLUMN min_match_score INTEGER DEFAULT 70",
    ):
        try:
            await db.execute(col_ddl)
        except Exception:
            pass

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_items (
            item_id TEXT PRIMARY KEY,
            platform TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            body_text TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _cache_project_item(item: dict[str, Any]) -> None:
    pid = str(item["id"])
    _PROJECT_CACHE[pid] = item
    # Also support bare numeric ID aliases so legacy `fr_prop:12345` still resolves
    bare = pid.split(":", 1)[-1]
    if bare and bare not in _PROJECT_CACHE:
        _PROJECT_CACHE[bare] = item


async def _persist_radar_item(item: dict[str, Any], body_text: str = "") -> None:
    _cache_project_item(item)
    try:
        await init_freelance_radar_table()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO freelance_radar_items (item_id, platform, url, title, body_text)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                body_text = CASE WHEN excluded.body_text != '' THEN excluded.body_text ELSE freelance_radar_items.body_text END,
                title = excluded.title
            """,
            (
                str(item["id"])[:64],
                str(item.get("platform") or "Mostaql")[:24],
                str(item["url"])[:500],
                str(item["title"])[:200],
                (body_text or item.get("snippet") or "")[:6000],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed saving radar item", exc_info=True)


async def _load_radar_item(pid: str) -> dict[str, Any] | None:
    if pid in _PROJECT_CACHE:
        return _PROJECT_CACHE[pid]
    try:
        await init_freelance_radar_table()
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT item_id, platform, url, title, body_text FROM freelance_radar_items WHERE item_id = ? OR item_id LIKE ? LIMIT 1",
                (pid, f"%:{pid}"),
            )
        ).fetchone()
        if row:
            item = {
                "id": str(row["item_id"]),
                "platform": str(row["platform"]),
                "url": str(row["url"]),
                "title": str(row["title"]),
                "snippet": str(row["body_text"] or row["title"])[:350],
                "full_text": str(row["body_text"] or row["title"]),
            }
            _cache_project_item(item)
            return item
    except Exception:
        pass
    return None


def _fetch_mostaql_projects_sync(limit: int = 12) -> list[dict[str, Any]]:
    """Fetch latest public projects from Mostaql."""
    try:
        r = requests.get(_MOSTAQL_URL, headers=_HEADERS, timeout=12)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        projects: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in soup.select("h2 a[href*='/project/']"):
            href = (a.get("href") or "").strip()
            title = a.get_text(" ", strip=True)
            m = re.search(r"/project/(\d+)", href)
            if not m or m.group(1) in seen or not title:
                continue
            raw_pid = m.group(1)
            seen.add(raw_pid)
            url = href if href.startswith("http") else f"https://mostaql.com{href}"
            row = a.find_parent("tr") or a.find_parent("div")
            snippet = row.get_text(" ", strip=True)[:320] if row else title
            item = {
                "id": f"m_{raw_pid}",
                "raw_id": raw_pid,
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": title,
                "url": url,
                "snippet": snippet,
            }
            _cache_project_item(item)
            _PROJECT_CACHE[raw_pid] = item
            projects.append(item)
            if len(projects) >= limit:
                break
        return projects
    except Exception:
        logging.debug("Mostaql public feed fetch failed")
        return []


def _fetch_khamsat_requests_sync(limit: int = 12) -> list[dict[str, Any]]:
    """Fetch latest public project/service requests from Khamsat Community Requests."""
    try:
        r = requests.get(_KHAMSAT_URL, headers=_HEADERS, timeout=12)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/community/requests/']"):
            href = (a.get("href") or "").strip()
            title = a.get_text(" ", strip=True)
            m = re.search(r"/community/requests/(\d+)", href)
            if not m or m.group(1) in seen or len(title) < 6:
                continue
            raw_rid = m.group(1)
            seen.add(raw_rid)
            url = href if href.startswith("http") else f"https://khamsat.com{href}"
            row = a.find_parent("tr") or a.find_parent("div")
            snippet = row.get_text(" ", strip=True)[:320] if row else title
            item = {
                "id": f"k_{raw_rid}",
                "raw_id": raw_rid,
                "platform": "Khamsat",
                "platform_ar": "خمسات",
                "title": title,
                "url": url,
                "snippet": snippet,
            }
            _cache_project_item(item)
            items.append(item)
            if len(items) >= limit:
                break
        return items
    except Exception:
        logging.debug("Khamsat public feed fetch failed")
        return []


def _fetch_all_platform_feeds_sync(platforms: str = "mostaql,khamsat", limit_per_site: int = 10) -> list[dict[str, Any]]:
    plats = {p.strip().lower() for p in (platforms or "mostaql,khamsat").split(",") if p.strip()}
    combined: list[dict[str, Any]] = []
    if "mostaql" in plats or "مستقل" in plats:
        combined.extend(_fetch_mostaql_projects_sync(limit=limit_per_site))
    if "khamsat" in plats or "خمسات" in plats:
        combined.extend(_fetch_khamsat_requests_sync(limit=limit_per_site))
    return combined


def _fetch_project_full_details_sync(url: str, fallback_text: str = "") -> str:
    """Fetch clean full project description & budget/duration metadata for Gate 2 (Workflow Read Gate)."""
    try:
        r = requests.get(url, headers=_HEADERS, timeout=10)
        if not r.ok:
            return fallback_text
        soup = BeautifulSoup(r.text[:250_000], "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
            tag.decompose()
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        text = "\n".join(ln.strip() for ln in soup.get_text(separator="\n").splitlines() if ln.strip())
        if len(text) < 40:
            return fallback_text
        return f"URL: {url}\nTITLE: {title}\n\nTEXT:\n{text[:4500]}"
    except Exception:
        return fallback_text


def _matches_keywords(project: dict[str, Any], keywords: list[str]) -> bool:
    if not keywords:
        return True
    hay = f"{project.get('title', '')} {project.get('snippet', '')} {project.get('full_text', '')}".lower()
    return any(kw.lower() in hay for kw in keywords)


def passes_radar_quality_filter(
    ev: dict[str, Any],
    keywords: list[str] | None = None,
    project: dict[str, Any] | None = None,
    min_score: int = 70,
    for_auto_apply: bool = False,
) -> tuple[bool, str]:
    """Enforce strict multi-gate quality threshold so Radar NEVER notifies on weak/scam/duplicate jobs."""
    if ev.get("duplicate"):
        return False, "duplicate"

    risk = ev.get("risk") or {}
    risk_level = risk.get("level", "low")
    if risk_level == "high":
        return False, "high_risk"
    if for_auto_apply and risk_level != "low":
        return False, f"autopilot_requires_low_risk:{risk_level}"

    match = ev.get("match") or {}
    profile = ev.get("profile") or {}
    score = match.get("score")

    if profile.get("has_profile") and score is not None:
        effective_min = max(75, int(min_score)) if for_auto_apply else int(min_score)
        if int(score) < effective_min:
            return False, f"low_match:{score}<{effective_min}"
    else:
        if for_auto_apply:
            return False, "autopilot_requires_verified_profile"
        if keywords and project and not _matches_keywords(project, keywords):
            return False, "keyword_mismatch"

    return True, "ok"


def _generate_proposal_sync(
    project: dict[str, Any],
    profile: dict[str, Any] | None = None,
    estimate: dict[str, Any] | None = None,
) -> str:
    prof = profile or {}
    smart = prof.get("smart_profile") or {}
    known_skills = ", ".join(sorted(prof.get("known_skills") or set())) or smart.get("skills", "")
    portfolio_url = smart.get("portfolio_url", "")
    role_title = smart.get("role_title", "")
    plat_ar = project.get("platform_ar") or ("خمسات" if project.get("platform") == "Khamsat" else "مستقل")
    est_hint = f"\nالتقدير المقترح: {estimate.get('summary_ar', '')}" if estimate else ""

    if prof.get("has_profile"):
        profile_block = (
            f"\nبيانات المستخدم الحقيقية (التزم بها فقط ولا تخترع أي مهارة أو سنوات خبرة غير موجودة هنا):\n"
            f"- المجال: {role_title or 'غير محدد'}\n"
            f"- المهارات الحقيقية: {known_skills or 'غير محددة'}\n"
            f"- رابط الأعمال: {portfolio_url or 'لا يوجد رابط محفوظ — لا تكتب أي رابط وهمي أو أقواس [رابط]'}\n"
        )
    else:
        profile_block = "\nملاحظة: لا تخترع سنوات خبرة أو أعمال سابقة أو روابط وهمية أو أقواس مثل [رابط معرض أعمالك].\n"

    desc = (project.get("full_text") or project.get("snippet") or "")[:900]
    prompt = (
        f"اكتب عرض عمل (Proposal) احترافي وصادق باللغة العربية الواضحة لمشروع على موقع {plat_ar}:\n"
        f"عنوان المشروع: {project['title']}\n"
        f"تفاصيل المشروع: {desc}{est_hint}\n"
        f"{profile_block}\n"
        "القواعد الصارمة:\n"
        "• ابدأ بتحية مهنية وإظهار فهمك الدقيق للمطلوب.\n"
        "• اذكر خطة تنفيذ واضحة من 3 خطوات عملية.\n"
        "• استخدم فقط المهارات الحقيقية المذكورة أعلاه، وممنوع تماماً اختلاق خبرات أو سنوات خبرة أو روابط غير موجودة.\n"
        "• اختم بدعوة لطيفة للتواصل وتحديد التفاصيل.\n"
        "• بدون علامات ** أو مقدمات خارج العرض (اكتب نص العرض الجاهز مباشرة)."
    )
    out = groq_chat_sync(
        prompt,
        system_prompt="You are an honest, top-rated Arab freelance proposal writer who never fabricates experience.",
        temperature=0.3,
        max_tokens=800,
    )
    if out:
        return out.replace("**", "").strip()
    skills_tail = f" باستخدام خبرتي في {known_skills}" if known_skills else ""
    return (
        f"مرحباً،\nاطلعت على تفاصيل مشروع «{project['title']}» ومستعد لتنفيذه{skills_tail} بأعلى جودة وفي الوقت المحدد.\n"
        "سأعمل على تقسيم التنفيذ إلى 3 مراحل واضحة: تحليل المتطلبات، بناء وتطوير الحل بشكل منظم، ثم الاختبار والتسليم النهائي.\n"
        "يسعدني تواصلك لمناقشة التفاصيل والبدء فوراً."
    )


def _build_platform_fields_json(
    platform: str,
    proposal: str,
    rec_cost: int | str,
    rec_days: int | str,
) -> tuple[str, str]:
    """Return `(fields_json, submit_button_text)` tailored for Mostaql or Khamsat."""
    if str(platform).lower() == "khamsat":
        fields = [
            {
                "target": 'textarea[name="content"], textarea[name="details"], textarea',
                "label": "تفاصيل العرض",
                "value": proposal,
            },
        ]
        return json.dumps(fields, ensure_ascii=False), "أضف تعليق"
    fields = [
        {"target": 'input[name="period"]', "label": "مدة التنفيذ (بالأيام)", "value": str(rec_days)},
        {"target": 'input[name="cost"]', "label": "القيمة / الميزانية", "value": str(rec_cost)},
        {"target": 'textarea[name="details"]', "label": "تفاصيل العرض", "value": proposal},
    ]
    return json.dumps(fields, ensure_ascii=False), "أضف عرضك"


async def prepare_validated_radar_package(
    user_id: int,
    proj: dict[str, Any],
    *,
    keywords: list[str] | None = None,
    min_score: int = 70,
    for_auto_apply: bool = False,
) -> dict[str, Any] | None:
    """Run ALL 8 permanent gates on a Radar item and prepare proposal + form payload if it passes."""
    from features.job_apply_engine import (
        evaluate_project_for_user,
        validate_proposal_against_profile,
    )

    full_body = str(proj.get("full_text") or "").strip()
    if len(full_body) < 80:
        full_body = await asyncio.to_thread(_fetch_project_full_details_sync, proj["url"], proj.get("snippet", ""))
        proj["full_text"] = full_body

    # Satisfy Gate 2 (Workflow Read Gate) & persist snapshot/links in SQLite
    raw_doc = full_body if full_body.startswith("URL:") else f"URL: {proj['url']}\nTITLE: {proj['title']}\n\nTEXT:\n{full_body}"
    record_read_page_snapshot(user_id, proj["url"], raw_doc)
    record_browsed_output(user_id, proj["url"], raw_doc)
    await _persist_radar_item(proj, body_text=full_body)

    ev = await evaluate_project_for_user(user_id, proj["url"], full_body, project_title=proj["title"])
    ok_gate, reject_reason = passes_radar_quality_filter(
        ev,
        keywords=keywords,
        project=proj,
        min_score=min_score,
        for_auto_apply=for_auto_apply,
    )
    if not ok_gate:
        logging.debug("Radar filtered out %s (%s)", proj["url"], reject_reason)
        return None

    proposal = await asyncio.to_thread(_generate_proposal_sync, proj, ev["profile"], ev["estimate"])
    rec_cost = str(ev["estimate"].get("recommended_cost") or 50)
    rec_days = str(ev["estimate"].get("recommended_days") or 3)
    val = validate_proposal_against_profile(
        proposal_text=proposal,
        profile=ev["profile"],
        project_text=full_body,
        proposed_cost=rec_cost,
        proposed_days=rec_days,
        estimate=ev["estimate"],
    )
    if not val["ok"]:
        logging.debug("Radar proposal rejected by anti-fabrication guard: %s", val["blocking_issues"])
        return None

    fields_json, click_text = _build_platform_fields_json(proj.get("platform", "Mostaql"), proposal, rec_cost, rec_days)
    return {
        "project": proj,
        "ev": ev,
        "proposal": proposal,
        "rec_cost": rec_cost,
        "rec_days": rec_days,
        "fields_json": fields_json,
        "click_text": click_text,
        "warnings": val.get("warnings") or [],
    }


def _format_radar_opportunity_text(pkg: dict[str, Any], autopilot_note: str = "") -> str:
    p = pkg["project"]
    ev = pkg["ev"]
    m = ev["match"]
    r = ev["risk"]
    est = ev["estimate"]
    plat_ar = p.get("platform_ar") or ("خمسات" if p.get("platform") == "Khamsat" else "مستقل")
    matched = ", ".join(m["matched_skills"][:4]) or "متوافق مع تخصصك"
    risk_line = f"\n• تنبيه: {r['risks'][0]}" if r.get("risks") else ""
    head = autopilot_note or f"🎯 فرصة فريلانس قوية على {plat_ar} اجتازت الفحص بالـ 8 بوابات!"
    return (
        f"{head}\n\n"
        f"📌 {p['title']}\n"
        f"• التوافق: {m['label_ar']} ({matched})\n"
        f"• الحجم والمخاطر: {est['scope_ar']} • مخاطرة {r['label_ar']}{risk_line}\n"
        f"• التقدير العادل: {est['summary_ar']} (المقترح: {pkg['rec_cost']} {est['currency']} / {pkg['rec_days']} يوم)"
    )


async def generate_proposal_for_project_id(pid: str, user_id: int = 0) -> str:
    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ بيانات المشروع ده انتهت صلاحيتها، ابعت «ابحث عن فرص فريلانس» لتحديث القائمة."
    profile = None
    header_extra = ""
    if user_id:
        from features.job_apply_engine import check_duplicate_application, evaluate_project_for_user

        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على مشروع ({proj['title']}) بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار تلقائياً."
        full_body = str(proj.get("full_text") or proj.get("snippet") or "")
        ev = await evaluate_project_for_user(user_id, proj["url"], full_body, project_title=proj["title"])
        profile = ev["profile"]
        header_extra = (
            f"📊 التوافق: {ev['match']['label_ar']} | الحجم: {ev['estimate']['scope_ar']} | "
            f"المخاطر: {ev['risk']['label_ar']} | التقدير: {ev['estimate']['summary_ar']}\n\n"
        )
    proposal = await asyncio.to_thread(_generate_proposal_sync, proj, profile)
    return f"✍️ عرض جاهز لمشروع ({proj['title']}):\n{header_extra}{proposal}"


async def open_one_tap_apply_card(bot: Bot | None, user_id: int, chat_id: int, pid: str) -> str:
    """Create the interactive 1-Tap Confirm/Edit/Cancel card for a Radar opportunity (enforcing all 8 gates)."""
    from core.action_confirm import create_pending_confirmation, render_confirmation_preview
    from features.job_apply_engine import run_pre_apply_gates

    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ الفرصة دي مبقتش متاحة في القائمة، اطلب مني أفحص الفرص الجديدة تاني."

    pkg = await prepare_validated_radar_package(user_id, proj, min_score=45, for_auto_apply=False)
    if not pkg:
        # Even if score is weak or duplicate, run_pre_apply_gates or explain cleanly
        from features.job_apply_engine import check_duplicate_application

        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على مشروع «{proj['title']}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار."
        return f"⚠️ الفرصة «{proj['title']}» لم تجتز بوابات الملاءمة والأمان بعد فحص التفاصيل الكاملة."

    allowed, block_msg, job_meta = await run_pre_apply_gates(
        user_id=user_id,
        url=proj["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
    )
    if not allowed:
        return block_msg

    payload = {
        "url": proj["url"],
        "fields_json": pkg["fields_json"],
        "click_text": pkg["click_text"],
        **job_meta,
    }
    preview = render_confirmation_preview("web_interact", payload)
    if bot is not None:
        _, status = await create_pending_confirmation(
            bot,
            user_id,
            chat_id,
            action_type="web_interact",
            payload=payload,
            preview_text=preview,
        )
        return status
    return preview


async def _try_autopilot_submit(bot: Bot, user_id: int, chat_id: int, pkg: dict[str, Any]) -> tuple[bool, str]:
    """Execute autonomous background job submission without user confirmation when Autopilot is enabled."""
    from core.action_confirm import _execute_web_interact_with_self_healing
    from features.job_apply_engine import run_pre_apply_gates
    from phone.android_bridge import get_paired_device, send_command_to_phone

    p = pkg["project"]
    ev = pkg["ev"]
    dev = await get_paired_device(user_id)
    if not dev:
        return False, "الموبايل مش مربوط حالياً — بعتلك الفرصة جاهزة على المراجعة بضغطة واحدة."

    allowed, block_msg, job_meta = await run_pre_apply_gates(
        user_id=user_id,
        url=p["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
    )
    if not allowed:
        return False, block_msg

    ok, result_html = await _execute_web_interact_with_self_healing(
        user_id=user_id,
        raw_url=p["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
        send_fn=send_command_to_phone,
        job_apply=bool(job_meta.get("job_apply", True)),
        job_assessment=job_meta.get("job_assessment"),
    )
    if ok:
        msg = (
            f"⚡ <b>تم التقديم التلقائي بنجاح بدون الرجوع إليك!</b>\n\n"
            f"📌 {p['title']}\n"
            f"• التوافق: {ev['match']['label_ar']} | المخاطر: {ev['risk']['label_ar']}\n"
            f"• السعر والمدة: {pkg['rec_cost']} {ev['estimate']['currency']} • {pkg['rec_days']} يوم\n\n"
            f"{result_html}"
        )
        await bot.send_message(chat_id=chat_id, text=msg, parse_mode="HTML", disable_web_page_preview=True)
        return True, result_html

    # Honest fallback: never pretend submission worked if CAPTCHA / login / timeout happened
    return False, result_html


async def subscribe_radar(
    user_id: int,
    chat_id: int,
    keywords: str = "",
    platforms: str = "mostaql,khamsat",
    auto_apply: bool = False,
    min_match_score: int = 70,
) -> None:
    await init_freelance_radar_table()
    clean_kw = keywords.strip()
    if not clean_kw:
        from features.job_apply_engine import load_user_skills_profile

        prof = await load_user_skills_profile(user_id)
        if prof.get("known_skills"):
            clean_kw = ", ".join(sorted(prof["known_skills"])[:8])
    db = await get_db()
    await db.execute(
        """
        INSERT INTO freelance_radar_subs
            (user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score)
        VALUES (?, ?, ?, 1, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id=excluded.chat_id,
            keywords=CASE WHEN excluded.keywords != '' THEN excluded.keywords ELSE freelance_radar_subs.keywords END,
            active=1,
            platforms=excluded.platforms,
            auto_apply=excluded.auto_apply,
            min_match_score=excluded.min_match_score
        """,
        (user_id, chat_id, clean_kw, platforms, 1 if auto_apply else 0, int(min_match_score)),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass


async def set_radar_auto_apply(user_id: int, enabled: bool) -> bool:
    await init_freelance_radar_table()
    db = await get_db()
    cur = await db.execute(
        "UPDATE freelance_radar_subs SET auto_apply = ?, active = 1 WHERE user_id = ?",
        (1 if enabled else 0, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def get_radar_status(user_id: int) -> dict[str, Any] | None:
    await init_freelance_radar_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score FROM freelance_radar_subs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    return dict(row) if row else None


async def stop_radar(user_id: int) -> None:
    await init_freelance_radar_table()
    db = await get_db()
    await db.execute("UPDATE freelance_radar_subs SET active=0 WHERE user_id=?", (user_id,))
    await db.commit()


async def run_freelance_radar_scan(
    bot: Bot,
    *,
    target_user_id: int | None = None,
    send_empty_notice: bool = False,
) -> int:
    """Scan Mostaql + Khamsat, run 8-gate evaluation on unseen projects, and alert/auto-apply."""
    await init_freelance_radar_table()
    db = await get_db()
    if target_user_id is not None:
        cur = await db.execute(
            "SELECT user_id, chat_id, keywords, last_seen_ids, platforms, auto_apply, min_match_score "
            "FROM freelance_radar_subs WHERE user_id = ?",
            (target_user_id,),
        )
    else:
        cur = await db.execute(
            "SELECT user_id, chat_id, keywords, last_seen_ids, platforms, auto_apply, min_match_score "
            "FROM freelance_radar_subs WHERE active = 1"
        )
    subs = await cur.fetchall()
    if not subs:
        return 0

    all_projects = await asyncio.to_thread(_fetch_all_platform_feeds_sync, "mostaql,khamsat", 12)
    if not all_projects:
        return 0

    total_notified = 0
    for s in subs:
        uid = int(s["user_id"])
        chat_id = int(s["chat_id"])
        plats = {p.strip().lower() for p in str(s["platforms"] or "mostaql,khamsat").split(",") if p.strip()}
        auto_apply = bool(s["auto_apply"])
        min_score = int(s["min_match_score"] or 70)
        kws = [k.strip() for k in re.split(r"[,،\s]+", str(s["keywords"] or "")) if len(k.strip()) >= 2]
        seen = {x for x in str(s["last_seen_ids"] or "").split(",") if x}
        new_seen = set(seen)
        sent_count = 0

        for p in all_projects:
            if p["platform"].lower() not in plats:
                continue
            if p["id"] in seen or p.get("raw_id") in seen:
                continue
            new_seen.add(p["id"])

            # Quick keyword pre-screen only if profile missing or explicit keywords supplied
            pkg = await prepare_validated_radar_package(
                uid,
                p,
                keywords=kws,
                min_score=min_score,
                for_auto_apply=auto_apply,
            )
            # If autopilot strict low-risk check filtered a strong medium-risk match, still allow normal 1-tap alert!
            if pkg is None and auto_apply:
                pkg = await prepare_validated_radar_package(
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
            text="🔎 فحصت أحدث الفرص على مستقل وخمسات بالـ 8 بوابات، ومفيش فرص جديدة قوية تطابق مهاراتك دلوقتي (استبعدت الضعيف والمكرر وعالي المخاطرة).",
        )
    return total_notified


def register_freelance_radar_job(scheduler, bot: Bot) -> None:
    """Check Mostaql & Khamsat every 10 minutes with 8-gate filtering + optional Autopilot."""

    async def _radar_tick() -> None:
        await run_freelance_radar_scan(bot)

    scheduler.add_job(_radar_tick, trigger=IntervalTrigger(minutes=10), id="mostaql_radar_tick", replace_existing=True)


async def try_local_freelance_radar(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    if any(k in norm for k in ("وقف رادار مستقل", "ايقاف رادار مستقل", "الغي رادار مستقل", "وقف رادار الفريلانس", "ايقاف رادار الفريلانس", "الغي رادار الفريلانس")):
        await stop_radar(user_id)
        await record_local_brain_hit(today_str)
        return "🛑 تم إيقاف رادار الفريلانس بنجاح."

    if any(k in norm for k in ("وقف التقديم التلقائي", "الغي التقديم التلقائي", "ارجعلي قبل التقديم")):
        updated = await set_radar_auto_apply(user_id, False)
        await record_local_brain_hit(today_str)
        return (
            "🛑 تم إيقاف التقديم التلقائي — هبعتلك الفرص القوية تراجعها بضغطة واحدة الأول."
            if updated
            else "ℹ️ الرادار غير مفعل حالياً — تقدر تشغله عبر «شغل رادار الفريلانس»."
        )

    auto_flag = any(
        k in norm
        for k in ("من غير ما ترجعلي", "بدون ما ترجعلي", "متسألنيش", "تقديم تلقائي", "قدم تلقائي", "تلقائيا")
    )

    m = re.search(r"رادار\s+(?:مستقل(?:\s+وخمسات)?|خمسات|الفريلانس)\s*[:،,-]?\s*(.*)", clean_raw.strip())
    if m or any(k in norm for k in ("شغل رادار الفريلانس", "فعل رادار الفريلانس", "شغل رادار مستقل", "فعل رادار مستقل", "فعل رادار خمسات")):
        kws = (m.group(1).strip() if m else "")
        for strip_tok in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي", "تلقائيا"):
            kws = kws.replace(strip_tok, "").strip(" ،,-")
        plats = "khamsat" if ("خمسات" in norm and "مستقل" not in norm and "فريلانس" not in norm) else "mostaql,khamsat"
        await subscribe_radar(user_id, chat_id, keywords=kws, platforms=plats, auto_apply=auto_flag)
        await record_local_brain_hit(today_str)
        mode_msg = (
            "⚡ التقديم التلقائي مفعل: لو لقيت فرصة مناسبة (>=75٪) ومخاطرتها منخفضة هقدم عليها تلقائي بدون ما أرجعلك!"
            if auto_flag
            else "🚀 نظام الفحص بالـ 8 بوابات مفعل: هبعتلك الفرص القوية فقط جاهزة للمراجعة والتقديم بضغطة واحدة!"
        )
        return (
            f"🎯 تم تفعيل رادار الفريلانس الذكي ({plats})!\n"
            f"{mode_msg}"
        )

    if any(k in norm for k in ("مشاريع مستقل", "هات مشاريع مستقل", "شغل مستقل", "فرص الفريلانس", "طلبات خمسات")) or (
        ("مستقل" in norm or "خمسات" in norm or "فريلانس" in norm)
        and any(w in norm for w in ("وظايف", "وظائف", "مشاريع", "فرص", "شغل"))
    ):
        await record_local_brain_hit(today_str)
        projects = await asyncio.to_thread(_fetch_all_platform_feeds_sync, "mostaql,khamsat", 5)
        if not projects:
            return "⚠️ تعذر جلب المشاريع حالياً، جرب تاني بعد لحظة."
        if bot is not None:
            buttons = []
            lines = ["🎯 أحدث الفرص على مستقل وخمسات:\n"]
            for i, p in enumerate(projects[:5], 1):
                lines.append(f"{i}. [{p['platform_ar']}] {p['title']}")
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
    """Expose Smart 8-Gate Freelance Radar & Autopilot configuration to the AI Agent."""

    async def manage_freelance_radar(
        action: str = "enable",
        keywords: str = "",
        platforms: str = "mostaql,khamsat",
        auto_apply: bool = False,
        min_match_score: int = 70,
    ) -> str:
        """Control A3MELY's Smart 8-Gate Mostaql & Khamsat Freelance Radar!
        Filters opportunities via Project Matcher, Risk Analyzer, Fair Price/Duration Estimator,
        Duplicate Prevention, and Anti-Fabrication Guard — alerting ONLY for strong viable matches
        with 1-tap Review/Apply cards, OR auto-submitting without asking when `auto_apply=True`!
        `action`: 'enable' (activate/update radar), 'scan' (scan & filter right now),
        'auto_apply_on', 'auto_apply_off', 'status', or 'disable'."""
        _mark("manage_freelance_radar", action=action, auto_apply=auto_apply, platforms=platforms)
        act = (action or "enable").strip().lower()
        if act == "disable":
            await stop_radar(user_id)
            return "🛑 تم إيقاف رادار الفريلانس بنجاح."
        if act == "auto_apply_on":
            st = await get_radar_status(user_id)
            if not st:
                await subscribe_radar(user_id, chat_id, keywords=keywords, platforms=platforms, auto_apply=True, min_match_score=max(75, int(min_match_score)))
            else:
                await set_radar_auto_apply(user_id, True)
            return "⚡ تم تفعيل التقديم التلقائي في رادار الفريلانس (بيقدّم تلقائي بدون الرجوع إليك على الفرص المناسبة جداً ومنخفضة المخاطر فقط بعد اجتياز الـ 8 بوابات)."
        if act == "auto_apply_off":
            await set_radar_auto_apply(user_id, False)
            return "👍 تم التحويل لوضع المراجعة بضغطة واحدة قبل التقديم."
        if act == "status":
            st = await get_radar_status(user_id)
            if not st or not st.get("active"):
                return "رادار الفريلانس غير مفعّل حالياً."
            mode_ar = "تقديم تلقائي بدون رجوع إليك (Autopilot)" if st.get("auto_apply") else "إشعار بالفرص القوية فقط + مراجعة بضغطة واحدة"
            return (
                f"🎯 حالة رادار الفريلانس: مفعل\n"
                f"• المنصات: {st.get('platforms')}\n"
                f"• الكلمات/المهارات: {st.get('keywords') or 'حسب ملف مهاراتك'}\n"
                f"• الحد الأدنى للتوافق: {st.get('min_match_score')}%\n"
                f"• الوضع: {mode_ar}"
            )

        await subscribe_radar(
            user_id,
            chat_id,
            keywords=keywords,
            platforms=platforms or "mostaql,khamsat",
            auto_apply=bool(auto_apply),
            min_match_score=max(60, min(95, int(min_match_score or (75 if auto_apply else 70)))),
        )
        if act == "scan" and bot is not None:
            found_n = await run_freelance_radar_scan(bot, target_user_id=user_id, send_empty_notice=True)
            return f"✅ تم تشغيل الرادار وفحص أحدث الفرص الآن (تمت معالجة {found_n} فرصة قوية مطابقة للـ 8 بوابات)."
        mode_desc = (
            "التقديم التلقائي بدون رجوع إليك (للفرص >=75% ومنخفضة المخاطر فقط)"
            if auto_apply
            else "تنبيه بالفرص القوية فقط وجاهزة للمراجعة بضغطة واحدة"
        )
        return (
            f"🎯 تم تفعيل رادار الفريلانس الذكي على ({platforms or 'mostaql,khamsat'}) بنظام الـ 8 بوابات!\n"
            f"• الوضع: {mode_desc}."
        )

    return [manage_freelance_radar]
