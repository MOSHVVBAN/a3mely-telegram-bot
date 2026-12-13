from features.goals.store_and_parser import *  # noqa: F401,F403


async def create_autonomous_goal(
    user_id: int,
    chat_id: int,
    goal_text: str,
    *,
    keywords: str = "",
    platforms: str = "",
    custom_urls: str = "",
    min_budget: float | None = None,
    min_client_rating: float | None = None,
    min_match_score: int = 70,
    action_mode: str = "",
    deadline_hours: float | None = None,
    deadline_at: str = "",
    send_summary_if_none: bool = True,
    goal_type: str = "",
    phone_actions_json: str = "",
    tz: ZoneInfo | None = None,
) -> tuple[int, str]:
    """Create and persist a Goal-Driven Background Agent mission in SQLite (freelance OR universal web+phone)."""
    await init_goal_agent_tables()
    used_tz = tz or get_tz()
    parsed = parse_goal_constraints(goal_text, tz=used_tz)

    from features.goal_planner import build_universal_goal_plan, is_universal_or_phone_goal

    is_universal = is_universal_or_phone_goal(goal_text, explicit_goal_type=goal_type, phone_actions_json=phone_actions_json)
    univ_plan = (
        build_universal_goal_plan(
            goal_text,
            custom_urls=custom_urls or parsed["custom_urls"],
            keywords=keywords or parsed["keywords"],
            phone_actions_json=phone_actions_json,
        )
        if is_universal
        else {}
    )
    final_goal_type = str(univ_plan.get("goal_type") or "freelance") if is_universal else "freelance"
    final_phone_actions = list(univ_plan.get("phone_actions") or [])

    final_kw = keywords.strip() or parsed["keywords"]
    final_plats = platforms.strip() or parsed["platforms"] or "all"
    final_urls = custom_urls.strip() or parsed["custom_urls"]
    final_budget = float(min_budget) if (min_budget is not None and float(min_budget) > 0) else parsed["min_budget"]
    final_rating = float(min_client_rating) if (min_client_rating is not None and float(min_client_rating) > 0) else parsed["min_client_rating"]
    final_action = (action_mode.strip().lower() if action_mode.strip() else parsed["action_mode"])
    if final_action not in ("prepare_approval_card", "notify_only", "auto_apply", "phone_action"):
        final_action = "phone_action" if final_phone_actions else "prepare_approval_card"
    elif is_universal and final_phone_actions and not action_mode.strip():
        final_action = "phone_action"

    final_deadline = deadline_at.strip()
    if not final_deadline:
        if deadline_hours and float(deadline_hours) > 0:
            final_deadline = (datetime.now(used_tz) + timedelta(hours=float(deadline_hours))).isoformat()
        else:
            final_deadline = parsed["deadline_at"]
    final_send_summary = bool(send_summary_if_none) and bool(parsed.get("send_summary_if_none", True))

    init_stats = {
        "runs": 0,
        "scanned": 0,
        "matched": 0,
        "rejected_keyword": 0,
        "rejected_budget": 0,
        "rejected_rating": 0,
        "rejected_quality": 0,
        "budgets_seen": [],
        "ratings_seen": [],
        "sample_titles": [],
        "reject_log": [],
    }

    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO autonomous_goals (
            user_id, chat_id, goal_text, keywords, platforms, custom_urls,
            min_budget, min_client_rating, min_match_score, action_mode,
            deadline_at, send_summary_if_none, seen_urls_json, stats_json, status,
            goal_type, plan_json, step_state_json, phone_actions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, 'active', ?, ?, '{}', ?)
        """,
        (
            user_id,
            chat_id,
            goal_text.strip()[:500],
            final_kw[:200],
            final_plats[:120],
            final_urls[:500],
            final_budget,
            final_rating,
            max(40, min(95, int(min_match_score or 70))),
            final_action,
            final_deadline,
            1 if final_send_summary else 0,
            json.dumps(init_stats, ensure_ascii=False),
            final_goal_type,
            json.dumps(univ_plan, ensure_ascii=False),
            json.dumps(final_phone_actions, ensure_ascii=False),
        ),
    )
    await db.commit()
    goal_id = int(cur.lastrowid)
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass

    if is_universal:
        src_lbl = univ_plan.get("watch_source", "web_search")
        act_names = ", ".join(a.get("action", "") for a in final_phone_actions) or "تنبيه فوري على تليجرام"
        return (
            goal_id,
            f"🤖 تم تشغيل وكيل المهام الذاتية المستقلة #{goal_id} بنجاح!\n\n"
            f"• الهدف: {goal_text.strip()[:180]}\n"
            f"• مصدر المراقبة التكيفي: {src_lbl}\n"
            f"• التنفيذ التلقائي عند تحقق الشرط: {act_names}\n"
            f"• الموعد النهائي: {final_deadline[:16].replace('T', ' ')}\n\n"
            "الوكيل شغال في الخلفية باستمرار، بيتكيّف تلقائياً مع أي تغيير في المصادر، وهينفّذ خطوة بخطوة فور تحقق الشرط.",
        )

    conds: list[str] = []
    if final_kw:
        conds.append(f"• التخصص/الكلمات: {final_kw}")
    conds.append(f"• المنصات: {final_plats}")
    if final_budget is not None:
        conds.append(f"• الحد الأدنى للميزانية: ${final_budget:g}")
    if final_rating is not None:
        conds.append(f"• الحد الأدنى لتقييم العميل: {final_rating:g}/5")
    action_ar = {
        "prepare_approval_card": "كتابة عرض مخصص وتجهيزه في كارت الموافقة بضغطة واحدة",
        "auto_apply": "تقديم تلقائي بعد اجتياز الـ 8 بوابات والشروط بالكامل",
        "notify_only": "تنبيه فوري بتفاصيل الفرصة",
        "phone_action": "تنفيذ تلقائي على الموبايل عند تحقق الشرط",
    }[final_action]
    conds.append(f"• التصرف عند التطابق: {action_ar}")
    if final_deadline:
        conds.append(f"• موعد تقرير ملخص السوق (لو مفيش مطابق): {final_deadline[:16].replace('T', ' ')}")

    return (
        goal_id,
        f"🤖 تم تشغيل وكيل المهام الخلفية للهدف #{goal_id} بنجاح!\n\n"
        + "\n".join(conds)
        + "\n\nالوكيل هيفحص السوق باستمرار، يتجاهل المشاريع الضعيفة تلقائياً، ويتحرك فوراً مع الفرص القوية فقط.",
    )


async def list_autonomous_goals(user_id: int) -> str:
    await init_goal_agent_tables()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, goal_text, keywords, platforms, min_budget, min_client_rating, action_mode, status, deadline_at, send_summary_if_none, stats_json "
            "FROM autonomous_goals WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 15",
            (user_id,),
        )
    ).fetchall()

    # Also check if a general Freelance Radar subscription is active so the user sees the complete picture!
    radar_status: dict[str, Any] | None = None
    try:
        from features.freelance_radar import get_radar_status

        st_r = await get_radar_status(user_id)
        if st_r and int(st_r.get("active") or 0) == 1:
            radar_status = st_r
    except Exception:
        radar_status = None

    if not rows and not radar_status:
        return "🤖 مفيش أهداف خلفية أو رادارات مراقبة نشطة حالياً في قاعدة البيانات."

    lines: list[str] = []
    if rows:
        lines.append(f"🤖 أهدافك الخلفية النشطة ({len(rows)}):\n")
        mode_map = {
            "prepare_approval_card": "تجهيز عرض في كارت الموافقة",
            "auto_apply": "تقديم تلقائي",
            "notify_only": "تنبيه فقط",
        }
        for r in rows:
            try:
                st = json.loads(r["stats_json"] or "{}")
            except Exception:
                st = {}
            bud = f"≥${r['min_budget']:g}" if r["min_budget"] is not None else "غير محدد"
            rat = f"≥{r['min_client_rating']:g}/5" if r["min_client_rating"] is not None else "غير محدد"
            mode_ar = mode_map.get(str(r["action_mode"] or ""), "كارت الموافقة")
            sum_ar = "ملخص السوق عند الانتهاء" if int(r["send_summary_if_none"] or 0) else "صامت تماماً لو مفيش مطابق"
            dl = str(r["deadline_at"] or "")[:16].replace("T", " ") or "غير محدد"
            lines.append(
                f"• [هدف #{r['id']}] {r['goal_text'][:120]}\n"
                f"  - الكلمات: {r['keywords'] or 'عام'} | المنصات: {r['platforms']}\n"
                f"  - الميزانية: {bud} | تقييم العميل: {rat}\n"
                f"  - التصرف: {mode_ar} | عند عدم وجود مطابق: {sum_ar}\n"
                f"  - الموعد النهائي: {dl} | جولات الفحص: {st.get('runs', 0)} (فُحص {st.get('scanned', 0)} / مطابق {st.get('matched', 0)})"
            )
        lines.append("\nلإيقاف أي هدف اكتب: «وقف الهدف رقم 1»")
    else:
        lines.append("🤖 مفيش أهداف مشروطة (Autonomous Goals) مسجلة حالياً.")

    if radar_status:
        r_plats = radar_status.get("platforms") or "all"
        r_kws = radar_status.get("keywords") or "حسب بروفايلك"
        r_auto = "تقديم تلقائي" if int(radar_status.get("auto_apply") or 0) else "كارت موافقة قبل التقديم"
        lines.append(
            f"\n🎯 رادار الفرص العام نشط حالياً:\n"
            f"  - المنصات: {r_plats} | الكلمات: {r_kws} | الوضع: {r_auto}"
        )
    return "\n".join(lines)


async def cancel_autonomous_goal(user_id: int, goal_id: int) -> bool:
    await init_goal_agent_tables()
    db = await get_db()
    cur = await db.execute(
        "UPDATE autonomous_goals SET status = 'paused', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ? AND status = 'active'",
        (goal_id, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


def _build_market_summary_report(goal: dict[str, Any], stats: dict[str, Any]) -> str:
    """Build a crisp Arabic Market Summary Report when a goal deadline arrives with 0 qualifying matches."""
    scanned = int(stats.get("scanned", 0))
    runs = int(stats.get("runs", 0))
    rej_kw = int(stats.get("rejected_keyword", 0))
    rej_bud = int(stats.get("rejected_budget", 0))
    rej_rat = int(stats.get("rejected_rating", 0))
    rej_qual = int(stats.get("rejected_quality", 0))
    budgets = [float(b) for b in (stats.get("budgets_seen") or []) if isinstance(b, (int, float))]
    ratings = [float(r) for r in (stats.get("ratings_seen") or []) if isinstance(r, (int, float))]
    titles = list(stats.get("sample_titles") or [])[:5]

    kw_lbl = goal.get("keywords") or "المجال المطلوب"
    plats = goal.get("platforms") or "المنصات المختارة"
    avg_b = round(sum(budgets) / len(budgets), 1) if budgets else None
    max_b = round(max(budgets), 1) if budgets else None
    avg_r = round(sum(ratings) / len(ratings), 2) if ratings else None

    lines = [
        f"📊 ملخص السوق — الهدف #{goal['id']} ({kw_lbl} على {plats})",
        "",
        f"انتهت مهلة المتابعة بدون ظهور مشروع واحد يستوفي كل شروطك معاً، وده ملخص اللي رصدته خلال {max(1, runs)} جولة فحص:",
        f"• إجمالي المشاريع التي تم فحصها: {scanned} مشروع",
    ]
    if avg_b is not None:
        lines.append(f"• متوسط الميزانيات المرصودة: ${avg_b:g} (أعلى ميزانية: ${max_b:g})")
    if avg_r is not None:
        lines.append(f"• متوسط تقييم أصحاب المشاريع: {avg_r:g}/5")

    reasons: list[str] = []
    if rej_bud:
        reasons.append(f"{rej_bud} بميزانية أقل من الحد المطلوب")
    if rej_rat:
        reasons.append(f"{rej_rat} بتقييم عميل أقل من المطلوب")
    if rej_kw:
        reasons.append(f"{rej_kw} خارج تخصص ({kw_lbl})")
    if rej_qual:
        reasons.append(f"{rej_qual} لم تجتز فحص الجودة والمخاطر بالـ 8 بوابات")
    if reasons:
        lines.append("• أسباب الاستبعاد: " + "، ".join(reasons))
    if titles:
        lines.append("\n📌 أمثلة من المشاريع اللي نزلت في السوق:")
        for t in titles:
            lines.append(f"  - {t[:90]}")

    # Optional short strategic advice
    if rej_bud and not rej_kw:
        tip = "السوق فيه طلب فعلي لكن الميزانيات كانت أقل من شرطك؛ ممكن تجرب خفض حد الميزانية شوية أو توسيع المنصات (مثل Upwork / RemoteOK)."
    elif scanned == 0 or rej_kw == scanned:
        tip = f"كان في هدوء ملحوظ في مشاريع «{kw_lbl}» خلال الفترة دي؛ ممكن أكمّل المتابعة يومين كمان أو أوسّع الكلمات المفتاحية."
    else:
        tip = "تقدر تقولي «شغّل هدف جديد» بشروط أوسع لو حابب نكمل المتابعة."
    lines.append(f"\n💡 التوصية: {tip}")
    return "\n".join(lines)

__all__ = ['create_autonomous_goal', 'list_autonomous_goals', 'cancel_autonomous_goal', '_build_market_summary_report']
