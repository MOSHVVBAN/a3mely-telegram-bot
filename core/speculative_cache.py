"""Speculative Execution Cache (15-Min TTL) for Zero-Latency Instant Approvals.

Exploits idle time between proactive notifications (e.g., `freelance_radar` finding an ideal project)
and the user tapping "Apply / Review":
1. In the background, pre-generates & Critic-refines (`>= 8/10`) the tailored proposal, pre-warms
   DOM form selectors for the target URL via `self_healing_dom`, runs pre-apply gates, and caches
   the complete ready-to-render confirmation bundle in RAM + SQLite (`speculative_action_cache`)
   for 15 minutes (`DEFAULT_SPECULATIVE_TTL_SEC = 900`).
2. When the user taps "Apply" (`fr_apply:<pid>`) or "Proposal" (`fr_prop:<pid>`), the bot serves
   the pre-built bundle in milliseconds with ZERO LLM wait and ZERO network latency.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

from core.db import get_db

DEFAULT_SPECULATIVE_TTL_SEC = 900  # 15 minutes

# Fast hot RAM cache: `(user_id, item_key)` -> `{"expires_at": float, "action_type": str, "bundle": dict}`
_RAM_SPEC_CACHE: dict[tuple[int, str], dict[str, Any]] = {}
_BG_SPEC_TASKS: set[asyncio.Task] = set()


async def init_speculative_cache_tables() -> None:
    """Create `speculative_action_cache` table in SQLite (must be initialized in app.py & core/bot.py)."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS speculative_action_cache (
            user_id INTEGER NOT NULL,
            item_key TEXT NOT NULL,
            action_type TEXT NOT NULL DEFAULT 'web_interact',
            bundle_json TEXT NOT NULL,
            hit_count INTEGER NOT NULL DEFAULT 0,
            created_epoch REAL NOT NULL,
            expires_epoch REAL NOT NULL,
            PRIMARY KEY (user_id, item_key)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_spec_cache_exp ON speculative_action_cache(expires_epoch)"
    )
    await db.commit()


def _prune_ram_cache(now_epoch: float) -> None:
    expired = [k for k, v in _RAM_SPEC_CACHE.items() if float(v.get("expires_epoch") or 0) <= now_epoch]
    for k in expired:
        _RAM_SPEC_CACHE.pop(k, None)
    # Keep RAM bounded
    if len(_RAM_SPEC_CACHE) > 200:
        oldest = sorted(_RAM_SPEC_CACHE.items(), key=lambda kv: float(kv[1].get("expires_epoch") or 0))[:40]
        for k, _ in oldest:
            _RAM_SPEC_CACHE.pop(k, None)


async def put_speculative_bundle(
    user_id: int,
    item_key: str,
    bundle: dict[str, Any],
    *,
    action_type: str = "web_interact",
    ttl_sec: int = DEFAULT_SPECULATIVE_TTL_SEC,
) -> None:
    """Store a pre-computed speculative execution bundle in both RAM and SQLite for `ttl_sec` (default 15m)."""
    if not user_id or not item_key:
        return
    now_ep = time.time()
    exp_ep = now_ep + max(30, int(ttl_sec))
    key = (int(user_id), str(item_key).strip())
    _prune_ram_cache(now_ep)
    _RAM_SPEC_CACHE[key] = {
        "action_type": action_type,
        "bundle": dict(bundle),
        "created_epoch": now_ep,
        "expires_epoch": exp_ep,
    }
    try:
        await init_speculative_cache_tables()
        db = await get_db()
        await db.execute("DELETE FROM speculative_action_cache WHERE expires_epoch < ?", (now_ep,))
        await db.execute(
            """
            INSERT INTO speculative_action_cache
                (user_id, item_key, action_type, bundle_json, hit_count, created_epoch, expires_epoch)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(user_id, item_key) DO UPDATE SET
                action_type = excluded.action_type,
                bundle_json = excluded.bundle_json,
                created_epoch = excluded.created_epoch,
                expires_epoch = excluded.expires_epoch
            """,
            (
                int(user_id),
                str(item_key).strip()[:120],
                action_type[:40],
                json.dumps(bundle, ensure_ascii=False),
                now_ep,
                exp_ep,
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Speculative cache SQLite write failed", exc_info=True)


async def get_speculative_bundle(user_id: int, item_key: str) -> dict[str, Any] | None:
    """Fetch a valid (non-expired) speculative bundle in <1ms from RAM (or SQLite cold reload)."""
    if not user_id or not item_key:
        return None
    now_ep = time.time()
    key = (int(user_id), str(item_key).strip())

    # 1. Hot RAM path (<1ms)
    entry = _RAM_SPEC_CACHE.get(key)
    if entry is not None:
        if float(entry.get("expires_epoch") or 0) > now_ep:
            try:
                db = await get_db()
                await db.execute(
                    "UPDATE speculative_action_cache SET hit_count = hit_count + 1 WHERE user_id = ? AND item_key = ?",
                    (int(user_id), str(item_key).strip()),
                )
                await db.commit()
            except Exception:
                pass
            return dict(entry["bundle"])
        _RAM_SPEC_CACHE.pop(key, None)

    # 2. SQLite fallback (survives server restarts within the 15-min window)
    try:
        await init_speculative_cache_tables()
        db = await get_db()
        row = await (
            await db.execute(
                """
                SELECT action_type, bundle_json, created_epoch, expires_epoch
                FROM speculative_action_cache
                WHERE user_id = ? AND item_key = ? AND expires_epoch > ?
                """,
                (int(user_id), str(item_key).strip(), now_ep),
            )
        ).fetchone()
        if not row:
            return None
        bundle = json.loads(row["bundle_json"] or "{}")
        if not isinstance(bundle, dict):
            return None
        _RAM_SPEC_CACHE[key] = {
            "action_type": row["action_type"],
            "bundle": dict(bundle),
            "created_epoch": float(row["created_epoch"]),
            "expires_epoch": float(row["expires_epoch"]),
        }
        await db.execute(
            "UPDATE speculative_action_cache SET hit_count = hit_count + 1 WHERE user_id = ? AND item_key = ?",
            (int(user_id), str(item_key).strip()),
        )
        await db.commit()
        return bundle
    except Exception:
        return None


async def invalidate_speculative_bundle(user_id: int, item_key: str) -> None:
    _RAM_SPEC_CACHE.pop((int(user_id), str(item_key).strip()), None)
    try:
        db = await get_db()
        await db.execute(
            "DELETE FROM speculative_action_cache WHERE user_id = ? AND item_key = ?",
            (int(user_id), str(item_key).strip()),
        )
        await db.commit()
    except Exception:
        pass


def _infer_form_dom_selectors_from_html(url: str, html_text: str) -> dict[str, str]:
    """Extract reusable DOM CSS selectors for proposal/application form fields from page HTML at $0."""
    host = (urlparse(url or "").netloc or "").lower().removeprefix("www.")
    defaults = {
        "period": "input[name=period]",
        "cost": "input[name=cost]",
        "details": "textarea[name=details]",
        "submit": "button[type=submit]",
    }
    if "khamsat.com" in host:
        defaults = {
            "details": "textarea[name=content]",
            "submit": "button[type=submit]",
        }
    if not html_text:
        return defaults

    found = dict(defaults)
    # Inspect actual <textarea> and <input> name/id attributes in the live HTML
    m_ta = re.search(r'<textarea[^>]+(?:name|id)=["\']([^"\']+)["\']', html_text, re.IGNORECASE)
    if m_ta:
        ta_name = m_ta.group(1).strip()
        found["details"] = f"textarea[name={ta_name}]"
    for inp_m in re.finditer(r'<input[^>]+(?:name|id)=["\']([^"\']+)["\']', html_text, re.IGNORECASE):
        iname = inp_m.group(1).strip()
        ilow = iname.lower()
        if any(k in ilow for k in ("period", "duration", "days", "delivery")):
            found["period"] = f"input[name={iname}]"
        elif any(k in ilow for k in ("cost", "price", "budget", "amount", "bid")):
            found["cost"] = f"input[name={iname}]"
    return found


def _fetch_page_html_quick_sync(url: str, timeout_sec: float = 5.0) -> str:
    """Best-effort fast HTTP GET to pre-warm form DOM selectors (non-blocking, fails silently)."""
    if not url or not url.startswith("http"):
        return ""
    try:
        import requests

        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36"},
            timeout=timeout_sec,
        )
        if resp.status_code == 200 and resp.text:
            return resp.text[:45000]
    except Exception:
        pass
    return ""


async def speculatively_prepare_freelance_lead(
    user_id: int,
    pkg: dict[str, Any],
    *,
    ttl_sec: int = DEFAULT_SPECULATIVE_TTL_SEC,
    fetch_dom_html: bool = True,
) -> dict[str, Any] | None:
    """Background Speculative Execution for a high-match freelance lead:
    1. Pre-warms DOM form selectors for the project page (and caches into `self_healing_dom` if available).
    2. Refines proposal through the Critic Loop (`>= 8/10`) + anti-fabrication check.
    3. Pre-builds `fields_json`, `job_meta`, and rendered Confirmation Card `preview_html`.
    4. Stores the ready bundle for 15 minutes so tapping 'Apply' renders in milliseconds!
    """
    proj = pkg.get("project") or {}
    pid = str(proj.get("id") or "").strip()
    url = str(proj.get("url") or "").strip()
    if not user_id or not pid or not url:
        return None

    try:
        from core.action_confirm import render_confirmation_preview
        from core.critic_loop import critique_and_refine_output
        from features.job_apply_engine import run_pre_apply_gates, validate_proposal_against_profile

        # 1) Pre-warm DOM selectors for the project form
        html_txt = await asyncio.to_thread(_fetch_page_html_quick_sync, url) if fetch_dom_html else ""
        dom_selectors = _infer_form_dom_selectors_from_html(url, html_txt)

        # 2) Run Critic Loop ahead of time on the drafted proposal so user never waits when clicking Apply!
        raw_proposal = str(pkg.get("proposal") or "").strip()
        ev = pkg.get("ev") or {}
        profile = ev.get("profile") or {}
        proj_ctx = f"{proj.get('title') or ''}\n{proj.get('full_text') or proj.get('snippet') or ''}".strip()

        final_proposal = raw_proposal
        critic_passed = False
        if raw_proposal:
            has_ar = any("\u0600" <= ch <= "\u06ff" for ch in raw_proposal)
            crit_res = await critique_and_refine_output(
                user_id=user_id,
                task_type="job_proposal",
                draft_text=raw_proposal,
                request_context=proj_ctx or url,
                user_profile_text=str(profile.get("raw_text") or "")[:1400],
                profile_dict=profile if profile else None,
                target_lang="ar" if has_ar else "en_deliverable",
                max_revisions=2,
                record_training=True,
            )
            cand = str(crit_res.get("final_text") or "").strip()
            if cand and crit_res.get("revised"):
                v_chk = validate_proposal_against_profile(cand, profile, project_text=proj_ctx)
                if v_chk.get("ok"):
                    final_proposal = cand
            critic_passed = bool(crit_res.get("passed"))

        # 3) Rebuild `fields_json` with pre-warmed DOM selectors + Critic-polished proposal
        try:
            fields_list = json.loads(str(pkg.get("fields_json") or "[]"))
        except Exception:
            fields_list = []
        if isinstance(fields_list, list):
            for item in fields_list:
                if not isinstance(item, dict):
                    continue
                tgt_low = str(item.get("target") or item.get("label") or "").lower()
                if any(k in tgt_low for k in ("period", "duration", "days", "مدة")):
                    if dom_selectors.get("period"):
                        item["target"] = dom_selectors["period"]
                elif any(k in tgt_low for k in ("cost", "price", "budget", "ميزانية", "سعر")):
                    if dom_selectors.get("cost"):
                        item["target"] = dom_selectors["cost"]
                elif any(k in tgt_low for k in ("detail", "content", "proposal", "عرض", "textarea")):
                    if dom_selectors.get("details"):
                        item["target"] = dom_selectors["details"]
                    if final_proposal:
                        item["value"] = final_proposal
        updated_fields_json = json.dumps(fields_list, ensure_ascii=False)

        # 4) Run pre-apply gates once ahead of time & pre-render preview
        click_text = str(pkg.get("click_text") or "أضف عرضك")
        allowed, _block_msg, job_meta = await run_pre_apply_gates(
            user_id=user_id,
            url=url,
            fields_json=updated_fields_json,
            click_text=click_text,
        )
        if not allowed:
            return None

        payload = {
            "url": url,
            "fields_json": updated_fields_json,
            "click_text": click_text,
            "dom_selectors": dom_selectors,
            "_speculative_critic_passed": critic_passed,
            **job_meta,
        }
        preview_html = render_confirmation_preview("web_interact", payload)
        header_extra = ""
        if ev and ev.get("match") and ev.get("estimate") and ev.get("risk"):
            header_extra = (
                f"📊 التوافق: {ev['match']['label_ar']} | الحجم: {ev['estimate']['scope_ar']} | "
                f"المخاطر: {ev['risk']['label_ar']} | التقدير: {ev['estimate']['summary_ar']}\n\n"
            )

        bundle = {
            "pid": pid,
            "title": str(proj.get("title") or ""),
            "url": url,
            "proposal": final_proposal,
            "proposal_display": f"✍️ عرض جاهز للفرصة ({proj.get('title') or ''}):\n{header_extra}{final_proposal}",
            "payload": payload,
            "preview_html": preview_html,
            "dom_selectors": dom_selectors,
            "critic_passed": critic_passed,
            "prepared_at": time.time(),
        }
        await put_speculative_bundle(user_id, pid, bundle, action_type="web_interact", ttl_sec=ttl_sec)
        return bundle
    except Exception:
        logging.debug("Speculative freelance lead preparation failed for %s", pid, exc_info=True)
        return None


def schedule_speculative_lead_prep(user_id: int, pkg: dict[str, Any], *, ttl_sec: int = DEFAULT_SPECULATIVE_TTL_SEC) -> asyncio.Task | None:
    """Fire-and-forget background task preparing a high-match lead during user idle time."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    task = loop.create_task(speculatively_prepare_freelance_lead(user_id, pkg, ttl_sec=ttl_sec))
    _BG_SPEC_TASKS.add(task)
    task.add_done_callback(_BG_SPEC_TASKS.discard)
    return task


async def get_speculative_cache_stats() -> dict[str, Any]:
    await init_speculative_cache_tables()
    db = await get_db()
    now_ep = time.time()
    row = await (
        await db.execute(
            "SELECT COUNT(*) AS active_cnt, SUM(hit_count) AS hits FROM speculative_action_cache WHERE expires_epoch > ?",
            (now_ep,),
        )
    ).fetchone()
    return {
        "active_entries": int((row["active_cnt"] if row else 0) or 0),
        "cache_hits": int((row["hits"] if row else 0) or 0),
        "ram_entries": len(_RAM_SPEC_CACHE),
    }
