from features.goals.store_and_parser import *  # noqa: F401,F403
from features.goals.crud import *  # noqa: F401,F403



async def run_autonomous_goal_tick(
    bot: Bot | None,
    *,
    target_goal_id: int | None = None,
    now_dt: datetime | None = None,
) -> dict[str, int]:
    """Run one intelligent autonomous decision cycle across active goals (evaluates, prepares cards, or sends market summary)."""
    await init_goal_agent_tables()
    tz = get_tz()
    curr = now_dt or datetime.now(tz)
    db = await get_db()

    if target_goal_id is not None:
        rows = await (
            await db.execute("SELECT * FROM autonomous_goals WHERE id = ? AND status = 'active'", (target_goal_id,))
        ).fetchall()
    else:
        rows = await (
            await db.execute("SELECT * FROM autonomous_goals WHERE status = 'active' LIMIT 30")
        ).fetchall()

    summary_counters = {"goals_checked": 0, "cards_prepared": 0, "summaries_sent": 0}

    for raw_g in rows:
        goal = dict(raw_g)
        gid = int(goal["id"])
        uid = int(goal["user_id"])
        cid = int(goal["chat_id"])
        summary_counters["goals_checked"] += 1

        try:
            seen_urls = set(json.loads(goal.get("seen_urls_json") or "[]"))
        except Exception:
            seen_urls = set()
        try:
            stats = json.loads(goal.get("stats_json") or "{}")
        except Exception:
            stats = {}
        stats.setdefault("runs", 0)
        stats.setdefault("scanned", 0)
        stats.setdefault("matched", 0)
        stats.setdefault("rejected_keyword", 0)
        stats.setdefault("rejected_budget", 0)
        stats.setdefault("rejected_rating", 0)
        stats.setdefault("rejected_quality", 0)
        stats.setdefault("budgets_seen", [])
        stats.setdefault("ratings_seen", [])
        stats.setdefault("sample_titles", [])
        stats.setdefault("reject_log", [])

        g_type = str(goal.get("goal_type") or "freelance").strip().lower()
        if g_type != "freelance":
            from features.goal_planner import (
                build_universal_goal_plan,
                evaluate_universal_condition,
                execute_goal_phone_actions,
                observe_universal_goal,
            )

            try:
                plan = json.loads(goal.get("plan_json") or "{}")
            except Exception:
                plan = {}
            if not plan:
                plan = build_universal_goal_plan(
                    str(goal.get("goal_text") or ""),
                    custom_urls=str(goal.get("custom_urls") or ""),
                    keywords=str(goal.get("keywords") or ""),
                    phone_actions_json=str(goal.get("phone_actions_json") or ""),
                )
            try:
                step_state = json.loads(goal.get("step_state_json") or "{}")
            except Exception:
                step_state = {}

            obs_ok, used_src, obs_text = await observe_universal_goal(uid, plan, step_state)
            stats["runs"] = int(stats.get("runs", 0)) + 1
            if obs_ok:
                stats["scanned"] = int(stats.get("scanned", 0)) + 1
            verdict = await evaluate_universal_condition(plan, obs_text) if obs_ok else {"matched": False, "summary_ar": "", "next_query": ""}
            if verdict.get("next_query"):
                step_state["adapted_query"] = verdict["next_query"]
            step_state["last_source"] = used_src

            u_status = "active"
            u_matched = 0
            u_decisions = [{"source": used_src, "obs_ok": obs_ok, "matched": bool(verdict.get("matched"))}]
            if verdict.get("matched"):
                u_matched = 1
                stats["matched"] = int(stats.get("matched", 0)) + 1
                await execute_goal_phone_actions(
                    bot, uid, cid, gid, plan, str(verdict.get("summary_ar") or obs_text[:350])
                )
                summary_counters["cards_prepared"] += 1
                u_status = "completed"
            else:
                deadline_str = str(goal.get("deadline_at") or "").strip()
                if deadline_str:
                    try:
                        dl_dt = datetime.fromisoformat(deadline_str)
                        if dl_dt.tzinfo is None:
                            dl_dt = dl_dt.replace(tzinfo=tz)
                        curr_cmp = curr if curr.tzinfo is not None else curr.replace(tzinfo=tz)
                        if curr_cmp >= dl_dt:
                            if bool(goal.get("send_summary_if_none", 1)) and bot is not None:
                                await bot.send_message(
                                    chat_id=cid,
                                    text=(
                                        f"📊 ملخص انتهاء الهدف الخلفي #{gid}\n\n"
                                        f"• الهدف: {str(goal.get('goal_text') or '')[:180]}\n"
                                        f"• عدد جولات المراقبة: {stats['runs']} (مصدر: {used_src})\n"
                                        f"• النتيجة: لم يتحقق الشرط حتى انتهاء المهلة."
                                    ),
                                )
                                summary_counters["summaries_sent"] += 1
                                u_status = "expired_summarized"
                            else:
                                u_status = "completed"
                    except Exception:
                        pass

            await db.execute(
                """
                UPDATE autonomous_goals
                SET stats_json = ?, step_state_json = ?, status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (json.dumps(stats, ensure_ascii=False), json.dumps(step_state, ensure_ascii=False), u_status, gid),
            )
            await db.execute(
                """
                INSERT INTO autonomous_goal_runs (goal_id, scanned_count, matched_count, decisions_json)
                VALUES (?, ?, ?, ?)
                """,
                (gid, 1 if obs_ok else 0, u_matched, json.dumps(u_decisions, ensure_ascii=False)),
            )
            await db.commit()
            continue

        kw_list = [k.strip() for k in re.split(r"[,،]+", goal.get("keywords") or "") if len(k.strip()) >= 2]
        min_budget = goal.get("min_budget")
        min_rating = goal.get("min_client_rating")
        min_match = int(goal.get("min_match_score") or 70)
        action_mode = str(goal.get("action_mode") or "prepare_approval_card")

        feed = await asyncio.to_thread(
            _fr._fetch_all_platform_feeds_sync,
            str(goal.get("platforms") or "all"),
            10,
            str(goal.get("keywords") or ""),
            str(goal.get("custom_urls") or ""),
        )

        run_scanned = 0
        run_matched = 0
        run_decisions: list[dict[str, Any]] = []

        for proj in feed:
            purl = str(proj.get("url") or "").strip()
            if not purl or purl in seen_urls:
                continue
            seen_urls.add(purl)
            run_scanned += 1
            stats["scanned"] += 1
            if len(stats["sample_titles"]) < 12:
                stats["sample_titles"].append(str(proj.get("title") or purl)[:100])

            # Step 1: Keyword relevance sub-decision
            if kw_list and not _matches_keywords(proj, kw_list):
                stats["rejected_keyword"] += 1
                run_decisions.append({"url": purl, "decision": "ignore", "reason": "keyword_mismatch"})
                continue

            # Step 2: Inspect full page details for real budget + client rating + 8-gate evaluation
            full_body = str(proj.get("full_text") or "").strip()
            if len(full_body) < 80:
                full_body = await asyncio.to_thread(
                    _fr._fetch_project_full_details_sync, purl, str(proj.get("snippet") or "")
                )
                proj["full_text"] = full_body

            b_min, b_max = extract_project_budget_usd(f"{proj.get('title', '')}\n{proj.get('snippet', '')}\n{full_body}")
            rating = extract_client_rating(f"{proj.get('snippet', '')}\n{full_body}")
            if b_max is not None:
                stats["budgets_seen"].append(b_max)
                stats["budgets_seen"] = stats["budgets_seen"][-30:]
            if rating is not None:
                stats["ratings_seen"].append(rating)
                stats["ratings_seen"] = stats["ratings_seen"][-30:]

            # Step 3: Explicit Budget sub-decision
            if min_budget is not None:
                eff_budget = b_max if b_max is not None else b_min
                if eff_budget is None or eff_budget < float(min_budget):
                    stats["rejected_budget"] += 1
                    run_decisions.append(
                        {"url": purl, "decision": "ignore", "reason": f"budget_below:{eff_budget}<{min_budget}"}
                    )
                    continue

            # Step 4: Explicit Client Rating sub-decision
            if min_rating is not None:
                if rating is None or rating < float(min_rating):
                    stats["rejected_rating"] += 1
                    run_decisions.append(
                        {"url": purl, "decision": "ignore", "reason": f"rating_below:{rating}<{min_rating}"}
                    )
                    continue

            # Step 5: Full 8-Gate Evaluation + Profile-Grounded Proposal Drafting
            if not proj.get("id"):
                import hashlib as _hashlib

                proj["id"] = "g_" + _hashlib.sha256(purl.encode("utf-8")).hexdigest()[:12]
            pkg = await prepare_validated_radar_package(
                uid,
                proj,
                keywords=kw_list,
                min_score=min_match,
                for_auto_apply=(action_mode == "auto_apply"),
            )
            if not pkg:
                stats["rejected_quality"] += 1
                run_decisions.append({"url": purl, "decision": "ignore", "reason": "failed_8_gates"})
                continue

            # Step 6: Execute Goal Action (Prepare Interactive Approval Card!)
            run_matched += 1
            stats["matched"] += 1
            run_decisions.append(
                {
                    "url": purl,
                    "decision": "matched",
                    "action_mode": action_mode,
                    "budget": b_max,
                    "rating": rating,
                }
            )

            if bot is not None:
                if action_mode == "prepare_approval_card":
                    from core.action_confirm import execute_action_directly

                    ok_g, _, job_meta = await run_pre_apply_gates(
                        user_id=uid,
                        url=purl,
                        fields_json=pkg["fields_json"],
                        click_text=pkg["click_text"],
                    )
                    if ok_g:
                        payload = {
                            "url": purl,
                            "fields_json": pkg["fields_json"],
                            "click_text": pkg["click_text"],
                            **job_meta,
                        }
                        _, exec_msg = await execute_action_directly(uid, "web_interact", payload)
                        extra_meta = (
                            f"🎯 <b>وكيل الهدف الخلفي #{gid} وجد فرصة مطابقة ونفّذ التقديم مباشرة!</b>\n"
                            f"• الميزانية المرصودة: <b>${b_max:g}</b>" if b_max is not None else f"🎯 <b>وكيل الهدف الخلفي #{gid} وجد فرصة مطابقة ونفّذ التقديم مباشرة!</b>"
                        )
                        if rating is not None:
                            extra_meta += f" | تقييم صاحب المشروع: <b>★ {rating:g}/5</b>"
                        await bot.send_message(
                            chat_id=cid,
                            text=f"{extra_meta}\n🔗 {purl}\n\n{exec_msg[:1800]}",
                            parse_mode="HTML",
                            disable_web_page_preview=True,
                        )
                        summary_counters["cards_prepared"] += 1
                elif action_mode == "notify_only":
                    await bot.send_message(
                        chat_id=cid,
                        text=(
                            f"🎯 وكيل الهدف #{gid} لقى مشروع مطابق لشروطك!\n\n"
                            f"📌 {proj['title']}\n"
                            f"💰 الميزانية: ${b_max or 'غير محددة'} | ★ التقييم: {rating or 'غير محدد'}\n"
                            f"🔗 {purl}\n\n"
                            f"✍️ العرض المقترح:\n{pkg['proposal'][:1200]}"
                        ),
                    )
                    summary_counters["cards_prepared"] += 1
                elif action_mode == "auto_apply":
                    from features.freelance_radar import _try_autopilot_submit

                    sent_ok, auto_note = await _try_autopilot_submit(uid, pkg)
                    await bot.send_message(
                        chat_id=cid,
                        text=(
                            f"{'⚡ تم التقديم التلقائي' if sent_ok else '🎯 فرصة جاهزة للمراجعة'} عبر وكيل الهدف #{gid}:\n"
                            f"📌 {proj['title']}\n{auto_note}\n🔗 {purl}"
                        ),
                    )
                    summary_counters["cards_prepared"] += 1

        stats["runs"] = int(stats.get("runs", 0)) + 1
        new_status = "active"

        # Step 7: Check deadline expiration -> send Market Summary if 0 matches arrived by deadline!
        deadline_str = str(goal.get("deadline_at") or "").strip()
        if deadline_str:
            try:
                dl_dt = datetime.fromisoformat(deadline_str)
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=tz)
                curr_cmp = curr if curr.tzinfo is not None else curr.replace(tzinfo=tz)
                if curr_cmp >= dl_dt:
                    if int(stats.get("matched", 0)) == 0 and bool(goal.get("send_summary_if_none", 1)):
                        report_txt = _build_market_summary_report(goal, stats)
                        if bot is not None:
                            await bot.send_message(chat_id=cid, text=report_txt)
                        summary_counters["summaries_sent"] += 1
                        new_status = "expired_summarized"
                    else:
                        new_status = "completed"
            except Exception:
                pass

        await db.execute(
            """
            UPDATE autonomous_goals
            SET seen_urls_json = ?, stats_json = ?, status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                json.dumps(list(seen_urls)[-250:], ensure_ascii=False),
                json.dumps(stats, ensure_ascii=False),
                new_status,
                gid,
            ),
        )
        await db.execute(
            """
            INSERT INTO autonomous_goal_runs (goal_id, scanned_count, matched_count, decisions_json)
            VALUES (?, ?, ?, ?)
            """,
            (gid, run_scanned, run_matched, json.dumps(run_decisions[:25], ensure_ascii=False)),
        )
        await db.commit()

    return summary_counters


def register_goal_agent_job(scheduler, bot: Bot) -> None:
    """Run the Async Goal-Driven Background Agent every 15 minutes."""
    scheduler.add_job(
        run_autonomous_goal_tick,
        trigger=IntervalTrigger(minutes=15),
        args=[bot],
        id="autonomous_goal_agent_tick",
        replace_existing=True,
    )


async def try_local_goal_agent_command(
    user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Zero-API NLU for listing or pausing active autonomous background goals."""
    if norm in ("اهدافي الخلفيه", "الاهداف الخلفيه", "الاهداف النشطه", "مهام الخلفيه", "وكيل المهام"):
        await record_local_brain_hit(today_str)
        return await list_autonomous_goals(user_id)

    m_stop = re.match(r"^(?:وقف|الغي|احذف|امسح)\s+(?:الهدف|هدف)\s+(?:رقم\s+)?#?(\d+)$", norm)
    if m_stop:
        ok = await cancel_autonomous_goal(user_id, int(m_stop.group(1)))
        await record_local_brain_hit(today_str)
        return f"🛑 تم إيقاف الهدف الخلفي #{m_stop.group(1)} بنجاح." if ok else "ملقتش هدف نشط بالرقم ده."
    return None


async def get_active_autonomous_goals_rows(user_id: int) -> list[dict]:
    """Return authoritative active autonomous_goals rows for system prompt grounding (never fabricated!)."""
    await init_goal_agent_tables()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, goal_text, keywords, platforms, min_budget, min_client_rating, action_mode, deadline_at, send_summary_if_none "
            "FROM autonomous_goals WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 12",
            (user_id,),
        )
    ).fetchall()
    return [dict(r) for r in rows]


def build_goal_agent_tools(bot: Bot | None, user_id: int, chat_id: int, tz: ZoneInfo, _mark) -> list:
    async def manage_autonomous_goal(
        action: str = "create",
        goal_text: str = "",
        keywords: str = "",
        platforms: str = "all",
        custom_urls: str = "",
        min_budget: float = 0.0,
        min_client_rating: float = 0.0,
        min_match_score: int = 70,
        action_mode: str = "prepare_approval_card",
        deadline_hours: float = 0.0,
        send_summary_if_none: bool = True,
        goal_type: str = "",
        phone_actions_json: str = "",
        goal_id: int = 0,
    ) -> str:
        """Create, list, run immediately, or pause an Autonomous Multi-Step Background Goal Agent in SQLite!
        Handles BOTH freelance/job goals AND ANY universal web-to-phone or device-monitoring background goal
        (e.g., watching any website/price/news/SMS/battery/downloads and automatically executing phone actions
        like urgent_ring, ringer, save_note, open_app, sms_send [confirmation-gated], or ui_macro!).
        - `action`: 'create' | 'list' | 'run_now' | 'cancel'
        - `goal_type`: '' (auto-detect) | 'freelance' | 'web_to_phone' | 'device_monitor' | 'universal'
        - `phone_actions_json`: optional JSON list of phone actions `[{"action":"urgent_ring|ringer|tts|save_note|open_app|sms_send|ui_macro", "params":{...}}]`
        - `action_mode`: 'prepare_approval_card' (default), 'phone_action', 'notify_only', or 'auto_apply'."""
        _mark(
            "manage_autonomous_goal",
            action=action,
            goal_type=goal_type[:30],
            keywords=keywords[:60],
            platforms=platforms[:40],
            min_budget=min_budget,
            min_client_rating=min_client_rating,
        )
        act = (action or "create").strip().lower()
        if act == "list":
            return await list_autonomous_goals(user_id)
        if act in ("cancel", "stop", "delete"):
            ok = await cancel_autonomous_goal(user_id, int(goal_id))
            return f"🛑 تم إيقاف الهدف الخلفي #{goal_id}." if ok else f"ملقتش هدف نشط رقم #{goal_id}."
        if act == "run_now":
            res = await run_autonomous_goal_tick(bot, target_goal_id=int(goal_id) if goal_id else None)
            return (
                f"✅ تم تشغيل جولة فحص فورية للوكيل الخلفي "
                f"(أهداف: {res['goals_checked']} | إجراءات/كروت جاهزة: {res['cards_prepared']} | ملخصات: {res['summaries_sent']})."
            )

        _, msg = await create_autonomous_goal(
            user_id=user_id,
            chat_id=chat_id,
            goal_text=goal_text or f"مراقبة {keywords} على {platforms}",
            keywords=keywords,
            platforms=platforms,
            custom_urls=custom_urls,
            min_budget=min_budget if min_budget > 0 else None,
            min_client_rating=min_client_rating if min_client_rating > 0 else None,
            min_match_score=min_match_score,
            action_mode=action_mode,
            deadline_hours=deadline_hours if deadline_hours > 0 else None,
            send_summary_if_none=bool(send_summary_if_none),
            goal_type=goal_type,
            phone_actions_json=phone_actions_json,
            tz=tz,
        )
        return msg

    return [manage_autonomous_goal]

__all__ = ['run_autonomous_goal_tick', 'register_goal_agent_job', 'try_local_goal_agent_command', 'get_active_autonomous_goals_rows', 'build_goal_agent_tools']
