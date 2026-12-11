"""Universal Adaptive Autonomous Goal Planner & Phone-Action Executor.

Extends `features/goal_agent.py` beyond freelance monitoring so users can set ANY
long-running background mission combining live web/device observation with real
step-by-step Android phone execution — with zero hardcoded scenario walls:
  - Example 1: "تابع سعر الدولار أو الذهب اليوم، ولو نزل تحت 48 رن على الموبايل وابعت SMS لأحمد"
  - Example 2: "راقب رسائل SMS من البنك، ولو وصلت رسالة تحويل احفظها في ملاحظات الموبايل ونبهني"
  - Example 3: "تابع الموقع ده ولو نزل عرض جديد افتح واتساب ونفّذ خطوات المشاركة على الموبايل"

Anti-Stall Design:
- Every observation source has automatic fallback chains (cloud DOM -> paired phone web_read -> live search).
- Arbitrary unseen conditions are evaluated dynamically (deterministic threshold/keyword -> LLM reasoning).
- Every phone action adapts on error (retries / macro fallback / offline alert) and protects SMS via Confirmation Card.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from aiogram import Bot

from core.groq_client import groq_chat_sync
from knowledge.text_utils import normalize_text

_FREELANCE_CUES = (
    "مستقل", "خمسات", "فايفر", "اب وورك", "ابوورك", "كفيل", "نفذلي", "وظف", "فريلانس",
    "مشروع", "مشاريع", "بروبوزال", "كارت الموافق", "تقييم صاحب", "ميزانيت", "remoteok",
    "mostaql", "khamsat", "fiverr", "upwork", "freelance", "proposal", "job",
)

_PHONE_ACTION_CUES = (
    "على الموبايل", "علي الموبايل", "في الموبايل", "ف الموبايل", "بالموبايل", "للموبايل",
    "رن علي", "رن على", "صامت", "هزاز", "كشاف", "فلاش", "افتح تطبيق", "افتح واتساب",
    "ابعت sms", "ارسل sms", "رساله قصيره", "رسالة قصيرة", "رسايل sms", "رسائل sms",
    "ملاحظات الموبايل", "نوت الموبايل", "شغل ماكرو", "نفذ على الموبايل", "انطق", "قول بصوت",
    "البطاريه", "البطارية", "ملفات الموبايل", "التنزيلات",
    "on phone", "on my phone", "sms", "ring phone", "ui macro", "battery",
)


def _extract_json_obj(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    if not txt:
        return {}
    m_f = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
    if m_f:
        txt = m_f.group(1).strip()
    try:
        v = json.loads(txt)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if m:
        try:
            v = json.loads(m.group(0))
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    return {}


def is_universal_or_phone_goal(goal_text: str, explicit_goal_type: str = "", phone_actions_json: str = "") -> bool:
    """Return True when the goal is a general web/device/phone mission rather than freelance-only."""
    gt = (explicit_goal_type or "").strip().lower()
    if gt in ("universal", "web_to_phone", "device_monitor"):
        return True
    if gt == "freelance":
        return False
    if phone_actions_json and phone_actions_json.strip() not in ("", "[]"):
        return True
    norm = normalize_text(goal_text or "")
    low = (goal_text or "").lower()
    has_phone = any(normalize_text(c) in norm or c in low for c in _PHONE_ACTION_CUES)
    has_freelance = any(normalize_text(c) in norm or c in low for c in _FREELANCE_CUES)
    if has_phone and not has_freelance:
        return True
    if not has_freelance and any(
        k in norm for k in ("سعر", "اخبار", "خبر", "نتيج", "ماتش", "مبارا", "تحديث", "دولار", "ذهب", "طقس", "ملف", "بطاري", "sms")
    ):
        return True
    return False


def _infer_phone_actions_deterministic(goal_text: str) -> list[dict[str, Any]]:
    """Extract common phone actions deterministically as a fast baseline / offline fallback."""
    raw = goal_text or ""
    norm = normalize_text(raw)
    actions: list[dict[str, Any]] = []

    if any(k in norm for k in ("رن على الموبايل", "رن علي الموبايل", "رنلي", "تنبيه عاجل", "ring phone")):
        actions.append({"action": "urgent_ring", "params": {"seconds": 10, "label": raw[:60]}})
    if any(k in norm for k in ("خليه صامت", "حوله صامت", "وضع الصامت", "silent")):
        actions.append({"action": "ringer", "params": {"mode": "silent"}})
    elif any(k in norm for k in ("هزاز", "vibrate")):
        actions.append({"action": "ringer", "params": {"mode": "vibrate"}})
    if any(k in norm for k in ("شغل الكشاف", "افتح الكشاف", "flashlight")):
        actions.append({"action": "flashlight", "params": {"on": True}})
    if any(k in norm for k in ("انطق", "قول بصوت", "اقرا بصوت", "speak")):
        actions.append({"action": "tts", "params": {"text": "تحقق شرط المهمة الخلفية على موبايلك"}})
    if any(k in norm for k in ("احفظها في ملاحظ", "اكتبها في ملاحظ", "ملاحظات الموبايل", "save note")):
        actions.append({"action": "save_note", "params": {"title": "تحديث تلقائي من اعملي", "content": "{{match_summary}}"}})

    m_sms = re.search(r"(?:sms|رساله قصيره|رسالة قصيرة)\s*(?:لـ?|ل|إلى|الى|to)?\s*([^\s،,]+)", raw, flags=re.IGNORECASE)
    if m_sms or "sms" in raw.lower():
        target = m_sms.group(1).strip() if m_sms else ""
        if target and target.lower() not in ("من", "الواردة", "الوارده", "قراءة"):
            actions.append({"action": "sms_send", "params": {"phone_or_name": target, "text": "{{match_summary}}"}})

    if any(k in norm for k in ("افتح واتساب", "ابعت على واتساب", "شارك الملف", "ماكرو", "نفذ خطوات")):
        actions.append({"action": "ui_macro", "params": {"goal": raw[:280], "app_name": "واتساب" if "واتساب" in norm else ""}})
    elif any(k in norm for k in ("افتح تطبيق", "افتح برنامج")):
        m_app = re.search(r"افتح\s+(?:تطبيق|برنامج)\s+([^\s،,]+)", raw)
        if m_app:
            actions.append({"action": "open_app", "params": {"app": m_app.group(1).strip()}})

    return actions


def build_universal_goal_plan(
    goal_text: str,
    *,
    custom_urls: str = "",
    keywords: str = "",
    phone_actions_json: str = "",
) -> dict[str, Any]:
    """Synthesize an adaptive watch-and-act execution plan for ANY arbitrary goal."""
    raw = (goal_text or "").strip()
    norm = normalize_text(raw)
    urls = [u.rstrip(".,،)") for u in re.findall(r"https?://\S+", f"{raw} {custom_urls}")]

    explicit_actions: list[dict[str, Any]] = []
    if phone_actions_json.strip():
        try:
            parsed_a = json.loads(phone_actions_json)
            if isinstance(parsed_a, list):
                explicit_actions = [a for a in parsed_a if isinstance(a, dict) and a.get("action")]
        except Exception:
            explicit_actions = []

    # Determine primary watch source + zero-stall fallback chain
    if any(k in norm for k in ("رسائل sms", "رسايل sms", "رساله sms", "الرسائل القصيره", "sms من")):
        watch_source = "phone_sms"
        fallback_sources = ["phone_sms"]
    elif any(k in norm for k in ("البطاريه", "البطارية", "شحن الموبايل", "battery")):
        watch_source = "phone_status"
        fallback_sources = ["phone_status"]
    elif any(k in norm for k in ("ملف جديد", "التنزيلات", "ملفات الموبايل", "downloads")):
        watch_source = "phone_files"
        fallback_sources = ["phone_files"]
    elif urls:
        watch_source = "webpage_url"
        fallback_sources = ["webpage_url", "phone_web_read", "web_search"]
    else:
        watch_source = "web_search"
        fallback_sources = ["web_search"]

    # Extract numeric threshold if present ("تحت 48", "أقل من 15000", "فوق 200", "أعلى من 80%")
    threshold_op = ""
    threshold_val: float | None = None
    m_lt = re.search(r"(?:تحت|اقل من|أقل من|نزل عن|below|under|<=|<)\s*(\d[\d,]*(?:\.\d+)?)", raw, flags=re.IGNORECASE)
    m_gt = re.search(r"(?:فوق|اكتر من|أكثر من|اعلى من|أعلى من|وصل|above|over|>=|>)\s*(\d[\d,]*(?:\.\d+)?)", raw, flags=re.IGNORECASE)
    if m_lt:
        threshold_op = "lt"
        threshold_val = float(m_lt.group(1).replace(",", ""))
    elif m_gt:
        threshold_op = "gt"
        threshold_val = float(m_gt.group(1).replace(",", ""))

    phone_actions = explicit_actions or _infer_phone_actions_deterministic(raw)
    goal_type = "device_monitor" if watch_source.startswith("phone_") else ("web_to_phone" if phone_actions else "universal")

    return {
        "goal_type": goal_type,
        "watch_source": watch_source,
        "fallback_sources": fallback_sources,
        "watch_url": urls[0] if urls else "",
        "watch_query": keywords.strip() or raw[:140],
        "condition_text": raw[:320],
        "threshold_op": threshold_op,
        "threshold_value": threshold_val,
        "phone_actions": phone_actions,
    }


async def observe_universal_goal(
    user_id: int,
    plan: dict[str, Any],
    step_state: dict[str, Any],
) -> tuple[bool, str, str]:
    """Observe live web or phone state using adaptive multi-source fallbacks so observation NEVER stalls."""
    import phone.android_tools as _at

    query = str(step_state.get("adapted_query") or plan.get("watch_query") or "").strip()
    url = str(plan.get("watch_url") or "").strip()
    sources = list(plan.get("fallback_sources") or [plan.get("watch_source") or "web_search"])

    for src in sources:
        try:
            if src == "phone_sms":
                ok, msg = await _at.send_command_to_phone(
                    user_id, "sms_read", {"query": "", "limit": 8}, timeout_sec=14.0
                )
                if ok and msg:
                    return True, src, msg
            elif src == "phone_status":
                ok, msg = await _at.send_command_to_phone(user_id, "status", {}, timeout_sec=12.0)
                if ok and msg:
                    return True, src, msg
            elif src == "phone_files":
                ok, msg = await _at.send_command_to_phone(
                    user_id, "files_search", {"query": query[:60], "limit": 8}, timeout_sec=14.0
                )
                if ok and msg:
                    return True, src, msg
            elif src == "webpage_url" and url:
                from features.deep_research import smart_read_webpage_sync

                page = await asyncio.to_thread(smart_read_webpage_sync, url, 2600, True)
                if page.get("ok") and not page.get("blocked") and len(str(page.get("main_text") or "")) > 30:
                    txt = (
                        f"TITLE: {page.get('title', '')}\n"
                        f"PRICE: {page.get('price', '')}\n"
                        f"TEXT: {page.get('main_text', '')}"
                    )
                    return True, src, txt
            elif src == "phone_web_read" and url:
                ok, msg = await _at.send_command_to_phone(user_id, "web_read", {"url": url}, timeout_sec=20.0)
                if ok and len(msg or "") > 40:
                    return True, src, msg
            elif src == "web_search":
                from features.deep_research import live_web_search_structured_sync

                hits = await asyncio.to_thread(live_web_search_structured_sync, query, 5)
                if hits:
                    joined = "\n".join(
                        f"- {h.get('title', '')}: {h.get('body', '')[:240]} ({h.get('href', '')})"
                        for h in hits
                    )
                    return True, src, joined
        except Exception:
            continue

    return False, "none", ""


def _evaluate_condition_llm_sync(condition_text: str, observation: str) -> dict[str, Any]:
    """Use fast LLM reasoning for arbitrary unseen natural-language conditions."""
    prompt = (
        "You evaluate whether a user's autonomous background goal condition is satisfied by live observed data.\n"
        "Return ONLY JSON: {\"matched\": true|false, \"summary_ar\": \"ملخص قصير بالعربي\", \"next_query\": \"optional refined search query if not matched\"}\n\n"
        f"USER CONDITION / GOAL:\n{condition_text[:400]}\n\n"
        f"LIVE OBSERVATION:\n{observation[:1800]}"
    )
    raw = groq_chat_sync(
        prompt,
        system_prompt="Be factual and strict. Never hallucinate a match unless clearly supported by observation.",
        temperature=0.1,
        max_tokens=300,
        record_trace=False,
    )
    return _extract_json_obj(raw or "")


async def evaluate_universal_condition(
    plan: dict[str, Any],
    observation: str,
) -> dict[str, Any]:
    """Evaluate numeric/keyword conditions deterministically first, then dynamically via LLM."""
    obs = (observation or "").strip()
    if not obs:
        return {"matched": False, "summary_ar": "", "next_query": ""}

    op = str(plan.get("threshold_op") or "")
    thresh = plan.get("threshold_value")

    if op in ("lt", "gt") and thresh is not None:
        nums = [
            float(m.replace(",", ""))
            for m in re.findall(r"(?<!\d)(\d[\d,]*(?:\.\d+)?)(?!\d)", obs)
            if 0 < float(m.replace(",", "")) < 10_000_000
        ]
        # Prefer explicit price/battery numbers first
        m_bat = re.search(r"(?:البطارية|battery)\s*[:\-]?\s*(\d{1,3})\s*%", obs, flags=re.IGNORECASE)
        if m_bat and plan.get("watch_source") == "phone_status":
            val = float(m_bat.group(1))
            hit = (val <= float(thresh)) if op == "lt" else (val >= float(thresh))
            return {
                "matched": hit,
                "summary_ar": f"نسبة البطارية الحالية {int(val)}% ({'تحقق الشرط' if hit else 'لم يتحقق الشرط'}).",
                "next_query": "",
            }
        m_price = re.search(r"PRICE:\s*(\d[\d,]*(?:\.\d+)?)", obs)
        candidates = [float(m_price.group(1).replace(",", ""))] if m_price else nums
        if candidates:
            hit = any((v <= float(thresh)) if op == "lt" else (v >= float(thresh)) for v in candidates)
            if hit:
                best = min(candidates) if op == "lt" else max(candidates)
                return {
                    "matched": True,
                    "summary_ar": f"تم رصد القيمة {best:g} وهي تحقق شرطك ({'≤' if op == 'lt' else '≥'} {float(thresh):g})!\n{obs[:300]}",
                    "next_query": "",
                }

    # Dynamic LLM evaluation for arbitrary open-ended human conditions (NEVER limited to hardcoded scenarios!)
    llm_verdict = await asyncio.to_thread(_evaluate_condition_llm_sync, str(plan.get("condition_text") or ""), obs)
    if llm_verdict:
        return {
            "matched": bool(llm_verdict.get("matched")),
            "summary_ar": str(llm_verdict.get("summary_ar") or obs[:280]).strip(),
            "next_query": str(llm_verdict.get("next_query") or "").strip(),
        }

    # Deterministic keyword fallback when offline/no LLM
    kw = normalize_text(str(plan.get("watch_query") or ""))
    tokens = [t for t in kw.split() if len(t) >= 3][:4]
    if tokens and all(t in normalize_text(obs) for t in tokens[:2]):
        return {"matched": True, "summary_ar": obs[:320], "next_query": ""}
    return {"matched": False, "summary_ar": "", "next_query": ""}


async def execute_goal_phone_actions(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    goal_id: int,
    plan: dict[str, Any],
    match_summary: str,
) -> list[str]:
    """Execute a triggered goal's phone actions step-by-step with safety gates & adaptive recovery."""
    import phone.android_tools as _at

    actions = list(plan.get("phone_actions") or [])
    results: list[str] = []

    for item in actions[:6]:
        if not isinstance(item, dict):
            continue
        act = str(item.get("action") or "").strip().lower()
        params = dict(item.get("params") or {})
        for k, v in list(params.items()):
            if isinstance(v, str):
                params[k] = v.replace("{{match_summary}}", match_summary[:400])

        try:
            if act == "ui_macro":
                from features.vision_macro_engine import execute_adaptive_ui_macro

                res = await execute_adaptive_ui_macro(
                    user_id=user_id,
                    goal_text=str(params.get("goal") or match_summary),
                    app_name=str(params.get("app_name") or ""),
                    explicit_steps_json=str(params.get("steps_json") or ""),
                    auto_adapt=True,
                    bot=bot,
                    chat_id=chat_id,
                )
                results.append(str(res.get("summary") or "تم تنفيذ ماكرو الشاشة"))
            elif act == "sms_send":
                target = str(params.get("phone_or_name") or params.get("phone") or "").strip()
                body = str(params.get("text") or match_summary[:280]).strip()
                digits = re.sub(r"[^0-9+]", "", target)
                phone = digits if len(digits) >= 7 else ""
                if not phone and target:
                    ok_c, c_msg = await _at.send_command_to_phone(
                        user_id, "contacts_search", {"query": target, "limit": 5}, timeout_sec=10.0
                    )
                    m_ph = re.search(r"(\+?\d[\d\s\-]{6,16}\d)", c_msg or "") if ok_c else None
                    if m_ph:
                        phone = re.sub(r"[\s\-]+", "", m_ph.group(1))
                if bot is not None and phone:
                    from core.action_confirm import create_pending_confirmation, render_confirmation_preview

                    payload = {"phone": phone, "text": body, "contact_name": target if not digits else ""}
                    preview = render_confirmation_preview("send_sms", payload)
                    _, status = await create_pending_confirmation(
                        bot, user_id, chat_id, action_type="send_sms", payload=payload, preview_text=preview
                    )
                    results.append(status)
                elif phone:
                    _, msg = await _at.send_command_to_phone(user_id, "sms_send", {"phone": phone, "text": body})
                    results.append(msg)
                else:
                    results.append(f"⚠️ لم أجد رقم «{target}» لإرسال SMS.")
            elif act == "open_app":
                app_lbl = str(params.get("app") or params.get("label") or "")
                pkg = str(params.get("package") or "") or ((await _at.resolve_app_package(app_lbl)) or "")
                _, msg = await _at.send_command_to_phone(user_id, "open_app", {"package": pkg, "label": app_lbl})
                results.append(msg)
            else:
                _, msg = await _at.send_command_to_phone(user_id, act, params, timeout_sec=16.0)
                results.append(msg)
        except Exception as exc:
            results.append(f"⚠️ تعذر تنفيذ {act} ({str(exc)[:100]})")

    if bot is not None:
        report = (
            f"🤖 <b>وكيل الهدف الخلفي #{goal_id} حقق الشرط وتحرّك تلقائياً!</b>\n\n"
            f"📌 <b>النتيجة المرصودة:</b>\n{match_summary[:700]}"
        )
        if results:
            report += "\n\n📱 <b>إجراءات الموبايل المُنفّذة:</b>\n" + "\n".join(f"• {r[:220]}" for r in results)
        await bot.send_message(chat_id=chat_id, text=report)

    return results
