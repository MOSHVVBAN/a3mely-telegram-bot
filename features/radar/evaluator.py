"""8-Gate evaluation, proposal generation, 1-Tap approval card creation, and Autopilot submission."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from aiogram import Bot

from core.groq_client import groq_chat_sync
from core.web_session_memory import record_browsed_output, record_read_page_snapshot
from features.radar.fetcher import _fetch_project_full_details_sync, _matches_keywords
from features.radar.store import _load_radar_item, _persist_radar_item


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
    plat_ar = project.get("platform_ar") or project.get("platform") or "المنصة"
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
        f"اكتب عرض عمل أو رسالة تقديم (Proposal / Cover Letter) احترافية وصادقة للفرصة دي على {plat_ar}:\n"
        f"عنوان الفرصة: {project['title']}\n"
        f"التفاصيل: {desc}{est_hint}\n"
        f"{profile_block}\n"
        "القواعد الصارمة:\n"
        "• اكتب العرض بنفس لغة الفرصة (العربية للمواقع العربية، والإنجليزية للفرص الأجنبية الواضحة).\n"
        "• ابدأ بتحية مهنية وإظهار فهمك الدقيق للمطلوب.\n"
        "• اذكر خطة تنفيذ واضحة من 3 خطوات عملية.\n"
        "• استخدم فقط المهارات الحقيقية المذكورة أعلاه، وممنوع تماماً اختلاق خبرات أو سنوات خبرة أو روابط غير موجودة.\n"
        "• بدون علامات ** أو مقدمات خارج العرض (اكتب نص العرض الجاهز مباشرة)."
    )
    import features.freelance_radar as _fr_mod

    out = _fr_mod.groq_chat_sync(
        prompt,
        system_prompt="You are an honest, top-rated freelance & job application writer who never fabricates experience.",
        temperature=0.3,
        max_tokens=800,
    )
    if out:
        return out.replace("**", "").strip()
    skills_tail = f" باستخدام خبرتي في {known_skills}" if known_skills else ""
    return (
        f"مرحباً،\nاطلعت على تفاصيل «{project['title']}» ومستعد لتنفيذه{skills_tail} بأعلى جودة وفي الوقت المحدد.\n"
        "سأعمل على تقسيم التنفيذ إلى 3 مراحل واضحة: تحليل المتطلبات، بناء وتطوير الحل بشكل منظم، ثم الاختبار والتسليم النهائي.\n"
        "يسعدني تواصلك لمناقشة التفاصيل والبدء فوراً."
    )


def _detect_submit_cta_from_text(full_body: str, fallback: str = "Apply") -> str:
    m = re.search(r"^BUTTONS:\s*(.+)$", full_body or "", flags=re.MULTILINE)
    if not m:
        return fallback
    raw_btns = [b.strip() for b in m.group(1).split(",") if b.strip()]
    for b in raw_btns:
        low = b.lower()
        if any(
            cue in low
            for cue in (
                "أضف عرضك", "اضف عرضك", "أضف تعليق", "اضف تعليق",
                "تقديم", "قدم", "إرسال", "ارسال",
                "apply", "submit proposal", "place bid", "send proposal", "submit application",
            )
        ):
            return b[:40]
    return raw_btns[0][:40] if raw_btns else fallback


def _build_platform_fields_json(
    platform: str,
    proposal: str,
    rec_cost: int | str,
    rec_days: int | str,
    full_body: str = "",
) -> tuple[str, str]:
    """Return `(fields_json, submit_button_text)` tailored for Mostaql, Khamsat, or ANY job/freelance site."""
    plat_low = str(platform or "").lower()
    if plat_low == "khamsat":
        fields = [
            {
                "target": 'textarea[name="content"], textarea[name="details"], textarea',
                "label": "تفاصيل العرض",
                "value": proposal,
            },
        ]
        return json.dumps(fields, ensure_ascii=False), "أضف تعليق"
    if plat_low == "mostaql":
        fields = [
            {"target": 'input[name="period"]', "label": "مدة التنفيذ (بالأيام)", "value": str(rec_days)},
            {"target": 'input[name="cost"]', "label": "القيمة / الميزانية", "value": str(rec_cost)},
            {"target": 'textarea[name="details"]', "label": "تفاصيل العرض", "value": proposal},
        ]
        return json.dumps(fields, ensure_ascii=False), "أضف عرضك"

    # Universal adaptive form fields + live detected submit CTA for ANY website (Upwork/Wuzzuf/Kafiil/Nafezly/Careers)
    fields = [
        {
            "target": (
                'input[name="period"], input[name="duration"], input[name="days"], input[name*="duration"]'
            ),
            "label": "مدة التنفيذ (بالأيام)",
            "value": str(rec_days),
        },
        {
            "target": (
                'input[name="cost"], input[name="amount"], input[name="price"], input[name="bid"], '
                'input[name*="budget"], input[name*="salary"]'
            ),
            "label": "القيمة / الميزانية",
            "value": str(rec_cost),
        },
        {
            "target": (
                'textarea[name="details"], textarea[name="content"], textarea[name="proposal"], '
                'textarea[name*="cover"], textarea[name*="message"], textarea[name*="letter"], textarea'
            ),
            "label": "رسالة التقديم / العرض",
            "value": proposal,
        },
    ]
    cta = _detect_submit_cta_from_text(full_body, fallback="تقديم الطلب")
    return json.dumps(fields, ensure_ascii=False), cta


async def prepare_validated_radar_package(
    user_id: int,
    proj: dict[str, Any],
    *,
    keywords: list[str] | None = None,
    min_score: int = 70,
    for_auto_apply: bool = False,
) -> dict[str, Any] | None:
    """Run ALL 8 permanent gates on a Radar/Watchdog opportunity from ANY platform and prepare payload if it passes."""
    from features.job_apply_engine import (
        evaluate_project_for_user,
        validate_proposal_against_profile,
    )

    import features.freelance_radar as _fr_mod

    full_body = str(proj.get("full_text") or "").strip()
    if len(full_body) < 80:
        full_body = await asyncio.to_thread(_fr_mod._fetch_project_full_details_sync, proj["url"], proj.get("snippet", ""))
        # If cloud HTTP failed/blocked on an auth/Cloudflare site & phone is paired -> read silently via paired phone!
        if len(full_body) < 80:
            try:
                from phone.android_bridge import get_paired_device, send_command_to_phone

                if await get_paired_device(user_id):
                    ok_ph, ph_txt = await send_command_to_phone(
                        user_id, "web_read", {"url": proj["url"]}, timeout_sec=16.0
                    )
                    if ok_ph and len(ph_txt or "") > 60:
                        full_body = str(ph_txt)
            except Exception:
                pass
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

    proposal = await asyncio.to_thread(_fr_mod._generate_proposal_sync, proj, ev["profile"], ev["estimate"])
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

    fields_json, click_text = _build_platform_fields_json(
        proj.get("platform", "Web"),
        proposal,
        rec_cost,
        rec_days,
        full_body=full_body,
    )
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
    plat_ar = p.get("platform_ar") or p.get("platform") or "الويب"
    matched = ", ".join(m["matched_skills"][:4]) or "متوافق مع تخصصك"
    risk_line = f"\n• تنبيه: {r['risks'][0]}" if r.get("risks") else ""
    head = autopilot_note or f"🎯 فرصة قوية على {plat_ar} اجتازت الفحص بالـ 8 بوابات!"
    return (
        f"{head}\n\n"
        f"📌 {p['title']}\n"
        f"• التوافق: {m['label_ar']} ({matched})\n"
        f"• الحجم والمخاطر: {est['scope_ar']} • مخاطرة {r['label_ar']}{risk_line}\n"
        f"• التقدير العادل: {est['summary_ar']} (المقترح: {pkg['rec_cost']} {est['currency']} / {pkg['rec_days']} يوم)"
    )


async def generate_proposal_for_project_id(pid: str, user_id: int = 0) -> str:
    if user_id:
        try:
            from core.speculative_cache import get_speculative_bundle

            cached = await get_speculative_bundle(user_id, pid)
            if cached and cached.get("proposal_display"):
                return str(cached["proposal_display"])
        except Exception:
            pass
    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ بيانات الفرصة دي انتهت صلاحيتها، ابعت «دورلي على شغل» لتحديث القائمة."
    profile = None
    header_extra = ""
    if user_id:
        from features.job_apply_engine import check_duplicate_application, evaluate_project_for_user

        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على «{proj['title']}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار تلقائياً."
        full_body = str(proj.get("full_text") or proj.get("snippet") or "")
        ev = await evaluate_project_for_user(user_id, proj["url"], full_body, project_title=proj["title"])
        profile = ev["profile"]
        header_extra = (
            f"📊 التوافق: {ev['match']['label_ar']} | الحجم: {ev['estimate']['scope_ar']} | "
            f"المخاطر: {ev['risk']['label_ar']} | التقدير: {ev['estimate']['summary_ar']}\n\n"
        )
    import features.freelance_radar as _fr_mod

    proposal = await asyncio.to_thread(_fr_mod._generate_proposal_sync, proj, profile)
    return f"✍️ عرض جاهز للفرصة ({proj['title']}):\n{header_extra}{proposal}"


async def open_one_tap_apply_card(bot: Bot | None, user_id: int, chat_id: int, pid: str) -> str:
    """Create the interactive 1-Tap Confirm/Edit/Cancel card for ANY Radar/Watchdog opportunity (instant via Speculative Cache)."""
    from core.action_confirm import create_pending_confirmation, render_confirmation_preview
    from features.job_apply_engine import check_duplicate_application, run_pre_apply_gates

    # Zero-Latency Fast Path: serve pre-warmed proposal + DOM selectors + gates from 15-min Speculative Cache!
    try:
        from core.speculative_cache import get_speculative_bundle

        cached = await get_speculative_bundle(user_id, pid)
        if cached and isinstance(cached.get("payload"), dict):
            cached_url = str(cached.get("url") or cached["payload"].get("url") or "")
            dup = await check_duplicate_application(user_id, cached_url) if cached_url else None
            if dup:
                return f"🛑 أنت قدّمت بالفعل على «{cached.get('title') or cached_url}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار."
            preview = str(cached.get("preview_html") or "") or render_confirmation_preview("web_interact", cached["payload"])
            if bot is not None:
                _, status = await create_pending_confirmation(
                    bot,
                    user_id,
                    chat_id,
                    action_type="web_interact",
                    payload=dict(cached["payload"]),
                    preview_text=preview,
                )
                return status
            return preview
    except Exception:
        pass

    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ الفرصة دي مبقتش متاحة في القائمة، اطلب مني أفحص الفرص الجديدة تاني."

    import features.freelance_radar as _fr_mod

    pkg = await _fr_mod.prepare_validated_radar_package(user_id, proj, min_score=45, for_auto_apply=False)
    if not pkg:
        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على «{proj['title']}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار."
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
            f"• الموقع: {p.get('platform_ar') or p.get('platform')}\n"
            f"• التوافق: {ev['match']['label_ar']} | المخاطر: {ev['risk']['label_ar']}\n"
            f"• السعر والمدة: {pkg['rec_cost']} {ev['estimate']['currency']} • {pkg['rec_days']} يوم\n\n"
            f"{result_html}"
        )
        await bot.send_message(chat_id=chat_id, text=msg, parse_mode="HTML", disable_web_page_preview=True)
        return True, result_html

    return False, result_html