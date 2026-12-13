"""Evolution tests: part3_phone_and_vision."""
from tests.evolution.base import *  # noqa: F401,F403


class Part3PhoneAndVisionMixin:
    async def test_normal_reminder_vs_wakeup_alarm_buttons_and_no_nag_spam(self):
        from core.nag_alarm import (
            _active_nag_tasks,
            acknowledge_nag,
            build_alarm_keyboard,
            compose_nag_message,
            is_wakeup_alarm_text,
            start_nagging_sequence,
        )
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()

        # 1. Classification: normal study/meeting reminders vs explicit wake-up alarms
        self.assertFalse(is_wakeup_alarm_text("تذكير: مذاكرة السوفت وير عشان البروجيكت"))
        self.assertFalse(is_wakeup_alarm_text("ميتنج الساعة 7"))
        self.assertTrue(is_wakeup_alarm_text("صحيني الساعة 7 الصبح"))
        self.assertTrue(is_wakeup_alarm_text("منبه الفجر"))

        # 2. Normal reminder keyboard uses '✅ تمام' & '⏳ أجّله 10 د' (NEVER 'صحيت' or 'غفوة')
        kb_rem = build_alarm_keyboard(501, is_recurring=False, is_wakeup=False)
        btn_texts_rem = [b.text for row in kb_rem.inline_keyboard for b in row]
        self.assertIn("✅ تمام", btn_texts_rem)
        self.assertIn("⏳ أجّله 10 د", btn_texts_rem)
        self.assertFalse(any("صحيت" in t or "غفوة" in t for t in btn_texts_rem))

        # 3. Normal reminder message strips duplicate 'تذكير:' prefix and has zero sleep/wake-up phrasing
        msg_rem = compose_nag_message(
            0, "تذكير: مذاكرة السوفت وير عشان البروجيكت", "محمد", "ar_eg", "pampered", is_wakeup=False
        )
        self.assertIn("مذاكرة السوفت وير عشان البروجيكت", msg_rem)
        self.assertNotIn("«تذكير:", msg_rem)
        self.assertNotIn("صحيت", msg_rem)
        self.assertNotIn("غفوة", msg_rem)
        self.assertNotIn("اصحى", msg_rem)

        # 4. start_nagging_sequence for a normal reminder sends ONCE and does NOT start a nagging spam loop!
        sent_payloads: list[dict] = []

        async def _fake_send(bot, chat_id, text, reply_markup=None, user_id=None):
            sent_payloads.append({"chat_id": chat_id, "text": text, "kb": reply_markup})
            return True

        await start_nagging_sequence(
            _fake_send,
            bot=None,
            reminder_id=501,
            user_id=941,
            chat_id=941,
            text="تذكير: مذاكرة السوفت وير عشان البروجيكت",
        )
        self.assertEqual(len(sent_payloads), 1)
        self.assertNotIn(501, _active_nag_tasks)

        # 5. Explicit wake-up alarm DOES keep wake-up buttons and nagging loop
        kb_wake = build_alarm_keyboard(502, is_recurring=False, is_wakeup=True)
        btn_texts_wake = [b.text for row in kb_wake.inline_keyboard for b in row]
        self.assertIn("✅ صحيت / تمام", btn_texts_wake)
        self.assertIn("⏰ غفوة 10 د", btn_texts_wake)

        await start_nagging_sequence(
            _fake_send,
            bot=None,
            reminder_id=502,
            user_id=941,
            chat_id=941,
            text="صحيني الساعة 7 الصبح",
        )
        self.assertIn(502, _active_nag_tasks)
        acknowledge_nag(502)

    # 42. Repeated Timed Reminder Requests Force Real Tool Execution (Never Falsely Claim 'متسجلين من المرة اللي فاتت')
    async def test_repeated_timed_reminder_forces_real_tool_execution_no_fake_already_scheduled(self):
        import types as py_types

        import core.agent as agent_mod
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        uid = 942
        user_msg = "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير علشان البروجيكت وفي ميتنج الساعه 7 يعني بعد ساعتين"

        # 1. Gemini first replies "التذكيرين متسجلين من المرة اللي فاتت" with ZERO tool calls -> guard forces retry!
        sent_prompts: list[str] = []

        class _FakeRetryChat:
            async def send_message(self, parts):
                sent_prompts.append(str(parts))
                if len(sent_prompts) == 1:
                    return py_types.SimpleNamespace(
                        text="ولا يهمك يا وحش، التذكيرين متسجلين وشغالين تمام التمام من المرة اللي فاتت!"
                    )
                return py_types.SimpleNamespace(text="تم تسجيل التذكيرين من جديد بنجاح ✅")

        class _FakeClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(
                        create=lambda model, history, config: _FakeRetryChat()
                    )
                )

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )
        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ):
            reply, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=user_msg, user_first_name="محمد"
            )

        self.assertEqual(len(sent_prompts), 2, "Anti-hallucination guard must force a retry when 0 tools ran!")
        self.assertIn("create_reminder", sent_prompts[1])
        self.assertIn("تم تسجيل التذكيرين", reply)

        # 2. During a Gemini 503 outage (Groq text-only fallback), NEVER lie that the reminder was scheduled!
        class _Fail503Chat:
            async def send_message(self, parts):
                raise RuntimeError("503 UNAVAILABLE")

        class _FailClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(
                        create=lambda model, history, config: _Fail503Chat()
                    )
                )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FailClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "groq_chat_sync", return_value="ظبطتهالك يا وحش هفكرك بعد 5 دقايق!"
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            agent_mod.asyncio, "sleep", new=AsyncMock()
        ):
            reply_groq, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=user_msg, user_first_name="محمد"
            )

        self.assertIn("ماتسجلش فعلياً", reply_groq)
        self.assertNotIn("ظبطتهالك", reply_groq)

    # 43. Real-Time Clock Remaining Duration Math & Adaptive User-Mirroring Tone (No Unsolicited 'يا غالي'/'يا وحش')
    async def test_real_time_clock_math_and_adaptive_user_mirroring_tone(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        from core.tools_productivity import build_productivity_tools
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.style_learner import build_style_prompt_hint, get_user_style, observe_user_style

        await init_knowledge_tables()
        uid = 943
        tz = ZoneInfo("Africa/Cairo")

        # 1. create_reminder computes exact real remaining duration from Now (e.g. 70 mins -> "بعد ساعة و10 دقايق")
        tools = build_productivity_tools(None, uid, uid, tz, lambda *a, **kw: None)
        create_rem = [t for t in tools if t.__name__ == "create_reminder"][0]
        target_70m = (datetime.now(tz) + timedelta(minutes=70)).strftime("%Y-%m-%d %H:%M")
        res = await create_rem(text="ميتنج الساعة 7", exact_datetime=target_70m)
        self.assertIn("ACTUAL remaining time from Now", res)
        self.assertIn("ساعة و10 دقايق", res)

        # 2. Adaptive style learner defaults to 'natural', mirrors slang ONLY when used, and decays back on calm messages
        st0 = await get_user_style(uid)
        self.assertEqual(st0["tone"], "natural")
        hint_nat = build_style_prompt_hint(st0, target_lang="ar")
        self.assertIn("يا غالي", hint_nat)
        self.assertIn("DO NOT use unsolicited nicknames", hint_nat)

        # User uses buddy slang -> mirrors casual
        st_bro = await observe_user_style(uid, "ازيك يا صاحبي عامل ايه يا وحش")
        self.assertEqual(st_bro["tone"], "casual")

        # User sends a normal calm message -> gracefully returns to natural without staying stuck in hype slang!
        st_calm = await observe_user_style(uid, "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير عشان البروجيكت")
        self.assertEqual(st_calm["tone"], "natural")

        # User writes formally -> mirrors formal
        st_formal = await observe_user_style(uid, "لو سمحت ممكن تذكرني بالاجتماع القادم")
        self.assertEqual(st_formal["tone"], "formal")

    # 44. Zero-Failure Compound & Multi-Clause Timed Reminders ($0 API, Immune to 503 Outages)
    async def test_zero_failure_compound_multi_reminder_local_nlu(self):
        from datetime import datetime
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        import core.local_brain as lb_mod
        from core.db import get_user_active_reminders
        from features.bills_splitter import init_bills_table
        from features.exam_coach import init_exams_table
        from features.habits import init_habits_tables
        from features.med_tracker import init_med_tracker_table
        from features.pomodoro import init_pomodoro_tables
        from features.price_watchdog import init_watchdog_table
        from features.vault import init_vault_table
        from features.web_workflows import init_web_workflows_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_tools import init_learned_apps_table
        from phone.context_triggers import init_context_triggers_table
        from phone.smart_routines import init_routines_table

        await init_knowledge_tables()
        await init_routines_table()
        await init_context_triggers_table()
        await init_habits_tables()
        await init_pomodoro_tables()
        await init_exams_table()
        await init_med_tracker_table()
        await init_bills_table()
        await init_vault_table()
        await init_watchdog_table()
        await init_learned_apps_table()
        await init_web_workflows_table()
        tz = ZoneInfo("Africa/Cairo")
        fixed_now = datetime(2026, 12, 9, 17, 50, 10, tzinfo=tz)

        class _FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

        uid = 944
        exact_user_prompt = (
            "عايزك تفكرني بعد 5 دقايق اذاكر السوفت وير علشان البروجيكت "
            "وفي ميتنج الساعه 7 يعني بعد ساعتين"
        )

        with patch.object(lb_mod, "datetime", _FixedDatetime), patch(
            "core.local_brain_helpers.set_alarm_with_smart_fallback", new=AsyncMock()
        ) as mock_alarm:
            res = await lb_mod.try_local_brain(None, uid, uid, exact_user_prompt, tz)

        self.assertIsNotNone(res)
        reply, _ = res
        mock_alarm.assert_not_awaited()
        self.assertIn("في الشات", reply)
        self.assertIn("بعد 5 دقايق", reply)
        self.assertIn("ساعة و10 دقايق", reply)
        self.assertNotIn("يا وحش", reply)
        self.assertNotIn("يا غالي", reply)

        active = await get_user_active_reminders(uid)
        self.assertEqual(len(active), 2)
        run_times = sorted(r["run_at"][11:16] for r in active)
        self.assertEqual(run_times, ["17:55", "19:00"])

        # Multi-clause with quarter-hour & explicit evening clock time
        uid2 = 9441
        prompt2 = "فكرني بعد ربع ساعة أكلم أحمد والساعة 9 بالليل أراجع الشبكات"
        with patch.object(lb_mod, "datetime", _FixedDatetime):
            res2 = await lb_mod.try_local_brain(None, uid2, uid2, prompt2, tz)
        self.assertIsNotNone(res2)
        active2 = await get_user_active_reminders(uid2)
        self.assertEqual(len(active2), 2)
        self.assertEqual(sorted(r["run_at"][11:16] for r in active2), ["18:05", "21:00"])

        # Conditional/exam entity rules & mixed non-reminder commands MUST bypass to full AI Agent!
        for bypass_prompt in (
            "عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله",
            "عايزك تنبهني قبل كل فاتورة ب 3 ايام عشان مادفعش غرامة",
            "فكرني بعد 5 دقايق أشرب مية وصرفت 50 جنيه قهوة",
        ):
            with patch.object(lb_mod, "datetime", _FixedDatetime):
                self.assertIsNone(
                    await lb_mod.try_local_brain(None, 9442, 9442, bypass_prompt, tz),
                    f"Must bypass to full AI Agent: {bypass_prompt}",
                )

    # 45. Gradual Student Model Live Rollout: Shadow Telemetry, Hybrid Tool Execution & Safe Fallback
    async def test_gradual_student_model_shadow_hybrid_primary_and_tool_exec(self):
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import get_user_active_reminders
        from knowledge.distillation.owner_train_commands import handle_student_mode
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await sm.init_student_model_tables()

        uid = 945
        bot = _FakeBot()

        # 1. Owner switches to 'shadow' mode -> persisted in DB
        await sm.set_student_routing_mode("shadow")
        self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )

        class _ChatShadow:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(text="أهلاً يا محمد، تقدر تبدأ بالمراجعة الأساسية.")

        class _ClientShadow:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _ChatShadow())
                )

        async def _fake_shadow_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": "ممكن تبدأ بالمفاهيم الأساسية خطوة بخطوة.",
                "tool_calls": [],
                "reply": "ممكن تبدأ بالمفاهيم الأساسية خطوة بخطوة.",
            }

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_ClientShadow()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_fake_shadow_student
        ):
            reply_shadow, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="اشرحلي قواعد البيانات باختصار", user_first_name="محمد"
            )
            await asyncio.sleep(0.05)

        self.assertIn("بالمراجعة", reply_shadow)
        summary = await sm.get_student_eval_summary()
        self.assertGreaterEqual(summary["shadow_count"], 1)
        self.assertEqual(summary["tool_match_rate"], 1.0)
        self.assertEqual(summary["lang_match_rate"], 1.0)

        # 2. Switch to 'hybrid' mode -> Student Model executes real Python `create_reminder` tool directly ($0 Cloud API!)
        await sm.set_student_routing_mode("hybrid")
        self.assertTrue(sm.is_student_hybrid_eligible("فكرني بعد 20 دقيقة أشرب مية"))
        self.assertFalse(sm.is_student_hybrid_eligible("قدملي علي المشروع ده في مستقل"))

        step_responses = [
            {
                "raw": '<tool_call>\n{"name": "create_reminder", "arguments": {"text": "أشرب مية", "minutes_from_now": "20"}}\n</tool_call>',
                "tool_calls": [{"name": "create_reminder", "arguments": {"text": "أشرب مية", "minutes_from_now": "20"}}],
                "reply": "",
            },
            {
                "raw": "تمام يا محمد، هبعتلك في الشات بعد 20 دقيقة عشان تشرب مية.",
                "tool_calls": [],
                "reply": "تمام يا محمد، هبعتلك في الشات بعد 20 دقيقة عشان تشرب مية.",
            },
        ]

        async def _fake_hybrid_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return step_responses.pop(0)

        from core.tools_productivity import build_productivity_tools

        def _fake_build_prod_tools(b, u, c, tz_arg, tracker, **kwargs):
            def _mk_fn(name: str = "other", args: dict | None = None, **kw):
                tracker["called"] = True
                merged = dict(args or {})
                merged.update(kw)
                tracker.setdefault("calls", []).append({"name": name, "arguments": merged, "args": merged})
            return build_productivity_tools(b, u, c, tz_arg, _mk_fn)

        gemini_should_not_run = AsyncMock(side_effect=AssertionError("Gemini must NOT run when hybrid succeeds!"))
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", side_effect=gemini_should_not_run
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", side_effect=_fake_build_prod_tools
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_fake_hybrid_student
        ):
            reply_hybrid, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="فكرني بعد 20 دقيقة أشرب مية", user_first_name="محمد"
            )

        self.assertIn("20 دقيقة", reply_hybrid)
        rems_hybrid = await get_user_active_reminders(uid)
        self.assertEqual(len(rems_hybrid), 1)
        self.assertEqual(rems_hybrid[0]["text"], "أشرب مية")

        # 3. Safe fallback in 'primary' mode if student emits unknown tool -> transparently falls back to Gemini
        await sm.set_student_routing_mode("primary")

        class _GeminiBackupChat:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(text="تم التعامل عبر الاحتياطي بأمان.")

        class _GeminiBackupClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _GeminiBackupChat())
                )

        async def _failing_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": '<tool_call>{"name": "nonexistent_tool", "arguments": {}}</tool_call>',
                "tool_calls": [{"name": "nonexistent_tool", "arguments": {}}],
                "reply": "",
            }

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_GeminiBackupClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            agent_mod, "record_training_trace", new=AsyncMock()
        ), patch.object(
            sm, "ask_student_model_structured", side_effect=_failing_student
        ):
            reply_fallback, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="نفذ طلب متقدم", user_first_name="محمد"
            )
        self.assertIn("الاحتياطي", reply_fallback)

        # 4. Owner command `/student_mode off` updates SQLite routing mode cleanly
        fake_owner_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=uid, username="owner"),
            text="/student_mode off",
            answer=AsyncMock(),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch(
            "knowledge.distillation.owner_train_commands.backup_db_snapshot", new=AsyncMock()
        ):
            await handle_student_mode(fake_owner_msg)
        self.assertEqual(await sm.get_effective_student_routing_mode(), "off")
        fake_owner_msg.answer.assert_awaited_once()

    # 46. Persistent Web Session Memory in SQLite Across Simulated Server Restart
    async def test_web_session_memory_persists_across_server_restart_sqlite(self):
        import sqlite3
        import time as py_time

        from core.web_session_memory import (
            _WEB_SESSIONS,
            clear_web_session_memory,
            format_recent_web_links_for_agent,
            get_read_page_snapshot,
            has_active_web_session,
            init_web_session_memory_tables,
            record_browsed_links,
            record_read_page_snapshot,
            sanitize_and_repair_url,
        )

        uid = 946
        clear_web_session_memory(uid)
        await init_web_session_memory_tables()

        record_browsed_links(
            uid,
            "https://www.fiverr.com/moshvvban",
            [
                ("Portfolio Showcase", "https://www.fiverr.com/users/moshvvban/portfolio"),
                ("E-Commerce Project", "https://mostaql.com/project/1297704-متجر-الكتروني"),
            ],
        )
        record_read_page_snapshot(
            uid,
            "https://www.fiverr.com/moshvvban",
            "TITLE: Mohamed | Fiverr\n\nTEXT:\nI'm Mohamed, a Web Developer working on building websites and web applications.",
        )

        # Simulate complete server/process restart: wipe ALL RAM dicts!
        _WEB_SESSIONS.clear()

        self.assertTrue(has_active_web_session(uid))
        ctx = format_recent_web_links_for_agent(uid, "Portfolio")
        self.assertIn("fiverr.com", ctx)
        self.assertIn("I'm Mohamed, a Web Developer", ctx)

        snap = get_read_page_snapshot(uid, "https://www.fiverr.com/moshvvban")
        self.assertIsNotNone(snap)
        self.assertIn("Web Developer", snap["text"])

        repaired = sanitize_and_repair_url("https://mostaql.com/project/1297704-%D8%R", user_id=uid)
        self.assertIn("/project/1297704", repaired)

        # Verify expired SQLite rows (>7200s) prune cleanly on cold reload
        _WEB_SESSIONS.clear()
        conn = sqlite3.connect(self._db_path)
        conn.execute("UPDATE web_session_state SET updated_epoch = ? WHERE user_id = ?", (py_time.time() - 8000.0, uid))
        conn.commit()
        conn.close()
        self.assertFalse(has_active_web_session(uid))

    # 47. Auto-Regression Flywheel: Real Correction -> Golden Trace (q=4) + Dynamic Eval Gate
    async def test_auto_regression_flywheel_captures_real_corrections_and_eval_gates(self):
        import sqlite3
        import types as py_types

        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import save_message
        from knowledge.distillation import (
            get_trace_stats,
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.fts_store import init_knowledge_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions
        from training.kaggle.train_a3mely import _load_dynamic_benchmark_cases

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 947
        bot = _FakeBot()
        await save_message(uid, "user", "عايزك تدخل ع Portfolio وتشوف اي اللي جوا")
        await save_message(
            uid,
            "model",
            "دخلت على بورتفوليو VORA (https://vora-portfolio.vercel.app) ولقيت نبذة عن البراند.",
        )

        fake_types = py_types.SimpleNamespace(
            Content=lambda role, parts: {"role": role, "parts": parts},
            Part=py_types.SimpleNamespace(from_text=lambda text: text, from_bytes=lambda data, mime_type: data),
            GenerateContentConfig=lambda **kw: py_types.SimpleNamespace(**kw),
        )

        def _tools_recording(b, u, c, tz_arg, tracker, **kwargs):
            def _mark():
                tracker["called"] = True
                tracker["calls"].append(
                    {
                        "name": "browse_website_via_phone",
                        "arguments": {
                            "url": "https://www.fiverr.com/",
                            "mode": "read",
                            "find_text": "Portfolio",
                        },
                    }
                )

            _mark()
            return []

        class _FixChat:
            async def send_message(self, parts):
                return py_types.SimpleNamespace(
                    text="تمام يا محمد، دخلت على البورتفوليو جوه حسابك في fiverr.com وقرأت تفاصيل المشاريع."
                )

        class _FixClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda model, history, config: _FixChat())
                )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_FixClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", side_effect=_tools_recording
        ):
            fixed_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="انا كان قصدي بورتفوليو فايفر مش VORA",
                user_first_name="محمد",
            )

        self.assertIn("fiverr.com", fixed_reply)

        # 1) Golden high-priority training trace saved with source='regression_correction' & quality_score=4
        stats = await get_trace_stats()
        self.assertGreaterEqual(stats.get("regression_correction", 0), 1)
        conn = sqlite3.connect(self._db_path)
        tr_row = conn.execute(
            "SELECT user_prompt, quality_score FROM training_traces WHERE source='regression_correction' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(tr_row)
        self.assertIn("Portfolio", tr_row[0])
        self.assertEqual(int(tr_row[1]), 4)

        # 2) Persistent dynamic eval regression gate saved in SQLite & loaded by both eval_suite and Kaggle script
        dyn_cases = load_dynamic_eval_cases(self._db_path)
        self.assertEqual(len(dyn_cases), 1)
        dyn = dyn_cases[0]
        self.assertEqual(dyn["expected_tool"], "browse_website_via_phone")
        self.assertTrue(any("vora" in f.lower() for f in dyn["forbidden_substrings"]))

        kaggle_dyn = _load_dynamic_benchmark_cases(self._db_path)
        self.assertEqual(len(kaggle_dyn), 1)
        self.assertEqual(kaggle_dyn[0]["id"], dyn["id"])

        # 3) Future model repeating VORA mistake FAILS dynamic gate, while corrected Fiverr call PASSES!
        base_preds = {c["id"]: "" for c in GOLDEN_EVAL_CASES}
        bad_preds = {
            **base_preds,
            dyn["id"]: '<tool_call>{"name": "browse_website_via_phone", "arguments": {"url": "https://vora-portfolio.vercel.app"}}</tool_call>\nدخلت على بورتفوليو VORA',
        }
        res_bad = evaluate_predictions(bad_preds, db_path=self._db_path, include_dynamic=True)
        bad_dyn = [d for d in res_bad["details"] if d["id"] == dyn["id"]][0]
        self.assertFalse(bad_dyn["passed"])

        good_preds = {
            **base_preds,
            dyn["id"]: '<tool_call>{"name": "browse_website_via_phone", "arguments": {"url": "https://www.fiverr.com/", "mode": "read", "find_text": "Portfolio"}}</tool_call>\nدخلت على بورتفوليو فايفر على fiverr.com',
        }
        res_good = evaluate_predictions(good_preds, db_path=self._db_path, include_dynamic=True)
        good_dyn = [d for d in res_good["details"] if d["id"] == dyn["id"]][0]
        self.assertTrue(good_dyn["passed"])

    # 48. Smart 8-Gate Mostaql & Khamsat Radar + 1-Tap Review Card + Optional Autopilot
    async def test_smart_8gate_freelance_radar_one_tap_and_autopilot(self):
        import types as py_types
        import features.freelance_radar as fr
        from core.action_confirm import init_action_confirmations_table
        from core.tool_router import filter_tools_for_message
        from features.job_apply_engine import check_duplicate_application, init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_action_confirmations_table()
        await init_smart_profile_table()
        await init_job_applications_table()
        await fr.init_freelance_radar_table()

        uid = 948
        await upsert_smart_profile(
            uid,
            full_name="محمد",
            role_title="Python & FastAPI Backend Developer",
            skills="Python, FastAPI, Django, SQL, Telegram Bot, Automation",
            bio_summary="مطور بايثون وأنظمة خلفية",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # Dynamic router exposes manage_freelance_radar on radar / autopilot phrasing
        def manage_freelance_radar():
            pass

        def add_user_task():
            pass

        routed = filter_tools_for_message(
            [manage_freelance_radar, add_user_task],
            "لو لقيت وظيفة مناسبة في مستقل أو خمسات قدّم عليها من غير ما ترجعلي",
        )
        self.assertIn("manage_freelance_radar", [fn.__name__ for fn in routed])

        sample_feed = [
            {
                "id": "m_7001",
                "raw_id": "7001",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تصميم لوجو وهوية بصرية كاملة ببرنامج اليستريتور",
                "url": "https://mostaql.com/project/7001",
                "snippet": "مطلوب مصمم جرافيك محترف Illustrator Photoshop Branding.",
            },
            {
                "id": "m_7002",
                "raw_id": "7002",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "بناء API بـ FastAPI و Python",
                "url": "https://mostaql.com/project/7002",
                "snippet": "مطلوب عينة مجانية قبل التعاقد والتواصل والدفع خارج المنصة على واتساب مجانا.",
            },
            {
                "id": "k_8003",
                "raw_id": "8003",
                "platform": "Khamsat",
                "platform_ar": "خمسات",
                "title": "برمجة بوت تليجرام وربطه بـ FastAPI و SQL",
                "url": "https://khamsat.com/community/requests/8003",
                "snippet": "مطلوب مطور Python لبناء بوت تليجرام احترافي مع FastAPI وقاعدة بيانات SQL لمدة 5 أيام بميزانية 100 دولار.",
            },
        ]

        full_details_map = {
            "https://mostaql.com/project/7001": "مطلوب مصمم جرافيك Illustrator و Photoshop لتصميم شعار وهوية بصرية.",
            "https://mostaql.com/project/7002": "مطلوب مطور Python ولكن بشرط عمل عينة مجانية أولاً والدفع خارج المنصة على تلجرام.",
            "https://khamsat.com/community/requests/8003": (
                "مطلوب مطور Python و FastAPI و SQL لبناء بوت تليجرام وربطه بقاعدة بيانات SQLite "
                "لمدة 5 أيام بميزانية 100 دولار، وصف واضح ومحدد."
            ),
        }

        sent_messages: list[dict] = []

        class _RadarBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None):
                sent_messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
                return py_types.SimpleNamespace(message_id=len(sent_messages))

        radar_bot = _RadarBot()

        # 1) Default Alert Mode (auto_apply=False): filters weak + high-risk, alerts ONLY on Khamsat strong match!
        await fr.subscribe_radar(uid, uid, keywords="", platforms="mostaql,khamsat", auto_apply=False, min_match_score=70)
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=sample_feed), patch.object(
            fr, "_fetch_project_full_details_sync", side_effect=lambda u, fallback_text="": full_details_map.get(u, fallback_text)
        ), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، يمكنني تنفيذ بوت التليجرام وربطه بـ FastAPI و SQL خلال 5 أيام وفق خطة واضحة.",
        ):
            notified = await fr.run_freelance_radar_scan(radar_bot, target_user_id=uid)

        self.assertEqual(notified, 1)
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("خمسات", sent_messages[0]["text"])
        self.assertIn("FastAPI", sent_messages[0]["text"])
        cb_data = [btn.callback_data for row in sent_messages[0]["reply_markup"].inline_keyboard for btn in row if btn.callback_data]
        self.assertIn("fr_apply:k_8003", cb_data)
        self.assertIn("fr_prop:k_8003", cb_data)

        # Clicking 1-tap Apply executes directly WITHOUT opening a second Confirmation Card!
        async def _mock_khamsat_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: comment | CLICKED: أضف تعليقك\n\n"
                "URL: https://khamsat.com/community/requests/8003\n\nTEXT:\nتم إضافة تعليقك بنجاح\n",
            )

        with patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، مستعد لبناء بوت التليجرام باستخدام Python و FastAPI و SQL في 5 أيام.",
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_khamsat_submit):
            status = await fr.open_one_tap_apply_card(radar_bot, uid, uid, "k_8003")
        self.assertNotIn("PENDING_USER_CONFIRMATION", status)
        self.assertIn("تم التحقق من نجاح التقديم", status)
        self.assertEqual(len(sent_messages), 2)

        # 2) Autopilot Mode (auto_apply=True): submits new strong low-risk Mostaql match silently WITHOUT confirmation card!
        autopilot_item = [
            {
                "id": "m_7009",
                "raw_id": "7009",
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تطوير نظام Backend بـ Python و FastAPI",
                "url": "https://mostaql.com/project/7009",
                "snippet": "مطلوب مطور Python لبناء FastAPI backend مع SQL لمدة 4 أيام بميزانية 150 دولار.",
                "full_text": "مطلوب مطور Python لبناء FastAPI backend وربطه بقاعدة بيانات SQL لمدة 4 أيام بميزانية 150 دولار.",
            }
        ]
        phone_exec_calls: list[tuple] = []

        async def _fake_phone_submit(user_id_arg, action, params, timeout_sec=36.0):
            phone_exec_calls.append((action, params))
            return (
                True,
                "ACTION_LOG: SET_OK:period=4 | SET_OK:cost=150 | SET_OK:details=ok | CLICKED:أضف عرضك\n\nTEXT: تم إضافة عرضك بنجاح",
            )

        await fr.subscribe_radar(uid, uid, keywords="", platforms="mostaql,khamsat", auto_apply=True, min_match_score=75)
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=autopilot_item), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="مرحباً، جاهز لتطوير النظام باستخدام Python و FastAPI و SQL خلال 4 أيام.",
        ), patch("phone.android_bridge.get_paired_device", new=AsyncMock(return_value={"device_name": "SM-A075F"})), patch(
            "phone.android_bridge.send_command_to_phone", side_effect=_fake_phone_submit
        ):
            auto_count = await fr.run_freelance_radar_scan(radar_bot, target_user_id=uid)

        self.assertEqual(auto_count, 1)
        self.assertEqual(len(phone_exec_calls), 1)
        self.assertEqual(phone_exec_calls[0][0], "web_interact")
        self.assertIn("تم التقديم التلقائي بنجاح بدون الرجوع إليك", sent_messages[-1]["text"])
        dup_rec = await check_duplicate_application(uid, "https://mostaql.com/project/7009")
        self.assertIsNotNone(dup_rec)
        self.assertEqual(dup_rec["status"], "submitted")

    # 49. Smart Condition, Price-Drop Threshold & Keyword Event Watchdogs
    async def test_condition_price_drop_and_keyword_event_watchdogs(self):
        import features.price_watchdog as pw
        from core.local_brain import try_local_brain
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await pw.init_watchdog_table()
        uid = 949
        tz = ZoneInfo("Africa/Cairo")

        # 1) Register Price-Drop threshold watchdog + Keyword Event watchdog
        snaps = {
            "https://store.example.com/iphone16": ("iPhone 16 Pro", "sig_p1", "44500 EGP"),
            "https://jobs.example.com/status": ("حالة التقديم - مغلق الآن", "sig_k1", ""),
        }

        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]):
            ok1, msg1 = await pw.add_watch_item(
                uid, uid, "https://store.example.com/iphone16", label="iPhone 16", target_max_price=40000.0
            )
            ok2, msg2 = await pw.add_watch_item(
                uid, uid, "https://jobs.example.com/status", label="تقديم المنحة", target_keyword="مفتوح الآن"
            )
        self.assertTrue(ok1)
        self.assertIn("40000", msg1)
        self.assertTrue(ok2)
        self.assertIn("مفتوح الآن", msg2)

        alerts: list[str] = []

        class _WatchBot:
            async def send_message(self, chat_id, text, reply_markup=None):
                alerts.append(text)

        watch_bot = _WatchBot()

        # Pass 1: Price dropped to 42000 (still ABOVE 40000!) & random DOM change without keyword -> ZERO false alerts!
        snaps["https://store.example.com/iphone16"] = ("iPhone 16 Pro", "sig_p2", "42000 EGP")
        snaps["https://jobs.example.com/status"] = ("حالة التقديم - تحديث عام", "sig_k2", "")
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 0)

        # Pass 2: Price drops below 40000 (38900 EGP) AND keyword "مفتوح الآن" appears -> BOTH alert immediately!
        snaps["https://store.example.com/iphone16"] = ("iPhone 16 Pro", "sig_p3", "38900 EGP")
        snaps["https://jobs.example.com/status"] = ("تحديث: التقديم مفتوح الآن", "sig_k3", "")
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 2)
        self.assertIn("38900", alerts[0])
        self.assertIn("40000", alerts[0])
        self.assertIn("مفتوح الآن", alerts[1])

        # Pass 3: Re-checking unchanged state does NOT spam duplicate alerts
        alerts.clear()
        with patch.object(pw, "_fetch_page_snapshot", side_effect=lambda u: snaps[u]), patch.object(
            pw, "get_paired_device", new=AsyncMock(return_value=None)
        ):
            await pw._run_watchdog_checks(watch_bot)
        self.assertEqual(len(alerts), 0)

        # 2) $0 Local Brain handles natural Arabic price-threshold request cleanly
        with patch("features.price_hunter._sync_hunt_prices", return_value=[{"store": "Amazon.eg", "url": "https://www.amazon.eg/dp/B099"}]), patch.object(
            pw, "_fetch_page_snapshot", return_value=("Galaxy Watch", "sig_g1", "11500 EGP")
        ):
            local_res, _ = await try_local_brain(None, uid, uid, "راقب سعر ساعة سامسونج لو نزل تحت 10000", tz)
        self.assertIsNotNone(local_res)
        self.assertIn("10000", local_res)

    # 50. Universal Any-Site Radar & Custom Company Career URL Monitoring (Zero Lock-in to Mostaql/Khamsat)
    async def test_universal_any_site_radar_and_custom_url_monitoring(self):
        import types as py_types
        import features.freelance_radar as fr
        from features.job_apply_engine import check_duplicate_application, init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await fr.init_freelance_radar_table()

        uid = 950
        await upsert_smart_profile(
            uid,
            full_name="محمد",
            role_title="Python Backend Developer",
            skills="Python, FastAPI, SQL, Docker",
            bio_summary="مطور بايثون ويب",
        )

        # 1) HTML listing extractor works on ANY custom company career page
        custom_html = """
        <html><body>
          <div class="job-card">
            <h3><a href="/careers/senior-python-fastapi">Backend Engineer (Python / FastAPI / SQL)</a></h3>
          </div>
          <div class="job-card">
            <h3><a href="/careers/3d-animator">3D Maya Animator</a></h3>
          </div>
        </body></html>
        """
        extracted = fr._extract_listing_links_from_html(custom_html, "https://careers.acme-tech.io/openings")
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0]["url"], "https://careers.acme-tech.io/careers/senior-python-fastapi")
        self.assertEqual(extracted[0]["platform"], "careers.acme-tech.io")

        # 2) Universal Radar (`platforms="wuzzuf,upwork"` + `custom_urls=...`) alerts strong matches on custom/other sites!
        multi_feed = [
            extracted[0],
            {
                "id": "u_upw1",
                "raw_id": "upw1",
                "platform": "upwork.com",
                "platform_ar": "أبوورك",
                "title": "Build FastAPI + SQL microservice",
                "url": "https://www.upwork.com/jobs/~01998877",
                "snippet": "Looking for Python & FastAPI developer for SQL microservice ($200, 4 days).",
                "full_text": "URL: https://www.upwork.com/jobs/~01998877\nBUTTONS: Submit Proposal\n\nTEXT:\nLooking for Python FastAPI SQL microservice backend developer for 4 days, budget $200.",
            },
            extracted[1],
        ]
        details_map = {
            "https://careers.acme-tech.io/careers/senior-python-fastapi": (
                "URL: https://careers.acme-tech.io/careers/senior-python-fastapi\nBUTTONS: Apply Now\n\nTEXT:\n"
                "Hiring Python & FastAPI Backend Engineer with SQL skills for 10 days, budget $500."
            ),
            "https://careers.acme-tech.io/careers/3d-animator": "Looking for 3D Maya Character Animator (Blender/Maya only).",
        }

        alerts: list[dict] = []

        class _AnySiteBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None):
                alerts.append({"text": text, "kb": reply_markup})
                return py_types.SimpleNamespace(message_id=len(alerts))

        any_bot = _AnySiteBot()
        await fr.subscribe_radar(
            uid,
            uid,
            platforms="all",
            custom_urls="https://careers.acme-tech.io/openings",
            auto_apply=False,
            min_match_score=70,
        )
        with patch.object(fr, "_fetch_all_platform_feeds_sync", return_value=multi_feed), patch.object(
            fr, "_fetch_project_full_details_sync", side_effect=lambda u, fallback_text="": details_map.get(u, fallback_text)
        ), patch.object(
            fr,
            "_generate_proposal_sync",
            return_value="Hello, I can build the Python FastAPI and SQL solution cleanly.",
        ):
            notified = await fr.run_freelance_radar_scan(any_bot, target_user_id=uid)

        self.assertEqual(notified, 2)
        joined_texts = "\n".join(a["text"] for a in alerts)
        self.assertIn("careers.acme-tech.io", joined_texts)
        self.assertIn("أبوورك", joined_texts)
        self.assertNotIn("3D Maya Animator", joined_texts)

        # 3) Universal CTA detection picks live "Submit Proposal" button on Upwork / "Apply Now" on custom career site
        _, cta_upwork = fr._build_platform_fields_json("upwork.com", "Proposal text", 200, 4, full_body=multi_feed[1]["full_text"])
        self.assertEqual(cta_upwork, "Submit Proposal")

        # 4) Local NLU detects arbitrary platforms like LinkedIn & Upwork + auto_apply cleanly
        plats_ar = fr._detect_platforms_from_text("دورلي علي وظايف في لينكدان واب وورك", "")
        self.assertIn("linkedin", plats_ar)
        self.assertIn("upwork", plats_ar)

    # 51. Auto-Shadow Default on GPU Runtimes & Polished /train_status UI + 1-Tap Buttons
    async def test_train_status_polish_buttons_and_auto_shadow_on_gpu(self):
        import types as py_types
        import core.student_model as sm
        from knowledge.distillation.regression_flywheel import init_regression_flywheel_tables
        from knowledge.distillation.trace_store import init_training_traces_table, record_training_trace
        from knowledge.distillation.owner_train_commands import (
            _clean_trace_preview,
            handle_student_mode_cb,
            handle_train_status,
        )

        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()

        # 1) Auto-shadow on GPU when ML stack is present, off otherwise
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STUDENT_ROUTING_MODE", None)
            with patch.object(sm, "_has_ml_packages", return_value=True):
                self.assertEqual(sm.get_student_routing_mode(), "shadow")
                self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")
            with patch.object(sm, "_has_ml_packages", return_value=False):
                self.assertEqual(sm.get_student_routing_mode(), "off")

        # 2) Word-boundary trace preview never truncates mid-word
        sample_prompt = "اعمل شيت Excel يوضح ميزانية شهرية بدخل 12000 جنيه، مع أقسام: إيجار ومواصلات وطعام"
        preview = _clean_trace_preview(sample_prompt, max_len=66)
        self.assertNotIn("إيجا…", preview)
        self.assertTrue(preview.endswith("…"))

        # 3) Record synthetic_teacher trace and check /train_status HTML formatting + inline buttons
        await record_training_trace(
            source="synthetic_teacher",
            user_prompt=sample_prompt,
            assistant_reply="تم تجهيز الشيت بنجاح.",
            tool_calls=[],
            model_name="synthetic-teacher",
            quality_score=3,
        )

        sent: list[dict] = []
        fake_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=951, username="owner"),
            text="/train_status",
            answer=AsyncMock(side_effect=lambda txt, **kw: sent.append({"text": txt, "kw": kw})),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch.object(
            sm, "_has_ml_packages", return_value=True
        ):
            await handle_train_status(fake_msg)

        self.assertEqual(len(sent), 1)
        rendered = sent[0]["text"]
        self.assertEqual(sent[0]["kw"].get("parse_mode"), "HTML")
        self.assertIn("<code>/student_mode</code>", rendered)
        self.assertIn("<code>/train_on</code>", rendered)
        self.assertIn("تدريب الأدوات الذكي", rendered)
        self.assertNotIn("[synthetic_teacher]", rendered)
        kb = sent[0]["kw"].get("reply_markup")
        self.assertIsNotNone(kb)
        cb_datas = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertEqual(cb_datas, ["sm:shadow", "sm:cascade", "sm:hybrid", "sm:primary", "sm:off"])

        # 4) Clicking sm:hybrid updates mode in SQLite & refreshes inline card
        edited: list[dict] = []
        cb_msg = py_types.SimpleNamespace(
            edit_text=AsyncMock(side_effect=lambda txt, **kw: edited.append({"text": txt, "kw": kw}))
        )
        fake_cb = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=951, username="owner"),
            data="sm:hybrid",
            message=cb_msg,
            answer=AsyncMock(),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)), patch(
            "knowledge.distillation.owner_train_commands.backup_db_snapshot", new=AsyncMock()
        ):
            await handle_student_mode_cb(fake_cb)
            await asyncio.sleep(0.02)

        self.assertEqual(await sm.get_effective_student_routing_mode(), "hybrid")
        fake_cb.answer.assert_awaited_once()
        self.assertEqual(len(edited), 1)
        all_btn_texts = [btn.text for row in edited[0]["kw"]["reply_markup"].inline_keyboard for btn in row]
        self.assertIn("✓ ⚡ تشغيل هجين Hybrid", all_btn_texts)

    # 52. Self-Healing Web DOM Extractor (site_dom_patterns SQLite cache + 1-shot LLM repair + auto-reheal)
    async def test_self_healing_dom_extractor_caches_heals_and_reheals(self):
        import types as py_types
        import core.self_healing_dom as shd
        import features.freelance_radar as fr
        import features.price_watchdog as pw
        from core.tools import build_user_tools

        await shd.init_self_healing_dom_table()
        shd._LAST_REPAIR_ATTEMPT.clear()

        redesigned_html_v1 = """
        <html><body>
          <script>var ignore = 123;</script>
          <main id="board">
            <article class="v2-opportunity-box">
              <h3 class="v2-heading"><a class="v2-title-link" href="/jobs/ai-backend">Build Python FastAPI Bot</a></h3>
              <p class="v2-summary">Need Python FastAPI SQL API for 5 days, $300</p>
            </article>
            <article class="v2-opportunity-box">
              <h3 class="v2-heading"><a class="v2-title-link" href="/jobs/nextjs-dash">Next.js Admin Dashboard</a></h3>
              <p class="v2-summary">Modern dashboard UI</p>
            </article>
          </main>
        </body></html>
        """
        skel = shd.compact_html_skeleton(redesigned_html_v1, max_chars=2000)
        self.assertIn("v2-opportunity-box", skel)
        self.assertNotIn("var ignore", skel)

        llm_calls: list[tuple[str, str]] = []

        def _fake_llm_discover(domain: str, page_kind: str, skeleton: str) -> dict[str, str]:
            llm_calls.append((domain, page_kind))
            if page_kind == "price":
                return {"price_selector": "span.v2-discount-tag", "xpath_hint": "//span[@class='v2-discount-tag']"}
            if "v3-role" in skeleton:
                return {
                    "item_selector": "section.v3-role",
                    "title_selector": "a.v3-open",
                    "link_selector": "a.v3-open",
                    "snippet_selector": "div.v3-desc",
                }
            return {
                "item_selector": "article.v2-opportunity-box",
                "title_selector": "a.v2-title-link",
                "link_selector": "a.v2-title-link",
                "snippet_selector": "p.v2-summary",
            }

        with patch.object(shd, "_discover_selectors_with_llm", side_effect=_fake_llm_discover):
            # 1) First run after redesign -> calls LLM ONCE & persists pattern to SQLite
            items_1 = shd.extract_listings_self_healing_sync(
                redesigned_html_v1, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(len(items_1), 2)
            self.assertEqual(items_1[0]["title"], "Build Python FastAPI Bot")
            self.assertEqual(items_1[0]["url"], "https://mostaql.com/jobs/ai-backend")

            cached = shd.get_cached_dom_pattern_sync("mostaql.com", "listings")
            self.assertIsNotNone(cached)
            self.assertEqual(cached["item_selector"], "article.v2-opportunity-box")

            # 2) Second run with same layout (new job titles) -> $0 local cache ONLY, 0 extra LLM calls!
            redesigned_html_v1_more = redesigned_html_v1.replace("Build Python FastAPI Bot", "Scrape & Automate Portal")
            items_2 = shd.extract_listings_self_healing_sync(
                redesigned_html_v1_more, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(items_2[0]["title"], "Scrape & Automate Portal")
            self.assertGreaterEqual(shd.get_cached_dom_pattern_sync("mostaql.com", "listings")["success_count"], 2)

            # 3) Site redesigns AGAIN (v3) -> old cached selector yields 0 -> auto-heals once & updates SQLite!
            redesigned_html_v3 = """
            <html><body>
              <section class="v3-role">
                <a class="v3-open" href="/jobs/v3-ml">ML Engineer Python</a>
                <div class="v3-desc">Remote backend role</div>
              </section>
            </body></html>
            """
            items_3 = shd.extract_listings_self_healing_sync(
                redesigned_html_v3, "https://mostaql.com/projects", platform_name="Mostaql", platform_ar="مستقل"
            )
            self.assertEqual(len(llm_calls), 2)
            self.assertEqual(len(items_3), 1)
            self.assertEqual(items_3[0]["title"], "ML Engineer Python")
            self.assertEqual(shd.get_cached_dom_pattern_sync("mostaql.com", "listings")["item_selector"], "section.v3-role")

            # 4) Price watchdog uses cached/healed price_selector when currency symbols aren't matched by regex
            store_html = (
                "<html><head><title>Laptop Pro</title></head><body>"
                "<span class='v2-discount-tag'>38,500</span></body></html>"
            )
            fake_resp = py_types.SimpleNamespace(
                ok=True,
                url="https://shop.example-store.com/p/laptop-pro",
                text=store_html,
                raise_for_status=lambda: None,
            )
            with patch.object(pw, "_is_safe_public_url", return_value=(True, "")), patch.object(
                pw.requests, "get", return_value=fake_resp
            ):
                _, _, price_found = pw._fetch_page_snapshot("https://shop.example-store.com/p/laptop-pro")
            self.assertEqual(price_found, "38,500")
            self.assertEqual(len(llm_calls), 3)
            # Second snapshot on same store -> $0 local cache!
            with patch.object(pw, "_is_safe_public_url", return_value=(True, "")), patch.object(
                pw.requests, "get", return_value=fake_resp
            ):
                _, _, price_cached = pw._fetch_page_snapshot("https://shop.example-store.com/p/laptop-pro")
            self.assertEqual(price_cached, "38,500")
            self.assertEqual(len(llm_calls), 3)

        # 5) Sparse/failed BackgroundWebReader output triggers Self-Healing DOM recovery inside browse_website_via_phone
        from core.web_session_memory import init_web_session_memory_tables
        from features.job_apply_engine import init_job_applications_table
        from phone.android_tools import build_android_agent_tools

        await init_web_session_memory_tables()
        await init_job_applications_table()
        tools = build_android_agent_tools(952, lambda *_a, **_kw: None, chat_id=952, tz=ZoneInfo("Africa/Cairo"))
        browse_fn = next(t for t in tools if t.__name__ == "browse_website_via_phone")
        fake_mostaql_resp = py_types.SimpleNamespace(
            ok=True,
            url="https://mostaql.com/projects",
            text="""<html><body><section class="v3-role"><a class="v3-open" href="/jobs/v3-ml">ML Engineer Python</a></section></body></html>""",
        )
        with patch("phone.android_tools.send_command_to_phone", new=AsyncMock(return_value=(True, "TEXT: empty"))), patch(
            "core.tools._is_safe_public_url", return_value=(True, "")
        ), patch("requests.get", return_value=fake_mostaql_resp):
            healed_out = await browse_fn(url="https://mostaql.com/projects", mode="read", find_text="ML Engineer")
        self.assertIn("SELF_HEALED_LINKS:", healed_out)
        self.assertIn("ML Engineer Python", healed_out)

    # 53. Semantic Memory & Proactive Associative Graph (local embeddings + FTS5 + cross-event conflict reasoning)
    async def test_semantic_memory_graph_proactive_exam_outing_link(self):
        import types as py_types
        import core.agent as agent_mod
        from core.db import get_db
        from core.web_session_memory import init_web_session_memory_tables
        from features.smart_profile import init_smart_profile_table
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables
        from knowledge.semantic_memory_graph import (
            compute_local_embedding,
            cosine_similarity,
            init_semantic_memory_tables,
            ingest_semantic_memory_event,
            query_semantic_memory_graph,
        )

        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()

        uid = 953
        tz = ZoneInfo("Africa/Cairo")

        # 1) Local 64-dim vector embeddings cluster related meanings closer than unrelated noise
        v_exam = compute_local_embedding("امتحان Algorithms غداً الساعة 9 الصبح")
        v_study = compute_local_embedding("مراجعة ومذاكرة مادة الخوارزميات قبل الاختبار")
        v_cook = compute_local_embedding("طريقة عمل المكرونة بالبشاميل في الفرن")
        self.assertGreater(cosine_similarity(v_exam, v_study), cosine_similarity(v_exam, v_cook))

        # 2) Simulate user uploading a PDF/screenshot of an exam schedule LAST WEEK (NOT registered in exams table!)
        last_week_dt = datetime(2026, 12, 3, 14, 0, tzinfo=tz)
        node_exam_id = await ingest_semantic_memory_event(
            user_id=uid,
            source_type="pdf",
            raw_text="[ملف: CS_Midterm_Schedule.pdf] شوف الجدول ده",
            assistant_reply="الملف فيه جدول امتحان Algorithms يوم 2026-12-10 الساعة 9:00 AM في قاعة B2.",
            title="جدول امتحان Algorithms",
            tz=tz,
            ref_dt=last_week_dt,
        )
        self.assertIsNotNone(node_exam_id)

        # 3) On Dec 9 evening, user casually says "أنا خارج مع صحابي بالليل" (zero explicit exam keywords!)
        tonight_dt = datetime(2026, 12, 9, 19, 30, tzinfo=tz)
        res = await query_semantic_memory_graph(
            uid,
            "أنا خارج مع صحابي بالليل",
            tz=tz,
            ref_dt=tonight_dt,
        )
        self.assertEqual(len(res["proactive_alerts"]), 1)
        alert = res["proactive_alerts"][0]
        self.assertIn("Algorithms", alert["summary"])
        self.assertEqual(alert["event_date"], "2026-12-10")
        self.assertEqual(alert["days_away"], 1)

        # 4) Ingesting the outing creates a `potential_conflict` edge in semantic_memory_edges
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="chat",
            raw_text="أنا خارج مع صحابي بالليل",
            assistant_reply="خد بالك امتحانك بكره الصبح",
            tz=tz,
            ref_dt=tonight_dt,
        )
        db = await get_db()
        edge_row = await (
            await db.execute(
                "SELECT relation_type FROM semantic_memory_edges WHERE user_id = ? AND dst_node_id = ?",
                (uid, node_exam_id),
            )
        ).fetchone()
        self.assertIsNotNone(edge_row)
        self.assertEqual(edge_row["relation_type"], "potential_conflict")

        # 5) End-to-end `_build_dynamic_system_prompt` automatically injects PROACTIVE_ASSOCIATIVE_ALERT when Agent runs!
        class _FixedDec9Evening(datetime):
            @classmethod
            def now(cls, tz_arg=None):
                return datetime(2026, 12, 9, 19, 30, tzinfo=tz_arg)

        with patch.object(agent_mod, "datetime", _FixedDec9Evening):
            dyn_prompt = await agent_mod._build_dynamic_system_prompt(
                uid, tz, user_first_name="محمد", user_query="أنا خارج مع صحابي بالليل"
            )
        self.assertIn("PROACTIVE_ASSOCIATIVE_ALERT", dyn_prompt)
        self.assertIn("2026-12-10 09:00", dyn_prompt)
        self.assertIn("Algorithms", dyn_prompt)

    # 54. Autonomous Multi-Step Background Goal Agent (filters budget/rating/8-gates, prepares Approval Card, sends Market Summary on expiry)
    async def test_autonomous_goal_agent_filters_prepares_card_and_market_summary(self):
        from datetime import timedelta
        from core.action_confirm import init_action_confirmations_table
        from core.db import get_db
        from features.freelance_radar import init_freelance_radar_table
        from features.goal_agent import (
            create_autonomous_goal,
            init_goal_agent_tables,
            parse_goal_constraints,
            run_autonomous_goal_tick,
        )
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile

        await init_action_confirmations_table()
        await init_freelance_radar_table()
        await init_job_applications_table()
        await init_smart_profile_table()
        await init_goal_agent_tables()

        uid = 954
        tz = ZoneInfo("Africa/Cairo")
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & React Engineer",
            skills="Next.js, React, TypeScript, Tailwind CSS, Node.js, PostgreSQL",
            bio_summary="Built production SaaS dashboards in Next.js 15 & TypeScript",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Constraint parser extracts platform, budget > $200, client rating > 4.5, approval card mode, and tomorrow-night summary!
        goal_prompt = (
            "راقبلي مشاريع الـ Next.js على مستقل، أول ما ينزل مشروع ميزانيته فوق 200 دولار "
            "وتقييم صاحبه فوق 4.5، اكتبلي عرض مناسب لخبراتي، وحضّرهولي في كارت الموافقة، "
            "ولو مجاش مشاريع لحد بكره بالليل ابعتلي ملخص السوق كان عامل إزاي"
        )
        ref_now = datetime(2026, 12, 9, 18, 0, tzinfo=tz)
        parsed = parse_goal_constraints(goal_prompt, now_dt=ref_now)
        self.assertIn("mostaql", parsed["platforms"])
        self.assertEqual(parsed["min_budget"], 200.0)
        self.assertEqual(parsed["min_client_rating"], 4.5)
        self.assertEqual(parsed["action_mode"], "prepare_approval_card")
        self.assertTrue(parsed["send_summary_if_none"])
        self.assertIn("2026-12-10T21:00", parsed["deadline_at"])

        # 2) Create goal #1 -> scan 3 projects: $80 low budget (reject), $300 low rating 3.8 (reject), $350 rating 4.8 (MATCH -> Approval Card!)
        gid_1, create_msg = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text=goal_prompt,
            keywords="Next.js",
            platforms="mostaql",
            min_budget=200.0,
            min_client_rating=4.5,
            min_match_score=65,
            action_mode="prepare_approval_card",
            send_summary_if_none=True,
            tz=tz,
        )
        self.assertGreater(gid_1, 0)
        self.assertIn("كارت الموافقة", create_msg)

        feed_projects = [
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تعديل بسيط على موقع Next.js",
                "url": "https://mostaql.com/project/954001",
                "snippet": "الميزانية $50 - $80 وتقييم صاحب المشروع 4.9/5",
            },
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "منصة Next.js كاملة مع React",
                "url": "https://mostaql.com/project/954002",
                "snippet": "الميزانية $250 - $300 وتقييم صاحب المشروع 3.8/5",
            },
            {
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": "تطوير لوحة تحكم Next.js و TypeScript احترافية",
                "url": "https://mostaql.com/project/954003",
                "snippet": "الميزانية $300 - $400 وتقييم صاحب المشروع 4.8/5",
            },
        ]

        def _fake_details(url: str, _snippet: str = "") -> str:
            if "954001" in url:
                return "مشروع Next.js بسيط. الميزانية $50 - $80. تقييم صاحب المشروع 4.9 / 5. المدة 3 أيام."
            if "954002" in url:
                return "منصة Next.js و React. الميزانية $250 - $300. تقييم صاحب المشروع 3.8 / 5. المدة 10 أيام."
            return (
                "مطلوب مطور Next.js و React و TypeScript و Tailwind CSS لتطوير 4 صفحات واجهة أمامية "
                "سريعة ومتجاوبة مع ربط API جاهز. الميزانية $300 - $400. المدة 10 أيام. تقييم صاحب المشروع 4.8 / 5."
            )

        bot = _FakeBot()

        async def _mock_goal_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: details | CLICKED: أضف عرضك\n\n"
                "URL: https://mostaql.com/project/954003\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
            )

        with patch("features.freelance_radar._fetch_all_platform_feeds_sync", return_value=feed_projects), patch(
            "features.freelance_radar._fetch_project_full_details_sync", side_effect=_fake_details
        ), patch(
            "features.freelance_radar.groq_chat_sync",
            return_value="أهلاً بك، لدي خبرة عملية في بناء لوحات تحكم Next.js و TypeScript و Tailwind CSS مع PostgreSQL ويمكنني تنفيذ المشروع بدقة عالية.",
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_goal_submit):
            res_1 = await run_autonomous_goal_tick(bot, target_goal_id=gid_1, now_dt=ref_now)

        self.assertEqual(res_1["goals_checked"], 1)
        self.assertEqual(res_1["cards_prepared"], 1)
        self.assertEqual(res_1["summaries_sent"], 0)
        self.assertEqual(len(bot.sent_messages), 1)
        card = bot.sent_messages[0]
        self.assertIn("954003", card["text"])
        self.assertIn("ونفّذ التقديم مباشرة", card["text"])
        self.assertNotIn("تأكيد قبل التنفيذ", card["text"])
        self.assertIsNone(card["kwargs"].get("reply_markup"))

        # 3) Goal #2 expires with 0 qualifying matches -> Agent sends rich Arabic Market Summary Report & marks `expired_summarized`!
        gid_2, _ = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="راقبلي مشاريع Next.js فوق 500 دولار ولو مجاش ابعتلي ملخص السوق",
            keywords="Next.js",
            platforms="mostaql",
            min_budget=500.0,
            min_client_rating=4.5,
            deadline_hours=1.0,
            send_summary_if_none=True,
            tz=tz,
        )
        bot_2 = _FakeBot()
        future_after_deadline = datetime.now(tz) + timedelta(hours=3)
        with patch("features.freelance_radar._fetch_all_platform_feeds_sync", return_value=feed_projects[:2]), patch(
            "features.freelance_radar._fetch_project_full_details_sync", side_effect=_fake_details
        ):
            res_2 = await run_autonomous_goal_tick(bot_2, target_goal_id=gid_2, now_dt=future_after_deadline)

        self.assertEqual(res_2["cards_prepared"], 0)
        self.assertEqual(res_2["summaries_sent"], 1)
        self.assertEqual(len(bot_2.sent_messages), 1)
        self.assertIn("ملخص السوق", bot_2.sent_messages[0]["text"])
        self.assertIn("بميزانية أقل من الحد المطلوب", bot_2.sent_messages[0]["text"])

        db = await get_db()
        g2_row = await (await db.execute("SELECT status FROM autonomous_goals WHERE id = ?", (gid_2,))).fetchone()
        self.assertEqual(g2_row["status"], "expired_summarized")

    # 55. Confidence-Based Cascade Routing (Local Brain -> Student LoRA >=85% -> Cloud LLM + Auto-Regression Flywheel)
    async def test_confidence_based_cascade_routing_and_flywheel_escalation(self):
        import types as py_types
        import core.agent as agent_mod
        import core.student_model as sm
        from core.db import get_db
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await sm.init_student_model_tables()

        uid = 955
        bot = _FakeBot()

        # 1) Strict `<tool_call>` validator & confidence scorer catch malformed tags, missing required args, & low logprobs
        async def _demo_task_tool(title: str, priority: str = "normal") -> str:
            return f"ADDED:{title}:{priority}"

        tool_map = {"add_user_task": _demo_task_tool}

        ok_conf = sm.compute_student_turn_confidence(
            user_prompt="ضيف مهمة مراجعة الشبكات",
            raw_text='<tool_call>{"name": "add_user_task", "arguments": {"title": "مراجعة الشبكات"}}</tool_call>',
            parsed_calls=[{"name": "add_user_task", "arguments": {"title": "مراجعة الشبكات"}}],
            reply="",
            tool_map=tool_map,
            token_confidence=0.93,
            threshold=0.85,
        )
        self.assertTrue(ok_conf["passed"])
        self.assertTrue(ok_conf["tool_schema_ok"])
        self.assertGreaterEqual(ok_conf["score"], 0.85)

        bad_arg_conf = sm.compute_student_turn_confidence(
            user_prompt="ضيف مهمة",
            raw_text='<tool_call>{"name": "add_user_task", "arguments": {}}</tool_call>',
            parsed_calls=[{"name": "add_user_task", "arguments": {}}],
            reply="",
            tool_map=tool_map,
            token_confidence=0.95,
            threshold=0.85,
        )
        self.assertFalse(bad_arg_conf["passed"])
        self.assertFalse(bad_arg_conf["tool_schema_ok"])
        self.assertIn("missing_required_arg:add_user_task.title", bad_arg_conf["reasons"])

        low_prob_conf = sm.compute_student_turn_confidence(
            user_prompt="رتبلي خطة سفر معقدة بميزانيات متعددة",
            raw_text="ممكن نعمل كذا بس مش متأكد",
            parsed_calls=[],
            reply="ممكن نعمل كذا بس مش متأكد",
            tool_map=tool_map,
            token_confidence=0.61,
            threshold=0.85,
        )
        self.assertFalse(low_prob_conf["passed"])
        self.assertLess(low_prob_conf["score"], 0.85)

        # 2) In `cascade` mode: HIGH-confidence (>=85%) Egyptian Arabic tool turn executes directly via Student LoRA at $0 Cloud API!
        await sm.set_student_routing_mode("cascade")
        cloud_calls: list[str] = []
        executed_tasks: list[str] = []

        async def _real_add_task(title: str) -> str:
            executed_tasks.append(title)
            return f"تم إضافة المهمة: {title}"

        _real_add_task.__name__ = "add_user_task"

        st_step_idx = {"i": 0}

        async def _mock_high_conf_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            st_step_idx["i"] += 1
            if st_step_idx["i"] == 1:
                raw = '<tool_call>{"name": "add_user_task", "arguments": {"title": "تسليم شيت الخوارزميات"}}</tool_call>'
                return {
                    "raw": raw,
                    "tool_calls": [{"name": "add_user_task", "arguments": {"title": "تسليم شيت الخوارزميات"}}],
                    "reply": "",
                    "token_confidence": 0.92,
                }
            return {
                "raw": "ضفتلك مهمة تسليم شيت الخوارزميات لقائمتك بنجاح.",
                "tool_calls": [],
                "reply": "ضفتلك مهمة تسليم شيت الخوارزميات لقائمتك بنجاح.",
                "token_confidence": 0.94,
            }

        def _forbid_cloud():
            cloud_calls.append("SHOULD_NOT_CALL")
            raise AssertionError("Cloud LLM must NOT be called when Student LoRA confidence >= 85%!")

        with patch.object(sm, "ask_student_model_structured", new=_mock_high_conf_student), patch.object(
            agent_mod, "get_genai_client", side_effect=_forbid_cloud
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[_real_add_task]):
            reply_local, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message="ضيفلي مهمة تسليم شيت الخوارزميات", user_first_name="محمد"
            )

        self.assertEqual(cloud_calls, [])
        self.assertEqual(executed_tasks, ["تسليم شيت الخوارزميات"])
        self.assertIn("شيت الخوارزميات", reply_local)

        # 3) In `cascade` mode: LOW-confidence (0.52) / ambiguous turn does NOT mutate tools -> cascades cleanly to Cloud LLM
        #    AND automatically logs the Cloud gold solution into `training_traces` (source='cascade_escalation', q=4) + `dynamic_eval_cases`!
        executed_tasks.clear()

        async def _mock_low_conf_student(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            return {
                "raw": '<tool_call>{"name": "add_user_task", "arguments": {"title": "تخمين غير مؤكد"}}</tool_call>',
                "tool_calls": [{"name": "add_user_task", "arguments": {"title": "تخمين غير مؤكد"}}],
                "reply": "",
                "token_confidence": 0.52,
            }

        class _CloudChat:
            async def send_message(self, _parts):
                cloud_calls.append("cloud_resolved")
                return py_types.SimpleNamespace(
                    text="فهمت قصدك بدقة: رتّبتلك خطة مقارنة الميزانيات الثلاثية ووضحتلك أنسب خيار لمشروعك."
                )

        class _CloudClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda **_kw: _CloudChat())
                )

        fake_types = py_types.SimpleNamespace(
            Part=py_types.SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )

        ambiguous_prompt = "لو الميزانية اتقسمت على مرحلتين وربطناها بشروط تسليم مستقل، أحسبها إزاي صح؟"
        with patch.object(sm, "ask_student_model_structured", new=_mock_low_conf_student), patch.object(
            agent_mod, "types", fake_types
        ), patch.object(
            agent_mod, "get_genai_client", return_value=_CloudClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(agent_mod, "build_user_tools", return_value=[_real_add_task]):
            reply_cloud, _ = await agent_mod.run_agent(
                bot, user_id=uid, chat_id=uid, user_message=ambiguous_prompt, user_first_name="محمد"
            )

        # Unverified low-confidence student tool was NEVER executed!
        self.assertEqual(executed_tasks, [])
        self.assertEqual(cloud_calls, ["cloud_resolved"])
        self.assertIn("خطة مقارنة الميزانيات", reply_cloud)

        # Verify flywheel recorded BOTH golden trace (`cascade_escalation`, q=4) AND dynamic eval case + eval summary telemetry!
        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply FROM training_traces WHERE source = 'cascade_escalation' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(tr_row["quality_score"], 4)
        self.assertIn("خطة مقارنة الميزانيات", tr_row["assistant_reply"])

        ev_row = await (
            await db.execute(
                "SELECT id, category FROM dynamic_eval_cases WHERE id LIKE 'esc_%' ORDER BY rowid DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(ev_row)
        self.assertIn(ev_row["category"], ("cascade_tool", "cascade_reasoning"))

        eval_sum = await sm.get_student_eval_summary()
        self.assertGreaterEqual(eval_sum["cascade_handled"], 1)
        self.assertGreaterEqual(eval_sum["cascade_escalated"], 1)
        self.assertGreater(eval_sum["local_autonomy_rate"], 0.0)

    # 56. Vision-Guided Mobile UI & Screen Reasoning (Gemini Vision coords + WhatsApp client reply grounded in profile + 1-tap phone actions)
    async def test_vision_guided_mobile_ui_and_whatsapp_client_reply_reasoning(self):
        import json as _json
        import core.agent as agent_mod
        import features.vision_screen_agent as vsa
        from core.tool_router import filter_tools_for_message
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from features.memory_migration import init_migrated_memory_table
        from features.exam_coach import init_exams_table
        from core.web_session_memory import init_web_session_memory_tables
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from phone.android_tools import init_learned_apps_table

        await init_knowledge_tables()
        await init_device_tables()
        await init_learned_apps_table()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await vsa.init_vision_screen_tables()

        uid = 956
        tz = ZoneInfo("Africa/Cairo")
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & FastAPI Developer",
            skills="Next.js, React, TypeScript, FastAPI, Python, PostgreSQL",
            bio_summary="Built e-commerce stores and SaaS dashboards with Next.js & FastAPI",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Cache uploaded WhatsApp screenshot bytes & invoke `analyze_mobile_screen_ui` tool
        fake_png = b"\x89PNG\r\n\x1a\nfake_whatsapp_screenshot"
        vsa.remember_last_screen_image(uid, fake_png, "image/png")

        captured_prompts: list[str] = []
        mock_vision_json = _json.dumps(
            {
                "app_name": "WhatsApp",
                "screen_type": "client_chat",
                "context_summary": "محادثة شغل مع عميل على واتساب يسأل عن مدة وتكلفة بناء متجر إلكتروني بـ Next.js وربطه ببوابة دفع.",
                "extracted_text": "العميل: محتاج متجر إلكتروني سريع بـ Next.js، تقدر تخلصه في كام يوم وبكام؟",
                "ui_elements": [
                    {
                        "label": "مربع كتابة الرسالة",
                        "type": "input",
                        "bbox_1000": [900, 120, 970, 820],
                        "action_hint": "لصق الرد المقترح هنا",
                    },
                    {
                        "label": "زر الإرسال",
                        "type": "button",
                        "bbox_1000": [900, 840, 970, 960],
                        "action_hint": "إرسال الرسالة للعميل",
                    },
                ],
                "resolution_steps": [
                    "انسخ الرد الأنسب بضغطة واحدة لحافظة الموبايل.",
                    "افتح واتساب واضغط على مربع كتابة الرسالة في أسفل الشاشة واعمل لصق ثم اضغط زر الإرسال أسفل اليمين.",
                ],
                "suggested_replies": [
                    {
                        "tone": "عملي ومباشر",
                        "text": "أهلاً بحضرتك، نفذت متاجر إلكترونية سريعة قبل كده بـ Next.js و FastAPI، وبناءً على عدد الصفحات وبوابة الدفع المطلوبة نقدر نحدد المدة والتكلفة بدقة؛ تقدر تبعتلي التفاصيل الأساسية؟",
                    },
                    {
                        "tone": "مختصر مع البورتفوليو",
                        "text": "أهلاً بك، أقدر أنفذ المتجر بـ Next.js بجودة عالية وده رابط أعمالي: https://vora-portfolio.vercel.app — قولي تفاصيل المنتجات وبوابة الدفع عشان أديك عرض واضح بالمدة والسعر.",
                    },
                ],
            },
            ensure_ascii=False,
        )

        def _fake_vision_call(img_b: bytes, mime: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return mock_vision_json

        bot = _FakeBot()
        vis_tools = vsa.build_vision_screen_agent_tools(bot, uid, uid, tz, lambda *_a, **_kw: None)
        analyze_fn = next(f for f in vis_tools if f.__name__ == "analyze_mobile_screen_ui")

        with patch.object(vsa, "_call_gemini_vision_sync", side_effect=_fake_vision_call):
            report = await analyze_fn(user_goal="اقرأ شات العميل ده واقترحلي أفضل رد عليه")

        # Verify Gemini Vision prompt was grounded in user's real Smart Profile & portfolio
        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("Next.js", captured_prompts[0])
        self.assertIn("vora-portfolio.vercel.app", captured_prompts[0])

        # Verify report includes normalized coordinates, visual locations, steps, & tailored replies
        self.assertIn("WhatsApp", report)
        self.assertIn("زر الإرسال", report)
        self.assertIn("900,935", report)
        self.assertIn("أسفل اليمين", report)
        self.assertIn("vora-portfolio.vercel.app", report)

        # Verify 1-Tap inline action keyboard was sent (`vis:copy:<sid>:0`, `vis:open:<sid>`)
        self.assertEqual(len(bot.sent_messages), 1)
        kb = bot.sent_messages[0]["kwargs"].get("reply_markup")
        self.assertIsNotNone(kb)
        cb_datas = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        copy_cb = next(c for c in cb_datas if c.startswith("vis:copy:") and c.endswith(":0"))
        open_cb = next(c for c in cb_datas if c.startswith("vis:open:"))

        # 2) Clicking 1-tap buttons dispatches real `clipboard` and `open_app` (`com.whatsapp`) commands to paired phone!
        phone_cmds: list[tuple[str, dict]] = []

        async def _fake_phone_send(_u, action, params, timeout_sec=12.0):
            phone_cmds.append((action, params))
            return True, "OK"

        with patch.object(vsa, "send_command_to_phone", new=_fake_phone_send):
            copy_res = await vsa.handle_vision_callback_action(uid, copy_cb)
            open_res = await vsa.handle_vision_callback_action(uid, open_cb)

        self.assertIn("تم نسخ الرد", copy_res)
        self.assertIn("فتحتلك WhatsApp", open_res)
        self.assertEqual(phone_cmds[0][0], "clipboard")
        self.assertIn("Next.js", phone_cmds[0][1]["text"])
        self.assertEqual(phone_cmds[1][0], "open_app")
        self.assertEqual(phone_cmds[1][1]["package"], "com.whatsapp")

        # 3) Follow-up turn automatically injects persisted SQLite `LAST ANALYZED MOBILE SCREEN` context into Agent prompt!
        dyn_prompt = await agent_mod._build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="فين زرار الإرسال في الشاشة اللي بعتها؟"
        )
        self.assertIn("LAST ANALYZED MOBILE SCREEN", dyn_prompt)
        self.assertIn("WhatsApp", dyn_prompt)
        self.assertIn("زر الإرسال", dyn_prompt)

        # 4) Dynamic Tool Router routes `analyze_mobile_screen_ui` for both screenshots & UI queries
        routed = [f.__name__ for f in filter_tools_for_message([analyze_fn], "شوف السكرين شوت ده وقولي أضغط على أنهي زرار")]
        self.assertIn("analyze_mobile_screen_ui", routed)

    # 57. Tree-of-Thoughts + Lightweight Critic Loop (Groq gpt-oss-20b / Fallback) Refines Proposals, Replies & Trains LoRA
    async def test_tree_of_thoughts_critic_loop_refines_proposals_replies_and_trains_lora(self):
        import json as _json
        import types as py_types

        import core.action_confirm as ac_mod
        import core.agent as agent_mod
        import core.critic_loop as cl_mod
        import core.student_model as sm
        from core.db import get_db
        from core.web_session_memory import init_web_session_memory_tables, record_read_page_snapshot
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.episodic_consolidation import init_episodic_memory_tables, upsert_persona_rule
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await init_web_session_memory_tables()
        await ac_mod.init_action_confirmations_table()
        await cl_mod.init_critic_loop_tables()
        await init_episodic_memory_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 957
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Full-Stack Next.js & FastAPI Developer",
            skills="Next.js, React, TypeScript, FastAPI, Python, PostgreSQL, Stripe",
            bio_summary="مطور Full-Stack يبني متاجر إلكترونية ولوحات تحكم بـ Next.js و FastAPI",
            portfolio_url="https://vora-portfolio.vercel.app",
        )
        await upsert_persona_rule(
            uid,
            "أسلوبه في الإيميلات الرسمية مختصر ومباشر بدون إطالة",
            category="communication_style",
            confidence=0.92,
            source="manual",
        )

        # 1) Task classification: complex high-stakes tasks trigger Critic, routine chats skip cleanly
        self.assertEqual(cl_mod.detect_critic_task_type("اكتبلي عرض احترافي لمشروع متجر Next.js على مستقل"), "job_proposal")
        self.assertEqual(cl_mod.detect_critic_task_type("رد على العميل وتفاوض معاه على السعر في ايميل رسمي"), "negotiation")
        self.assertEqual(cl_mod.detect_critic_task_type("اعمل بحث معمق وقارن بين FastAPI و Django لمشروع SaaS"), "deep_research")
        self.assertIsNone(cl_mod.detect_critic_task_type("صباح الخير عامل ايه"))

        # 2) Generic + fabricated draft (< 8/10) triggers background ToT rewrite -> upgraded >= 8/10 & fed to LoRA flywheel!
        project_url = "https://mostaql.com/project/957001-nextjs-stripe-store"
        project_desc = (
            "مطلوب مطور لبناء متجر إلكتروني سريع بـ Next.js و TypeScript وربطه ببوابة دفع Stripe "
            "مع لوحة تحكم FastAPI وتقارير مخزون خلال 10 أيام."
        )
        record_read_page_snapshot(uid, project_url, f"TITLE: متجر Next.js\n\nTEXT:\n{project_desc}")

        weak_generic_draft = (
            "أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة وفي أسرع وقت ممكن. "
            "لدي خبرة واسعة في هذا المجال ويمكنني تنفيذه باحترافية."
        )
        strong_tot_draft = (
            "أهلاً بحضرتك، راجعت تفاصيل المتجر الإلكتروني المطلوب بـ Next.js و TypeScript وربط بوابة دفع Stripe "
            "مع لوحة تحكم FastAPI وتقارير المخزون. خطة التنفيذ خلال 10 أيام:\n"
            "• الأيام 1-3: تأسيس واجهة المتجر بـ Next.js و TypeScript وصفحات المنتجات والسلة.\n"
            "• الأيام 4-7: بناء Backend بـ FastAPI وقاعدة PostgreSQL وربط Stripe مع Webhooks وتقارير المخزون.\n"
            "• الأيام 8-10: اختبار شامل لعمليات الدفع وتسليم الكود الموثق.\n"
            "تقدر تراجع نماذج أعمالي من هنا: https://vora-portfolio.vercel.app"
        )

        critic_scores_seen: list[float] = []

        def _fake_groq_critic(_task_type, draft_text, _ctx, _prof, _rules):
            if "أسرع وقت ممكن" in draft_text or "بأعلى جودة" in draft_text:
                critic_scores_seen.append(4.5)
                return {
                    "score": 4.5,
                    "is_generic": True,
                    "has_fabrication": False,
                    "addresses_client_point": False,
                    "follows_persona_rules": True,
                    "issues": ["العرض عام جداً (Generic) ولم يذكر Next.js أو Stripe أو خطة التنفيذ."],
                    "tot_recommended_angle": "technical_execution_plan",
                    "fix_instructions": "اذكر خطة تنفيذ واضحة لـ Next.js و FastAPI و Stripe خلال 10 أيام.",
                }
            critic_scores_seen.append(9.2)
            return {
                "score": 9.2,
                "is_generic": False,
                "has_fabrication": False,
                "addresses_client_point": True,
                "follows_persona_rules": True,
                "issues": [],
                "tot_recommended_angle": "technical_execution_plan",
                "fix_instructions": "",
            }

        # 3) Confirmation Card (`create_pending_confirmation` for `web_interact` job_apply) silently upgrades weak draft BEFORE rendering!
        bot = _FakeBot()
        fields_payload = _json.dumps(
            [
                {"target": "input[name=period]", "label": "مدة التنفيذ", "value": "10"},
                {"target": "input[name=cost]", "label": "الميزانية", "value": "350"},
                {"target": "textarea[name=details]", "label": "تفاصيل العرض", "value": weak_generic_draft},
            ],
            ensure_ascii=False,
        )
        with patch.object(cl_mod, "_call_groq_critic_sync", side_effect=_fake_groq_critic), patch.object(
            cl_mod, "_call_groq_tot_rewrite_sync", return_value=strong_tot_draft
        ):
            token, status_msg = await ac_mod.create_pending_confirmation(
                bot,
                user_id=uid,
                chat_id=uid,
                action_type="web_interact",
                payload={
                    "url": project_url,
                    "fields_json": fields_payload,
                    "click_text": "أضف عرضك",
                    "job_apply": True,
                },
                preview_text="تقديم عرض على مشروع مستقل",
            )

        self.assertTrue(token)
        self.assertIn("PENDING_USER_CONFIRMATION", status_msg)
        self.assertGreaterEqual(len(bot.sent_messages), 1)
        preview_html = bot.sent_messages[-1]["text"]
        # Card shows the upgraded ToT proposal (NOT the weak generic cliché!) and NEVER leaks internal Critic scores/tags!
        self.assertIn("Stripe", preview_html)
        self.assertIn("FastAPI", preview_html)
        self.assertNotIn("في أسرع وقت ممكن", preview_html)
        self.assertNotIn("critic_refined", preview_html.lower())
        self.assertNotIn("4.5/10", preview_html)
        self.assertEqual(critic_scores_seen, [4.5, 9.2])

        # Verify persisted telemetry in `critic_eval_logs` + LoRA Flywheel capture (`critic_refined`, q=4) + `crt_*` eval case!
        stats = await cl_mod.get_critic_stats()
        self.assertGreaterEqual(stats["total"], 1)
        self.assertGreaterEqual(stats["refined"], 1)
        self.assertGreaterEqual(stats["avg_final"], 8.0)

        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply FROM training_traces WHERE source='critic_refined' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(int(tr_row["quality_score"]), 4)
        self.assertIn("Stripe", tr_row["assistant_reply"])

        dyn_cases = load_dynamic_eval_cases(self._db_path)
        self.assertTrue(any(c["id"].startswith("crt_") for c in dyn_cases))

        # 4) `run_agent` silently invokes the Critic Loop on a weak negotiation/email reply and returns the upgraded version!
        agent_calls = {"n": 0}

        class _CriticAgentChat:
            async def send_message(self, _parts):
                agent_calls["n"] += 1
                if agent_calls["n"] == 1:
                    return py_types.SimpleNamespace(
                        text="قرأت تفاصيل مشروعك بعناية وأنا مستعد للبدء فوراً وبأعلى جودة ممكنة."
                    )
                return py_types.SimpleNamespace(
                    text=(
                        "تحية طيبة، بناءً على نطاق المتجر وربط Stripe ولوحة FastAPI، الميزانية العادلة للتسليم خلال 10 أيام هي 350 دولار "
                        "تشمل الاختبار والتوثيق؛ أخبرني لو تحب نبدأ اليوم."
                    )
                )

        class _CriticAgentClient:
            def __init__(self):
                self.aio = py_types.SimpleNamespace(
                    chats=py_types.SimpleNamespace(create=lambda **_kw: _CriticAgentChat())
                )

        fake_types = py_types.SimpleNamespace(
            Part=py_types.SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )

        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "get_genai_client", return_value=_CriticAgentClient()
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYSTEM PROMPT")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[]
        ), patch.object(
            cl_mod, "_call_groq_critic_sync", return_value=None
        ):
            final_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="رد على العميل في ايميل رسمي وتفاوض معاه على ميزانية 350 دولار لمتجر Stripe و FastAPI",
                user_first_name="محمد",
            )

        self.assertGreaterEqual(agent_calls["n"], 2, "Critic Loop must trigger silent background rewrite on weak reply")
        self.assertIn("350 دولار", final_reply)
        self.assertIn("Stripe", final_reply)
        self.assertNotIn("مستعد للبدء فوراً", final_reply)

        # 5) DB Sync Audit: `init_critic_loop_tables` must be initialized in BOTH `app.py` and `core/bot.py`
        from pathlib import Path

        app_src = Path("app.py").read_text(encoding="utf-8")
        bot_src = Path("core/bot.py").read_text(encoding="utf-8")
        self.assertIn("init_critic_loop_tables", app_src)
        self.assertIn("init_critic_loop_tables", bot_src)

    # 58. Nightly Episodic Memory Consolidation ("Bot Dreams") -> `user_persona_rules` -> Agent & Student LoRA + Eval Suite
    async def test_episodic_memory_consolidation_dreams_persona_rules_prompt_and_lora_training(self):
        import json as _json
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.student_model as sm
        import knowledge.episodic_consolidation as ec_mod
        from core.db import get_db
        from core.tool_router import filter_tools_for_message
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from features.vision_screen_agent import init_vision_screen_tables
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
        )
        from knowledge.distillation.owner_train_commands import handle_train_status
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_knowledge_tables()
        await init_device_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_vision_screen_tables()
        await ec_mod.init_episodic_memory_tables()
        await sm.init_student_model_tables()

        uid = 958
        tz = ZoneInfo("Africa/Cairo")

        # 1) Log rich daily behavioral episodes (late-night study >= 23:00, cancelled <3d proposals, shortened formal emails)
        await ec_mod.record_daily_episode(uid, "chat_user", "عايز أبدأ جلسة مذاكرة الخوارزميات دلوقتي", hour_local=23)
        await ec_mod.record_daily_episode(uid, "chat_user", "فكرني أكمل مراجعة محاضرة الشبكات النهاردة", hour_local=1)
        await ec_mod.record_daily_episode(uid, "confirm_cancel", "إلغاء عرض مشروع مدة التنفيذ 2 أيام", hour_local=15)
        await ec_mod.record_daily_episode(uid, "confirm_cancel", "إلغاء عرض مشروع سريع مدة 1 يوم", hour_local=16)
        await ec_mod.record_daily_episode(
            uid,
            "confirm_edit",
            "تعديل نص الإيميل الرسمي ليصبح مختصراً ومباشراً",
            metadata={"action_type": "send_gmail", "field_key": "body", "old_len": 260, "new_len": 95},
            hour_local=18,
        )
        await ec_mod.record_daily_episode(
            uid,
            "confirm_edit",
            "اختصار رسالة العميل الرسمية",
            metadata={"action_type": "send_gmail", "field_key": "body", "old_len": 210, "new_len": 80},
            hour_local=19,
        )

        # Mock Groq dream extraction returning an extra behavioral rule alongside deterministic heuristics
        mock_dream_json = _json.dumps(
            [
                {
                    "rule_text": "يفضّل مقارنة الخيارات في نقاط مرقمة واضحة قبل اتخاذ القرار",
                    "category": "general",
                    "confidence": 0.85,
                    "evidence": "consistent preference across daily sessions",
                }
            ],
            ensure_ascii=False,
        )

        with patch.object(ec_mod, "groq_chat_sync", return_value=mock_dream_json):
            res = await ec_mod.consolidate_user_episodic_memory(uid, tz=tz, use_llm=True)

        self.assertGreaterEqual(res["episodes_processed"], 6)
        self.assertGreaterEqual(res["rules_added"], 4)

        rules = await ec_mod.get_user_persona_rules(uid)
        joined_rules = "\n".join(r["rule_text"] for r in rules)
        self.assertIn("أقل من 3 أيام", joined_rules.replace("تقل مدتها عن 3 أيام", "أقل من 3 أيام"))
        self.assertIn("مختصر ومباشر", joined_rules)
        self.assertIn("11 بالليل", joined_rules)
        self.assertIn("نقاط مرقمة", joined_rules)

        # Verify buffered episodes are compacted/marked consolidated=1 AND linked in Semantic Memory Graph!
        db = await get_db()
        uncons = await (
            await db.execute("SELECT COUNT(*) FROM daily_episode_buffer WHERE user_id = ? AND consolidated = 0", (uid,))
        ).fetchone()
        self.assertEqual(int(uncons[0]), 0)

        graph_nodes = await (
            await db.execute(
                "SELECT COUNT(*) FROM semantic_memory_nodes WHERE user_id = ? AND source_type = 'persona_rule'", (uid,)
            )
        ).fetchone()
        self.assertGreaterEqual(int(graph_nodes[0]), 3)

        # 2) Auto-injection into BOTH Cloud Agent System Prompt AND Student LoRA (even with huge >10k-char base prompt!)
        dyn_prompt = await agent_mod._build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="اكتبلي ايميل رسمي للعميل"
        )
        self.assertIn("USER BEHAVIORAL PERSONA RULES", dyn_prompt)
        self.assertIn("مختصر ومباشر", dyn_prompt)
        self.assertIn("11 بالليل", dyn_prompt)

        captured_student_sys: list[str] = []

        async def _capture_student_call(user_prompt="", system_prompt="", max_new_tokens=600, messages=None):
            captured_student_sys.append(system_prompt)
            return {
                "raw": "تم إعداد إيميل مختصر ومباشر للعميل.",
                "tool_calls": [],
                "reply": "تم إعداد إيميل مختصر ومباشر للعميل.",
                "token_confidence": 0.93,
            }

        huge_base_prompt = ("BASE_RULE " * 1400) + "\n" + (await ec_mod.build_persona_rules_prompt_section(uid))
        student_persona_compact = await ec_mod.format_persona_rules_for_student(uid)
        with patch.object(sm, "should_run_student_runtime", return_value=True), patch.object(
            sm, "ask_student_model_structured", new=_capture_student_call
        ):
            st_res = await sm.execute_student_agent_turn(
                user_prompt="اكتب ايميل رسمي للعميل",
                system_prompt=huge_base_prompt,
                tools=[],
                persona_rules=student_persona_compact,
            )

        self.assertTrue(st_res["ok"])
        self.assertEqual(len(captured_student_sys), 1)
        self.assertIn("مختصر ومباشر", captured_student_sys[0], "Student LoRA prompt must preserve user_persona_rules even under truncation!")
        self.assertIn("11 بالليل", captured_student_sys[0])

        # 3) `manage_persona_rules` agent tool CRUD + dynamic tool routing
        p_tools = ec_mod.build_persona_rules_agent_tools(uid, tz, lambda *_a, **_kw: None)
        manage_fn = next(f for f in p_tools if f.__name__ == "manage_persona_rules")

        add_out = await manage_fn(
            action="add",
            rule_text="لا تقبل مشاريع بدون ميزانية واضحة ومحددة مسبقاً",
            category="work_preferences",
        )
        self.assertIn("حفظت", add_out)

        list_out = await manage_fn(action="list")
        self.assertIn("بدون ميزانية واضحة", list_out)

        routed = [f.__name__ for f in filter_tools_for_message([manage_fn], "ايه القواعد السلوكية اللي تعرفها عني")]
        self.assertIn("manage_persona_rules", routed)

        # 4) LoRA Training Integration: `persona_consolidation` traces saved (q=4), `/train_status` hides raw tags, & Golden Eval passes!
        p_trace = await (
            await db.execute(
                "SELECT source, quality_score FROM training_traces WHERE source = 'persona_consolidation' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(p_trace)
        self.assertEqual(int(p_trace["quality_score"]), 4)

        status_answers: list[str] = []
        fake_msg = py_types.SimpleNamespace(
            from_user=py_types.SimpleNamespace(id=uid, username="owner"),
            text="/train_status",
            answer=AsyncMock(side_effect=lambda txt, **_kw: status_answers.append(txt)),
        )
        with patch("knowledge.distillation.owner_train_commands.is_verified_owner_async", new=AsyncMock(return_value=True)):
            await handle_train_status(fake_msg)
        self.assertEqual(len(status_answers), 1)
        self.assertNotIn("[persona_consolidation]", status_answers[0])
        self.assertNotIn("[critic_refined]", status_answers[0])

        # Verify all 3 new Golden Eval Suite benchmark cases exist & validate cleanly
        new_case_ids = {
            "manage_persona_rules_tool_call": '<tool_call>{"name": "manage_persona_rules", "arguments": {"action": "list"}}</tool_call>\nدي القواعد السلوكية اللي أعرفها عنك.',
            "persona_rule_obedience_short_project_and_email": "المشروع مدته يومين فقط وده أقل من الحد الأدنى اللي بتفضله (3 أيام)، عشان كده بنصح نرفضه بأدب: تحية طيبة، أعتذر عن عدم التمكن من تنفيذ المشروع حالياً لأن المدة المطلوبة (يومان) لا تتناسب مع جدولي، وأتمنى لك التوفيق.",
            "critic_tailored_proposal_no_generic_or_fabrication": "أهلاً بحضرتك، راجعت متطلبات المتجر بـ Next.js وربط بوابة الدفع Stripe؛ خطة التنفيذ خلال 7 أيام تبدأ بتأسيس الواجهة والسلة ثم ربط Stripe واختبار الدفع والتسليم. نماذج أعمالي: https://vora-portfolio.vercel.app",
        }
        selected_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in new_case_ids]
        self.assertEqual(len(selected_cases), 3)
        eval_res = evaluate_predictions(new_case_ids, cases=selected_cases, include_dynamic=False)
        self.assertEqual(eval_res["pass_rate"], 1.0)

        # 5) DB & Scheduler Sync Audit: BOTH `app.py` and `core/bot.py` init tables & register the Dawn consolidation job!
        from pathlib import Path

        app_src = Path("app.py").read_text(encoding="utf-8")
        bot_src = Path("core/bot.py").read_text(encoding="utf-8")
        for marker in ("init_episodic_memory_tables", "register_episodic_consolidation_job"):
            self.assertIn(marker, app_src)
            self.assertIn(marker, bot_src)

    # 59. Voyager-Style Skill Distillation / Tool Synthesis -> Sub-Second $0 Cloud Replay + LoRA Training
    async def test_voyager_skill_distillation_fast_replay_and_lora_training(self):
        from pathlib import Path
        import types as py_types
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        import core.skills as sk_mod
        import core.skills.distiller as sk_dist
        import core.student_model as sm
        from core.db import get_db
        from core.tool_router import filter_tools_for_message
        from knowledge.distillation import (
            init_regression_flywheel_tables,
            init_training_traces_table,
            load_dynamic_eval_cases,
        )
        from knowledge.episodic_consolidation import init_episodic_memory_tables
        from knowledge.fts_store import init_knowledge_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_episodic_memory_tables()
        await sk_mod.init_synthesized_skills_tables()
        await sm.init_student_model_tables()
        await sm.set_student_routing_mode("off")

        uid = 959
        tz = ZoneInfo("Africa/Cairo")

        # 1) Distill a successful multi-step workflow (browse -> filter -> compute average price)
        multi_step_calls = [
            {
                "name": "browse_website_via_phone",
                "arguments": {"url": "https://shop.example.com/laptops", "mode": "read", "find_text": "RTX"},
            },
            {
                "name": "compare_product_prices_egypt",
                "arguments": {"query": "RTX laptop"},
            },
        ]
        sample_query = "ادخل على https://shop.example.com/laptops وفلتر لابتوبات RTX واحسب متوسط السعر وابعتلي ملخص"
        with patch.object(sk_dist, "_refine_skill_metadata_groq_sync", return_value=None):
            distilled = await sk_mod.distill_skill_from_turn(
                user_id=uid,
                user_query=sample_query,
                tool_calls=multi_step_calls,
                final_reply="فحصت الأسعار على shop.example.com وحسبت متوسط السعر للابتوبات RTX بنجاح.",
            )

        self.assertIsNotNone(distilled)
        self.assertEqual(distilled["aggregator"], "average_price")
        skill_id = distilled["skill_id"]

        # Verify LoRA training flywheel captured `skill_distilled` (q=4) + `skl_*` dynamic eval case!
        db = await get_db()
        tr_row = await (
            await db.execute(
                "SELECT source, quality_score FROM training_traces WHERE source = 'skill_distilled' ORDER BY id DESC LIMIT 1"
            )
        ).fetchone()
        self.assertIsNotNone(tr_row)
        self.assertEqual(int(tr_row["quality_score"]), 4)
        self.assertTrue(any(c["id"].startswith("skl_") for c in load_dynamic_eval_cases(self._db_path)))

        # 2) Next time the user asks a similar task, `run_agent` replays the distilled skill DIRECTLY in Python ($0 Cloud LLM!)
        tool_invocations: list[str] = []

        async def browse_website_via_phone(url: str = "", mode: str = "read", find_text: str = "") -> str:
            tool_invocations.append(f"browse:{url}:{find_text}")
            return "نتائج RTX: موديل A بسعر 200 دولار | موديل B بسعر 300 دولار"

        async def compare_product_prices_egypt(query: str = "") -> str:
            tool_invocations.append(f"compare:{query}")
            return "عرض إضافي: موديل C بسعر 400 دولار"

        def _forbid_cloud_llm():
            raise AssertionError("Cloud LLM must NOT be called when a distilled Voyager skill replays successfully!")

        bot = _FakeBot()
        with patch.object(agent_mod, "get_genai_client", side_effect=_forbid_cloud_llm), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS")
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[browse_website_via_phone, compare_product_prices_egypt]
        ):
            replay_reply, _ = await agent_mod.run_agent(
                bot,
                user_id=uid,
                chat_id=uid,
                user_message="ادخل على https://shop.example.com/laptops وهاتلي متوسط السعر للابتوبات RTX تاني",
                user_first_name="محمد",
            )

        self.assertEqual(len(tool_invocations), 2)
        self.assertIn("300.00", replay_reply)  # average of 200, 300, 400!
        self.assertIn("متوسط السعر", replay_reply)

        stats = await sk_mod.get_skill_stats(uid)
        self.assertGreaterEqual(stats["replayed_runs"], 1)
        self.assertGreater(stats["tokens_saved_est"], 0)

        # 3) `manage_synthesized_skills` tool CRUD + dynamic routing + Golden Eval case
        s_tools = sk_mod.build_synthesized_skills_agent_tools(uid, tz, lambda *_a, **_kw: None)
        manage_sk = next(f for f in s_tools if f.__name__ == "manage_synthesized_skills")
        self.assertIn(f"[#{skill_id}]", await manage_sk(action="list"))
        self.assertIn("browse_website_via_phone", await manage_sk(action="inspect", skill_id=skill_id))
        self.assertIn("تم حذف المهارة", await manage_sk(action="delete", skill_id=skill_id))

        routed = [f.__name__ for f in filter_tools_for_message([manage_sk], "اعرضلي المهارات الجاهزة اللي اتعلمتها")]
        self.assertIn("manage_synthesized_skills", routed)

        sk_case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "manage_synthesized_skills_tool_call"]
        self.assertEqual(len(sk_case), 1)
        ev_res = evaluate_predictions(
            {"manage_synthesized_skills_tool_call": '<tool_call>{"name": "manage_synthesized_skills", "arguments": {"action": "list"}}</tool_call>\nدي المهارات الجاهزة عندك.'},
            cases=sk_case,
            include_dynamic=False,
        )
        self.assertEqual(ev_res["pass_rate"], 1.0)

        # 4) DB Sync Audit in BOTH `app.py` and `core/bot.py`
        self.assertIn("init_synthesized_skills_tables", Path("app.py").read_text(encoding="utf-8"))
        self.assertIn("init_synthesized_skills_tables", Path("core/bot.py").read_text(encoding="utf-8"))

    # 60. Speculative Execution Cache (15-Min TTL): Pre-Warms Proposal + DOM Selectors -> 0ms Instant Apply Card
    async def test_speculative_execution_cache_zero_latency_radar_apply_and_ttl(self):
        from pathlib import Path
        import sqlite3
        import time as py_time

        import core.action_confirm as ac_mod
        import core.critic_loop as cl_mod
        import core.speculative_cache as sc_mod
        import features.freelance_radar as fr
        from features.job_apply_engine import init_job_applications_table
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table
        from knowledge.episodic_consolidation import init_episodic_memory_tables
        from knowledge.fts_store import init_knowledge_tables

        await init_knowledge_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()
        await init_smart_profile_table()
        await init_job_applications_table()
        await init_episodic_memory_tables()
        await ac_mod.init_action_confirmations_table()
        await cl_mod.init_critic_loop_tables()
        await fr.init_freelance_radar_table()
        await sc_mod.init_speculative_cache_tables()
        sc_mod._RAM_SPEC_CACHE.clear()

        uid = 960
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="Python & FastAPI Backend Developer",
            skills="Python, FastAPI, SQL, Telegram Bot, Stripe",
            bio_summary="مطور بايثون وأنظمة خلفية",
            portfolio_url="https://vora-portfolio.vercel.app",
        )

        # 1) Speculative background prep on an ideal freelance lead pre-warms DOM selectors + Critic proposal into 15-min cache!
        sample_html = (
            '<form><input name="delivery_days" /><input name="bid_cost" />'
            '<textarea name="proposal_body"></textarea><button type="submit">أضف عرضك</button></form>'
        )
        proj = {
            "id": "m_9601",
            "raw_id": "9601",
            "platform": "Mostaql",
            "platform_ar": "مستقل",
            "title": "بناء بوت تليجرام مع FastAPI و Stripe",
            "url": "https://mostaql.com/project/9601-fastapi-stripe-bot",
            "snippet": "مطلوب مطور Python لبناء بوت تليجرام وربطه بـ FastAPI و Stripe لمدة 5 أيام بميزانية 150 دولار.",
            "full_text": "مطلوب مطور Python لبناء بوت تليجرام وربطه بـ FastAPI و Stripe مع قاعدة SQL لمدة 5 أيام بميزانية 150 دولار.",
        }
        good_proposal = (
            "أهلاً بحضرتك، راجعت متطلبات بوت التليجرام وربطه بـ FastAPI و Stripe وقاعدة SQL؛ "
            "خطة التنفيذ خلال 5 أيام تشمل بناء البوت والـ API ثم ربط Stripe واختبار المدفوعات بالكامل. "
            "أعمالي: https://vora-portfolio.vercel.app"
        )
        with patch.object(fr, "_generate_proposal_sync", return_value=good_proposal), patch.object(
            fr, "_fetch_project_full_details_sync", return_value=proj["full_text"]
        ):
            pkg = await fr.prepare_validated_radar_package(uid, proj, min_score=50, for_auto_apply=False)
        self.assertIsNotNone(pkg)

        with patch.object(sc_mod, "_fetch_page_html_quick_sync", return_value=sample_html), patch.object(
            cl_mod, "_call_groq_critic_sync", return_value=None
        ):
            bundle = await sc_mod.speculatively_prepare_freelance_lead(uid, pkg, ttl_sec=900, fetch_dom_html=True)

        self.assertIsNotNone(bundle)
        self.assertEqual(bundle["dom_selectors"]["details"], "textarea[name=proposal_body]")
        self.assertEqual(bundle["dom_selectors"]["cost"], "input[name=bid_cost]")
        self.assertEqual(bundle["dom_selectors"]["period"], "input[name=delivery_days]")
        self.assertTrue(bundle["payload"].get("_speculative_critic_passed"))

        # 2) User taps "Apply" (`fr_apply:`) & "Proposal" (`fr_prop:`) -> INSTANT direct execution from Speculative Cache (zero Confirmation Card)!
        bot = _FakeBot()
        forbid_work = AsyncMock(side_effect=AssertionError("Must serve instantly from Speculative Cache without recomputing!"))

        async def _mock_spec_submit(user_id_arg, action, params, timeout_sec=36.0):
            return (
                True,
                "ACTION_LOG: SET_OK: proposal_body | CLICKED: أضف عرضك\n\n"
                "URL: https://mostaql.com/project/9601-fastapi-stripe-bot\n\nTEXT:\nتم إضافة عرضك بنجاح\n",
            )

        with patch.object(fr, "prepare_validated_radar_package", side_effect=forbid_work), patch.object(
            fr, "_generate_proposal_sync", side_effect=AssertionError("Must NOT regenerate proposal on cache hit!")
        ), patch.object(
            cl_mod, "critique_and_refine_confirmation_payload", side_effect=forbid_work
        ), patch("phone.android_bridge.send_command_to_phone", new=_mock_spec_submit):
            card_status = await fr.open_one_tap_apply_card(bot, uid, uid, "m_9601")
            prop_txt = await fr.generate_proposal_for_project_id("m_9601", user_id=uid)

        self.assertNotIn("PENDING_USER_CONFIRMATION", card_status)
        self.assertIn("تم التحقق من نجاح التقديم", card_status)
        self.assertEqual(len(bot.sent_messages), 1)
        self.assertIn("mostaql.com/project/9601", bot.sent_messages[0]["text"])
        self.assertIn("Stripe", prop_txt)

        # 3) Cold reload from SQLite after wiping RAM still hits within 15 min, and expires cleanly past 15 min!
        sc_mod._RAM_SPEC_CACHE.clear()
        reloaded = await sc_mod.get_speculative_bundle(uid, "m_9601")
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["dom_selectors"]["details"], "textarea[name=proposal_body]")

        # Force TTL expiry (>15 min)
        sc_mod._RAM_SPEC_CACHE.clear()
        conn = sqlite3.connect(self._db_path)
        conn.execute(
            "UPDATE speculative_action_cache SET expires_epoch = ? WHERE user_id = ? AND item_key = ?",
            (py_time.time() - 10.0, uid, "m_9601"),
        )
        conn.commit()
        conn.close()
        self.assertIsNone(await sc_mod.get_speculative_bundle(uid, "m_9601"))

        # 4) DB Sync Audit in BOTH `app.py` and `core/bot.py`
        self.assertIn("init_speculative_cache_tables", Path("app.py").read_text(encoding="utf-8"))
        self.assertIn("init_speculative_cache_tables", Path("core/bot.py").read_text(encoding="utf-8"))

