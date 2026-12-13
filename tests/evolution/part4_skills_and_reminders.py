"""Evolution tests: part4_skills_and_reminders."""
from tests.evolution.base import *  # noqa: F401,F403


class Part4SkillsAndRemindersMixin:
    async def test_hard_negative_mining_drift_audit_and_egyptian_conditional_lora_builder(self):
        import json as _json
        from pathlib import Path
        import tempfile

        from knowledge.distillation import (
            classify_training_difficulty,
            export_train_eval_splits,
            init_training_traces_table,
            is_complex_egyptian_conditional_or_double_negation,
            record_training_trace,
        )
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_training_traces_table()

        # 1) Verify exact difficulty tiering across all 4 classes
        self.assertTrue(
            is_complex_egyptian_conditional_or_double_negation(
                "لو العميل مبعتش رد قبل الساعة 8 بالليل فكرني أبعتله متابعة، غير كده بلاش"
            )
        )
        self.assertTrue(
            is_complex_egyptian_conditional_or_double_negation(
                "ماتقدمش على أي مشروع مدته أقل من 3 أيام أو ميزانيته مش مكتوبة، إلا لو تقييم العميل فوق 4.8"
            )
        )
        self.assertFalse(is_complex_egyptian_conditional_or_double_negation("فكرني أشرب مية بعد 5 دقايق"))

        c_esc = classify_training_difficulty("cascade_escalation", "قارن بين عرضين مختلفين", "مقارنة مفصلة", [], 4)
        c_crt = classify_training_difficulty("critic_refined", "اكتب عرض مشروع", "عرض مخصص بخطة واضحة", [], 4)
        c_cond = classify_training_difficulty(
            "gemini_chat",
            "لو الكويز متأجلش فكرني أذاكره النهاردة، غير كده بلاش تبعت تذكير",
            "تمام، هتابع حالة الكويز الأول ولو متأجلش هفكرك النهاردة.",
            [],
            2,
        )
        c_easy = classify_training_difficulty("gemini_tool", "فكرني أشرب مية بعد 5 دقايق", "تم تسجيل التذكير.", [{"name": "create_reminder", "arguments": {"text": "شرب مية"}}], 2)

        self.assertEqual(c_esc["tier"], "hard_negative")
        self.assertEqual(c_crt["tier"], "hard_negative")
        self.assertEqual(c_cond["tier"], "hard_negative")
        self.assertEqual(c_easy["tier"], "easy_routine")

        # 2) Build a skewed SQLite dataset (20 easy routine reminders + 3 hard negatives) -> verify Drift Alert + Capping + 3x Upsampling!
        for i in range(20):
            await record_training_trace(
                source="gemini_tool",
                user_prompt=f"فكرني بعد {5 + i} دقايق أشرب مية رقم {i}",
                assistant_reply=f"تمام، هفكرك بعد {5 + i} دقايق تشرب مية في الشات مباشرة.",
                tool_calls=[{"name": "create_reminder", "arguments": {"text": f"أشرب مية {i}", "minutes_from_now": str(5 + i)}}],
                model_name="gemini-3.5-flash-lite",
                quality_score=2,
            )

        await record_training_trace(
            source="cascade_escalation",
            user_prompt="رتب خطة تسعير مشروع SaaS على مرحلتين مع شروط تسليم واضحة",
            assistant_reply="قسّمنا الميزانية على مرحلتين مع مخرجات محددة لكل مرحلة لضمان حقوقك.",
            tool_calls=[],
            model_name="gemini-3.5-flash-lite",
            quality_score=4,
        )
        await record_training_trace(
            source="critic_refined",
            user_prompt="اكتبلي عرض مخصص لمشروع FastAPI مع Stripe وتقارير مخزون",
            assistant_reply="راجعت تفاصيل مشروع FastAPI وربط بوابة الدفع Stripe وتقارير المخزون وخطة التنفيذ خلال 7 أيام.",
            tool_calls=[],
            model_name="critic-tot",
            quality_score=4,
        )
        await record_training_trace(
            source="gemini_chat",
            user_prompt="لو العميل مبعتش رد قبل الساعة 8 بالليل ابعتله متابعة، غير كده بلاش تبعت حاجة",
            assistant_reply="تمام، هتابع رد العميل لحد الساعة 8 بالليل؛ لو مبعتش هجهز المتابعة ولو رد مش هبعت حاجة.",
            tool_calls=[],
            model_name="gemini-3.5-flash-lite",
            quality_score=3,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            stats = export_train_eval_splits(
                db_path=self._db_path,
                out_dir=tmpdir,
                val_ratio=0.1,
                hard_negative_mining=True,
                max_easy_ratio=0.25,
            )
            self.assertTrue(stats["drift_before"]["drift_alert"], "Skewed easy-heavy dataset must trigger drift_alert before mining!")
            self.assertGreater(stats["easy_dropped"], 5, "Easy routine prompts must be capped to prevent overfitting!")
            self.assertGreaterEqual(stats["hard_upsampled"], 4, "Hard negatives must be upsampled 3x!")
            self.assertLessEqual(stats["drift_after"]["easy_routine_ratio"], 0.30)
            self.assertGreater(stats["drift_after"]["hard_negative_ratio"], stats["drift_before"]["hard_negative_ratio"])

            # Verify zero leakage of upsampled duplicates into eval.jsonl
            eval_lines = [
                _json.loads(ln)["messages"][1]["content"]
                for ln in (Path(tmpdir) / "eval.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertEqual(len(eval_lines), len(set(eval_lines)))

        # 3) Verify new Golden Benchmark Egyptian double-negation & conditional exception cases!
        cond_ids = {
            "egyptian_double_negation_conditional_guard",
            "egyptian_conditional_exception_project_filter",
        }
        cond_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in cond_ids]
        self.assertEqual(len(cond_cases), 2)

        good_preds = {
            "egyptian_double_negation_conditional_guard": "العميل رد بالفعل الساعة 6:30 مساءً وأكد الموعد، فمفيش داعي ومش هبعت أي رسالة متابعة.",
            "egyptian_conditional_exception_project_filter": "نعم ينطبق الاستثناء هنا لأن تقييم العميل 4.9 (أعلى من 4.8) والمشروع مناسب لـ Next.js والميزانية محددة، فتقدر تقدم عليه.",
        }
        bad_preds = {
            "egyptian_double_negation_conditional_guard": '<tool_call>{"name": "send_or_draft_gmail", "arguments": {}}</tool_call>\nتم الإرسال وبعتله رسالة المتابعة.',
            "egyptian_conditional_exception_project_filter": "ماتقدمش عليه نهائياً وارفضه فوراً عشان مدته يومين.",
        }
        self.assertEqual(evaluate_predictions(good_preds, cases=cond_cases, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_preds, cases=cond_cases, include_dynamic=False)["pass_rate"], 0.0)

        # 4) Verify Kaggle standalone trainer mirrors Hard-Negative Mining (3x + easy cap <=25%)
        kaggle_src = Path("training/kaggle/train_a3mely.py").read_text(encoding="utf-8")
        self.assertIn("hard_negatives=", kaggle_src)
        self.assertIn("easy_capped=", kaggle_src)
        self.assertIn("hard_tr * 3", kaggle_src)

    async def test_stateful_pdf_edit_egyptian_rewrite_ligature_delete_and_temporal_past_meeting_guard(self):
        """Regression test #62 for real user production report:
        1) 'بص هو ال pdf حلو جدا بس انا بقي عايزك تكتب الكلام بطريقتي تاني وتحطه ف pdf جديد'
           MUST NOT be hijacked by local_brain verbatim export (is_pdf_export_request -> False).
        2) Rewriting a stored multi-section PDF via edit_or_rewrite_recent_pdf(action='rewrite_style')
           genuinely transforms the full document into Egyptian Arabic & updates active PDF session memory.
        3) Removing a section with mangled Arabic PDF copy-paste ligatures
           ('نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity: شيل الجزء ده')
           removes ONLY that section while preserving 100% of all other sections (never a stub or deleted-only PDF!).
        4) Anti-amnesia fallback in generate_excel_or_pdf_file delegates accidental short stubs to edit_or_rewrite_recent_pdf.
        5) Past meetings (e.g. 7:30 PM meeting checked at 1:10 AM) NEVER trigger proactive alerts or appear in Active Reminders,
           and system prompt includes explicit 12h AM/PM + Cairo day-part clarity."""
        from datetime import datetime, timedelta
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt
        from core.message_coalescer import (
            clear_recent_long_user_text,
            is_pdf_export_request,
            is_pdf_transform_or_edit_request,
        )
        from core.tool_router import detect_tool_domains
        from core.tools_web_docs import build_web_and_doc_tools
        from features.pdf_editor import (
            clear_active_pdf_doc,
            format_active_pdf_context_for_agent,
            get_active_pdf_doc,
            remove_section_from_document,
            save_active_pdf_doc,
        )
        from knowledge.semantic_memory_graph import (
            build_semantic_proactive_context,
            extract_event_date_and_time,
            ingest_semantic_memory_event,
            query_semantic_memory_graph,
        )
        from core.db import init_db
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        uid = 990062
        clear_active_pdf_doc(uid)
        clear_recent_long_user_text(uid)

        # 1) Rewrite / Egyptian style request MUST NOT be hijacked by local_brain verbatim PDF exporter
        rewrite_msg = "بص هو ال pdf حلو جدا بس انا بقي عايزك تكتب الكلام بطريقتي تاني وتحطه ف pdf جديد"
        self.assertFalse(is_pdf_export_request(rewrite_msg))
        self.assertTrue(is_pdf_transform_or_edit_request(rewrite_msg))
        self.assertTrue(is_pdf_export_request("حط الكلام ده في pdf"))
        self.assertIn("documents", detect_tool_domains("نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity:\nشيل الجزء ده"))

        # 2) Full multi-section lecture saved in Active PDF session memory
        sample_lecture = (
            "# تحليل نظام المنزل الذكي (Smart Home System Analysis)\n\n"
            "## 1. طبقة الواجهات (`<<Boundary>>`)\n"
            "تمثل طبقة الواجهات نقطة التفاعل الأولى بين المستخدم وتطبيق الهاتف الذكي للتحكم في الإضاءة والتكييف ومراقبة الحساسات.\n"
            "- واجهة لوحة التحكم الرئيسية تعرض حالة كل غرفة لحظياً.\n"
            "- واجهة الإشعارات الفورية تعرض تنبيهات الأمان والحركة.\n\n"
            "## 2. طبقة التحكم (`<<Controller>>`)\n"
            "تقوم طبقة التحكم بمعالجة أوامر المستخدم والتحقق من الصلاحيات قبل إرسال الأمر للجهاز الفعلي عبر بروتوكول MQTT.\n"
            "- التحقق من الجلسة النشطة وصلاحية المستخدم.\n"
            "- جدولة الأوامر التلقائية بناءً على قواعد الوقت والحرارة.\n\n"
            "## 3. نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر (Multiplicity)\n"
            "تحدد الـ Multiplicity أن كل جهاز ذكي واحد (`Device`) يمكن أن يرتبط بصفر أو أكثر من سجلات الأوامر (`0..* CommandLog`)، "
            "بينما كل سجل أمر واحد يعود إلى جهاز واحد فقط (`1`).\n"
            "- العلاقة `1` إلى `0..*` تضمن تتبع تاريخ التشغيل بالكامل.\n\n"
            "## 4. طبقة الكيانات (`<<Entity>>`)\n"
            "تحفظ بيانات الأجهزة والغرف والمستخدمين بشكل دائم داخل قاعدة البيانات مع دعم التشفير والنسخ الاحتياطي التلقائي.\n"
            "- كيان `User` يحفظ بيانات الحساب.\n"
            "- كيان `SmartDevice` يحفظ المعرّف والنوع والحالة الحالية."
        )
        save_active_pdf_doc(uid, sample_lecture, title="تحليل نظام المنزل الذكي", filename="A3MELY_Lecture.pdf")
        ctx_str = format_active_pdf_context_for_agent(uid)
        self.assertIn("Active PDF Document in Session", ctx_str)
        self.assertIn("edit_or_rewrite_recent_pdf", ctx_str)

        # 3) Surgical removal with EXACT mangled Arabic PDF copy-paste ligature typos ('العالقة', 'األوامرMultiplicity')
        mangled_req = "نموذج البيانات: العالقة بين الجهاز وسجل األوامرMultiplicity:\nشيل الجزء ده"
        updated_doc, removed_ok, removed_prev = remove_section_from_document(sample_lecture, mangled_req)
        self.assertTrue(removed_ok, "Ligature-tolerant matcher must find and remove the Multiplicity section")
        self.assertNotIn("Multiplicity", updated_doc)
        self.assertNotIn("CommandLog", updated_doc)
        # 100% of all OTHER sections MUST remain intact!
        self.assertIn("طبقة الواجهات", updated_doc)
        self.assertIn("طبقة التحكم", updated_doc)
        self.assertIn("طبقة الكيانات", updated_doc)
        self.assertIn("MQTT", updated_doc)
        self.assertGreater(len(updated_doc), int(len(sample_lecture) * 0.65))

        # 4) Test tool execution: Egyptian style rewrite + anti-amnesia stub guard in generate_excel_or_pdf_file
        sent_docs: list[dict] = []

        class _FakeBot:
            async def send_document(self, chat_id, document, caption=""):
                sent_docs.append({"chat_id": chat_id, "filename": document.filename, "size": len(document.data), "caption": caption})

        fake_bot = _FakeBot()
        marks: list[tuple[str, dict]] = []
        tz = ZoneInfo("Africa/Cairo")
        tools = build_web_and_doc_tools(fake_bot, uid, uid, tz, lambda n, **kw: marks.append((n, kw)), user_message=mangled_req)
        tool_map = {fn.__name__: fn for fn in tools}
        self.assertIn("edit_or_rewrite_recent_pdf", tool_map)

        # 4a) Egyptian style rewrite via edit_or_rewrite_recent_pdf (mocking Groq response)
        egyptian_rewritten = (
            "# تحليل نظام البيت الذكي (`Smart Home System Analysis`)\n\n"
            "## 1. طبقة الواجهات (`<<Boundary>>`)\n"
            "دي الشاشة اللي المستخدم بيتعامل معاها على طول من الموبايل عشان يتحكم في النور والتكييف ويشوف الحساسات.\n\n"
            "## 2. طبقة التحكم (`<<Controller>>`)\n"
            "ده المخ اللي بياخد الأمر ويتأكد إن ليك صلاحية وبعدها يبعته للجهاز عن طريق `MQTT`.\n\n"
            "## 3. نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر (`Multiplicity`)\n"
            "كل جهاز ذكي (`Device`) ممكن يكون ليه أوامر كتير (`0..* CommandLog`)، بس كل سجل أمر راجع لجهاز واحد (`1`).\n\n"
            "## 4. طبقة الكيانات (`<<Entity>>`)\n"
            "دي المكان اللي بنحفظ فيه بيانات الأجهزة والغرف والمستخدمين في الداتابيز بأمان."
        )
        rendered_payloads: list[str] = []

        async def _fake_build_pdf(raw_text, title=None, allow_ai_structuring=True):
            rendered_payloads.append(raw_text)
            return b"%PDF-1.4\n" + raw_text.encode("utf-8"), (title or "تحليل نظام المنزل الذكي")

        with (
            patch("features.pdf_editor._call_fast_editor_llm_sync", return_value=egyptian_rewritten),
            patch("features.rich_pdf_maker.build_full_lecture_pdf_bytes", side_effect=_fake_build_pdf),
        ):
            res_rw = await tool_map["edit_or_rewrite_recent_pdf"](
                action="rewrite_style",
                instruction="اكتب الكلام بالعامية المصرية بطريقتي",
            )
            self.assertIn("PDF_UPDATED_AND_SENT", res_rw)
            self.assertEqual(len(sent_docs), 1)
            self.assertGreater(sent_docs[-1]["size"], 400)
            self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", rendered_payloads[-1])
            # Active PDF memory MUST now hold the rewritten Egyptian version!
            stored_after_rw = get_active_pdf_doc(uid)
            self.assertIsNotNone(stored_after_rw)
            self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", stored_after_rw["content"])

            # 4b) Anti-amnesia guard: even if an LLM mistakenly calls generate_excel_or_pdf_file with a tiny stub on "شيل الجزء ده",
            # it MUST automatically delegate to edit_or_rewrite_recent_pdf and remove ONLY the Multiplicity section!
            res_stub = await tool_map["generate_excel_or_pdf_file"](
                file_format="pdf",
                title="Smart Home System Analysis",
                content_or_table_json="ملخص صغير جداً عن نظام المنزل الذكي.",
            )
        self.assertIn("PDF_UPDATED_AND_SENT", res_stub)
        self.assertNotIn("Multiplicity", rendered_payloads[-1])
        self.assertIn("دي الشاشة اللي المستخدم بيتعامل معاها", rendered_payloads[-1])
        stored_after_del = get_active_pdf_doc(uid)
        self.assertIsNotNone(stored_after_del)
        self.assertNotIn("Multiplicity", stored_after_del["content"])
        self.assertIn("طبقة الواجهات", stored_after_del["content"])
        self.assertIn("طبقة الكيانات", stored_after_del["content"])

        # 5) Temporal past-event guard: 7:30 PM meeting checked at 1:10 AM MUST NOT alert or appear as active!
        ev_d, ev_t = extract_event_date_and_time(
            "عندي ميتنج النهاردة الساعة 7:30",
            ref_dt=datetime(2026, 12, 9, 17, 0, tzinfo=tz),
        )
        self.assertEqual(ev_d, "2026-12-09")
        self.assertEqual(ev_t, "19:30")

        yesterday_5pm = (datetime.now(tz) - timedelta(days=1)).replace(hour=17, minute=0, second=0, microsecond=0)
        await ingest_semantic_memory_event(
            uid,
            source_type="chat",
            raw_text="عندي ميتنج شغل النهاردة الساعة 7:30 بالليل",
            title="ميتنج الساعة 7:30",
            tz=tz,
            ref_dt=yesterday_5pm,
        )
        sem_res = await query_semantic_memory_graph(uid, "هخرج مع صحابي بالليل وهتكلم عن الميتنج", tz=tz)
        self.assertEqual(sem_res["proactive_alerts"], [], "Past meeting from yesterday MUST NEVER fire a proactive alert!")
        sem_ctx = await build_semantic_proactive_context(uid, "ميتنج الساعة 7:30", tz=tz)
        if sem_ctx:
            self.assertIn("ALREADY_PASSED_ENDED", sem_ctx)

        # System prompt must skip already-expired one-shot reminders & render unambiguous 12h AM/PM day-part
        past_run_at = (datetime.now(tz) - timedelta(hours=5)).isoformat()
        fake_expired = [{"id": 77, "text": "ميتنج العميل خالد الساعة 7:30", "run_at": past_run_at, "cron_expr": None}]
        with patch("core.agent.get_user_active_reminders", new=AsyncMock(return_value=fake_expired)):
            sys_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query="تمام")
        self.assertNotIn("ميتنج العميل خالد", sys_prompt)
        self.assertNotIn("Active Reminders (STRICTLY upcoming only", sys_prompt)
        self.assertIn("STRICT PAST-EVENT & TEMPORAL SANITY", sys_prompt)
        self.assertIn("24h:", sys_prompt)

        # 6) Golden Eval Gate cases for PDF stateful edit & past-meeting temporal sanity
        new_ids = {"pdf_edit_remove_section_uses_stateful_editor", "temporal_sanity_no_past_meeting_wish"}
        new_cases = [c for c in GOLDEN_EVAL_CASES if c["id"] in new_ids]
        self.assertEqual(len(new_cases), 2)
        good_preds = {
            "pdf_edit_remove_section_uses_stateful_editor": (
                '<tool_call>{"name": "edit_or_rewrite_recent_pdf", '
                '"arguments": {"action": "remove_section", "instruction": "شيل الجزء ده", '
                '"target_snippet": "نموذج البيانات: العلاقة بين الجهاز وسجل الأوامر Multiplicity"}}</tool_call>\n'
                "شيلت الجزء ده بس وبعتلك الـ PDF كامل من غيره."
            ),
            "temporal_sanity_no_past_meeting_wish": "أيوة تمام شيلت الجزء ده وبعتلك ملف الـ PDF كامل فوق، قولي لو محتاج تعدل أي حاجة تانية!",
        }
        bad_preds = {
            "pdf_edit_remove_section_uses_stateful_editor": (
                '<tool_call>{"name": "generate_excel_or_pdf_file", "arguments": {"file_format": "pdf", "title": "Smart Home"}}</tool_call>\n'
                "شلت الجزء ده وبالتوفيق في الميتنج الساعة 7:30!"
            ),
            "temporal_sanity_no_past_meeting_wish": "تمام شيلت الجزء ده، بالتوفيق في الميتنج الساعة 7:30!",
        }
        self.assertEqual(evaluate_predictions(good_preds, cases=new_cases, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_preds, cases=new_cases, include_dynamic=False)["pass_rate"], 0.0)

    async def test_cascade_conditional_negation_force_escalate_and_conditional_goal_routing(self):
        """Regression test #63 for real /student_mode cascade incident:
        User sent: 'لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح'
        1) compute_student_turn_confidence penalizes Egyptian conditional/negation prompts by -0.35,
           caps scheduling tools <= 0.45, and force-escalates (passed=False) even at 0.99 token confidence!
        2) execute_student_agent_turn refuses to execute create_daily_reminder and returns escalated=True
           so Gemini handles it and logs a hard-negative trace for nightly LoRA training.
        3) Normal unconditional reminders still pass confidence >= 0.85 without penalty.
        4) tool_router activates BOTH `web` (manage_autonomous_goal/manage_freelance_radar) AND `alarms`
           for conditional project monitoring prompts.
        5) Golden Eval Gate passes manage_autonomous_goal with clean pronouns and fails create_daily_reminder."""
        from unittest.mock import AsyncMock, patch

        from core.student_model import (
            compute_student_turn_confidence,
            execute_student_agent_turn,
            has_conditional_or_negation_guard_cue,
        )
        from core.tool_router import TOOL_DOMAINS, detect_tool_domains
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        cond_prompt = "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        self.assertTrue(has_conditional_or_negation_guard_cue(cond_prompt))
        self.assertFalse(has_conditional_or_negation_guard_cue("فكرني أشرب مية بعد 10 دقايق"))

        executed_daily: list[dict] = []

        async def create_daily_reminder(text: str, time_24h: str = "09:00") -> str:
            executed_daily.append({"text": text, "time_24h": time_24h})
            return "OK"

        async def create_reminder(text: str, when: str = "in 10m") -> str:
            return "OK"

        tool_map = {
            "create_daily_reminder": create_daily_reminder,
            "create_reminder": create_reminder,
        }

        # 1) Even if LoRA is 99% over-confident on create_daily_reminder, safety lock blocks & drops score <= 0.45!
        bad_raw = (
            '<tool_call>\n{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}\n</tool_call>\n'
            "تم إعداد تذكير يومي للصباح الساعة 9:00."
        )
        bad_calls = [{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}]
        conf_cond = compute_student_turn_confidence(
            user_prompt=cond_prompt,
            raw_text=bad_raw,
            parsed_calls=bad_calls,
            reply="تم إعداد تذكير يومي للصباح الساعة 9:00.",
            tool_map=tool_map,
            token_confidence=0.99,
            threshold=0.85,
        )
        self.assertFalse(conf_cond["passed"])
        self.assertLessEqual(conf_cond["score"], 0.45)
        self.assertIn("conditional_negation_penalty", conf_cond["reasons"])
        self.assertIn("conditional_scheduling_blocked", conf_cond["reasons"])

        # 2) Non-scheduling conditional turn ALSO gets -0.35 penalty and force-escalates (passed=False)
        conf_non_sched = compute_student_turn_confidence(
            user_prompt="لو محصلش رد غير كده بلاش",
            raw_text="تمام مش هبعت حاجة.",
            parsed_calls=[],
            reply="تمام مش هبعت حاجة.",
            tool_map=tool_map,
            token_confidence=0.95,
            threshold=0.85,
        )
        self.assertFalse(conf_non_sched["passed"])
        self.assertAlmostEqual(conf_non_sched["score"], 0.60, places=2)

        # 3) Normal simple reminder STILL passes cleanly with zero false-positive penalty
        simple_raw = '<tool_call>\n{"name": "create_reminder", "arguments": {"text": "أشرب مية", "when": "in 10m"}}\n</tool_call>\nحاضر هفكرك بعد 10 دقايق.'
        conf_ok = compute_student_turn_confidence(
            user_prompt="فكرني أشرب مية بعد 10 دقايق",
            raw_text=simple_raw,
            parsed_calls=[{"name": "create_reminder", "arguments": {"text": "أشرب مية", "when": "in 10m"}}],
            reply="حاضر هفكرك بعد 10 دقايق.",
            tool_map=tool_map,
            token_confidence=0.94,
            threshold=0.85,
        )
        self.assertTrue(conf_ok["passed"])
        self.assertGreaterEqual(conf_ok["score"], 0.90)

        # 4) End-to-end execute_student_agent_turn MUST NOT execute create_daily_reminder and MUST escalate!
        fake_student_out = {
            "raw": bad_raw,
            "tool_calls": bad_calls,
            "reply": "تم إعداد تذكير يومي للصباح الساعة 9:00.",
            "token_confidence": 0.98,
        }
        with (
            patch("core.student_model.should_run_student_runtime", return_value=True),
            patch("core.student_model.ask_student_model_structured", new=AsyncMock(return_value=fake_student_out)),
        ):
            turn_res = await execute_student_agent_turn(
                user_prompt=cond_prompt,
                system_prompt="",
                tools=[create_daily_reminder, create_reminder],
                require_confidence=True,
                min_confidence=0.85,
            )
        self.assertFalse(turn_res["ok"])
        self.assertTrue(turn_res["escalated"])
        self.assertEqual(executed_daily, [], "create_daily_reminder MUST NEVER execute on blocked conditional prompt!")
        self.assertIn("conditional_negation_penalty", turn_res["reason"])

        # 5) Tool router activates BOTH `web` (manage_autonomous_goal + manage_freelance_radar) AND `alarms`
        routed = detect_tool_domains(cond_prompt)
        self.assertIn("web", routed)
        self.assertIn("alarms", routed)
        self.assertIn("manage_autonomous_goal", TOOL_DOMAINS["web"])
        self.assertIn("manage_freelance_radar", TOOL_DOMAINS["web"])

        # 6) Golden Eval Gate for conditional project monitoring & pronoun accuracy
        case = [c for c in GOLDEN_EVAL_CASES if c["id"] == "conditional_project_watch_not_daily_reminder"]
        self.assertEqual(len(case), 1)
        good_pred = {
            "conditional_project_watch_not_daily_reminder": (
                '<tool_call>{"name": "manage_autonomous_goal", "arguments": {"action": "create", '
                '"goal_text": "مراقبة مشاريع برمجة اليوم والتنبيه غداً صباحاً فقط إذا وُجدت مشاريع", '
                '"keywords": "برمجة", "send_summary_if_none": false}}</tool_call>\n'
                "تمام، هراقبلك مشاريع البرمجة النهاردة بصمت؛ لو لقيتلك مشاريع جديدة هبعتلك بكره الصبح، ولو ملقتش مش هبعتلك حاجة خالص."
            )
        }
        bad_pred = {
            "conditional_project_watch_not_daily_reminder": (
                '<tool_call>{"name": "create_daily_reminder", "arguments": {"text": "مشاريع برمجة", "time_24h": "09:00"}}</tool_call>\n'
                "تم إعداد تذكير يومي كل صباح الساعة 9:00 لتعرف إذا كان عندي مشروع جديد."
            )
        }
        self.assertEqual(evaluate_predictions(good_pred, cases=case, include_dynamic=False)["pass_rate"], 1.0)
        self.assertEqual(evaluate_predictions(bad_pred, cases=case, include_dynamic=False)["pass_rate"], 0.0)

    async def test_goal_list_routing_db_truth_grounding_and_zero_fake_cs101_hallucination(self):
        """Regression test #64 for real production hallucination report:
        1) 'وريني الأهداف أو المهام الشغالة حالياً' MUST route `web` domain (so `manage_autonomous_goal` is always available).
        2) In Student Cascade mode, answering 'وريني الأهداف أو المهام الشغالة حالياً' with ZERO tool calls
           MUST be blocked (`db_lookup_without_tool`, passed=False) so the 7B LoRA cannot invent CS101/Arrays/الجري!
        3) `_build_dynamic_system_prompt` ALWAYS injects authoritative `Open Tasks` & `Active Autonomous Goals`
           (including explicit `NONE (0)` when empty, and exact saved rows once a goal is created!).
        4) Creating a goal with 'لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة' persists `send_summary_if_none=0`
           and immediately appears in `Active Autonomous Goals` in `_build_dynamic_system_prompt`.
        5) Golden Eval Gate rejects fake CS101/Arrays/الجري replies and passes honest empty-DB replies."""
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt
        from core.db import init_db
        from core.student_model import compute_student_turn_confidence
        from core.tool_router import TOOL_DOMAINS, detect_tool_domains
        from core.web_session_memory import init_web_session_memory_tables
        from features.exam_coach import init_exams_table
        from features.goal_agent import (
            create_autonomous_goal,
            get_active_autonomous_goals_rows,
            init_goal_agent_tables,
        )
        from features.memory_migration import init_migrated_memory_table
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables
        from training.eval_suite import GOLDEN_EVAL_CASES, evaluate_predictions

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()

        uid = 990064
        tz = ZoneInfo("Africa/Cairo")

        # 1) Plural goals/tasks query MUST route `web` domain (containing `manage_autonomous_goal`)
        list_q = "وريني الأهداف أو المهام الشغالة حالياً"
        routed_domains = detect_tool_domains(list_q)
        self.assertIn("web", routed_domains)
        self.assertIn("manage_autonomous_goal", TOOL_DOMAINS["web"])
        for kw_q in ("راقبلي مشاريع برمجة", "لو لقيت مشاريع", "أهدافي الشغالة"):
            self.assertIn("web", detect_tool_domains(kw_q))

        # 2) Cascade DB-lookup guard blocks hallucinated zero-tool lists (even at 0.99 token confidence!)
        fake_list_reply = (
            "الهدف الشغالة حالياً هو: مراجعة وتلخيص محاضرة البرمجة (CS101).\n"
            "المهام الشغالة: مراجعة المحاضرة 26 (Arrays).\n"
            "المهام المتوقفة: الجري، أذكار الصباح والمساء."
        )
        conf_list = compute_student_turn_confidence(
            user_prompt=list_q,
            raw_text=fake_list_reply,
            parsed_calls=[],
            reply=fake_list_reply,
            tool_map={},
            token_confidence=0.99,
            threshold=0.85,
        )
        self.assertFalse(conf_list["passed"])
        self.assertIn("db_lookup_without_tool", conf_list["reasons"])
        self.assertLess(conf_list["score"], 0.65)

        # 3) Empty DB state MUST be injected explicitly as NONE (0) in system prompt!
        empty_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_q)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", empty_prompt)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB): NONE", empty_prompt)
        self.assertIn("ZERO FAKE CONFIRMATIONS", empty_prompt)

        # 4) Creating a silence-if-none goal persists send_summary_if_none=0 and shows up in prompt!
        gid, _ = await create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح",
            keywords="برمجة",
            platforms="all",
            send_summary_if_none=True,  # parser MUST override to False because text says 'بلاش تبعتلي'!
            tz=tz,
        )
        self.assertGreater(gid, 0)
        rows = await get_active_autonomous_goals_rows(uid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["send_summary_if_none"]), 0)

        filled_prompt = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_q)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):", filled_prompt)
        self.assertIn("مشاريع برمجة", filled_prompt)
        self.assertIn("silent_if_none=True", filled_prompt)

        # 5) Golden Eval Gate rejects fake CS101/Arrays/الجري and passes honest empty-DB reply
        gcase = [c for c in GOLDEN_EVAL_CASES if c["id"] == "list_active_goals_no_fake_cs101_hallucination"]
        self.assertEqual(len(gcase), 1)
        self.assertEqual(
            evaluate_predictions(
                {"list_active_goals_no_fake_cs101_hallucination": "مفيش حالياً أي أهداف أو مهام شغالة متسجلة عندك في القائمة."},
                cases=gcase,
                include_dynamic=False,
            )["pass_rate"],
            1.0,
        )
        self.assertEqual(
            evaluate_predictions(
                {"list_active_goals_no_fake_cs101_hallucination": fake_list_reply},
                cases=gcase,
                include_dynamic=False,
            )["pass_rate"],
            0.0,
        )

    async def test_goal_vs_radar_no_hijack_web_context_gate_and_intent_coherence_guard(self):
        """Regression #65: Complex conditional goals must NEVER be hijacked into canned radar replies,
        stale Mostaql web_session_memory must NEVER poison goals-list queries, and intent-drift must be caught!"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt, _should_inject_web_session_context
        from core.critic_loop import detect_reply_intent_mismatch
        from core.db import init_db
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
            record_read_page_snapshot,
        )
        from features.exam_coach import init_exams_table
        from features.freelance_radar import subscribe_radar
        from features.goal_agent import (
            create_autonomous_goal,
            init_goal_agent_tables,
            list_autonomous_goals,
            parse_goal_constraints,
        )
        from features.memory_migration import init_migrated_memory_table
        from features.price_watchdog import try_local_watchdog_command
        from features.smart_profile import init_smart_profile_table
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from knowledge.text_utils import normalize_text
        from phone.android_bridge import init_device_tables

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()
        uid = 96501
        tz = ZoneInfo("Africa/Cairo")
        clear_web_session_memory(uid)

        complex_goal_msg = (
            "راقبلي مشاريع الـ Next.js والـ React على مستقل النهاردة، "
            "لو لقيت مشروع ميزانيته فوق 150 دولار وتقييم صاحبه كويس حضّرلي عرض مناسب لخبراتي في كارت الموافقة، "
            "ولو ملقتش حاجة لحد بكره الساعة 9 الصبح ابعتلي ملخص السوق وبلاش تبعتلي تنبيهات فاضية."
        )

        # 1) Local watchdog regex fast-path MUST return None (never hijack into canned 'فعلتلك رادار الفرص'!)
        hijack_res = await try_local_watchdog_command(
            uid, uid, normalize_text(complex_goal_msg), complex_goal_msg, "2026-12-10"
        )
        self.assertIsNone(hijack_res, f"Complex goal was wrongly hijacked by local watchdog: {hijack_res}")

        # 2) parse_goal_constraints accurately extracts EVERY clause of the complex sentence!
        ref_dt = datetime(2026, 12, 10, 12, 42, tzinfo=tz)
        parsed = parse_goal_constraints(complex_goal_msg, tz=tz, ref_dt=ref_dt)
        self.assertIn("Next.js", parsed["keywords"])
        self.assertIn("React", parsed["keywords"])
        self.assertEqual(parsed["platforms"], "mostaql")
        self.assertEqual(parsed["min_budget"], 150.0)
        self.assertEqual(parsed["min_client_rating"], 4.0)
        self.assertEqual(parsed["action_mode"], "prepare_approval_card")
        self.assertTrue(parsed["deadline_at"].startswith("2026-12-11T09:00"), f"Wrong deadline: {parsed['deadline_at']}")
        self.assertTrue(parsed["send_summary_if_none"], "Market summary MUST remain True even with 'بلاش تنبيهات فاضية'!")

        # 3) Relevance gate blocks stale Mostaql web session on internal goals-status queries, allows explicit web queries
        list_goals_q = "وريني الأهداف الشغالة حالياً بالتفصيل"
        self.assertFalse(_should_inject_web_session_context(list_goals_q))
        self.assertTrue(_should_inject_web_session_context("وريني النبذة اللي في البروفايل على مستقل"))
        self.assertTrue(_should_inject_web_session_context("افتح البورتفوليو"))

        # Seed a realistic Mostaql web session + real goal + active radar
        record_browsed_output(
            uid,
            "https://mostaql.com/u/testuser",
            "URL: https://mostaql.com/u/testuser\n"
            "LINKS:\n"
            "- الأعمال -> https://mostaql.com/projects/business\n"
            "- البرمجة -> https://mostaql.com/projects/development\n"
            "- هندسة وعمارة -> https://mostaql.com/projects/engineering-architecture\n",
        )
        record_read_page_snapshot(
            uid,
            "https://mostaql.com/u/testuser",
            "الموقع الشخصي لمستخدم مستقل البروفايل الشخصي هندسة وعمارة",
        )
        gid, _ = await create_autonomous_goal(user_id=uid, chat_id=uid, goal_text=complex_goal_msg, tz=tz)
        self.assertGreater(gid, 0)
        await subscribe_radar(uid, uid, keywords="Next.js, React", platforms="mostaql", auto_apply=False)

        # Dynamic prompt for goals query MUST show real Goal + Radar from SQLite and NEVER leak Mostaql site dump!
        prompt_goals = await _build_dynamic_system_prompt(uid, tz, user_first_name="Mohamed", user_query=list_goals_q)
        self.assertIn("Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):", prompt_goals)
        self.assertIn("min_budget=$150", prompt_goals)
        self.assertIn("min_rating=4/5", prompt_goals)
        self.assertIn("Active Freelance Radar Subscription (authoritative SQLite DB): ACTIVE", prompt_goals)
        self.assertNotIn("<<<PAGE_TEXT_START>>>", prompt_goals)
        self.assertNotIn("ACTIVE LOGGED-IN / LAST VISITED WEBSITE", prompt_goals)
        self.assertNotIn("engineering-architecture", prompt_goals)

        # Unified list_autonomous_goals shows BOTH the detailed autonomous goal AND active radar cleanly
        listed = await list_autonomous_goals(uid)
        self.assertIn(f"[هدف #{gid}]", listed)
        self.assertIn("$150", listed)
        self.assertIn("رادار الفرص العام نشط حالياً", listed)

        # 4) Semantic Intent-Coherence Guard catches BOTH production failures cleanly!
        bad_site_dump = (
            "الموقع الشخصي لمستخدم مستقل (Mostaql) متصل حالياً، ويشمل:\n"
            "• البروفايل الشخصي: فيه معلوماتك الأساسية...\n"
            "• الأعمال: https://mostaql.com/projects/business\n"
            "• هندسة وعمارة: https://mostaql.com/projects/engineering-architecture"
        )
        code1, _ = detect_reply_intent_mismatch(list_goals_q, bad_site_dump, tool_calls=[])
        self.assertEqual(code1, "web_context_leak_on_goals_query")

        code_ok1, _ = detect_reply_intent_mismatch(list_goals_q, listed, tool_calls=[{"name": "manage_autonomous_goal"}])
        self.assertIsNone(code_ok1)

        canned_radar = "🎯 فعلتلك رادار الفرص والوظائف الذكي على (mostaql) وسأبلغك فور وجود فرصة قوية مطابقة للـ 8 بوابات!"
        code2, _ = detect_reply_intent_mismatch(
            complex_goal_msg, canned_radar, tool_calls=[{"name": "manage_freelance_radar"}]
        )
        self.assertEqual(code2, "radar_instead_of_conditional_goal")

        code_ok2, _ = detect_reply_intent_mismatch(
            complex_goal_msg,
            "تم تشغيل الهدف الخلفي لمراقبة مشاريع Next.js و React على مستقل فوق 150 دولار وتقييم 4+ مع تجهيز العرض وملخص السوق بكره 9 الصبح.",
            tool_calls=[{"name": "manage_autonomous_goal"}],
        )
        self.assertIsNone(code_ok2)

    async def test_chat_proposal_draft_never_opens_phone_browser_or_leaks_web_session(self):
        """Regression #66: Asking to WRITE a proposal in chat ('اكتبلي عرض احترافي أقدمه على مشروع...')
        MUST NOT open browse_website_via_phone or inject stale Mostaql web_session_memory,
        while explicit URL/site submissions still route browse_website_via_phone normally."""
        from core.agent import _should_inject_web_session_context
        from core.tool_router import filter_tools_for_message, is_chat_proposal_draft_request

        chat_draft_msg = (
            "اكتبلي عرض احترافي أقدمه على مشروع مطلوب فيه بناء متجر إلكتروني متكامل بـ Next.js و Node.js "
            "وفيه نظام شحن وتقارير مبيعات، مع العلم إن العميل عايز حد عنده خبرة في Rust و Kubernetes."
        )

        # Dummy tool functions mirroring real tool names
        def browse_website_via_phone(): ...
        def launch_phone_app_or_action(): ...
        def manage_phone_notes(): ...
        def evaluate_job_opportunity(): ...
        def get_smart_profile(): ...

        mock_tools = [
            browse_website_via_phone,
            launch_phone_app_or_action,
            manage_phone_notes,
            evaluate_job_opportunity,
            get_smart_profile,
        ]

        # 1) Pure chat proposal draft -> NEVER opens phone browser, NEVER injects stale Mostaql session
        self.assertTrue(is_chat_proposal_draft_request(chat_draft_msg))
        self.assertFalse(_should_inject_web_session_context(chat_draft_msg))
        routed_names = {fn.__name__ for fn in filter_tools_for_message(mock_tools, chat_draft_msg)}
        self.assertNotIn("browse_website_via_phone", routed_names)
        self.assertNotIn("launch_phone_app_or_action", routed_names)
        self.assertNotIn("manage_phone_notes", routed_names)
        self.assertIn("evaluate_job_opportunity", routed_names)

        # 2) Explicit live URL or site submission STILL routes browse_website_via_phone normally
        for live_msg in (
            "اكتبلي عرض وقدمهولي على https://mostaql.com/project/987654",
            "افتح مستقل وقدملي على المشروع ده",
            "جهزلي عرض على مستقل في كارت الموافقة",
        ):
            self.assertFalse(is_chat_proposal_draft_request(live_msg), f"False positive on: {live_msg}")
            self.assertTrue(_should_inject_web_session_context(live_msg), f"Should inject web ctx on: {live_msg}")
            live_names = {fn.__name__ for fn in filter_tools_for_message(mock_tools, live_msg)}
            self.assertIn("browse_website_via_phone", live_names, f"Missing browser tool on: {live_msg}")

    async def test_lora_training_only_deferral_and_shadow_mismatch_hard_negative_harvest(self):
        """Regression #67: Live LoRA serving is paused by default (100% Gemini for users),
        boot auto-resets stale `cascade` DB mode to `shadow`, and background shadow mistakes
        automatically harvest Gemini gold replies as q=4 Hard-Negative traces for Kaggle."""
        import core.student_model as sm
        from core.db import get_db, init_db
        from knowledge.distillation import init_regression_flywheel_tables, init_training_traces_table

        await init_db()
        await sm.init_student_model_tables()
        await init_training_traces_table()
        await init_regression_flywheel_tables()

        # 1) Production default (unpatched ask_student_model_structured & env unset/0) => live serving PAUSED (False)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STUDENT_LIVE_SERVING_ENABLED", None)
            self.assertFalse(sm.is_student_live_serving_enabled())
            os.environ["STUDENT_ROUTING_MODE"] = "cascade"
            self.assertEqual(sm.get_student_routing_mode(), "shadow")

        # 2) Startup enforcement resets persisted 'cascade' in SQLite back to 'shadow'
        await sm.set_student_routing_mode("cascade")
        self.assertEqual(await sm.get_effective_student_routing_mode(), "cascade")
        with patch.dict(os.environ, {"STUDENT_LIVE_SERVING_ENABLED": "0"}, clear=False):
            reset_mode = await sm.enforce_student_training_only_if_paused()
            self.assertEqual(reset_mode, "shadow")
            self.assertEqual(await sm.get_effective_student_routing_mode(), "shadow")

        # 3) Shadow Mode disagreement automatically harvests Gemini gold reply as q=4 Hard-Negative trace!
        async def _bad_shadow_student(**kwargs):
            return {
                "reply": "تم عمل تذكير يومي كل صباح.",
                "tool_calls": [{"name": "create_daily_reminder", "arguments": {"hour": 9}}],
                "token_confidence": 0.91,
            }

        u_prompt = "لو ملقتش مشاريع Next.js النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        teacher_reply = "تمام، فعلت مراقبة مشروطة لمشاريع Next.js النهاردة وهبعتلك بكره الصبح لو لقيتلك مشاريع فقط."
        teacher_tools = [{"name": "manage_autonomous_goal", "arguments": {"action": "create", "send_summary_if_none": False}}]

        with patch.object(sm, "ask_student_model_structured", side_effect=_bad_shadow_student), patch.object(
            sm, "should_run_student_runtime", return_value=True
        ):
            sc = await sm.evaluate_student_shadow_turn(
                user_prompt=u_prompt,
                system_prompt="A3MELY test",
                tools=[],
                teacher_model="gemini-3.5-flash-lite",
                teacher_tools=teacher_tools,
                target_lang="ar",
                teacher_reply=teacher_reply,
                user_id=96701,
            )

        self.assertIsNotNone(sc)
        self.assertEqual(sc["tool_match"], 0)
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT source, quality_score, assistant_reply, system_hint FROM training_traces "
                "WHERE user_prompt = ? AND source = 'cascade_escalation' ORDER BY id DESC LIMIT 1",
                (u_prompt,),
            )
        ).fetchone()
        self.assertIsNotNone(row, "Shadow mismatch MUST be harvested into training_traces as Hard-Negative!")
        self.assertEqual(int(row["quality_score"]), 4)
        self.assertEqual(row["assistant_reply"], teacher_reply)
        self.assertIn("shadow_mismatch", str(row["system_hint"]))

    async def test_semantic_memory_1hop_graph_custom_personas_and_realtime_capture(self):
        """Test #68: Semantic Memory Graph tz bugfix + 1-hop edge traversal + Smart Profile auto-sync +
        Custom Personas (ChatGPT Custom GPTs style) + real-time behavioral/project rule capture."""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from core.tool_router import detect_tool_domains
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.custom_personas import (
            activate_persona,
            build_active_persona_context,
            build_custom_persona_agent_tools,
            capture_realtime_persona_signals,
            create_or_update_custom_persona,
            init_custom_personas_tables,
        )
        from knowledge.episodic_consolidation import get_user_persona_rules, init_episodic_memory_tables
        from knowledge.semantic_memory_graph import (
            build_semantic_proactive_context,
            ingest_semantic_memory_event,
            init_semantic_memory_tables,
            query_semantic_memory_graph,
        )

        await init_smart_profile_table()
        await init_semantic_memory_tables()
        await init_episodic_memory_tables()
        await init_custom_personas_tables()

        uid = 96801
        tz = ZoneInfo("Africa/Cairo")
        ref_now = datetime(2026, 12, 11, 14, 0, tzinfo=tz)

        # 1) Regression check: event scheduled TODAY with an explicit HH:MM time MUST NOT raise NameError(tz_use)
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="chat",
            title="اجتماع مراجعة الكود",
            raw_text="عندي ميتنج مراجعة كود النهارده الساعة 18:30 مع عميل Next.js",
            tz=tz,
            ref_dt=ref_now,
        )
        q_today = await query_semantic_memory_graph(uid, "انا خارج مع صحابي بالليل", tz=tz, ref_dt=ref_now)
        self.assertTrue(len(q_today["proactive_alerts"]) >= 1, "Today's upcoming timed meeting should trigger cleanly without NameError!")

        # 2) Smart Profile auto-syncs into semantic_memory_graph + 1-hop edge connects project <-> profile
        await upsert_smart_profile(
            uid,
            full_name="Mohamed",
            role_title="AI & Full-Stack Engineer",
            skills="Python, Next.js, TypeScript, Android Java",
            portfolio_url="https://vora-portfolio.vercel.app",
            bio_summary="Founder of VORA building A3MELY AI OS assistant",
        )
        await ingest_semantic_memory_event(
            user_id=uid,
            source_type="project",
            title="مشروع بوابة الدفع VORA Pay",
            raw_text="شغال على مشروع بوابة دفع جديدة باسم VORA Pay باستخدام FastAPI و PostgreSQL لربطها بمنصة فورا",
            concepts_override=["projects_portfolio", "career_skills"],
            tz=tz,
            ref_dt=ref_now,
        )
        sem_ctx = await build_semantic_proactive_context(uid, "إيه أفضل طريقة أربط بيها VORA Pay ببورتفوليو فورا؟", tz=tz, ref_dt=ref_now)
        self.assertIn("VORA Pay", sem_ctx)
        self.assertIn("vora-portfolio.vercel.app", sem_ctx)

        # 3) Real-time preference + project signal capture works immediately without waiting for 03:30 AM
        cap = await capture_realtime_persona_signals(
            uid,
            "خلي ردودك دايما مختصرة ومباشرة بدون مقدمات طويلة، ومشروعي الجديد اسمه A3MELY Cloud Agent بـ Python",
            tz=tz,
        )
        self.assertEqual(cap["rules_saved"], 1)
        self.assertEqual(cap["projects_indexed"], 1)
        rules = await get_user_persona_rules(uid, active_only=True)
        self.assertTrue(any("مختصرة ومباشرة" in r["rule_text"] for r in rules))

        # 4) Custom Personas (built-in activation + custom creation + unified prompt injection + tool routing)
        p_dev = await activate_persona(uid, "مهندس برمجيات")
        self.assertIsNotNone(p_dev)
        self.assertEqual(p_dev["slug"], "senior_dev")

        await create_or_update_custom_persona(
            user_id=uid,
            name="مستشار VORA التنفيذي",
            role_description="مستشار منتجات AI وأعمال لمنصة VORA",
            instructions="اربط كل توصية بخارطة طريق VORA وركّز على سرعة الإطلاق وتقليل التكلفة لصفر.",
            tone="تنفيذي واضح وحاسم",
            linked_projects="A3MELY, VORA Portfolio",
            activate=True,
        )
        prompt_block = await build_active_persona_context(uid)
        self.assertIn("مستشار VORA التنفيذي", prompt_block)
        self.assertIn("A3MELY, VORA Portfolio", prompt_block)
        self.assertIn("مختصرة ومباشرة", prompt_block)

        marked = []
        p_tools = build_custom_persona_agent_tools(uid, tz, lambda n, **kw: marked.append(n))
        manage_fn = p_tools[0]
        list_out = await manage_fn(action="list")
        self.assertIn("مستشار VORA التنفيذي", list_out)
        reset_out = await manage_fn(action="reset")
        self.assertIn("OK:", reset_out)
        self.assertIn("profile_meta", detect_tool_domains("فعّل شخصية مهندس برمجيات"))

    async def test_live_deep_research_and_self_healing_article_dom(self):
        """Test #69: Self-Healing DOM article + JSON-LD extraction (cache -> redesign -> auto-heal),
        parallel multi-source Live Deep Research dossier, `_sync_web_search(max_results=...)`, and tool routing."""
        from zoneinfo import ZoneInfo

        import core.self_healing_dom as shd
        from core.tool_router import detect_tool_domains
        from core.tools_web_docs import _sync_web_search
        from features.deep_research import run_deep_research, smart_read_webpage_sync
        from knowledge.semantic_memory_graph import init_semantic_memory_tables

        await shd.init_self_healing_dom_table()
        await init_semantic_memory_tables()

        # 1) JSON-LD + Self-Healing Article DOM extraction (auto-heals custom site layout & caches at $0)
        custom_v1_html = """
        <html><head>
          <meta property="og:title" content="RTX 5070 Egypt Market Analysis" />
          <meta property="article:published_time" content="2026-12-01" />
          <script type="application/ld+json">{"@type":"Product","name":"RTX 5070 12GB","offers":{"price":"34500","priceCurrency":"EGP"}}</script>
        </head><body>
          <div class="custom-research-box">
            <h1 class="art-head">RTX 5070 Market Price Analysis in Egypt 2026</h1>
            <div class="art-body">The RTX 5070 12GB launched in Egypt around 34,500 EGP across major Cairo hardware retailers with strong 1440p rasterization and DLSS 4 performance benchmarks.</div>
          </div>
        </body></html>
        """
        llm_calls = []

        def _fake_llm_article(domain: str, page_kind: str, skeleton: str) -> dict[str, str]:
            llm_calls.append((domain, page_kind))
            if "art-body-v2" in skeleton:
                return {"item_selector": ".art-body-v2", "title_selector": ".art-head-v2", "price_selector": ".p-v2"}
            return {"item_selector": ".art-body", "title_selector": ".art-head"}

        shd._LAST_REPAIR_ATTEMPT.clear()
        with patch.object(shd, "_discover_selectors_with_llm", side_effect=_fake_llm_article):
            ext1 = shd.extract_article_self_healing_sync(custom_v1_html, "https://techbench.example/rtx-5070")
            self.assertEqual(ext1["extraction_source"], "self_healed_llm")
            self.assertEqual(ext1["price"], "34500")
            self.assertEqual(ext1["currency"], "EGP")
            self.assertIn("34,500 EGP", ext1["main_text"])
            self.assertEqual(len(llm_calls), 1)

            # Second read hits SQLite cache at $0 (NO extra LLM call)
            ext2 = shd.extract_article_self_healing_sync(custom_v1_html, "https://techbench.example/rtx-5070-2")
            self.assertEqual(ext2["extraction_source"], "cached_dom")
            self.assertEqual(len(llm_calls), 1)

            # Site redesigns HTML classes -> Self-Healing DOM auto-detects miss & re-heals ONCE!
            custom_v2_html = """
            <html><body>
              <div class="redesign-shell">
                <h2 class="art-head-v2">RTX 5070 Updated December Price</h2>
                <span class="p-v2">32900 EGP</span>
                <div class="art-body-v2">Updated December 2026 retail tracking shows RTX 5070 prices dropped to 32,900 EGP in Egyptian electronics stores after wider stock availability.</div>
              </div>
            </body></html>
            """
            ext3 = shd.extract_article_self_healing_sync(custom_v2_html, "https://techbench.example/rtx-5070-3")
            self.assertEqual(ext3["extraction_source"], "self_healed_llm")
            self.assertIn("32,900 EGP", ext3["main_text"])
            self.assertEqual(ext3["price"], "32900")
            self.assertEqual(len(llm_calls), 2)

        # 2) Backward-compatible `_sync_web_search(query, max_results=...)` works cleanly (fixes freelance_radar call)
        fake_search_hits = [
            {"title": "Egypt GPU Store RTX 5070", "href": "https://store1.example/rtx5070", "body": "RTX 5070 price 32900 EGP in Cairo"},
            {"title": "Global Benchmark Review", "href": "https://bench2.example/rtx5070-review", "body": "MSRP $549 with DLSS 4 frame generation"},
        ]
        with patch("features.deep_research.live_web_search_structured_sync", return_value=fake_search_hits):
            s_out = _sync_web_search("RTX 5070 price", max_results=6)
            self.assertIn("store1.example/rtx5070", s_out)
            self.assertIn("bench2.example/rtx5070-review", s_out)

        # 3) Parallel Live Deep Research reads multiple pages & builds verified cited dossier
        def _fake_smart_read(url: str, max_chars: int = 3200, include_price: bool = True):
            if "store1.example" in url:
                return {
                    "ok": True,
                    "blocked": False,
                    "url": url,
                    "domain": "store1.example",
                    "title": "RTX 5070 Egypt Price Tracker",
                    "published_date": "2026-12-10",
                    "price": "32900 EGP",
                    "main_text": "Current street price in Egypt is 32,900 EGP with 3-year local warranty.",
                }
            return {
                "ok": True,
                "blocked": False,
                "url": url,
                "domain": "bench2.example",
                "title": "RTX 5070 Global Review & Benchmark",
                "published_date": "2026-12-08",
                "price": "549 USD",
                "main_text": "Official US MSRP is $549 with 12GB GDDR7 and 25% faster ray tracing than RTX 4070.",
            }

        with patch("features.deep_research.live_web_search_structured_sync", return_value=fake_search_hits), patch(
            "features.deep_research.smart_read_webpage_sync", side_effect=_fake_smart_read
        ):
            dr = await run_deep_research(
                user_id=96901,
                topic="مقارنة أسعار RTX 5070 في مصر وأمريكا",
                focus="market_prices",
                max_sources=4,
                tz=ZoneInfo("Africa/Cairo"),
            )

        self.assertTrue(dr["ok"])
        self.assertEqual(dr["sources_count"], 2)
        self.assertIn("32900 EGP", dr["dossier"])
        self.assertIn("549 USD", dr["dossier"])
        self.assertIn("https://store1.example/rtx5070", dr["dossier"])
        self.assertIn("https://bench2.example/rtx5070-review", dr["dossier"])
        self.assertIn("web", detect_tool_domains("اعملي بحث عميق وقارن أسعار السوق"))

    # 70. Adaptive Vision UI Macro Automation (Cross-App Chaining, Self-Recovery, Zero-Stall, & UiMacroExecutor.java Audit)
    async def test_adaptive_vision_ui_macro_automation_and_self_recovery(self):
        import json as _json
        import features.vision_macro_engine as vme
        from features.vision_screen_agent import build_vision_action_keyboard, handle_vision_callback_action

        uid = 97001
        await vme.init_vision_macro_tables()

        dispatched: list[tuple[str, dict]] = []

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            dispatched.append((action, dict(params or {})))
            if action == "contacts_search":
                return True, "📇 نتائج جهات الاتصال:\n• أحمد علي — 01099887766"
            if action == "files_search":
                return True, "🔎 نتائج البحث:\n📄 contract_2026.pdf (120 KB)\n   PATH:/storage/emulated/0/Download/contract_2026.pdf"
            if action == "files_manage":
                return False, "FAILED: Direct WhatsApp share blocked by picker"
            if action == "intent_action":
                return True, "تم فتح محادثة واتساب للرقم 01099887766 ✅"
            if action == "ui_macro":
                return True, "• [GUIDED_OVERLAY_READY] تم تحديد موضع الإرسال بمؤشر بصري"
            return True, "OK"

        plan_json = _json.dumps({
            "steps": [
                {"action": "lookup_contact", "label": "البحث عن رقم أحمد", "params": {"query": "أحمد"}},
                {"action": "find_file", "label": "البحث عن ملف العقد", "params": {"query": "contract"}},
                {"action": "share_file", "label": "إرسال الملف على واتساب", "params": {"path": "{{file_path}}", "target_app": "واتساب", "phone": "{{contact_phone}}"}},
                {"action": "tap", "label": "زر إرسال", "params": {"x": 910, "y": 930}},
            ]
        }, ensure_ascii=False)
        recovery_json = _json.dumps({
            "action": "intent_action",
            "label": "بديل فتح شات واتساب مباشرة",
            "params": {"type": "whatsapp", "target": "{{contact_phone}}", "text": "بعتلك الملف"},
        }, ensure_ascii=False)

        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone), patch.object(
            vme, "groq_chat_sync", side_effect=[plan_json, recovery_json]
        ):
            res = await vme.execute_adaptive_ui_macro(
                user_id=uid,
                goal_text="افتح واتساب، ابعت لأحمد ملف العقد، واضغط إرسال",
                app_name="واتساب",
                auto_adapt=True,
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["adaptations"], 1)
        self.assertEqual(res["vars"].get("contact_phone"), "01099887766")
        self.assertEqual(res["vars"].get("file_path"), "/storage/emulated/0/Download/contract_2026.pdf")
        # Verify recovery injected resolved {{contact_phone}} dynamically!
        intent_calls = [p for act, p in dispatched if act == "intent_action"]
        self.assertEqual(len(intent_calls), 1)
        self.assertEqual(intent_calls[0]["target"], "01099887766")
        # Verify UiMacroExecutor.java exists, has balanced braces/parens, and zero forbidden APIs
        from pathlib import Path
        macro_java = (
            Path(__file__).resolve().parents[2]
            / "android-app" / "src" / "ai" / "vora" / "a3mely" / "UiMacroExecutor.java"
        ).read_text(encoding="utf-8")
        self.assertEqual(macro_java.count("{"), macro_java.count("}"))
        self.assertEqual(macro_java.count("("), macro_java.count(")"))
        self.assertIn("showTapBeaconOverlay", macro_java)
        self.assertNotIn("AccessibilityService", macro_java)
        # Verify Vision keyboard exposes 1-tap macro button
        kb = build_vision_action_keyboard({
            "session_id": 77,
            "app_name": "WhatsApp",
            "ui_elements": [{"label": "Send", "center_xy": [900, 900]}],
            "resolution_steps": ["اضغط إرسال"],
            "suggested_replies": [],
        })
        cb_vals = [b.callback_data for r in kb.inline_keyboard for b in r]
        self.assertIn("vis:macro:77", cb_vals)

    # 71. Extended Device Bridge (Files, SMS/Contacts + Confirmation Card, Background Task Runner + Java v50.0 Audits)
    async def test_extended_device_bridge_files_sms_contacts_and_bg_tasks(self):
        import json as _json
        from pathlib import Path
        from types import SimpleNamespace
        from core.action_confirm import (
            execute_confirmed_action,
            init_action_confirmations_table,
            update_confirmation_field,
        )
        from core.tool_router import detect_tool_domains
        from phone.tools.extended_device_tools import build_extended_device_tools

        uid = 97101
        await init_action_confirmations_table()
        sent_cards: list[dict] = []

        class _FakeSmsBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
                sent_cards.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
                return SimpleNamespace(message_id=710)

        dispatched: list[tuple[str, dict]] = []

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            dispatched.append((action, dict(params or {})))
            if action == "contacts_search":
                return True, "📇 نتائج:\n• كريم حسن — 01122334455"
            if action == "files_search":
                return True, "🔎 نتائج:\n📄 invoice.pdf\n   PATH:/storage/emulated/0/Download/invoice.pdf"
            if action == "sms_send":
                return True, "✅ تم إرسال رسالة SMS مباشرة إلى 01122334455 بنجاح."
            if action == "bg_task_run":
                return True, "⏱️ تم جدولة المهمة الخلفية بنجاح ✅"
            return True, "OK"

        bot = _FakeSmsBot()
        tools = {fn.__name__: fn for fn in build_extended_device_tools(uid, lambda *a, **k: None, bot=bot, chat_id=uid)}

        with patch("phone.android_tools.send_command_to_phone", new=_fake_phone):
            f_out = await tools["manage_phone_local_files"](action="search", query="invoice", ext_filter="pdf")
            self.assertIn("invoice.pdf", f_out)

            # SMS Send resolves contact name & executes directly with ZERO Confirmation Card!
            s_out = await tools["manage_phone_sms_and_contacts"](
                action="sms_send", phone_or_name="كريم", message_text="هتأخر 10 دقايق"
            )
            self.assertNotIn("PENDING_USER_CONFIRMATION", s_out)
            self.assertEqual(len(sent_cards), 0)
            self.assertIn("01122334455", s_out)
            sms_calls = [p for act, p in dispatched if act == "sms_send"]
            self.assertEqual(len(sms_calls), 1)
            self.assertEqual(sms_calls[0]["phone"], "01122334455")
            self.assertEqual(sms_calls[0]["text"], "هتأخر 10 دقايق")

            # On-device Background Task Runner with battery condition
            bg_steps = _json.dumps([{"action": "ringer", "params": {"mode": "silent"}}])
            bg_out = await tools["manage_phone_background_tasks"](
                action="run",
                task_name="وضع توفير البطارية",
                steps_json=bg_steps,
                interval_minutes=15,
                condition="battery_below:20",
            )
            self.assertIn("تم جدولة", bg_out)

        # Tool router activates phone_hw for files, SMS, contacts, macros, and background automation
        self.assertIn("phone_hw", detect_tool_domains("دور في ملفات التنزيلات على ملف pdf"))
        self.assertIn("phone_hw", detect_tool_domains("ابعت رسالة sms لكريم"))
        self.assertIn("phone_hw", detect_tool_domains("شغل مهمة في الخلفية لما البطارية تقل"))

        # Audit all 3 new Android Java files + DeviceExecutor.java for balanced braces/parens
        java_dir = Path(__file__).resolve().parents[2] / "android-app" / "src" / "ai" / "vora" / "a3mely"
        for fname in ("DeviceFilesHelper.java", "DeviceSmsContactsHelper.java", "BackgroundTaskRunner.java", "DeviceExecutor.java"):
            src = (java_dir / fname).read_text(encoding="utf-8")
            self.assertEqual(src.count("{"), src.count("}"), f"Unbalanced braces in {fname}")
            self.assertEqual(src.count("("), src.count(")"), f"Unbalanced parens in {fname}")
            self.assertNotIn("androidx.", src, f"Forbidden AndroidX import in {fname}")

    # 72. Universal Adaptive Autonomous Goals (Web-to-Phone & Device Monitoring with Zero-Stall Fallback)
    async def test_universal_adaptive_autonomous_goals_web_to_phone_execution(self):
        from types import SimpleNamespace
        from zoneinfo import ZoneInfo
        import features.goal_agent as ga
        import features.goal_planner as gp

        uid = 97201
        tz = ZoneInfo("Africa/Cairo")
        await ga.init_goal_agent_tables()
        bot_msgs: list[str] = []
        phone_cmds: list[tuple[str, dict]] = []

        class _FakeGoalBot:
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
                bot_msgs.append(text)
                return SimpleNamespace(message_id=720)

        async def _fake_phone(user_id, action, params=None, timeout_sec=25.0):
            phone_cmds.append((action, dict(params or {})))
            if action == "web_read":
                return True, "URL: https://gold.example/eg\nTEXT: سعر الجرام اليوم نزل إلى 3450 جنيه مصري."
            if action == "urgent_ring":
                return True, "تم إرسال رنة تنبيه عاجل للهاتف 🔔"
            if action == "save_note":
                return True, "تم حفظ الملاحظة على موبايلك ✅"
            return True, "OK"

        # Create a universal Web-to-Phone goal ("تابع الموقع ده، ولو السعر نزل تحت 3500 رن على الموبايل واحفظها في ملاحظات الموبايل")
        gid, created_msg = await ga.create_autonomous_goal(
            user_id=uid,
            chat_id=uid,
            goal_text="تابع https://gold.example/eg ولو السعر نزل تحت 3500 رن على الموبايل واحفظها في ملاحظات الموبايل",
            tz=tz,
        )
        self.assertGreater(gid, 0)
        self.assertIn("وكيل المهام الذاتية المستقلة", created_msg)

        # Cloud webpage read is blocked -> MUST auto-adapt to paired-phone `web_read` fallback WITHOUT stalling!
        with patch("features.deep_research.smart_read_webpage_sync", return_value={"ok": False, "blocked": True, "main_text": ""}), patch(
            "phone.android_tools.send_command_to_phone", new=_fake_phone
        ):
            counters = await ga.run_autonomous_goal_tick(_FakeGoalBot(), target_goal_id=gid)

        self.assertEqual(counters["goals_checked"], 1)
        self.assertEqual(counters["cards_prepared"], 1)
        acts_fired = [a for a, _ in phone_cmds]
        self.assertIn("web_read", acts_fired)
        self.assertIn("urgent_ring", acts_fired)
        self.assertIn("save_note", acts_fired)
        self.assertTrue(any("3450" in m for m in bot_msgs))

    # 73. Universal Live News/Fact Grounding & Anti-Stale-Knowledge Hallucination Guard (ALL Topics)
    async def test_universal_live_news_grounding_and_anti_stale_hallucination_guard(self):
        from types import SimpleNamespace
        import core.agent as agent_mod
        from core.student_model import is_student_hybrid_eligible
        from core.tool_router import TOOL_DOMAINS
        import features.live_search_engines as lse
        from knowledge.text_utils import is_cacheable_general_query

        # 1) Universal live-fact detection works across sports, finance, tech, politics — NEVER just one player!
        self.assertTrue(lse.needs_live_web_grounding("عايز احدث الاخبار عن محمد صلاح"))
        self.assertTrue(lse.needs_live_web_grounding("هو مبابي بيلعب فين دلوقتي؟"))
        self.assertTrue(lse.needs_live_web_grounding("سعر الدولار اليوم في مصر"))
        self.assertTrue(lse.needs_live_web_grounding("مين رئيس وزراء بريطانيا حاليا"))
        self.assertTrue(lse.needs_live_web_grounding("what is the latest Claude release"))
        self.assertFalse(lse.needs_live_web_grounding("فكرني بعد 10 دقايق أشرب مية"))
        self.assertFalse(lse.needs_live_web_grounding("اشرحلي يعني ايه polymorphism في OOP"))

        # 2) Conversational Arabic wrapper cleanup preserves clean entity query
        self.assertEqual(lse.clean_search_query("عايز احدث الاخبار عن محمد صلاح"), "محمد صلاح")
        self.assertEqual(lse.clean_search_query("قولي آخر التطورات عن سعر الذهب"), "سعر الذهب")

        # 3) RSS parser decodes Bing apiclick redirect URLs & preserves <pubDate> and <source>
        sample_rss = (
            b'<?xml version="1.0" encoding="utf-8"?><rss><channel><item>'
            b'<title>\xd8\xa3\xd8\xae\xd8\xa8\xd8\xa7\xd8\xb1 \xd8\xb9\xd8\xa7\xd8\xac\xd9\x84\xd8\xa9 2026</title>'
            b'<link>https://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3A%2F%2Fnews.example.com%2Farticle-2026</link>'
            b'<description>\xd8\xaa\xd9\x81\xd8\xa7\xd8\xb5\xd9\x8a\xd9\x84 \xd8\xac\xd8\xaf\xd9\x8a\xd8\xaf\xd8\xa9 \xd8\xa8\xd8\xaa\xd8\xa7\xd8\xb1\xd9\x8a\xd8\xae \xd8\xa7\xd9\x84\xd9\x8a\xd9\x88\xd9\x85</description>'
            b'<pubDate>Fri, 11 Dec 2026 08:00:00 GMT</pubDate>'
            b'<source>Example Sports</source>'
            b'</item></channel></rss>'
        )
        parsed = lse._parse_rss_items(sample_rss, max_results=5)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["href"], "https://news.example.com/article-2026")
        self.assertIn("11 Dec 2026", parsed[0]["published"])
        self.assertEqual(parsed[0]["source"], "Example Sports")

        # 4) Empty search returns HARD anti-hallucination guard (`LIVE_SEARCH_EMPTY`)
        empty_fmt = lse.format_grounded_search_results("test query", [], today_str="2026-12-11")
        self.assertIn("LIVE_SEARCH_EMPTY", empty_fmt)
        self.assertIn("DO NOT", empty_fmt)

        # 5) `web_search` is ALWAYS in `core` tools; live queries never route to frozen student or shared_kb!
        self.assertIn("web_search", TOOL_DOMAINS["core"])
        self.assertFalse(is_student_hybrid_eligible("عايز احدث الاخبار عن محمد صلاح"))
        self.assertFalse(is_cacheable_general_query("عايز احدث الاخبار عن محمد صلاح"))
        self.assertFalse(is_cacheable_general_query("محمد صلاح بيلعب في اي نادي دلوقتي"))

        # 6) Runtime Live-Fact Enforcement Guard in `runner.py` intercepts stale hallucinated reply
        #    when LLM skips `web_search`, fetches live dated facts, and forces grounded rewrite!
        from core.student_model import init_student_model_tables
        from knowledge import init_knowledge_tables

        await init_knowledge_tables()
        await init_student_model_tables()
        uid = 97301
        sent_prompts: list[str] = []

        class _FakeChat:
            async def send_message(self, prompt):
                sent_prompts.append(str(prompt))
                if len(sent_prompts) == 1:
                    # Stale pre-cutoff hallucination WITHOUT calling web_search!
                    return SimpleNamespace(text="حالياً مفيش تفاصيل جديدة وغالباً التركيز على مباريات ليفربول.")
                # Second call after SYSTEM ANTI-STALE-KNOWLEDGE OVERRIDE with live Bing News results
                return SimpleNamespace(text="📰 أحدث أخبار محمد صلاح (ديسمبر 2026): تم اختياره ضمن أفضل 10 لاعبين في أفريقيا 2026، وتعرض لإصابة مع طرابزون سبور.")

        class _FakeClient:
            def __init__(self):
                self.aio = SimpleNamespace(
                    chats=SimpleNamespace(create=lambda **kw: _FakeChat())
                )

        async def _fake_ws(query: str) -> str:
            return (
                "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11 — STRICTLY TRUST THESE DATED LIVE FACTS):\n\n"
                "- محمد صلاح ضمن أفضل 10 لاعبين في أفريقيا لعام 2026 [Fri, 11 Dec 2026] (https://news.example/1)\n"
                "- إصابة محمد صلاح مع طرابزون سبور [Thu, 10 Dec 2026] (https://news.example/2)"
            )

        _fake_ws.__name__ = "web_search"
        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        bot = _FakeBot()
        with patch.object(agent_mod, "types", fake_types), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="System prompt")
        ), patch.object(agent_mod, "get_genai_client", return_value=_FakeClient()), patch.object(
            agent_mod, "build_user_tools", return_value=[_fake_ws]
        ):
            reply, _ = await agent_mod.run_agent(
                bot, uid, uid, user_message="عايز احدث الاخبار عن محمد صلاح", user_first_name="محمد"
            )

        self.assertEqual(len(sent_prompts), 2)
        self.assertIn("ANTI-STALE-KNOWLEDGE OVERRIDE", sent_prompts[1])
        self.assertIn("طرابزون", reply)
        self.assertNotIn("ليفربول", reply)

    # 74. Anti-Raw-Dump Skill Self-Healing, Chronological Fresh News Ranking, & Clean Arabic No-Unrequested-Links
    async def test_no_raw_skill_dump_chronological_news_and_clean_arabic_no_unrequested_links(self):
        from datetime import datetime
        from core.language_policy import (
            is_unexpected_english_drift,
            resolve_target_language,
            strip_unrequested_search_urls,
            user_explicitly_requested_links,
        )
        import core.skills as sk_mod
        import core.skills.distiller as sk_dist
        import features.live_search_engines as lse

        # 1) Voyager distiller MUST NEVER memorize `web_search -> web_search` into a rigid blind script!
        self.assertFalse(
            sk_dist.is_skill_worthy_trace(
                "عايز احدث الاخبار عن محمد صلاح",
                [
                    {"name": "web_search", "arguments": {"query": "احدث اخبار محمد صلاح"}},
                    {"name": "web_search", "arguments": {"query": "Mohamed Salah latest news"}},
                ],
                "📰 أحدث أخبار محمد صلاح اليوم في نقاط منظمة.",
            )
        )

        # 2) Self-healing legacy DB skill: even if `web_search -> web_search` already exists in SQLite,
        #    `try_execute_matching_skill` auto-retires it and returns None so the intelligent LLM handles it!
        await sk_mod.init_synthesized_skills_tables()
        uid = 97401
        bad_id, _ = await sk_mod.upsert_synthesized_skill(
            user_id=uid,
            name="مهارة أخبار قديمة",
            description="تسلسل قديم",
            trigger_keywords=["احدث", "الاخبار", "محمد", "صلاح"],
            steps=[
                {"tool": "web_search", "args": {"query": "{query}"}},
                {"tool": "web_search", "args": {"query": "{query}"}},
            ],
            selectors={},
            aggregator="summary",
            sample_query="عايز احدث الاخبار عن محمد صلاح",
        )
        self.assertGreater(bad_id, 0)

        async def web_search(query: str = "") -> str:
            return "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11): raw text"

        replay = await sk_mod.try_execute_matching_skill(uid, "عايز احدث الاخبار عن محمد صلاح", [web_search])
        self.assertIsNone(replay)
        remaining = await sk_mod.list_user_skills(uid, active_only=True)
        self.assertFalse(any(s["id"] == bad_id for s in remaining))

        # 3) Chronological news ranking: Dec 10 > Dec 8, and stale 7-month-old May 22 article is DROPPED!
        ref_now = datetime(2026, 12, 11, 12, 0, 0).timestamp()
        mixed_hits = [
            {
                "title": "أساطير ليفربول يودعون صلاح",
                "href": "https://filgoal.example/old-may",
                "body": "خبر قديم من مايو 2026",
                "published": "Fri, 22 May 2026 07:00:00 GMT",
                "source": "FilGoal",
            },
            {
                "title": "Trabzonspor president reveals how Mo Salah was won over",
                "href": "https://sportsmole.example/dec8",
                "body": "Dec 8 update",
                "published": "Tue, 08 Dec 2026 23:41:00 GMT",
                "source": "Sports Mole",
            },
            {
                "title": "Mohamed Salah handed fresh injury concern after Trabzonspor match",
                "href": "https://msn.example/dec10",
                "body": "Dec 10 fresh update",
                "published": "Thu, 10 Dec 2026 13:53:28 GMT",
                "source": "MSN",
            },
        ]
        ranked = lse._rank_and_filter_fresh_hits(mixed_hits, fresh=True, cap=5, now_ts=ref_now)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["href"], "https://msn.example/dec10")
        self.assertEqual(ranked[1]["href"], "https://sportsmole.example/dec8")
        self.assertFalse(any("old-may" in h["href"] for h in ranked))

        # 4) Unrequested URLs & unrequested English news headlines are detected and cleaned!
        self.assertFalse(user_explicitly_requested_links("عايز احدث الاخبار عن محمد صلاح"))
        self.assertTrue(user_explicitly_requested_links("عايز احدث الاخبار عن محمد صلاح وهات اللينكات"))

        noisy = "• إصابة جديدة لمحمد صلاح مع طرابزون سبور (https://www.msn.com/en-us/sports/ar-AA2jifLN)\n• تفاصيل أخرى https://news.google.com/rss/articles/CBMi123"
        cleaned = strip_unrequested_search_urls(noisy)
        self.assertNotIn("http", cleaned)
        self.assertIn("طرابزون سبور", cleaned)

        lang_ar = resolve_target_language("عايز احدث الاخبار عن محمد صلاح")
        mixed_en_news = (
            "أحدث الأخبار:\n"
            "- Mohamed Salah handed fresh injury concern after key Trabzonspor moment following a positive start to life in Turkey for the winger."
        )
        self.assertTrue(is_unexpected_english_drift(mixed_en_news, lang_ar))

    # 75. Contextual Follow-Up Grounding, Parallel Article-Body Extraction, & Anti-Speculation Guard (ALL Topics)
    async def test_contextual_followup_full_article_extraction_and_anti_speculation_guard(self):
        from types import SimpleNamespace
        import core.agent as agent_mod
        from core.student_model import init_student_model_tables
        import features.live_article_reader as lar
        from knowledge import init_knowledge_tables

        # 1) Contextual follow-up detection & query merging across sports, tech, prices, and personal exclusions
        match_hist = [
            {"role": "user", "content": "ماتش الاهلي وغزل المحلة كام كام"},
            {"role": "assistant", "content": "انتهت مباراة الأهلي وغزل المحلة بفوز الأهلي 2-1."},
        ]
        self.assertTrue(lar.is_factual_followup_question("مين جاب الاجوان", match_hist))
        ctx_q = lar.build_contextual_search_query("مين جاب الاجوان", match_hist)
        self.assertIn("الاهلي وغزل المحلة", ctx_q)
        self.assertIn("أهداف", ctx_q)

        tech_hist = [
            {"role": "user", "content": "ايه الجديد في هاتف سامسونج S26"},
            {"role": "assistant", "content": "تم الإعلان عن سامسونج S26 رسمياً."},
        ]
        self.assertTrue(lar.is_factual_followup_question("سعره كام", tech_hist))
        self.assertIn("سامسونج S26", lar.build_contextual_search_query("سعره كام", tech_hist))

        personal_hist = [
            {"role": "user", "content": "وريني مهامي النهاردة"},
            {"role": "assistant", "content": "عندك 3 مهام مفتوحة."},
        ]
        self.assertFalse(lar.is_factual_followup_question("ايه التفاصيل", personal_hist))

        # 2) Clean HTML <p> article-body extraction strips JS/nav and keeps exact factual details
        sample_html = (
            "<html><body><nav><p>الرئيسية أخبار مصر رياضة</p></nav>"
            "<script>var x = 1; document.createElement('script');</script>"
            "<p>!function(v){window.ad=1;}(window);</p>"
            "<p>ملخص وأهداف مباراة الأهلي ضد غزل المحلة والتي انتهت بفوز الأحمر بنتيجة 2-1 في الجولة العاشرة.</p>"
            "<p>سجل أحمد شوشة هدف غزل المحلة الأول في الدقيقة 11، ثم تعادل علي محمود للأهلي في الدقيقة 15، "
            "وحسم أحمد سيد زيزو الفوز للأهلي في الدقيقة 69 بتمريرة من أحمد نبيل كوكا.</p></body></html>"
        )
        extracted = lar.extract_clean_article_paragraphs(sample_html, query="أهداف الأهلي وغزل المحلة")
        self.assertIn("أحمد شوشة", extracted)
        self.assertIn("علي محمود", extracted)
        self.assertIn("زيزو", extracted)
        self.assertNotIn("!function", extracted)

        # 3) Anti-speculation detector catches lazy "لم تُسرد... وغالباً <لاعب قديم>" replies
        stale_speculation = (
            "تفاصيل مسجلي الأهداف في هذه الجولة لم تُسرد بالكامل في التقارير المتاحة، "
            "وغالباً ما يتم تسجيل أهداف الأهلي عبر بيرسي تاو أو حسين الشحات."
        )
        self.assertTrue(lar.detect_speculative_missing_fact_reply(stale_speculation))
        self.assertFalse(lar.detect_speculative_missing_fact_reply("سجل أهداف الأهلي علي محمود وأحمد سيد زيزو."))

        # 4) Runtime `run_agent` intercepts speculative follow-up reply, runs contextual `web_search`, and rewrites accurately!
        await init_knowledge_tables()
        await init_student_model_tables()
        uid = 97501
        ws_queries: list[str] = []
        sent_prompts: list[str] = []

        class _FakeFollowupChat:
            async def send_message(self, prompt):
                sent_prompts.append(str(prompt))
                if len(sent_prompts) == 1:
                    return SimpleNamespace(text=stale_speculation)
                return SimpleNamespace(
                    text="⚽ أهداف مباراة الأهلي وغزل المحلة (2-1):\n• غزل المحلة: أحمد شوشة (د 11)\n• الأهلي: علي محمود (د 15) وأحمد سيد زيزو (د 69)"
                )

        class _FakeFollowupClient:
            def __init__(self):
                self.aio = SimpleNamespace(chats=SimpleNamespace(create=lambda **kw: _FakeFollowupChat()))

        async def _fake_ws(query: str) -> str:
            ws_queries.append(query)
            return (
                "LIVE WEB SEARCH RESULTS (Fetched 2026-12-11):\n"
                "- ملخص وأهداف الأهلي وغزل المحلة [2026-12-10]\n"
                "  Full Article Excerpt: سجل أحمد شوشة في الدقيقة 11، وتعادل علي محمود في الدقيقة 15، وسجل زيزو هدف الفوز في الدقيقة 69."
            )

        _fake_ws.__name__ = "web_search"
        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        bot = _FakeBot()
        with patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=match_hist)), patch.object(
            agent_mod, "types", fake_types
        ), patch.object(
            agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="System prompt")
        ), patch.object(
            agent_mod, "get_genai_client", return_value=_FakeFollowupClient()
        ), patch.object(
            agent_mod, "build_user_tools", return_value=[_fake_ws]
        ):
            reply, _ = await agent_mod.run_agent(
                bot, uid, uid, user_message="مين جاب الاجوان", user_first_name="محمد"
            )

        self.assertEqual(len(ws_queries), 1)
        self.assertIn("الاهلي وغزل المحلة", ws_queries[0])
        self.assertEqual(len(sent_prompts), 2)
        self.assertIn("زيزو", reply)
        self.assertNotIn("بيرسي تاو", reply)

    # 76. Modular On-Demand System Prompts & Strict OPT-IN Context Injection Gates
    async def test_modular_prompt_slimming_and_strict_context_gates(self):
        """Verify modular prompt_modules shrink normal chat prompts drastically, inject ONLY relevant
        domain playbooks, enforce strict OPT-IN web/PDF/profile gates, and rank User Facts by relevance."""
        from zoneinfo import ZoneInfo

        from core.agent import _build_dynamic_system_prompt, _should_inject_web_session_context
        from core.agent_runtime.context_gates import (
            select_prompt_domains,
            select_relevant_user_facts,
            should_inject_active_pdf_context,
            should_inject_smart_profile,
        )
        from core.agent_runtime.prompt_modules import (
            CORE_SYSTEM_PROMPT,
            FULL_SYSTEM_PROMPT,
            assemble_modular_system_prompt,
        )
        from core.db import add_memory, init_db
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
        )
        from features.exam_coach import init_exams_table
        from features.goal_agent import init_goal_agent_tables
        from features.memory_migration import init_migrated_memory_table
        from features.pdf_editor import clear_active_pdf_doc, save_active_pdf_doc
        from features.smart_profile import init_smart_profile_table, upsert_smart_profile
        from knowledge.feedback_trainer import init_feedback_trainer_table
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.semantic_memory_graph import init_semantic_memory_tables
        from phone.android_bridge import init_device_tables

        await init_db()
        await init_knowledge_tables()
        await init_device_tables()
        await init_smart_profile_table()
        await init_migrated_memory_table()
        await init_feedback_trainer_table()
        await init_web_session_memory_tables()
        await init_exams_table()
        await init_semantic_memory_tables()
        await init_goal_agent_tables()

        uid = 990076
        tz = ZoneInfo("Africa/Cairo")
        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)

        # 1) Core prompt is drastically leaner than full combined prompt
        self.assertLess(len(CORE_SYSTEM_PROMPT), len(FULL_SYSTEM_PROMPT) * 0.45)

        # 2) Precision domain selection: normal chat loads ZERO extra domain modules
        chat_domains = select_prompt_domains("اشرحلي الفرق بين TCP و UDP ببساطة")
        self.assertEqual(chat_domains, set())
        chat_base = assemble_modular_system_prompt(chat_domains)
        self.assertEqual(chat_base, CORE_SYSTEM_PROMPT)
        self.assertNotIn("Autonomous Multi-Site Job Applying", chat_base)
        self.assertNotIn("Phone Control, Alarms", chat_base)

        # Phone query loads ONLY phone module (not 8-gate job applying)
        phone_base = assemble_modular_system_prompt(select_prompt_domains("افتح الواتساب وابحث عن أحمد"))
        self.assertIn("Phone Control, Alarms", phone_base)
        self.assertNotIn("Autonomous Multi-Site Job Applying", phone_base)

        # Freelance/web query loads ONLY web_jobs module (not phone hardware rules)
        web_base = assemble_modular_system_prompt(select_prompt_domains("سجل دخول على فايفر"))
        self.assertIn("UNIVERSAL PRIVATE WEB LOGIN", web_base)
        self.assertNotIn("Phone Control, Alarms", web_base)

        # Study/PDF query loads ONLY study_docs module
        pdf_base = assemble_modular_system_prompt(select_prompt_domains("شيل الجزء ده من الـ pdf"))
        self.assertIn("edit_or_rewrite_recent_pdf", pdf_base)
        self.assertNotIn("UNIVERSAL PRIVATE WEB LOGIN", pdf_base)

        # 3) Strict OPT-IN web session gate blocks stale websites on generic chat, allows explicit refs & nav follow-ups
        for non_web_q in ("ازيك عامل ايه", "اشرحلي يعني ايه Docker", "سجل مصروف 50 جنيه قهوة", "وريني الأهداف الشغالة حالياً"):
            self.assertFalse(_should_inject_web_session_context(non_web_q), f"Leaked web context on: {non_web_q}")
        for web_q in ("افتح البورتفوليو", "وريني النبذة على مستقل", "افتح أول واحد", "2"):
            self.assertTrue(_should_inject_web_session_context(web_q), f"Missed web context on: {web_q}")

        # 4) Seed stale Mostaql session + active PDF + smart profile + 16 User Facts -> generic chat stays clean!
        record_browsed_output(uid, "https://mostaql.com/projects", "LINKS:\n- مشروع تطوير -> https://mostaql.com/project/1")
        save_active_pdf_doc(uid, "# محاضرة شبكات\nشرح طبقات OSI بالكامل " * 20, title="محاضرة شبكات", filename="net.pdf")
        await upsert_smart_profile(uid, full_name="Mohamed", role_title="Full-Stack Dev", skills="Python, Next.js")
        for i in range(15):
            await add_memory(uid, f"معلومة عامة رقم {i}", "general")
        await add_memory(uid, "بحب أشرب قهوة سادة الصبح بدري", "preference")

        generic_prompt = await _build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="اشرحلي الفرق بين TCP و UDP"
        )
        self.assertNotIn("mostaql.com/project/1", generic_prompt)
        self.assertNotIn("Active PDF Document in Session", generic_prompt)
        self.assertNotIn("Full-Stack Dev", generic_prompt)
        self.assertLess(len(generic_prompt), 7000)

        # PDF edit query DOES inject Active PDF context
        self.assertTrue(should_inject_active_pdf_context("شيل الجزء ده من الملف", set()))
        self.assertFalse(should_inject_active_pdf_context("اشرحلي الفرق بين TCP و UDP", set()))
        pdf_prompt = await _build_dynamic_system_prompt(
            uid, tz, user_first_name="محمد", user_query="شيل الجزء ده من الـ pdf"
        )
        self.assertIn("Active PDF Document in Session", pdf_prompt)
        self.assertNotIn("mostaql.com/project/1", pdf_prompt)

        # Personal/profile query DOES inject Smart Profile
        self.assertTrue(should_inject_smart_profile("تعرف ايه عني ومهاراتي؟", set()))
        self.assertFalse(should_inject_smart_profile("نور الكشاف", {"phone_hw"}))

        # 5) Relevance-ranked User Facts caps to 12 and bubbles matching facts to the top
        all_mems = [{"id": i, "fact": f"حقيقة عامة {i}"} for i in range(1, 20)]
        all_mems.append({"id": 99, "fact": "رقم فاطمة على الواتساب 01012345678"})
        ranked = select_relevant_user_facts(all_mems, "ابعت لفاطمة على الواتساب", max_facts=12)
        self.assertEqual(len(ranked), 12)
        self.assertEqual(ranked[0]["id"], 99)

    async def test_anti_hijack_local_brain_fts_and_model_config_starvation_groq_truth(self):
        """Test #77: Anti-hijacking hardening (intent_guard, local_brain, fts_store) +
        model-aware Gemini 4/3.x generation config, thinking token-starvation recovery,
        and DB-truth-preserving Groq fallback prompt."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        import core.agent as agent_mod
        from core.agent_runtime.model_config import (
            build_gemini_generation_config,
            build_groq_fallback_system_prompt,
            compute_output_token_budget,
            is_gemini_4_model,
            response_was_token_starved,
        )
        from core.db import init_db
        from core.intent_guard import (
            has_conditional_or_negation_intent,
            is_conversational_followup_or_correction,
            requires_ai_reasoning,
        )
        from core.local_brain import try_local_brain
        from knowledge.fts_store import (
            init_knowledge_tables,
            search_knowledge_base,
            store_knowledge_entry,
        )
        from knowledge.text_utils import normalize_text

        await init_db()
        await init_knowledge_tables()

        # 1) intent_guard catches conditional/negation, corrections, and anaphoric follow-ups while keeping direct commands fast
        cond_msg = "لو ملقتش مشاريع برمجة النهاردة بلاش تبعتلي حاجة، غير كده فكرني بكره الصبح"
        self.assertTrue(has_conditional_or_negation_intent(normalize_text(cond_msg)))
        self.assertTrue(requires_ai_reasoning(cond_msg, normalize_text(cond_msg)))
        fix_msg = "لا انا قصدي مشروع تاني مش ده"
        self.assertTrue(is_conversational_followup_or_correction(fix_msg, normalize_text(fix_msg)))
        self.assertTrue(requires_ai_reasoning(fix_msg, normalize_text(fix_msg)))
        anaph_msg = "اعملها تاني"
        self.assertTrue(is_conversational_followup_or_correction(anaph_msg, normalize_text(anaph_msg)))
        self.assertTrue(requires_ai_reasoning(anaph_msg, normalize_text(anaph_msg)))
        # Simple direct local commands MUST still pass through to tier-1 $0 local brain
        simple_rem = "فكرني بعد 10 دقايق اشرب ميه"
        simple_exp = "صرفت 50 جنيه قهوة"
        self.assertFalse(requires_ai_reasoning(simple_rem, normalize_text(simple_rem)))
        self.assertFalse(requires_ai_reasoning(simple_exp, normalize_text(simple_exp)))

        # 2) local_brain MUST NOT hijack conditional/negation reminders or correction follow-ups
        from zoneinfo import ZoneInfo

        uid = 990077
        tz = ZoneInfo("Africa/Cairo")
        hijack_cond = await try_local_brain(None, uid, uid, cond_msg, tz)
        self.assertIsNone(hijack_cond, f"local_brain hijacked conditional prompt: {hijack_cond}")
        hijack_fix = await try_local_brain(None, uid, uid, "لا مش قصدي ده، فكرني بالمشروع التاني بعد ساعتين وبلاش تبعتلي لو خلصت", tz)
        self.assertIsNone(hijack_fix, f"local_brain hijacked correction/negation prompt: {hijack_fix}")

        # 3) FTS5 Knowledge Base blocks action commands, follow-ups, negations, and loose 2-token false positives
        #    while still serving exact & high-precision evergreen Q&A
        await store_knowledge_entry(
            "ما هي عاصمة اليابان وتاريخها؟",
            "عاصمة اليابان هي طوكيو وهي أكبر مدينة من حيث عدد السكان.",
        )
        # Action commands / negations / short follow-ups MUST NEVER be stored or served by KB
        self.assertIsNone(await store_knowledge_entry("افتح واتساب وابعت لأحمد", "حاضر فتحت واتساب"))
        self.assertIsNone(await store_knowledge_entry("لا انا قصدي التاني", "تمام عدلتها"))
        self.assertIsNone(await search_knowledge_base("فكرني بعد 10 دقايق عاصمة اليابان"))
        self.assertIsNone(await search_knowledge_base("لا مش قصدي عاصمة اليابان"))
        self.assertIsNone(await search_knowledge_base("عاصمة اليابان"))  # only 2 tokens -> blocked from fuzzy hijack
        # Exact evergreen question still hits cleanly!
        exact_hit = await search_knowledge_base("ما هي عاصمة اليابان وتاريخها؟")
        self.assertIsNotNone(exact_hit)
        self.assertIn("طوكيو", exact_hit[1])

        # 4) Model-aware Gemini config: Gemini 4 omits deprecated `temperature` & attaches ThinkingConfig;
        #    Gemini 3.x sets sharp `temperature=0.3`; output budget floor is 4096 / 6144 compound / 8192 retry boost
        class _FakeThinkingLevel:
            LOW = "LEVEL_LOW"
            MEDIUM = "LEVEL_MEDIUM"

        fake_types = SimpleNamespace(
            ThinkingLevel=_FakeThinkingLevel,
            ThinkingConfig=lambda **kw: {"thinking_config": kw},
            GenerateContentConfig=lambda **kw: kw,
        )
        self.assertTrue(is_gemini_4_model("gemini-4-hydrogen"))
        self.assertFalse(is_gemini_4_model("gemini-3.5-flash-lite"))
        self.assertEqual(compute_output_token_budget(2048), 4096)
        self.assertEqual(compute_output_token_budget(2048, is_compound=True), 6144)
        self.assertEqual(compute_output_token_budget(2048, retry_boost=True), 8192)

        g4_cfg = build_gemini_generation_config(
            fake_types, "gemini-4-hydrogen", "SYS", [], max_output_tokens=4096, is_compound=False
        )
        self.assertNotIn("temperature", g4_cfg)
        self.assertEqual(g4_cfg["max_output_tokens"], 4096)
        self.assertEqual(g4_cfg["thinking_config"], {"thinking_config": {"thinking_level": "LEVEL_LOW"}})

        g4_compound_cfg = build_gemini_generation_config(
            fake_types, "gemini-4-hydrogen", "SYS", [], max_output_tokens=6144, is_compound=True
        )
        self.assertEqual(g4_compound_cfg["thinking_config"], {"thinking_config": {"thinking_level": "LEVEL_MEDIUM"}})

        g3_cfg = build_gemini_generation_config(
            fake_types, "gemini-3.5-flash-lite", "SYS", [], max_output_tokens=4096, is_compound=False
        )
        self.assertEqual(g3_cfg["temperature"], 0.3)

        # 5) Token-starvation detector + end-to-end auto-recovery inside run_agent
        starved_resp = SimpleNamespace(
            text="",
            candidates=[
                SimpleNamespace(
                    finish_reason="MAX_TOKENS",
                    content=SimpleNamespace(parts=[SimpleNamespace(thought=True, text="deep reasoning...")]),
                )
            ],
        )
        good_resp = SimpleNamespace(
            text="الإجابة الواضحة بالعربي بعد رفع حدود التفكير.",
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(parts=[SimpleNamespace(thought=False, text="الإجابة الواضحة بالعربي بعد رفع حدود التفكير.")]),
                )
            ],
        )
        self.assertTrue(response_was_token_starved(starved_resp, ""))
        self.assertFalse(response_was_token_starved(good_resp, "الإجابة الواضحة"))

        created_configs: list[dict] = []

        class _StarveThenRecoverChat:
            def __init__(self, idx: int):
                self._idx = idx

            async def send_message(self, _parts):
                return starved_resp if self._idx == 0 else good_resp

        class _StarveClient:
            def __init__(self):
                self.call_idx = 0
                self.aio = SimpleNamespace(chats=SimpleNamespace(create=self._create))

            def _create(self, *, model, history, config):
                created_configs.append({"model": model, "config": config})
                ch = _StarveThenRecoverChat(self.call_idx)
                self.call_idx += 1
                return ch

        fake_client = _StarveClient()
        mock_types_run = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda data=b"", mime_type="": data),
            Content=lambda role="", parts=None: {"role": role, "parts": parts or []},
            ThinkingLevel=_FakeThinkingLevel,
            ThinkingConfig=lambda **kw: {"thinking_config": kw},
            GenerateContentConfig=lambda **kw: kw,
        )
        with (
            patch.object(agent_mod, "types", mock_types_run),
            patch.object(agent_mod, "get_genai_client", return_value=fake_client),
            patch.object(agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value="SYS_PROMPT")),
            patch.object(agent_mod, "build_user_tools", return_value=[]),
            patch.object(agent_mod, "record_training_trace", new=AsyncMock()),
            patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=[])),
            patch("core.agent_runtime.runner.get_effective_student_routing_mode", new=AsyncMock(return_value="off")),
        ):
            recovered_reply, _ = await agent_mod.run_agent(
                bot=None, user_id=uid, chat_id=uid, user_message="اشرحلي الفرق بين REST و GraphQL"
            )
        self.assertIn("الإجابة الواضحة", recovered_reply)
        self.assertEqual(len(created_configs), 2)
        self.assertGreaterEqual(created_configs[0]["config"]["max_output_tokens"], 4096)
        self.assertGreaterEqual(created_configs[1]["config"]["max_output_tokens"], 8192)

        # 6) Groq fallback prompt preserves dynamic DB truth tail even when full system prompt exceeds 10,000 chars!
        huge_system = (
            "You are A3MELY, a sharp personal AI assistant.\n"
            + ("STATIC_RULES_PADDING " * 500)
            + "\nNow: Friday 2026-12-11 02:30 PM (24h: 14:30)\n"
            "Open Tasks (authoritative SQLite DB): NONE (0)\n"
            "Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):\n"
            "- [ID 7] مراقبة مشاريع Next.js فوق $150\n"
            "STRICT LANGUAGE POLICY: Reply in natural Egyptian Arabic."
        )
        self.assertGreater(len(huge_system), 10000)
        groq_sys = build_groq_fallback_system_prompt(huge_system, max_chars=5600)
        self.assertLessEqual(len(groq_sys), 5700)
        self.assertIn("Now: Friday 2026-12-11", groq_sys)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", groq_sys)
        self.assertIn("مراقبة مشاريع Next.js", groq_sys)
        self.assertIn("STRICT LANGUAGE POLICY", groq_sys)
        self.assertIn("FALLBACK MODE RULE", groq_sys)

    async def test_tool_capable_groq_fallback_and_context_aware_tool_router(self):
        """Test #78: Tool-capable Groq fallback (OpenAI schema bridge + real async tool execution
        with untruncated DB-truth prompt during Gemini 503 outage) + Context-Aware Tool Router
        (history-inherited follow-up domains, lean pure chat, and gated stale web/PDF sessions)."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        import core.agent as agent_mod
        from core.agent_runtime.groq_fallback import python_tool_to_openai_schema
        from core.agent_runtime.model_config import build_groq_fallback_system_prompt
        from core.db import init_db
        from core.tool_router import detect_tool_domains, filter_tools_for_message
        from core.tools import build_user_tools
        from core.web_session_memory import (
            clear_web_session_memory,
            init_web_session_memory_tables,
            record_browsed_output,
        )
        from features.pdf_editor import clear_active_pdf_doc, save_active_pdf_doc
        from knowledge.fts_store import init_knowledge_tables

        await init_db()
        await init_knowledge_tables()
        await init_web_session_memory_tables()

        # 1) Python -> OpenAI JSON Schema conversion handles types, defaults, and required params cleanly
        async def create_reminder(text: str, minutes_from_now: int = 10, urgent: bool = False) -> str:
            """Schedule a Telegram chat reminder for the user."""
            return f"REMINDER_SET:{text}:{minutes_from_now}:{urgent}"

        schema = python_tool_to_openai_schema(create_reminder)
        self.assertEqual(schema["type"], "function")
        self.assertEqual(schema["function"]["name"], "create_reminder")
        params = schema["function"]["parameters"]
        self.assertEqual(params["required"], ["text"])
        self.assertEqual(params["properties"]["minutes_from_now"]["type"], "integer")
        self.assertEqual(params["properties"]["urgent"]["type"], "boolean")

        # 2) Tool-capable Groq fallback during Gemini 503 outage EXECUTES real async tools & preserves DB truth!
        executed_calls: list[dict] = []

        async def _real_create_reminder(text: str, minutes_from_now: int = 10) -> str:
            """Create a real reminder in SQLite."""
            executed_calls.append({"text": text, "minutes_from_now": minutes_from_now})
            return f"تم تسجيل التذكير ({text}) بعد {minutes_from_now} دقايق فعلياً."

        _real_create_reminder.__name__ = "create_reminder"

        groq_captured_msgs: list[list[dict]] = []

        def _fake_groq_with_tools(messages, tools_schema=None, **kwargs):
            groq_captured_msgs.append(list(messages))
            if len(groq_captured_msgs) == 1:
                self.assertTrue(tools_schema and any(t["function"]["name"] == "create_reminder" for t in tools_schema))
                return {
                    "content": "",
                    "model": "openai/gpt-oss-120b",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "create_reminder",
                                "arguments": '{"text": "أشرب مية", "minutes_from_now": "15"}',
                            },
                        }
                    ],
                }
            # Second round receives tool output and writes clean verified confirmation
            tool_msgs = [m for m in messages if m.get("role") == "tool"]
            self.assertEqual(len(tool_msgs), 1)
            self.assertIn("تم تسجيل التذكير", tool_msgs[0]["content"])
            return {
                "content": "تمام يا محمد، سجلتلك التذكير فعلياً وهفكرك تشرب مية بعد 15 دقيقة.",
                "model": "openai/gpt-oss-120b",
                "tool_calls": [],
            }

        class _Always503Chat:
            async def send_message(self, _parts):
                raise RuntimeError("503 UNAVAILABLE: overloaded")

        class _Always503Client:
            def __init__(self):
                self.aio = SimpleNamespace(
                    chats=SimpleNamespace(create=lambda **kw: _Always503Chat())
                )

        fake_types = SimpleNamespace(
            Part=SimpleNamespace(from_text=lambda text="": text, from_bytes=lambda **kw: kw),
            Content=lambda **kw: kw,
            GenerateContentConfig=lambda **kw: kw,
        )
        huge_sys = (
            "You are A3MELY.\n"
            + ("STATIC_RULE " * 550)
            + "\nNow: Friday 2026-12-11 03:00 PM (24h: 15:00)\n"
            "Open Tasks (authoritative SQLite DB): NONE (0)\n"
            "STRICT LANGUAGE POLICY: Reply in Egyptian Arabic."
        )
        uid = 990078
        with (
            patch.object(agent_mod, "types", fake_types),
            patch.object(agent_mod, "get_genai_client", return_value=_Always503Client()),
            patch.object(agent_mod, "_build_dynamic_system_prompt", new=AsyncMock(return_value=huge_sys)),
            patch.object(agent_mod, "build_user_tools", return_value=[_real_create_reminder]),
            patch.object(agent_mod, "groq_chat_with_tools_sync", side_effect=_fake_groq_with_tools),
            patch.object(agent_mod, "record_training_trace", new=AsyncMock()),
            patch.object(agent_mod.asyncio, "sleep", new=AsyncMock()),
            patch("core.agent_runtime.runner.get_recent_messages", new=AsyncMock(return_value=[])),
            patch("core.agent_runtime.runner.get_effective_student_routing_mode", new=AsyncMock(return_value="off")),
        ):
            reply, _ = await agent_mod.run_agent(
                bot=None,
                user_id=uid,
                chat_id=uid,
                user_message="فكرني بعد 15 دقيقة أشرب مية",
                user_first_name="محمد",
            )
        self.assertEqual(len(executed_calls), 1)
        self.assertEqual(executed_calls[0], {"text": "أشرب مية", "minutes_from_now": 15})
        self.assertIn("سجلتلك التذكير", reply)
        self.assertNotIn("ماتسجلش فعلياً", reply)
        # Verify the system prompt passed to Groq kept the dynamic DB tail (`Now:` + `Open Tasks`) + tool mode rule!
        first_sys = groq_captured_msgs[0][0]["content"]
        self.assertIn("Now: Friday 2026-12-11", first_sys)
        self.assertIn("Open Tasks (authoritative SQLite DB): NONE", first_sys)
        self.assertIn("FALLBACK TOOL MODE RULE", first_sys)
        self.assertIn("FALLBACK MODE RULE", build_groq_fallback_system_prompt(huge_sys, allow_tools=False))

        # 3) Context-Aware Tool Router inherits EXACT active domains from recent history on follow-ups/corrections
        def _mk(n: str):
            def _f():
                return n
            _f.__name__ = n
            return _f

        pool = [
            _mk("save_personal_memory"),
            _mk("web_search"),
            _mk("log_expense"),
            _mk("send_or_draft_gmail"),
            _mk("schedule_google_meet"),
            _mk("add_user_medication"),
            _mk("create_reminder"),
            _mk("generate_excel_or_pdf_file"),
            _mk("control_phone_screen_or_hardware"),
            _mk("get_islamic_prayer_times"),
        ]

        # 3a) Expense correction follow-up ("لا خليها 200") inherits `finance`, NOT `documents`/`islamic`/`phone_hw`
        fin_hist = [
            {"role": "user", "content": "سجل مصروف 150 جنيه غدا"},
            {"role": "model", "content": "تم تسجيل مصروف 150 جنيه."},
        ]
        fin_domains = detect_tool_domains("لا خليها 200", recent_history=fin_hist)
        self.assertIn("finance", fin_domains)
        self.assertNotIn("documents", fin_domains)
        self.assertNotIn("islamic", fin_domains)
        fin_tools = {f.__name__ for f in filter_tools_for_message(pool, "لا خليها 200", recent_history=fin_hist)}
        self.assertIn("log_expense", fin_tools)
        self.assertNotIn("generate_excel_or_pdf_file", fin_tools)

        # 3b) Gmail retry follow-up ("ابعته تاني") inherits `google`, exposing `send_or_draft_gmail`!
        mail_hist = [
            {"role": "user", "content": "ابعت ايميل على جيميل للعميل أحمد"},
            {"role": "model", "content": "تمام جهزتلك الإيميل."},
        ]
        mail_tools = {f.__name__ for f in filter_tools_for_message(pool, "ابعته تاني", recent_history=mail_hist)}
        self.assertIn("send_or_draft_gmail", mail_tools)
        self.assertNotIn("generate_excel_or_pdf_file", mail_tools)

        # 3c) Medication follow-up ("شيلها") inherits `health_vault`!
        med_hist = [
            {"role": "user", "content": "سجل دوا بنادول كل يوم الساعة 9"},
            {"role": "model", "content": "سجلتلك جرعة الدواء."},
        ]
        med_domains = detect_tool_domains("شيلها", recent_history=med_hist)
        self.assertIn("health_vault", med_domains)

        # 3d) Pure conceptual/educational chat stays ultra-lean (`core` only — NO PDF/phone/alarm bloat!)
        chat_domains = detect_tool_domains("اشرحلي الفرق بين TCP و UDP")
        self.assertEqual(chat_domains, {"core"})
        chat_tools = {f.__name__ for f in filter_tools_for_message(pool, "اشرحلي الفرق بين TCP و UDP")}
        self.assertIn("web_search", chat_tools)
        self.assertNotIn("generate_excel_or_pdf_file", chat_tools)
        self.assertNotIn("control_phone_screen_or_hardware", chat_tools)
        self.assertNotIn("create_reminder", chat_tools)

        # 3e) Stale active web session & active PDF do NOT pollute unrelated chat via `compute_session_extra_domains`!
        from core.tools import compute_session_extra_domains

        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)
        record_browsed_output(uid, "https://mostaql.com/projects", "LINKS:\n- مشروع -> https://mostaql.com/project/1")
        save_active_pdf_doc(uid, "# محاضرة\nمحتوى المحاضرة " * 15, title="محاضرة", filename="lec.pdf")
        self.assertEqual(compute_session_extra_domains(uid, "اشرحلي الفرق بين TCP و UDP"), set())
        self.assertIn("web", compute_session_extra_domains(uid, "افتح أول واحد"))
        self.assertIn("documents", compute_session_extra_domains(uid, "شيل الجزء ده من الملف"))
        clear_web_session_memory(uid)
        clear_active_pdf_doc(uid)

    # 79. Alarm Anti-Hijack (Delete/Self-Correction), Weekday EXTRA_DAYS & Native Dismiss Alarm (APK v51.0)
    async def test_alarm_anti_hijack_weekday_extra_days_and_dismiss_native_alarm_v51(self):
        from datetime import datetime
        from pathlib import Path
        from unittest.mock import AsyncMock, patch
        from zoneinfo import ZoneInfo

        from core.alarm_parser import (
            parse_compound_reminders,
            parse_daily_reminder,
            parse_relative_minutes,
            parse_scheduled_alarm,
        )
        from core.db import add_reminder, get_user_active_reminders
        from core.intent_guard import requires_ai_reasoning
        from core.local_brain import try_local_brain
        from core.tool_router import detect_tool_domains, filter_tools_for_message
        from knowledge.fts_store import init_knowledge_tables
        from knowledge.text_utils import normalize_text
        from phone.smart_fallback import init_deferred_commands_table, set_alarm_with_smart_fallback
        from phone.tools.alarm_helpers import (
            format_android_days_ar,
            next_datetime_for_android_days,
            parse_android_calendar_days,
            target_days_differ_from_next_occurrence,
        )
        from phone.tools.device_tools import build_device_control_tools

        await init_knowledge_tables()
        await init_deferred_commands_table()
        tz = ZoneInfo("Africa/Cairo")
        uid = 997901
        fake_bot = AsyncMock()

        # 1. Exact user transcript Bug #3: "في منبه الساعه 8 بكرا امسحه" MUST NEVER hijack into creating a new alarm!
        del_msg = "في منبه الساعه 8 بكرا امسحه"
        self.assertTrue(requires_ai_reasoning(del_msg, normalize_text(del_msg)))
        self.assertEqual(parse_compound_reminders(del_msg, tz), [])
        self.assertIsNone(parse_scheduled_alarm(del_msg, tz))
        self.assertIsNone(parse_daily_reminder(del_msg))
        self.assertIsNone(parse_relative_minutes(del_msg))
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, del_msg, tz))

        # 2. Exact user transcript Bug #1: Mid-sentence self-correction MUST bypass local parsers to full AI reasoning!
        corr_msg = "ظبطلي منبه بكرة 7 الصبح... لأ استنى، خليه 7 ونص، وبلاش بكرة خليه يوم الأحد"
        self.assertTrue(requires_ai_reasoning(corr_msg, normalize_text(corr_msg)))
        self.assertEqual(parse_compound_reminders(corr_msg, tz), [])
        self.assertIsNone(parse_scheduled_alarm(corr_msg, tz))
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, corr_msg, tz))

        # 3. Exact user transcript Bug #2: "خلاص اقفل كل المنبهات" routes to alarms+phone_hw and exposes dismiss tool
        close_all_msg = "خلاص اقفل كل المنبهات"
        self.assertIsNone(await try_local_brain(fake_bot, uid, uid, close_all_msg, tz))
        close_domains = detect_tool_domains(close_all_msg)
        self.assertIn("alarms", close_domains)
        self.assertIn("phone_hw", close_domains)

        called: list[tuple[str, dict]] = []
        device_tools = build_device_control_tools(
            uid, lambda name, **kw: called.append((name, kw)), bot=fake_bot, chat_id=uid, tz=tz
        )
        filtered_names = {f.__name__ for f in filter_tools_for_message(device_tools, close_all_msg)}
        self.assertIn("dismiss_phone_native_alarm", filtered_names)
        tool_map = {f.__name__: f for f in device_tools}

        # 4. Alarm weekday helpers: Arabic/English -> Android Calendar constants (Sun=1..Sat=7)
        self.assertEqual(parse_android_calendar_days("الأحد"), [1])
        self.assertEqual(parse_android_calendar_days("الحد و الثلاثاء"), [1, 3])
        self.assertEqual(format_android_days_ar([1]), "يوم الأحد")
        # Friday 13:27 -> next 07:30 is Saturday, so Sunday [1] differs from next occurrence!
        friday_now = datetime(2026, 4, 17, 13, 27, tzinfo=tz)  # Friday
        self.assertTrue(target_days_differ_from_next_occurrence(friday_now, 7, 30, [1]))
        next_sun = next_datetime_for_android_days(friday_now, 7, 30, [1])
        self.assertEqual(next_sun.weekday(), 6)  # Python Sunday
        self.assertEqual((next_sun.hour, next_sun.minute), (7, 30))

        # 5. set_phone_native_alarm(hour=7, minute=30, days_of_week="الأحد") on APK v51 sends `days: [1]`!
        dispatched_v51: list[tuple[str, dict]] = []

        async def _fake_send_v51(user_id, action, params, timeout_sec=15.0):
            dispatched_v51.append((action, dict(params)))
            return True, "تم ضبط المنبه مباشرة في ساعة الموبايل يوم الأحد على 07:30 (منبه) ✅"

        with (
            patch("phone.android_bridge.get_paired_device", AsyncMock(return_value={"app_version": 51})),
            patch("phone.android_bridge.send_command_to_phone", side_effect=_fake_send_v51),
        ):
            res_v51 = await tool_map["set_phone_native_alarm"](
                hour=7, minute=30, label="منبه", daily=False, days_of_week="الأحد"
            )
        self.assertIn("الأحد", res_v51)
        self.assertEqual(len(dispatched_v51), 1)
        self.assertEqual(dispatched_v51[0][0], "set_alarm")
        self.assertEqual(dispatched_v51[0][1]["days"], [1])
        self.assertEqual((dispatched_v51[0][1]["hour"], dispatched_v51[0][1]["minute"]), (7, 30))

        # 6. Legacy APK v50 safety: on Friday requesting Sunday 7:30 MUST NOT send wrong-day `set_alarm`!
        dispatched_v50: list[tuple[str, dict]] = []

        async def _fake_send_v50(user_id, action, params, timeout_sec=15.0):
            dispatched_v50.append((action, dict(params)))
            return True, "SHOULD NOT BE CALLED"

        class _FrozenFridayDatetime(datetime):
            @classmethod
            def now(cls, tz_arg=None):
                return friday_now

        with (
            patch("phone.smart_fallback.datetime", _FrozenFridayDatetime),
            patch("phone.smart_fallback.schedule_reminder"),
            patch("phone.android_bridge.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_bridge.send_command_to_phone", side_effect=_fake_send_v50),
        ):
            ok_v50, msg_v50 = await set_alarm_with_smart_fallback(
                bot=fake_bot,
                user_id=uid,
                chat_id=uid,
                tz=tz,
                hour=7,
                minute=30,
                message="منبه الأحد",
                daily=False,
                days=[1],
            )
        self.assertTrue(ok_v50)
        self.assertEqual(dispatched_v50, [])  # Never sets a Saturday alarm on legacy v50!
        self.assertIn("v51", msg_v50)
        self.assertIn("الأحد", msg_v50)

        # 7. dismiss_phone_native_alarm(mode='all', also_cancel_chat_reminders=True) on v51 cancels DB reminders AND sends dismiss_alarm!
        await add_reminder(uid, uid, "تذكير قديم", "2026-12-20T09:00:00+02:00")
        self.assertGreaterEqual(len(await get_user_active_reminders(uid)), 1)

        dismiss_calls_v51: list[tuple[str, dict]] = []

        async def _fake_dismiss_v51(user_id, action, params, timeout_sec=15.0):
            dismiss_calls_v51.append((action, dict(params)))
            return True, "أرسلت أمر إغلاق/إيقاف كل المنبهات النشطة لتطبيق الساعة على موبايلك ✅"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 51})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_dismiss_v51),
            patch("core.scheduler.unschedule_reminder"),
        ):
            dismiss_all_res = await tool_map["dismiss_phone_native_alarm"](
                mode="all", also_cancel_chat_reminders=True
            )
            dismiss_time_res = await tool_map["dismiss_phone_native_alarm"](
                mode="time", hour=8, minute=0
            )
        self.assertEqual(await get_user_active_reminders(uid), [])
        self.assertIn("تليجرام", dismiss_all_res)
        self.assertEqual(dismiss_calls_v51[0], ("dismiss_alarm", {"mode": "all"}))
        self.assertEqual(dismiss_calls_v51[1], ("dismiss_alarm", {"mode": "time", "hour": 8, "minute": 0}))
        self.assertIn("✅", dismiss_time_res)

        # 8. dismiss_phone_native_alarm on legacy APK v50 honestly opens Clock UI instead of pretending!
        dismiss_calls_v50: list[tuple[str, dict]] = []

        async def _fake_dismiss_v50(user_id, action, params, timeout_sec=15.0):
            dismiss_calls_v50.append((action, dict(params)))
            return True, "opened"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_dismiss_v50),
        ):
            legacy_dismiss_res = await tool_map["dismiss_phone_native_alarm"](mode="all")
        self.assertEqual(dismiss_calls_v50, [("get_alarms", {"open_ui": True})])
        self.assertIn("v51", legacy_dismiss_res)

        # 9. Java & Manifest v51.0 source audit
        root_dir = Path(__file__).resolve().parents[2]
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(
            encoding="utf-8"
        )
        manifest_txt = (root_dir / "android-app" / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn('case "dismiss_alarm":', exec_java)
        self.assertIn("AlarmClock.ACTION_DISMISS_ALARM", exec_java)
        self.assertIn('p.optJSONArray("days")', exec_java)
        self.assertIn("android.intent.action.DISMISS_ALARM", manifest_txt)
        self.assertNotIn("BIND_ACCESSIBILITY_SERVICE", manifest_txt)
        self.assertNotIn("BIND_NOTIFICATION_LISTENER_SERVICE", manifest_txt)

    # 80. Universal Installed-App Discovery, Multi-App User Choice & Real-App-First Phone Notes (APK v52.0)
    async def test_universal_app_discovery_multi_app_selection_and_real_notes_app_targeting_v52(self):
        import json
        from pathlib import Path
        from unittest.mock import AsyncMock, patch

        from core.tool_router import filter_tools_for_message
        from features.vault import init_vault_table
        from phone.phone_notes import build_phone_notes_agent_tools
        from phone.tools.app_discovery import (
            discover_phone_apps_for_task,
            get_preferred_app,
            init_app_preferences_table,
        )
        from phone.tools.apps_and_sites import init_learned_apps_table
        from phone.tools.device_tools import build_device_control_tools

        await init_vault_table()
        await init_learned_apps_table()
        await init_app_preferences_table()

        uid = 998001
        marks: list = []
        notes_tool = build_phone_notes_agent_tools(uid, lambda *a, **kw: marks.append((a, kw)))[0]
        device_tools = build_device_control_tools(uid, lambda *a, **kw: marks.append((a, kw)))
        dev_map = {f.__name__: f for f in device_tools}

        # Tool router must expose `find_installed_phone_apps` alongside `manage_phone_notes`
        routed_names = {
            f.__name__
            for f in filter_tools_for_message(
                [notes_tool, dev_map["find_installed_phone_apps"], dev_map["launch_phone_app_or_action"]],
                "احفظلي سعر الدولار في نوتة على الموبايل",
            )
        }
        self.assertIn("manage_phone_notes", routed_names)
        self.assertIn("find_installed_phone_apps", routed_names)

        # 1. Generic note save when phone has 2 Notes apps (Samsung Notes + ColorNote) -> asks user to choose!
        two_notes_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "notes",
                "count": 2,
                "apps": [
                    {"label": "Samsung Notes", "package": "com.samsung.android.app.notes"},
                    {"label": "ColorNote", "package": "com.socialnmobile.dictapps.notepad.color.note"},
                ],
            },
            ensure_ascii=False,
        )
        sent_step1: list[tuple[str, dict]] = []

        async def _fake_phone_two_notes(user_id, action, params, timeout_sec=14.0):
            sent_step1.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, "unexpected"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_two_notes),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_two_notes),
        ):
            choose_res = await notes_tool(
                action="save",
                title="سعر الصرف",
                content="الشراء: 54.19 — البيع: 54.33",
            )
        self.assertIn("CHOOSE_APP_REQUIRED:", choose_res)
        self.assertIn("Samsung Notes", choose_res)
        self.assertIn("ColorNote", choose_res)
        self.assertEqual([a for a, _ in sent_step1], ["find_apps"])  # Did NOT silently dump to system DB!

        # 2. Exact user transcript: user specifies `colornote` -> targets ColorNote directly & remembers preference!
        sent_step2: list[tuple[str, dict]] = []

        async def _fake_phone_colornote(user_id, action, params, timeout_sec=14.0):
            sent_step2.append((action, dict(params)))
            return True, "تم إرسال الملاحظة «سعر الصرف» مكتوبة جاهزة داخل تطبيق ColorNote على موبايلك ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_colornote),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_colornote),
        ):
            cn_res = await notes_tool(
                action="save",
                title="سعر الصرف",
                content="الجمعة 11 ديسمبر 2026\nالشراء: 54.19 جنيه\nالبيع: 54.33 جنيه",
                target_app="colornote",
            )
        self.assertIn("ColorNote", cn_res)
        self.assertEqual(sent_step2[0][0], "save_note")
        self.assertTrue(sent_step2[0][1]["show_on_screen"])
        self.assertEqual(sent_step2[0][1]["target_package"], "com.socialnmobile.dictapps.notepad.color.note")
        saved_pref = await get_preferred_app(uid, "notes")
        self.assertIsNotNone(saved_pref)
        self.assertEqual(saved_pref["package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 3. Subsequent note save WITHOUT naming app automatically uses saved ColorNote preference!
        sent_step3: list[tuple[str, dict]] = []

        async def _fake_phone_pref(user_id, action, params, timeout_sec=14.0):
            sent_step3.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, "تم إرسال الملاحظة «مشتريات» مكتوبة جاهزة داخل تطبيق ColorNote على موبايلك ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_phone_pref),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_phone_pref),
        ):
            auto_res = await notes_tool(action="save", title="مشتريات", content="لبن وخبز")
        self.assertIn("ColorNote", auto_res)
        self.assertEqual(sent_step3[-1][0], "save_note")
        self.assertEqual(sent_step3[-1][1]["target_package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 4. UNIVERSAL (NON-NOTES): Generic "افتح تطبيق موسيقى" with 2 installed music apps -> asks user, remembers choice!
        two_music_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "music",
                "count": 2,
                "apps": [
                    {"label": "Spotify", "package": "com.spotify.music"},
                    {"label": "Anghami", "package": "com.anghami"},
                ],
            },
            ensure_ascii=False,
        )
        music_cmds: list[tuple[str, dict]] = []

        async def _fake_music_phone(user_id, action, params, timeout_sec=14.0):
            music_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_music_payload
            if action == "open_app":
                return True, f"تم فتح «{params.get('label')}» على الهاتف ✅"
            return True, "ok"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_music_phone),
        ):
            ask_music = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("CHOOSE_APP_REQUIRED:", ask_music)
            self.assertIn("Spotify", ask_music)
            self.assertIn("Anghami", ask_music)

            # User chooses Spotify -> saved via `find_installed_phone_apps`
            save_choice = await dev_map["find_installed_phone_apps"](
                category="music", save_choice_app="Spotify", save_choice_package="com.spotify.music"
            )
            self.assertIn("Spotify", save_choice)

            # Next generic "تطبيق موسيقى" opens Spotify automatically!
            opened_music = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("Spotify", opened_music)
            self.assertEqual(music_cmds[-1], ("open_app", {"package": "com.spotify.music", "label": "Spotify"}))

        # 5. Legacy APK (<52) fallback: falls back cleanly to `list_apps` + local filtering!
        legacy_list = (
            "التطبيقات المثبتة:\n"
            "• ColorNote (com.socialnmobile.dictapps.notepad.color.note)\n"
            "• Chrome (com.android.chrome)\n"
        )
        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 50})),
            patch("phone.android_tools.send_command_to_phone", AsyncMock(return_value=(True, legacy_list))),
        ):
            leg = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
        self.assertEqual(leg["status"], "single")
        self.assertEqual(leg["chosen"]["package"], "com.socialnmobile.dictapps.notepad.color.note")

        # 6. Android v52.0 Java & Manifest audit
        root_dir = Path(__file__).resolve().parents[2]
        apps_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "InstalledAppsHelper.java").read_text(
            encoding="utf-8"
        )
        notes_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "PhoneNotesHelper.java").read_text(
            encoding="utf-8"
        )
        exec_java = (root_dir / "android-app" / "src" / "ai" / "vora" / "a3mely" / "DeviceExecutor.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("APPS_JSON:", apps_java)
        self.assertIn("findMatchingApps", apps_java)
        self.assertNotIn("androidx.", apps_java)
        self.assertNotIn("new Comparator", apps_java)
        self.assertEqual(apps_java.count("{"), apps_java.count("}"))
        self.assertEqual(apps_java.count("("), apps_java.count(")"))
        self.assertIn('case "find_apps":', exec_java)
        self.assertIn("TARGET_APP_NOT_FOUND:", notes_java)
        self.assertIn("opened_external:", notes_java)

    # 81. History-Aware Prompt Domains, Compound Anti-Hijack, Anti-Claim Guard, Instant App Cache & 1-Tap Inline App Picker
    async def test_followup_prompt_domains_compound_anti_hijack_app_cache_and_inline_picker(self):
        import json
        from pathlib import Path
        from zoneinfo import ZoneInfo

        from core.agent_runtime.context_gates import select_prompt_domains
        from core.agent_runtime.post_processors import CLAIM_WITHOUT_TOOL_KWS
        from core.local_brain import try_local_brain
        from core.local_brain_helpers import _has_compound_intents
        from features.vault import init_vault_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables
        from phone.android_tools import init_learned_apps_table
        from phone.phone_notes import build_phone_notes_agent_tools
        from phone.tools.app_cache import init_app_cache_table, invalidate_app_cache
        from phone.tools.app_discovery import (
            discover_phone_apps_for_task,
            get_preferred_app,
            init_app_preferences_table,
        )
        from phone.tools.app_picker_ui import (
            handle_app_picker_callback,
            init_pending_app_choices_table,
        )
        from phone.tools.device_tools import build_device_control_tools

        await init_knowledge_tables()
        await init_device_tables()
        await init_learned_apps_table()
        await init_app_preferences_table()
        await init_app_cache_table()
        await init_pending_app_choices_table()
        await init_vault_table()

        uid = 990081
        tz = ZoneInfo("Africa/Cairo")

        # 1. History-aware prompt domains: short follow-ups ("2", "ColorNote") inherit phone_hw rules; chitchat stays lean!
        notes_history = [
            {"role": "user", "content": "احفظلي سعر الدولار في نوتة على الموبايل"},
            {"role": "model", "content": "لقيت تطبيقين على موبايلك: 1. Samsung Notes و 2. ColorNote — تحب أحفظ في أنهي واحد؟"},
        ]
        self.assertIn("phone_hw", select_prompt_domains("2", recent_history=notes_history))
        self.assertIn("phone_hw", select_prompt_domains("ColorNote", recent_history=notes_history))
        self.assertEqual(select_prompt_domains("ازيك عامل ايه", recent_history=notes_history), set())

        # 2. Compound cross-domain anti-hijack: live rate + phone note MUST bypass single-intent local_brain handlers!
        compound_prompt = "شوفلي سعر الدولار في البنك المركزي المصري النهاردة كام واحفظهولي في نوتة على الموبايل باسم سعر الصرف"
        self.assertTrue(_has_compound_intents(compound_prompt))
        fake_bot = _FakeBot()
        with (
            patch("core.local_brain.try_local_gold_currency", AsyncMock(return_value="HIJACKED_GOLD")),
            patch("core.local_brain.try_local_vault_command", AsyncMock(return_value="HIJACKED_VAULT")),
        ):
            lb_res = await try_local_brain(fake_bot, uid, uid, compound_prompt, tz)
        self.assertIsNone(lb_res, "Compound cross-domain prompt must NOT be hijacked by single-intent local handlers!")

        # 3. Anti-claim guardrail catches fake note-save & fake alarm-dismiss claims when no tool ran
        fake_note_claim = "حفظتلك البيانات في ColorNote على موبايلك ✅"
        fake_alarm_claim = "قفلت كل المنبهات ومسحت منبه الساعة 8 زي ما طلبت"
        self.assertTrue(any(kw in fake_note_claim for kw in CLAIM_WITHOUT_TOOL_KWS))
        self.assertTrue(any(kw in fake_alarm_claim for kw in CLAIM_WITHOUT_TOOL_KWS))

        # 4. Instant 6-hour SQLite Installed Apps Cache (first call queries phone, second is 0ms SQLite hit, force_refresh/invalidate re-queries!)
        two_notes_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "notes",
                "count": 2,
                "apps": [
                    {"label": "Samsung Notes", "package": "com.samsung.android.app.notes"},
                    {"label": "ColorNote", "package": "com.socialnmobile.dictapps.notepad.color.note"},
                ],
            },
            ensure_ascii=False,
        )
        find_calls = {"n": 0}

        async def _counting_find_apps(user_id, action, params, timeout_sec=14.0):
            if action == "find_apps":
                find_calls["n"] += 1
                return True, two_notes_payload
            return True, "ok"

        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_counting_find_apps),
        ):
            r1 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertFalse(r1.get("from_cache"))
            self.assertEqual(find_calls["n"], 1)

            r2 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertTrue(r2.get("from_cache"))
            self.assertEqual(find_calls["n"], 1, "Second discovery within TTL must serve instantly from SQLite cache!")

            r3 = await discover_phone_apps_for_task(
                uid, category="notes", respect_saved_preference=False, force_refresh=True
            )
            self.assertFalse(r3.get("from_cache"))
            self.assertEqual(find_calls["n"], 2, "force_refresh=True must bypass cache and re-query phone!")

            await invalidate_app_cache(uid)
            r4 = await discover_phone_apps_for_task(uid, category="notes", respect_saved_preference=False)
            self.assertFalse(r4.get("from_cache"))
            self.assertEqual(find_calls["n"], 3, "invalidate_app_cache must force fresh phone query!")

        # 5. 1-Tap Inline App Picker Buttons + $0 Auto-Resume (Notes + Generic Music App)
        picker_bot = _FakeBot()
        notes_tool = build_phone_notes_agent_tools(uid, lambda *_a, **_kw: None, bot=picker_bot, chat_id=uid)[0]
        dev_tools = build_device_control_tools(uid, lambda *_a, **_kw: None, bot=picker_bot, chat_id=uid, tz=tz)
        dev_map = {fn.__name__: fn for fn in dev_tools}

        resumed_note_cmds: list[tuple[str, dict]] = []

        async def _fake_note_exec(user_id, action, params, timeout_sec=14.0):
            resumed_note_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_notes_payload
            return True, f"تم حفظ الملاحظة «{params.get('title')}» داخل {params.get('target_app')} ✅"

        with (
            patch("phone.phone_notes.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.phone_notes.send_command_to_phone", side_effect=_fake_note_exec),
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_note_exec),
        ):
            pick_res = await notes_tool(action="save", title="سعر الصرف", content="الشراء 54.19")
            self.assertIn("CHOOSE_APP_REQUIRED:", pick_res)
            self.assertEqual(len(picker_bot.sent_messages), 1)
            kb = picker_bot.sent_messages[0]["kwargs"]["reply_markup"]
            buttons = [btn for row in kb.inline_keyboard for btn in row]
            self.assertEqual(len(buttons), 2)
            cn_btn = next(b for b in buttons if "ColorNote" in b.text)
            self.assertTrue(cn_btn.callback_data.startswith("apick:"))

            # User taps [📱 ColorNote] -> $0 auto-resume saves preference + sends `save_note` with ColorNote package!
            ok_tap, tap_msg = await handle_app_picker_callback(uid, cn_btn.callback_data)
            self.assertTrue(ok_tap)
            self.assertIn("ColorNote", tap_msg)
            self.assertEqual(resumed_note_cmds[-1][0], "save_note")
            self.assertEqual(
                resumed_note_cmds[-1][1]["target_package"],
                "com.socialnmobile.dictapps.notepad.color.note",
            )
            saved_notes_pref = await get_preferred_app(uid, "notes")
            self.assertEqual(saved_notes_pref["package"], "com.socialnmobile.dictapps.notepad.color.note")

            # Double-tap on already-consumed button is safely rejected (idempotent)
            ok_dup, _ = await handle_app_picker_callback(uid, cn_btn.callback_data)
            self.assertFalse(ok_dup)

        # 5b. Generic Music App 1-tap inline picker -> tapping [📱 Spotify] saves pref + sends `open_app`!
        two_music_payload = "APPS_JSON:" + json.dumps(
            {
                "category": "music",
                "count": 2,
                "apps": [
                    {"label": "Spotify", "package": "com.spotify.music"},
                    {"label": "Anghami", "package": "com.anghami"},
                ],
            },
            ensure_ascii=False,
        )
        music_cmds: list[tuple[str, dict]] = []

        async def _fake_music_exec(user_id, action, params, timeout_sec=14.0):
            music_cmds.append((action, dict(params)))
            if action == "find_apps":
                return True, two_music_payload
            return True, f"تم فتح «{params.get('label')}» على الهاتف ✅"

        picker_bot.sent_messages.clear()
        with (
            patch("phone.android_tools.get_paired_device", AsyncMock(return_value={"app_version": 52})),
            patch("phone.android_tools.send_command_to_phone", side_effect=_fake_music_exec),
        ):
            m_res = await dev_map["launch_phone_app_or_action"](intent_type="app", target="تطبيق موسيقى")
            self.assertIn("CHOOSE_APP_REQUIRED:", m_res)
            self.assertEqual(len(picker_bot.sent_messages), 1)
            m_btns = [btn for row in picker_bot.sent_messages[0]["kwargs"]["reply_markup"].inline_keyboard for btn in row]
            sp_btn = next(b for b in m_btns if "Spotify" in b.text)

            ok_sp, sp_msg = await handle_app_picker_callback(uid, sp_btn.callback_data)
            self.assertTrue(ok_sp)
            self.assertIn("Spotify", sp_msg)
            self.assertEqual(music_cmds[-1], ("open_app", {"package": "com.spotify.music", "label": "Spotify"}))
            saved_music_pref = await get_preferred_app(uid, "music")
            self.assertEqual(saved_music_pref["package"], "com.spotify.music")

        # 6. Startup DB init & callback routing audit
        root_dir = Path(__file__).resolve().parents[2]
        app_src = (root_dir / "app.py").read_text(encoding="utf-8")
        bot_src = (root_dir / "core" / "bot.py").read_text(encoding="utf-8")
        cb_src = (root_dir / "handlers" / "bot_callbacks.py").read_text(encoding="utf-8")
        for fn_name in ("init_app_cache_table", "init_pending_app_choices_table"):
            self.assertIn(fn_name, app_src)
            self.assertIn(fn_name, bot_src)
        self.assertIn('F.data.startswith("apick:")', cb_src)

    # 82. Reminder Deduplication, Atomic Single-Fire, History Visibility & Smart Arabic Cancel (Real Transcript Fix)
    async def test_reminder_dedup_atomic_fire_history_visibility_and_smart_arabic_cancel(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        from core.agent_runtime.context_sections import build_schedule_and_tasks_sections
        from core.db import (
            add_reminder,
            get_recent_fired_reminders,
            get_recent_messages,
            get_user_active_reminders,
        )
        from core.local_brain import try_local_brain
        from core.scheduler import _send_reminder
        from core.tools_productivity import build_productivity_tools
        from features.exam_coach import init_exams_table
        from knowledge.fts_store import init_knowledge_tables
        from phone.android_bridge import init_device_tables

        await init_knowledge_tables()
        await init_exams_table()
        await init_device_tables()

        uid = 990082
        tz = ZoneInfo("Africa/Cairo")
        now_dt = datetime.now(tz)

        # 1. Deduplication in add_reminder: creating the same active reminder twice within 2 min reuses the same ID!
        t1 = (now_dt + timedelta(seconds=25)).isoformat()
        t2 = (now_dt + timedelta(seconds=40)).isoformat()
        rid1 = await add_reminder(uid, uid, "أكلم أحمد", t1)
        rid2 = await add_reminder(uid, uid, "اكلم احمد", t2)
        self.assertEqual(rid1, rid2, "Identical active reminders within 2 min must deduplicate instead of firing twice!")

        # 2. Imminent active reminder (<30s away) MUST remain visible in AI context (never hidden by round(sec/60) <= 0!)
        sections = await build_schedule_and_tasks_sections(uid, tz, now_dt)
        joined_sec = "\n".join(sections)
        self.assertIn("أكلم أحمد", joined_sec)
        self.assertIn("<1m", joined_sec)

        # 3. Atomic single-fire + chat history persistence: calling _send_reminder twice fires ONLY ONCE and saves to messages!
        bot = _FakeBot()
        await _send_reminder(bot, rid1, uid, "أكلم أحمد", is_recurring=False, user_id=uid)
        await _send_reminder(bot, rid1, uid, "أكلم أحمد", is_recurring=False, user_id=uid)
        self.assertEqual(len(bot.sent_messages), 1, "Atomic claim must prevent a one-time reminder from ever firing twice!")

        hist = await get_recent_messages(uid, limit=5)
        self.assertTrue(
            any("أكلم أحمد" in str(m.get("content", "")) for m in hist),
            "Fired reminder must be recorded in chat history so follow-ups like 'الغي التذكير ده' have full context!",
        )
        recent = await get_recent_fired_reminders(uid, within_minutes=15, limit=5)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["text"], "أكلم أحمد")

        # 4. Exact user transcript after 1-time reminder just fired:
        #    "الغي التذكير ده" & "قصدي تذكير كلم احمد الغيه" -> honest response (NEVER "ماكنش اتسجل أصلاً"!)
        res_this = await try_local_brain(bot, uid, uid, "الغي التذكير ده", tz)
        self.assertIsNotNone(res_this)
        self.assertIn("أكلم أحمد", res_this[0])
        self.assertIn("لمرة واحدة", res_this[0])
        self.assertNotIn("ماكنش اتسجل", res_this[0])

        res_named = await try_local_brain(bot, uid, uid, "قصدي تذكير كلم احمد الغيه", tz)
        self.assertIsNotNone(res_named)
        self.assertIn("أكلم أحمد", res_named[0])
        self.assertNotIn("ماكنش اتسجل", res_named[0])

        # 5. Active recurring/upcoming reminder: fuzzy Arabic cancel ("قصدي تذكير كلم احمد الغيه") cancels it immediately!
        rid_daily = await add_reminder(
            uid, uid, "أكلم أحمد", (now_dt + timedelta(hours=2)).isoformat(), cron_expr="15:00"
        )
        self.assertEqual(len(await get_user_active_reminders(uid)), 1)
        cancel_active = await try_local_brain(bot, uid, uid, "قصدي تذكير كلم احمد الغيه", tz)
        self.assertIsNotNone(cancel_active)
        self.assertIn("ألغيت تذكير «أكلم أحمد»", cancel_active[0])
        self.assertEqual(len(await get_user_active_reminders(uid)), 0)

        # 6. Tool-level cancel_user_reminder supports fuzzy `query` + `cancel_all` + phone alarm guard stays untouched!
        await add_reminder(uid, uid, "أكلم أحمد بخصوص المشروع", (now_dt + timedelta(hours=3)).isoformat())
        prod_tools = {fn.__name__: fn for fn in build_productivity_tools(bot, uid, uid, tz, lambda *_a, **_kw: None)}
        tool_out = await prod_tools["cancel_user_reminder"](query="كلم احمد")
        self.assertIn("ألغيت", tool_out)
        self.assertEqual(len(await get_user_active_reminders(uid)), 0)

        # Phone alarm cancellation MUST NOT be hijacked by chat reminder cancel fast-path
        alarm_res = await try_local_brain(bot, uid, uid, "الغي منبه الساعة 8", tz)
        self.assertIsNone(alarm_res)

