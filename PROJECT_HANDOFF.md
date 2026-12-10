# A3MELY | اعملي — Complete Project Handoff & AI Context (Single Source of Truth)

> **READ THIS FIRST:** Every file path, version number, callback prefix, Android action name, and invariant below reflects the **exact live codebase (APK v48.0, 65/65 unit tests passing)**. Never guess flat paths like `bot.py` or `db.py` — the codebase is organized into modular packages: `core/`, `core/skills/`, `features/`, `handlers/`, `phone/`, `voice/`, `knowledge/`, `training/`, `web-secure-login/`, `android-app/`, `.github/workflows/`, `tests/`. **TOKEN-SAVER RULE:** Use this file as your direct path map and `grep -n` for exact line numbers — NEVER waste tokens reading unrelated files! **MODULARITY RULE:** Split new features into small focused modules (~150–350 lines each) — NEVER create 1000-line monoliths!

---

## 1. Project Identity & Infrastructure
- **Bot & App Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — developed by **VORA** (founder: **Mohamed**, Portfolio: `https://vora-portfolio.vercel.app`, WhatsApp: `https://wa.me/201098290657`).
- **Production Host:** Hugging Face Spaces `moshvvban/a3mely-bot` (**100% PRIVATE**, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
- **GitHub Repo:** `MOSHVVBAN/a3mely-telegram-bot` (**100% PRIVATE** — push from Codespace with `env -u GITHUB_TOKEN git push origin main`).
- **Database & Backup:** Async SQLite (`a3mely.db`, WAL mode) via `core/db.py`, backed up to Private HF Dataset `moshvvban/a3mely-brain-db` (`core/brain_backup.py`: restores on startup, syncs every ~4m, and immediately on phone pairing, `/train_on`, & `/student_mode`).
  - **SQLite Tables (MUST be initialized in BOTH `app.py` AND `core/bot.py`):** core tables + `pending_action_confirmations`, `user_sessions`, `deferred_phone_commands`, `phone_context_triggers`, `scheduled_web_workflows`, `apk_chat_messages`, `user_exam_prefs`, `job_applications`, `student_settings`, `student_eval_logs`, `web_session_state`, `web_session_links`, `web_session_read_pages`, `dynamic_eval_cases`, `freelance_radar_subs`, `freelance_radar_items`, `web_watchdogs`, `site_dom_patterns`, `semantic_memory_nodes`, `semantic_memory_edges`, `autonomous_goals`, `autonomous_goal_runs`, `vision_screen_sessions`, `critic_eval_logs`, `user_persona_rules`, `daily_episode_buffer`, `episodic_consolidation_runs`, `synthesized_skills`, `skill_execution_runs`, `speculative_action_cache`.
- **AI Stack (3-Tier Confidence-Based Cascade):**
  - **Tier 1 — $0 Local Brain & Compound Scheduling:** `core/local_brain.py` + `core/local_brain_helpers.py` + `core/alarm_parser.py` + `core/intent_guard.py` (runs BEFORE cloud LLMs; `parse_compound_reminders()` & `try_compound_local_reminders()` schedule conversational & multi-clause timed reminders at `$0` API even during 503 spikes, while `requires_ai_reasoning()` preserves conditional/cross-entity/goal-agent prompts for AI).
  - **Tier 2 — Trained Student LoRA Model + Confidence Cascade + Auto-Regression Flywheel:** Private HF Repo `moshvvban/a3mely-qwen2.5-7b-lora` (`core/student_model.py`, Qwen2.5-7B-Instruct QLoRA, auto-trained daily via `.github/workflows/auto_train_a3mely.yml` -> Kaggle GPU `moshvvban/a3mely-auto-trainer`, gated by `training/eval_suite.py`).
    - Live modes via `/student_mode <off|shadow|hybrid|cascade|primary>` or inline `sm:*` buttons in `/train_status` (auto-activates `shadow` on GPU when unconfigured; `/train_status` hides raw `[synthetic_teacher]` labels and renders clean Arabic summaries).
    - **Confidence-Based Cascade Routing (`cascade`):** Evaluates LoRA logprobs/confidence score + `<tool_call>` schema validation + **Egyptian Conditional/Double-Negation Safety Lock** (`-0.35` penalty + scheduling tool block & Force Escalate on `"لو "`, `"ملقتش"`, `"غير كده"`, `"إلا لو"`, `"بلاش"`, etc.) before execution. High-confidence simple requests (`>= 85%`) execute immediately via direct Python `<tool_call>`; conditional/ambiguous requests auto-escalate to Cloud LLM and log into `regression_flywheel` (`capture_cascade_escalation` -> `hard_negative_miner` `3×` nightly Kaggle training) so external API reliance drops safely toward 0%.
    - Real-world user chat corrections are auto-captured by `knowledge/distillation/regression_flywheel.py` into `training_traces` (`regression_correction`, `quality_score=4`) + `dynamic_eval_cases`.
  - **Tier 3 — Cloud Primary Agent LLM + Vision + Groq Failover:**
    - Primary: `gemini-3.5-flash-lite` (`core/agent.py`) with Dynamic Tool Routing (`core/tool_router.py`), Plan-and-Execute loop, Live Progress Tracking (`core/progress_tracker.py`), Photo-to-Workflow (`features/photo_workflows.py`), and Vision-Guided Mobile UI & Screen Reasoning (`features/vision_screen_agent.py`).
    - Fast Fallback: `core/groq_client.py` (`openai/gpt-oss-120b` + `openai/gpt-oss-20b`) on Gemini 503/quota spikes.
  - **Local Voice STT:** `faster-whisper` (`base`, `int8`, `ar`) in `voice/local_stt.py`.
- **Android Companion Relay ($0 Forever):** Firebase Realtime Database (`https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay`) via Short REST GET (`phone/firebase_relay.py` + `phone/firebase_media_sync.py`). ZERO HF URL inside the APK.
- **Secure Login Web Page:** Vercel `https://a3mely-telegram-bot-web-secure-logi.vercel.app` (`web-secure-login/{index.html,logo.png}`).
- **Android Companion App (Current Version: `v48.0`):**
  - Pure Java, Android SDK 34, `minSdk 26`, compiled with `javac -g:none --release 11`, packaged with `d8` + `aapt2`, signed with permanent `a3mely.keystore`.
  - **Permanent Keystore Persistence (v45.0+):** `.github/workflows/build_apk.yml` fetches/saves `ci/a3mely.keystore` inside private HF dataset `moshvvban/a3mely-brain-db` (using `HF_TOKEN` or `KEYSTORE_B64` secret) so EVERY new APK installs in-place over the previous version without uninstalling!
  - **CI Auto-Deploy Chain:** Pushing to `main` runs `build_apk.yml` -> builds & signs `static/a3mely-companion.apk` + `.idsig` + `static/apk_meta.json` -> commits to `main` -> triggers `sync-to-huggingface.yml` via `workflow_run` using `HfApi.upload_folder`.

---

## 2. Complete Directory & Module Map

### `core/` (Bot Entry, Agent, Routing, Persistence, Confirmation, Web Memory, Self-Healing DOM)
- `core/bot.py` — Main Telegram dispatcher (`@dp.message(F.text)`), initializes ALL DB tables & schedulers (including `run_due_autonomous_goals_job` and Dawn `register_episodic_consolidation_job`), intercepts active confirmation-card edits (`try_apply_pending_confirmation_edit`), coalesces split long messages (`coalesce_incoming_text`), stores verbatim long text (`remember_long_user_text`), logs daily behavioral episodes, runs local brain -> cascade/agent.
- `core/agent.py` — Gemini tool-calling agent loop + Confidence Cascade integration, injects `format_recent_web_links_for_agent`, exam `[#id]` context, Proactive Semantic Memory insights (`build_proactive_memory_context`), Last Analyzed Mobile Screen context (`build_vision_screen_context_for_agent`), **Behavioral Persona Rules (`build_persona_rules_prompt_section`)**, runs **Silent Tree-of-Thoughts Critic Loop (`critique_and_refine_output`)** on high-stakes tasks, `LiveProgressTracker`, Plan-and-Execute loop, Photo-to-Workflow prompts, and caches latest uploaded image bytes via `remember_last_screen_image`.
- `core/critic_loop.py` — **Tree-of-Thoughts + Lightweight Critic Loop (`critic_eval_logs`):**
  - Before surfacing high-stakes outputs (job/freelance proposals, client negotiations/formal emails, deep comparative research) or rendering Confirmation Cards (`web_interact` job apply & `send_gmail`), a fast `$0` Groq Critic (`openai/gpt-oss-20b` + deterministic profile/cliché/specificity/persona checks) scores drafts `0..10`.
  - Any draft scoring `< 8.0/10` is silently rewritten in the background using Tree-of-Thoughts strategic angles (`technical_execution_plan`, `roi_and_proof`, `concise_direct_value`) + hard `validate_proposal_against_profile` anti-fabrication re-check until `>= 8/10`, never leaking internal critic scores/tags to Telegram.
  - Successful `<8 -> >=8` refinements automatically feed the LoRA Distillation Flywheel (`capture_critic_refinement` -> `training_traces` `source='critic_refined'`, `q=4` + `crt_*` `dynamic_eval_cases`).
- `core/skills/` — **Voyager-Style Reusable Skill Distillation & Fast Execution (`synthesized_skills`, `skill_execution_runs`):**
  - `core/skills/store.py` — SQLite schema, normalized `$0` lexical/domain matching (`find_matching_skill`), CRUD & run stats.
  - `core/skills/distiller.py` — Auto-distills successful multi-step Agent tool chains (`>= 2` safe steps) into parameterized reusable skills + DOM selectors + safe numeric aggregators (`average_price`, `min_max_price`, `count_items`), and captures golden LoRA traces (`capture_distilled_skill_trace` -> `source='skill_distilled'`, `q=4` + `skl_*` eval cases).
  - `core/skills/executor.py` — Sub-second direct Python replay (`try_execute_matching_skill` wired into `core/agent.py` BEFORE Cloud LLM at `$0` tokens!) + `manage_synthesized_skills` tool (`list`/`inspect`/`delete`).
- `core/speculative_cache.py` — **15-Minute Speculative Execution Cache (`speculative_action_cache` + hot RAM dict):**
  - Triggered in the background (`schedule_speculative_lead_prep`) the moment `features/freelance_radar.py` sends a strong opportunity alert: pre-warms live form DOM selectors, Critic-refines the tailored proposal (`>= 8/10`), runs pre-apply gates, and caches the full Confirmation Card bundle for 15 minutes (`900s`).
  - When the user taps `fr_apply:` or `fr_prop:`, `open_one_tap_apply_card` & `generate_proposal_for_project_id` hit the cache in `<1ms` with ZERO LLM wait and skip redundant Critic re-scoring in `core/action_confirm.py`.
- `core/self_healing_dom.py` — **Self-Healing Web DOM Extractor (`site_dom_patterns`):**
  - Extracts structured items/fields from arbitrary HTML using cached CSS/XPath selectors at `$0` cost.
  - Whenever extraction returns empty or site HTML layout changes, sends a compact HTML skeleton to the LLM **once** to infer new CSS/XPath selectors, saves them to SQLite `site_dom_patterns`, and auto-reheals automatically on future redesigns. Wired into `freelance_radar.py`, `price_watchdog.py`, and `phone/android_tools.py`.
- `core/student_model.py` — Gradual Student LoRA runtime (`off`, `shadow`, `hybrid`, `cascade`, `primary`), confidence/logprob scoring + `<tool_call>` syntax/schema verification, guaranteed `user_persona_rules` preservation even under system-prompt truncation, direct Python tool execution, `student_settings` + `student_eval_logs` telemetry, and automatic escalation handoff into `regression_flywheel`.
- `core/action_confirm.py` — **Sensitive Action Confirmation Gate + Full Preview + Interactive Inline Editing + Self-Healing Web Submission:**
  - Actions gated: `web_interact`, `send_gmail`, `lock_phone`, `focus_lock` (10-min TTL, strict `user_id` isolation in `pending_action_confirmations`).
  - `render_confirmation_preview()` renders **full untruncated** proposals/emails (up to ~3350 chars safely inside Telegram's 4096-char HTML limit), humanized Arabic field labels (ZERO raw CSS selectors like `input[name=...]`), and short clickable HTML links (`mostaql.com/project/1297977`).
  - `build_confirmation_keyboard()` adds `✅ تأكيد وتنفيذ الآن` (`act_ok:<tok>`), `❌ إلغاء` (`act_no:<tok>`), and `✏️ تعديل البيانات` (`act_ed:<tok>`) for `web_interact` & `send_gmail`.
  - Zero-API ($0) inline field editing: `get_editable_fields`, `build_edit_fields_keyboard` (`act_ef:<tok>:<key>`, `act_eb:<tok>`, `act_ec:<tok>`), `start_confirmation_edit_session`, `update_confirmation_field`, `try_apply_pending_confirmation_edit`.
  - `analyze_web_interact_result()` inspects `ACTION_LOG:` + `TEXT:` to detect: `http_error`, `captcha_required`, `login_required`, `site_validation`, `form_not_found`, `submit_not_clicked`, or verified `success`. NEVER lies with `✅` or dumps raw `ACTION_LOG:`/`LINKS:`.
  - `_execute_web_interact_with_self_healing()` (36s timeout): repairs URLs via `sanitize_and_repair_url`, auto-retries canonical ID URL, auto-opens `web_login` on expired session, and **auto-opens pre-filled `web_autofill`** inside `WebPortalActivity` on the phone if CAPTCHA/Cloudflare/background-block occurs!
- `core/web_session_memory.py` — Per-user 2-hour TTL web session, link & verbatim snapshot memory **persisted to SQLite** (`web_session_state`, `web_session_links`, `web_session_read_pages` via Unix epoch timestamps so active sites/links survive server restarts seamlessly; `record_browsed_output`, `score_links_against_query`, `format_recent_web_links_for_agent`, `init_web_session_memory_tables`), plus `humanize_form_field_label`, `build_canonical_short_url`, `sanitize_and_repair_url`, `format_short_display_url`.
- `core/message_coalescer.py` — Buffers rapid multi-part Telegram messages (>4096 chars split by Telegram) into one merged turn, and keeps verbatim long text (`remember_long_user_text`) for lossless multi-page PDF export.
- `core/tool_router.py` — Dynamic domain tool router (`detect_tool_domains`, `filter_tools_for_message`), routes multi-site apply follow-ups, autonomous goals (`manage_autonomous_goals`), mobile screen vision (`analyze_mobile_screen_ui`, auto-enabled on `has_media=True` and screenshot/UI keywords), chat reminders vs phone clock alarms accurately.
- `core/tools.py`, `core/tools_productivity.py`, `core/tools_web_docs.py` — Modular agent tool builders (registers `build_autonomous_goal_agent_tools`, `build_vision_screen_agent_tools`, `send_or_draft_gmail`, `create_pdf_document`, etc.).
- `core/scheduler.py` — APScheduler reminders + background jobs (chat reminders, Nag Alarm `core/nag_alarm.py`, Freelance Radar, Price/Job Watchdogs, Autonomous Goal Agent).
- `core/language_policy.py` — Smart Context-Aware Language Policy & Post-Response Anti-Drift Guard (`resolve_target_language`, `is_unexpected_english_drift`).
- `core/disambiguation.py`, `core/intent_guard.py`, `core/progress_tracker.py`, `core/session_store.py`, `core/security.py`, `core/file_guard.py`, `core/google_workspace.py`, `core/brain_backup.py`, `core/db.py`.

### `knowledge/` (Semantic Memory Graph, FTS5, Distillation & Flywheel)
- `knowledge/semantic_memory_graph.py` — **Semantic Memory & Proactive Associative Graph (`semantic_memory_nodes`, `semantic_memory_edges`):**
  - Combines FTS5 + lightweight local vector embeddings + associative cross-entity linking across chats, uploaded screenshots/PDFs, exams, and URLs.
  - Surfaces proactive contextual reminders automatically (e.g., user sends an exam PDF/screenshot last week and says "أنا خارج مع صحابي بالليل" -> bot proactively connects the two events and warns about tomorrow's exam + offers a 5-point quick review even if never registered on the calendar).
- `knowledge/episodic_consolidation.py` — **Episodic Memory Consolidation ("Nightly Bot Dreams") & User Behavioral Graph (`user_persona_rules`, `daily_episode_buffer`, `episodic_consolidation_runs`):**
  - Captures lightweight daily episodes (chats, local-hour signals, confirmation card edits/cancellations) before rolling chat history expires, then runs a Dawn Cron Job once daily (`03:30 AM` user timezone via APScheduler) combining deterministic behavioral extractors + fast `$0` Groq (`openai/gpt-oss-20b`).
  - Extracts & reinforces durable behavioral rules (e.g., rejecting `<3`-day projects, concise direct formal emails, late-night study habits after 11 PM) into `user_persona_rules`, links them into `semantic_memory_graph`, injects them automatically into BOTH Cloud Agent (`core/agent.py`), Student LoRA (`core/student_model.py`), and Critic Loop (`core/critic_loop.py`), exposes `manage_persona_rules` tool, and feeds strong rules into LoRA distillation (`source='persona_consolidation'`, `q=4`).
- `knowledge/distillation/hard_negative_miner.py` — **Drift Measurement & Hard-Negative Mining for Daily Kaggle LoRA Training:**
  - Classifies traces into `hard_negative` (`3×` weight: LoRA low-confidence `cascade_escalation`, `critic_refined` first-attempt rejections, real `regression_correction`, and complex Egyptian Arabic conditional/double-negation phrases like *"لو كذا محصلش اعمل كذا، غير كده بلاش"*), `high_value` (`2×` weight: `skill_distilled`, `persona_consolidation`, multi-step tools, `q>=4`), `standard`, and `easy_routine` (capped at `<= 25%` of train split to prevent overfitting).
  - Wired into `knowledge/distillation/exporter.py`, mirrored standalone in `training/kaggle/train_a3mely.py`, taught via `synthetic_teacher.py`, and gated by Egyptian double-negation Golden Benchmark cases in `training/eval_suite.py`.
- `knowledge/distillation/regression_flywheel.py` — Captures real-world user corrections, low-confidence cascade escalations (`capture_cascade_escalation`), Critic Loop `<8 -> >=8` refinements (`capture_critic_refinement`), Voyager distilled skills (`capture_distilled_skill_trace`), and consolidated behavioral persona rules (`capture_persona_rule_trace`) into `training_traces` + `dynamic_eval_cases`.
- `knowledge/distillation/owner_train_commands.py` — `/train_status`, `/train_on`, `/student_mode`, and `sm:*` inline buttons (`sm:off`, `sm:shadow`, `sm:hybrid`, `sm:cascade`, `sm:primary`).
- `knowledge/fts_store.py`, `knowledge/style_learner.py`, `knowledge/feedback_trainer.py`, `knowledge/intent_miner.py`, `knowledge/seed_data.py`, `knowledge/text_utils.py`.

### `features/` (Autonomous Goals, Vision UI Reasoning, Radar, Watchdogs, Productivity, PDF, Exams)
- `features/goal_agent.py` — **Autonomous Multi-Step Background Goal Agent (`autonomous_goals`, `autonomous_goal_runs`):**
  - Async goal-driven agent (NOT a dumb cron job): accepts open-ended goals with criteria, budget/rating thresholds, deadline, and fallback summary instructions (e.g., *"راقبلي مشاريع الـ Next.js على مستقل أو أي موقع، أول ما ينزل مشروع ميزانيته فوق 200 دولار وتقييم صاحبه فوق 4.5، اكتبلي عرض مناسب لخبراتي وحضّرهولي في كارت الموافقة، ولو مجاش لحد بكره بالليل ابعتلي ملخص السوق"*).
  - Periodically evaluates live candidates using the 8-gate engine + self-healing DOM extractor, skips weak leads, prepares 1-tap approval cards for strong leads, and delivers a market summary digest at deadline if unmet. Tool: `manage_autonomous_goals`.
- `features/vision_screen_agent.py` — **Vision-Guided Mobile UI & Screen Reasoning (`vision_screen_sessions`):**
  - Bounded LRU image cache (`remember_last_screen_image` / `get_last_screen_image`, max 40 users) fed from `handlers/bot_media_handlers.py` and `core/agent.py`.
  - Calls Gemini Vision (`analyze_screen_image`, tool `analyze_mobile_screen_ui`) grounded in the user's verified Smart Profile (`smart_profile.py`), migrated memory (`memory_migration.py`), communication style (`style_learner.py`), and semantic memory graph.
  - Normalizes interactive UI bounding boxes (`bbox_1000` -> validated `0..1000`, tap `center_xy`, Arabic screen positions like `أعلى اليمين` / `أسفل اليمين`), extracts context & resolution steps, and drafts context-aware replies (e.g., reading a WhatsApp client work chat screenshot and proposing tailored replies matching the user's real past projects & tone).
  - Attaches 1-tap Telegram action buttons (`vis:copy:<sid>:<idx>` -> sends reply directly to phone `clipboard`, `vis:open:<sid>` -> launches detected app via `resolve_app_package` + `open_app`), and injects persisted screen sessions into follow-up turns via `build_vision_screen_context_for_agent`.
- `features/photo_workflows.py` — 5-Pipeline Photo Workflow router (includes Pipeline #5: Vision-Guided UI & Screen Reasoning).
- `features/freelance_radar.py` — Smart 8-Gate **Universal Multi-Site** Radar across ANY platform or custom URL (`mostaql`, `khamsat`, `kafiil`, `nafezly`, `wuzzuf`, `remoteok`, `upwork`, `linkedin`, `indeed`, `fiverr`, arbitrary `custom_urls`, paired-phone fallback, self-healing DOM extraction, 1-tap `fr_apply:` card, optional verified `auto_apply` Autopilot, `manage_freelance_radar`).
- `features/price_watchdog.py` — Condition, Price-Threshold (`target_price`), Keyword/Event (`target_keyword`), and Multi-Job (`watch_mode='job'` + `auto_apply` + paired-phone `web_read` fallback + self-healing DOM) background watchdog across ANY public or logged-in URL.
- `features/job_apply_engine.py` — Permanent 8-gate Job & Freelance Application Intelligence Engine (`Project Matcher`, `Risk Analyzer`, `Skills Profile + Anti-Fabrication Validator`, `Fair Price & Duration Estimator`, `Workflow Read Gate`, `Approval Card Assessment`, `Submission Verification`, SQLite `job_applications` duplicate prevention).
- `features/smart_reactions.py` — Context-aware emoji reactions (NEVER triggers sad reaction on isolated lecture words like `"مشكلة"`).
- `features/pdf_structurer.py`, `features/rich_pdf_maker.py` & `features/pdf_editor.py` — Multi-page WeasyPrint RTL Arabic/English PDF generator + stateful Active PDF session editor (`edit_or_rewrite_recent_pdf` tool: Arabic PDF copy-paste ligature-tolerant surgical section deletion `"شيل الجزء ده"`, chunked full-document Egyptian/personal-style rewriting `"بطريقتي / بالمصري"` without `local_brain` hijack, and anti-stub fallback in `generate_excel_or_pdf_file`).
- `features/exam_coach.py` & `features/exam_reminders.py` — Bilingual exam CRUD (`update_exam_or_quiz`, `delete_exam_or_quiz`) + proactive lead-day reminders (`configure_exam_lead_reminders`) + Semantic Memory Graph indexing.
- Plus: `daily_negotiator.py`, `web_workflows.py`, `med_tracker.py`, `vault.py`, `memory_migration.py`, `smart_profile.py`, `islamic_hub.py` + `islamic_data.py` + `islamic_scheduler.py`, `habits.py`, `pomodoro.py`, `flashcards.py`, `images_to_pdf.py`, `pdf_merger.py`, `doc_exporter.py`, `cv_builder.py`, `price_hunter.py`, `reply_coach.py`, etc.

### `handlers/` (Telegram Callbacks, Media, UI Views)
- `handlers/bot_callbacks.py` — Handles `menu:*`, `profile:*`, `send_apk`/`send_apk_update`, `ics_dl:*`, `kb_vote:*`, `task_done:*`, `rem_cancel:*`, `rem_ack:*`, `rem_snooze:*`, `neg:*`, `disamb:*`, `fr_apply:*`, **Vision Screen callbacks (`vis:copy:*`, `vis:open:*`)**, and Confirmation + Edit callbacks (`act_ok:*`, `act_no:*`, `act_ed:*`, `act_ef:*`, `act_eb:*`, `act_ec:*`).
- `handlers/bot_media_handlers.py` — Handles photos/docs/voice; caches uploaded photo bytes via `remember_last_screen_image` before `run_agent` and indexes uploaded study/document signals into `semantic_memory_graph`.
- `handlers/ui_views.py` — Renders `/tasks`, `/reminders`, `/expenses`, `/google`, `/phone` hub (honest APK state via binary version check).
- `handlers/bot_feature_handlers.py`, `handlers/islamic_habit_handlers.py`.

### `phone/` (Android Bridge, Tools, Smart Fallback, APK Updater)
- `phone/android_bridge.py` — **`LATEST_APK_VERSION = 48`**, Firebase command dispatch (`send_command_to_phone`), APK metadata & binary validation (`get_available_apk_info`, `get_effective_latest_apk_version`).
- `phone/android_tools.py` — All Android agent tools + $0 local Android commands (`browse_website_via_phone` with Social Anti-Ban Guard & self-healing DOM integration, `read_phone_alarms_and_reminders`, `set_phone_native_alarm`, `set_phone_native_timer`, `launch_phone_app_or_action`, `resolve_app_package`, `update_or_install_phone_app`, `control_phone_screen_or_hardware`, `copy_to_phone_clipboard`, `configure_phone_shake_or_find_gps`, `toggle_smart_secretary_mode`).
- `phone/apk_version.py`, `phone/update_notifier.py`, `phone/phone_notes.py`, `phone/smart_fallback.py`, `phone/context_triggers.py`, `phone/firebase_media_sync.py`, `phone/firebase_relay.py`, `phone/smart_routines.py`, `phone/security_camera_tools.py`.

### `android-app/` (Companion APK — `v48.0`)
- `AndroidManifest.xml` — `versionCode="48"`, `versionName="48.0"`. **STRICTLY ZERO `BIND_NOTIFICATION_LISTENER_SERVICE` and ZERO `BIND_ACCESSIBILITY_SERVICE`** (Play Protect clean).
- `src/ai/vora/a3mely/BackgroundWebReader.java` (**v48.0 Engine**) — Stealth Mobile Chrome UA, offscreen `1080x1920` layout, `pollUntilDomReady()` (12×650ms), crash-proof `buildFillAndClickJs`, `AutoConfirmChromeClient`, `SilentClient`.
- `src/ai/vora/a3mely/WebPortalActivity.java` (**v48.0**) — Modes: `"login"`, `"read"`, `"autofill"` (`EXTRA_FIELDS_JSON`, `EXTRA_CLICK_TEXT`).
- `src/ai/vora/a3mely/DeviceExecutor.java`, `BridgeService.java` (`APP_VERSION_CODE = 48`), `MainActivity.java` (`info.put("ver", 48)`), `FloatingVoiceService.java`, `NoteViewerActivity.java`, `PhoneNotesHelper.java`, `ShareReceiverActivity.java`, `A3melyQuickTileService.java`, `VoiceCommandActivity.java`, `ContextTriggerReceiver.java`, `ShakeDetectorHelper.java`, `A3melyDeviceAdminReceiver.java`, `BridgeKeepAliveReceiver.java`, `ActivityLogHelper.java`.

---

## 3. Owner Notes, Product Philosophy & Future Backlog
- **Universal Any-Site Design (CRITICAL User Note):** Never restrict freelance, job, price, or background monitoring features to just Mostaql/Khamsat. Those are examples only — every radar, watchdog, DOM extractor, and autonomous goal must work seamlessly on **any website, job board, store, or custom URL** (public or paired-phone logged-in).
- **Gradual Independence from External APIs:** The strategic goal is driving external API cost/dependency toward 0% via: `$0 Local Brain` -> `Self-Healing Local DOM Cache` -> `Student LoRA (Qwen2.5-7B)` with Confidence Cascade (`>= 85%`) -> nightly `Auto-Regression Flywheel` training from real user corrections & escalated turns.
- **Planned Future APK Upgrade (NOT started yet — keep APK at `v48.0` until explicitly requested):**
  - Upgrade `BackgroundWebReader.java` page extractor to read image `alt` attributes, `aria-label`, and trigger lazy-loaded/dynamic elements on sites like Fiverr so portfolio/gig titles appear by name rather than silent images.
- **Communication Preference:** Reply to the owner in concise, natural Egyptian Arabic; never expose internal developer labels (like `[synthetic_teacher]`, CSS selectors, raw logs, or internal filenames) in the Telegram bot UI.

---

## 4. Strict Invariants & Pitfalls (NEVER Violate!)
1. **4-Place Version Bump Rule (whenever modifying any `.java` or `AndroidManifest.xml`):** Always update ALL 4 places + tests together:
   - `android-app/AndroidManifest.xml` (`versionCode` & `versionName`)
   - `android-app/src/ai/vora/a3mely/BridgeService.java` (`APP_VERSION_CODE`)
   - `android-app/src/ai/vora/a3mely/MainActivity.java` (`info.put("ver", N)`)
   - `phone/android_bridge.py` (`LATEST_APK_VERSION`)
   - `tests/test_evolution.py` (update version assertions in Test 27 & Test 29)
   *(If changes are Python/server-side ONLY, do NOT touch `android-app/` or bump APK version — users don't need a new APK!)*
2. **Play Protect Zero-Risk Rule:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `BIND_ACCESSIBILITY_SERVICE` to `AndroidManifest.xml`.
3. **Java `d8` Build Rule (`build-tools 34.0.0` + Java 21 `--release 11`):** Never use nested anonymous inner classes or generic inner classes (`implements ValueCallback<String>`); always use `private static class` for listeners and Java lambdas (`val -> ...`) for `ValueCallback<String>`.
4. **Java Brace/Paren Audit Rule:** `tests/test_evolution.py` checks `count("{") == count("}")` and `count("(") == count(")")` on `BackgroundWebReader.java`, `WebPortalActivity.java`, `DeviceExecutor.java`, etc. Avoid unbalanced literal braces/parens inside string literals or comments.
5. **User-Facing Cleanliness Rule:** Never expose CSS selectors (`input[name=...]`), raw `ACTION_LOG:`/`LINKS:` logs, internal dataset tags (`[synthetic_teacher]`), technical jargon (`AES-256-GCM`, `Gemini`, `API`, `FTS5`), or false `✅` messages when an action failed. Always show full untruncated proposal/email text + short clickable links + `✏️ تعديل البيانات` button in confirmation cards.
6. **Social Anti-Ban Rule:** Never allow automated `browse_website_via_phone(mode="edit")` on Facebook/Instagram/TikTok/X/Snapchat; route to safe in-app search (`facebook_people` / `app_search`).
7. **DB & Router Sync Rule:** Initialize every SQLite table in BOTH `app.py` and `core/bot.py`. Keep `try_apply_pending_confirmation_edit` at the top of `handle_text` BEFORE message coalescing & local brain.
8. **Zero Cost & 100% Private Rule:** Keep GitHub repo, HF Space, HF Dataset, HF LoRA model, and Kaggle trainer private; zero paid APIs/relays.
9. **Build Workflow Rule:** `.github/workflows/build_apk.yml` uses `actions/setup-python@v5` before `pip install huggingface_hub` (required on Ubuntu 24.04 PEP 668) to persist `ci/a3mely.keystore` in `moshvvban/a3mely-brain-db`.

---

## 5. Verification & Deploy Commands
- **Python Syntax & Full Automated Suite (61/61 tests with real SQLite + Java/XML/CI audits):**
  ```bash
  python3 -m compileall -q app.py core features phone handlers voice knowledge training tests && python3 -m unittest tests/test_evolution.py -v
  ```
- **Deploy from Codespace / Local Git:**
  ```bash
  env -u GITHUB_TOKEN git push origin main
  ```
  *(GitHub Actions automatically builds & signs the APK when `android-app/` changes, commits `static/a3mely-companion.apk`, and triggers `sync-to-huggingface.yml` to update the live HF Space.)*
