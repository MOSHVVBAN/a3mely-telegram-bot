# A3MELY | اعملي — Complete Project Handoff & AI Context (Single Source of Truth)

> **READ THIS FIRST:** Every file path, version number, callback prefix, Android action name, and invariant below reflects the **exact live codebase (v48.0, 50/50 unit tests passing)**. Never guess flat paths like `bot.py` or `db.py` — the codebase is organized into modular packages: `core/`, `features/`, `handlers/`, `phone/`, `voice/`, `knowledge/`, `training/`, `web-secure-login/`, `android-app/`, `.github/workflows/`, `tests/`.

---

## 1. Project Identity & Infrastructure
- **Bot & App Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — developed by **VORA** (founder: **Mohamed**, Portfolio: `https://vora-portfolio.vercel.app`, WhatsApp: `https://wa.me/201098290657`).
- **Production Host:** Hugging Face Spaces `moshvvban/a3mely-bot` (**100% PRIVATE**, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
- **GitHub Repo:** `MOSHVVBAN/a3mely-telegram-bot` (**100% PRIVATE** — push from Codespace with `env -u GITHUB_TOKEN git push origin main`).
- **Database & Backup:** Async SQLite (`a3mely.db`, WAL mode) via `core/db.py`, backed up to Private HF Dataset `moshvvban/a3mely-brain-db` (`core/brain_backup.py`: restores on startup, syncs every ~4m, and immediately on phone pairing, `/train_on`, & `/student_mode`).
  - **SQLite Tables (MUST be initialized in BOTH `app.py` AND `core/bot.py`):** core tables + `pending_action_confirmations`, `user_sessions`, `deferred_phone_commands`, `phone_context_triggers`, `scheduled_web_workflows`, `apk_chat_messages`, `user_exam_prefs`, `job_applications`, `student_settings`, `student_eval_logs`, `web_session_state`, `web_session_links`, `web_session_read_pages`, `dynamic_eval_cases`, `freelance_radar_subs`, `freelance_radar_items`, `web_watchdogs`.
- **AI Stack:**
  - **$0 Local Brain & Compound Scheduling:** `core/local_brain.py` + `core/local_brain_helpers.py` + `core/alarm_parser.py` + `core/intent_guard.py` (runs BEFORE cloud LLMs; `parse_compound_reminders()` & `try_compound_local_reminders()` schedule conversational & multi-clause timed reminders at `$0` API even during 503 spikes, while `requires_ai_reasoning()` preserves conditional/cross-entity prompts for AI).
  - **Primary Agent LLM:** `gemini-3.5-flash-lite` (`core/agent.py`) with Dynamic Tool Routing (`core/tool_router.py`), Plan-and-Execute compound loop, Live Progress Tracking (`core/progress_tracker.py`), and Photo-to-Workflow (`features/photo_workflows.py`).
  - **Groq Fast Engine:** `core/groq_client.py` (`openai/gpt-oss-120b` + `openai/gpt-oss-20b`).
  - **Trained Student LoRA Model + Auto-Regression Flywheel:** Private HF Repo `moshvvban/a3mely-qwen2.5-7b-lora` (`core/student_model.py`, Qwen2.5-7B-Instruct QLoRA, auto-trained daily via `.github/workflows/auto_train_a3mely.yml` -> Kaggle GPU `moshvvban/a3mely-auto-trainer`, gated by `training/eval_suite.py`, controllable live via `/student_mode <off|shadow|hybrid|primary>` with direct Python `<tool_call>` execution & `student_eval_logs` telemetry; real-world user corrections auto-captured by `knowledge/distillation/regression_flywheel.py` into `training_traces` (`regression_correction`, `quality_score=4`) + `dynamic_eval_cases` regression gates).
  - **Local Voice STT:** `faster-whisper` (`base`, `int8`, `ar`) in `voice/local_stt.py`.
- **Android Companion Relay ($0 Forever):** Firebase Realtime Database (`https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay`) via Short REST GET (`phone/firebase_relay.py` + `phone/firebase_media_sync.py`). ZERO HF URL inside the APK.
- **Secure Login Web Page:** Vercel `https://a3mely-telegram-bot-web-secure-logi.vercel.app` (`web-secure-login/{index.html,logo.png}`).
- **Android Companion App (Current Version: `v48.0`):**
  - Pure Java, Android SDK 34, `minSdk 26`, compiled with `javac -g:none --release 11`, packaged with `d8` + `aapt2`, signed with permanent `a3mely.keystore`.
  - **Permanent Keystore Persistence (v45.0+):** `.github/workflows/build_apk.yml` fetches/saves `ci/a3mely.keystore` inside private HF dataset `moshvvban/a3mely-brain-db` (using `HF_TOKEN` or `KEYSTORE_B64` secret) so EVERY new APK installs in-place over the previous version without uninstalling!
  - **CI Auto-Deploy Chain:** Pushing to `main` runs `build_apk.yml` -> builds & signs `static/a3mely-companion.apk` + `.idsig` + `static/apk_meta.json` -> commits to `main` -> triggers `sync-to-huggingface.yml` via `workflow_run` using `HfApi.upload_folder`.

---

## 2. Complete Directory & Module Map

### `core/` (Bot Entry, Agent, Routing, Persistence, Confirmation, Web Memory)
- `core/bot.py` — Main Telegram dispatcher (`@dp.message(F.text)`), initializes DB tables & schedulers, intercepts active confirmation-card edits (`try_apply_pending_confirmation_edit`), coalesces split long messages (`coalesce_incoming_text`), stores verbatim long text (`remember_long_user_text`), runs local brain -> agent.
- `core/agent.py` — Gemini tool-calling agent loop, injects `format_recent_web_links_for_agent` (real discovered URLs for multi-site apply), exam `[#id]` context, `LiveProgressTracker`, Plan-and-Execute loop, Photo-to-Workflow prompts.
- `core/action_confirm.py` — **Sensitive Action Confirmation Gate + Full Preview + Interactive Inline Editing + Self-Healing Web Submission:**
  - Actions gated: `web_interact`, `send_gmail`, `lock_phone`, `focus_lock` (10-min TTL, strict `user_id` isolation in `pending_action_confirmations`).
  - `render_confirmation_preview()` renders **full untruncated** proposals/emails (up to ~3350 chars safely inside Telegram's 4096-char HTML limit), humanized Arabic field labels (ZERO raw CSS selectors like `input[name=...]`), and short clickable HTML links (`mostaql.com/project/1297977`).
  - `build_confirmation_keyboard()` adds `✅ تأكيد وتنفيذ الآن` (`act_ok:<tok>`), `❌ إلغاء` (`act_no:<tok>`), and `✏️ تعديل البيانات` (`act_ed:<tok>`) for `web_interact` & `send_gmail`.
  - Zero-API ($0) inline field editing: `get_editable_fields`, `build_edit_fields_keyboard` (`act_ef:<tok>:<key>`, `act_eb:<tok>`, `act_ec:<tok>`), `start_confirmation_edit_session`, `update_confirmation_field`, `try_apply_pending_confirmation_edit`.
  - `analyze_web_interact_result()` inspects `ACTION_LOG:` + `TEXT:` to detect: `http_error` (`400`/`403`/`404`/`419`/`500`/`502`/`503`), `captcha_required` (`CAPTCHA_DETECTED` / Cloudflare / reCAPTCHA), `login_required`, `site_validation`, `form_not_found`, `submit_not_clicked`, or verified `success`. NEVER lies with `✅` or dumps raw `ACTION_LOG:`/`LINKS:`.
  - `_execute_web_interact_with_self_healing()` (36s timeout): repairs URLs via `sanitize_and_repair_url`, auto-retries canonical ID URL on `400`/`404`/empty log/slug timeout, auto-opens `web_login` on expired session, and **auto-opens pre-filled `web_autofill`** inside `WebPortalActivity` on the phone if CAPTCHA/Cloudflare/background-block occurs!
- `core/web_session_memory.py` — Per-user 2-hour TTL web session, link & verbatim snapshot memory **persisted to SQLite** (`web_session_state`, `web_session_links`, `web_session_read_pages` via Unix epoch timestamps so active sites/links survive server restarts seamlessly; `record_browsed_output`, `score_links_against_query`, `format_recent_web_links_for_agent`, `init_web_session_memory_tables`), plus:
  - `humanize_form_field_label(selector)` -> clean Arabic labels (`القيمة / الميزانية`, `مدة التنفيذ (بالأيام)`, `تفاصيل العرض`, etc.).
  - `build_canonical_short_url(url)` -> converts `/project/1297704-%D9%85...` to `https://mostaql.com/project/1297704`.
  - `sanitize_and_repair_url(raw_url, user_id)` -> fixes corrupted/truncated percent-encoding (e.g. `%D8%R`) and resolves back to cached valid URLs by domain + numeric ID.
  - `format_short_display_url(url)` -> short clean display label (`mostaql.com/project/1297704`).
- `core/message_coalescer.py` — Buffers rapid multi-part Telegram messages (when Telegram splits long pasted lectures >4096 chars into multiple chunks) into one merged turn, and keeps verbatim long text (`remember_long_user_text`) for lossless multi-page PDF export.
- `core/tool_router.py` — Dynamic domain tool router (`detect_tool_domains`, `filter_tools_for_message`), routes multi-site apply follow-ups (`قدملي علي ده`, `ابعت عرض`) to `browse_website_via_phone`, routes chat reminders vs phone clock alarms accurately.
- `core/tools.py`, `core/tools_productivity.py`, `core/tools_web_docs.py` — Modular agent tool builders (`send_or_draft_gmail` uses shared `render_confirmation_preview`, `create_pdf_document` preserves full multi-page text, chat reminders vs native phone clock alarms clearly separated).
- `core/scheduler.py` — APScheduler reminders (fires directly in Telegram chat when user asks "فكرني في الشات الساعة 10", with timezone-safe Cairo scheduling + Nag Alarm support in `core/nag_alarm.py`).
- `core/language_policy.py` — Smart Context-Aware Language Policy & Post-Response Anti-Drift Guard (`resolve_target_language`, `is_unexpected_english_drift`): defaults normal Arabic chat (even with English tech names/URLs/tool outputs) to natural Arabic, answers English exams/quizzes in exam-ready English unless `"اشرح بالعربي"` is requested, and rewrites accidental English drift into Arabic before sending.
- `core/disambiguation.py`, `core/intent_guard.py`, `core/progress_tracker.py`, `core/session_store.py`, `core/security.py`, `core/file_guard.py`, `core/google_workspace.py`, `core/brain_backup.py`, `core/db.py`.

### `handlers/` (Telegram Callbacks, Media, UI Views)
- `handlers/bot_callbacks.py` — Handles `menu:*`, `profile:*`, `send_apk`/`send_apk_update`, `ics_dl:*`, `kb_vote:*`, `task_done:*`, `rem_cancel:*`, `rem_ack:*`, `rem_snooze:*`, `neg:*`, `disamb:*`, and Confirmation + Edit callbacks:
  - `act_ok:<tok>` (renders result with `parse_mode="HTML"`, `disable_web_page_preview=True`)
  - `act_no:<tok>` (cancels & clears edit session)
  - `act_ed:<tok>` (opens field-picker buttons)
  - `act_ef:<tok>:<key>` (starts edit session & shows 1-tap copyable `<pre>` current value for long fields)
  - `act_eb:<tok>` (returns to Confirm/Edit/Cancel buttons)
  - `act_ec:<tok>` (cancels active edit session)
- `handlers/ui_views.py` — Renders `/tasks`, `/reminders`, `/expenses`, `/google`, `/phone` hub (honest APK state via binary version check).
- `handlers/bot_feature_handlers.py`, `handlers/islamic_habit_handlers.py`, `handlers/bot_media_handlers.py`.

### `phone/` (Android Bridge, Tools, Smart Fallback, APK Updater)
- `phone/android_bridge.py` — **`LATEST_APK_VERSION = 48`**, Firebase command dispatch (`send_command_to_phone`), APK metadata & binary validation (`get_available_apk_info`, `get_effective_latest_apk_version`).
- `phone/android_tools.py` — All Android agent tools + $0 local Android commands:
  - `browse_website_via_phone(url, mode, fields_json, submit_button_text, find_text)`:
    - `mode="read"` repairs URL, reads silently, caches links in `web_session_memory`, surfaces `MATCHED_LINKS:` (short canonical URLs for Arabic slugs).
    - `mode="edit"` enforces **Social Anti-Ban Guard** (`_SOCIAL_ANTI_BAN_DOMAINS`: blocks automated actions on Facebook/Instagram/TikTok/X/Snapchat with `ANTI_BAN_BLOCKED`), renders full confirmation card via `render_confirmation_preview`, and awaits 1-tap Confirm/Edit.
    - `mode="login"` / `mode="logout"`.
  - `read_phone_alarms_and_reminders` (`get_alarms`), `set_phone_native_alarm` (with `set_alarm_with_smart_fallback`), `set_phone_native_timer`, `launch_phone_app_or_action` (universal app aliases + `app_search` including safe `facebook_people`), `update_or_install_phone_app`, `control_phone_screen_or_hardware`, `copy_to_phone_clipboard`, `configure_phone_shake_or_find_gps`, `toggle_smart_secretary_mode`.
- `phone/apk_version.py` — Zero-dependency binary AXML `versionCode` reader.
- `phone/update_notifier.py` — Silent `apk_chat_messages` cleanup of old APK files & stale `/phone` cards (`sync_phone_hub_chat_state`, `cleanup_old_apk_chat_messages`).
- `phone/phone_notes.py`, `phone/smart_fallback.py`, `phone/context_triggers.py`, `phone/firebase_media_sync.py`, `phone/firebase_relay.py`, `phone/smart_routines.py`, `phone/security_camera_tools.py`.

### `features/` (Productivity, PDF, Smart Reactions, Exam Coach, Workflows)
- `features/smart_reactions.py` — Context-aware emoji reactions (evaluates full situational intent, NEVER triggers sad reaction on isolated lecture words like `"مشكلة"`).
- `features/pdf_structurer.py` & `features/rich_pdf_maker.py` — Multi-page WeasyPrint RTL Arabic/English PDF generator preserving 100% of long verbatim pasted lectures without dropping sections.
- `features/exam_coach.py` & `features/exam_reminders.py` — Bilingual exam CRUD (`update_exam_or_quiz`, `delete_exam_or_quiz`) + proactive lead-day reminders (`configure_exam_lead_reminders`).
- `features/job_apply_engine.py` — Permanent 8-gate Job & Freelance Application Intelligence Engine (`Project Matcher`, `Risk Analyzer`, `Skills Profile + Anti-Fabrication Validator`, `Fair Price & Duration Estimator`, `Workflow Read Gate`, `Approval Card Assessment`, `Submission Verification`, and SQLite-backed cross-chat `Duplicate Prevention` in `job_applications`).
- `features/freelance_radar.py` — Smart 8-Gate Universal Multi-Site Radar across ANY platform or custom URL (`mostaql`, `khamsat`, `kafiil`, `nafezly`, `wuzzuf`, `remoteok`, `upwork`, `linkedin`, `indeed`, `fiverr`, `custom_urls`, paired-phone fallback, 1-tap `fr_apply:` card, optional verified `auto_apply` Autopilot, `manage_freelance_radar`).
- `features/price_watchdog.py` — Condition, Price-Threshold (`target_price`), Keyword/Event (`target_keyword`), and Multi-Job (`watch_mode='job'` + `auto_apply` + paired-phone `web_read` fallback) background watchdog across ANY public or logged-in URL.
- Plus: `daily_negotiator.py`, `web_workflows.py`, `photo_workflows.py`, `med_tracker.py`, `vault.py`, `memory_migration.py`, `smart_profile.py`, `islamic_hub.py` + `islamic_data.py` + `islamic_scheduler.py`, `habits.py`, `pomodoro.py`, `flashcards.py`, `images_to_pdf.py`, `pdf_merger.py`, `doc_exporter.py`, `cv_builder.py`, `price_hunter.py`, etc.

### `android-app/` (Companion APK — `v48.0`)
- `AndroidManifest.xml` — `versionCode="48"`, `versionName="48.0"`. **STRICTLY ZERO `BIND_NOTIFICATION_LISTENER_SERVICE` and ZERO `BIND_ACCESSIBILITY_SERVICE`** (Play Protect clean).
- `src/ai/vora/a3mely/BackgroundWebReader.java` (**v48.0 Engine**):
  - `configureStealthSettings(WebView)`: clean Mobile Chrome UA (strips `; wv` & `Version/4.0 `), wide viewport, DOM storage, third-party cookies, mixed content compatibility.
  - Offscreen `1080x1920` `measure` + `layout` so responsive/Bootstrap/React/Vue forms & submit buttons have real dimensions (`offsetParent !== null`).
  - `pollUntilDomReady()`: polls DOM readiness up to 12×650ms (handles 301/302 redirects, Cloudflare interstitials, SPA hydration).
  - `buildFillAndClickJs(fieldsJson, clickText, autoClick)`: crash-proof `JSON.parse(JSONObject.quote(safeFields))` (immune to Arabic/newlines/quotes), supports native HTML, React/Vue native setter, jQuery, TinyMCE, CKEditor, Quill/contenteditable, prefers visible form submit buttons + `form.requestSubmit()`, and emits `CAPTCHA_DETECTED` when reCAPTCHA/Turnstile/hCaptcha is present.
  - `AutoConfirmChromeClient` auto-accepts JS alerts/confirms; `SilentClient` keeps all redirects inside WebView (`shouldOverrideUrlLoading -> false`), captures HTTP/network errors, and handles post-submit navigation reloads without dropping `evaluateJavascript`.
- `src/ai/vora/a3mely/WebPortalActivity.java` (**v48.0**):
  - Modes: `"login"` (private cookie login + `web_login_done` inbox callback), `"read"`, and **`"autofill"`** (`EXTRA_FIELDS_JSON`, `EXTRA_CLICK_TEXT`) — opens the target page with shared cookies and runs `BackgroundWebReader.buildFillAndClickJs(..., false)` to pre-fill every form field automatically so the user completes CAPTCHA/Submit with 1 tap!
- `src/ai/vora/a3mely/DeviceExecutor.java` — Executes `set_alarm`, `get_alarms` (Play-Protect-safe `AlarmManager.getNextAlarmClock()`), `web_login`, `web_read`, `web_interact` (`28L`s timeout), **`web_autofill`**, `web_logout`, `set_timer`, `flashlight`, `ringer`, `find_phone`, `locate_phone`, `lock_phone`, `focus_lock`, `focus_unlock`, `secretary`, `open_app` (returns `NOT_INSTALLED:` instead of hijacking Play Store), `intent_action` (universal `app_search`, `facebook_people`, `whatsapp`, `email`, `sms`, `calendar`), `save_note`, `open_note`, `clipboard`, `shake_config`, `status`.
- `src/ai/vora/a3mely/BridgeService.java` — `APP_VERSION_CODE = 48`, Adaptive Polling (2.2s/10s/20s), timed WakeLock, `ContextTriggerReceiver`, Focus Lock 5× Volume Emergency Peek.
- `src/ai/vora/a3mely/MainActivity.java` — `info.put("ver", 48)`, pairing, optional permissions, Floating Voice Bubble toggle, 1-tap disconnect & wipe.
- `src/ai/vora/a3mely/FloatingVoiceService.java` — Sleek custom-drawn vector mic bubble with hold/drag-to-dismiss bottom `×` drop zone + muted voice earcons.
- Other Java components: `NoteViewerActivity.java`, `PhoneNotesHelper.java`, `ShareReceiverActivity.java`, `A3melyQuickTileService.java`, `VoiceCommandActivity.java`, `ContextTriggerReceiver.java`, `ShakeDetectorHelper.java`, `A3melyDeviceAdminReceiver.java`, `BridgeKeepAliveReceiver.java`, `ActivityLogHelper.java`.

---

## 3. Strict Invariants & Pitfalls (NEVER Violate!)
1. **4-Place Version Bump Rule (whenever modifying any `.java` or `AndroidManifest.xml`):** Always update ALL 4 places + tests together:
   - `android-app/AndroidManifest.xml` (`versionCode` & `versionName`)
   - `android-app/src/ai/vora/a3mely/BridgeService.java` (`APP_VERSION_CODE`)
   - `android-app/src/ai/vora/a3mely/MainActivity.java` (`info.put("ver", N)`)
   - `phone/android_bridge.py` (`LATEST_APK_VERSION`)
   - `tests/test_evolution.py` (update version assertions in Test 27 & Test 29)
   *(If changes are Python/server-side ONLY, do NOT bump APK version — users don't need a new APK!)*
2. **Play Protect Zero-Risk Rule:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `BIND_ACCESSIBILITY_SERVICE` to `AndroidManifest.xml`.
3. **Java `d8` Build Rule (`build-tools 34.0.0` + Java 21 `--release 11`):** Never use nested anonymous inner classes or generic inner classes (`implements ValueCallback<String>`); always use `private static class` for listeners and Java lambdas (`val -> ...`) for `ValueCallback<String>`.
4. **Java Brace/Paren Audit Rule:** `tests/test_evolution.py` checks `count("{") == count("}")` and `count("(") == count(")")` on `BackgroundWebReader.java`, `WebPortalActivity.java`, `DeviceExecutor.java`, etc. Avoid unbalanced literal braces/parens inside string literals or comments.
5. **User-Facing Cleanliness Rule:** Never expose CSS selectors (`input[name=...]`), raw `ACTION_LOG:`/`LINKS:` logs, technical jargon (`AES-256-GCM`, `Gemini`, `API`, `FTS5`), or false `✅` messages when an action failed. Always show full untruncated proposal/email text + short clickable links + `✏️ تعديل البيانات` button in confirmation cards.
6. **Social Anti-Ban Rule:** Never allow automated `browse_website_via_phone(mode="edit")` on Facebook/Instagram/TikTok/X/Snapchat; route to safe in-app search (`facebook_people` / `app_search`).
7. **DB & Router Sync Rule:** Initialize every SQLite table in BOTH `app.py` and `core/bot.py`. Keep `try_apply_pending_confirmation_edit` at the top of `handle_text` BEFORE message coalescing & local brain.
8. **Zero Cost & 100% Private Rule:** Keep GitHub repo, HF Space, HF Dataset, HF LoRA model, and Kaggle trainer private; zero paid APIs/relays.
9. **Build Workflow Rule:** `.github/workflows/build_apk.yml` uses `actions/setup-python@v5` before `pip install huggingface_hub` (required on Ubuntu 24.04 PEP 668) to persist `ci/a3mely.keystore` in `moshvvban/a3mely-brain-db`.

---

## 4. Verification & Deploy Commands
- **Python Syntax & Full Automated Suite (50/50 tests with real SQLite + Java/XML/CI audits):**
  ```bash
  python3 -m compileall -q app.py core features phone handlers voice knowledge training tests && python3 -m unittest tests/test_evolution.py -v
  ```
- **Deploy from Codespace / Local Git:**
  ```bash
  env -u GITHUB_TOKEN git push origin main
  ```
  *(GitHub Actions automatically builds & signs the APK when `android-app/` changes, commits `static/a3mely-companion.apk`, and triggers `sync-to-huggingface.yml` to update the live HF Space.)*
