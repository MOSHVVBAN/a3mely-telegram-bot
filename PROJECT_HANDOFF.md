# A3MELY | اعملي — Complete Project Handoff & AI Context (Single Source of Truth)

> **READ THIS FIRST:** Every file path, import path, model name, and command below reflects the **exact live codebase**. Never guess flat paths like `bot.py` or `db.py` — the project is organized into clean packages (`core/`, `features/`, `phone/`, `handlers/`, `voice/`, `knowledge/`, `web-secure-login/`, `android-app/`).

---

## 1. Project Overview & Purpose
- **Bot & App Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — an AI-powered personal productivity & Android automation agent developed by **VORA** (founder: **Mohamed**, Portfolio: `https://vora-portfolio.vercel.app`, WhatsApp: `https://wa.me/201098290657`).
- **Mission:** Understand natural Arabic/English requests, plan & execute multi-step real-world tasks across Telegram, web portals, and the user's Android phone — prioritizing $0 local execution, privacy, user confirmation for sensitive actions, and reliable fallback recovery.

---

## 2. Current Architecture & Technologies
- **Workspace Path:** `/workspaces/portfolio/instinct-bot`
- **Production Host:** Hugging Face Spaces (`moshvvban/a3mely-bot`, **100% PRIVATE**, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
- **GitHub Repo:** `MOSHVVBAN/a3mely-telegram-bot` (**100% PRIVATE** — ALWAYS push with `env -u GITHUB_TOKEN git push origin main` so `gh`'s stored user token is used instead of Codespace's limited `GITHUB_TOKEN`).
- **Database:** Async SQLite (`a3mely.db`, WAL mode) via `core/db.py`, backed up to Private HF Dataset `moshvvban/a3mely-brain-db` (`core/brain_backup.py` restores on startup, syncs every ~4 minutes, and syncs immediately on phone pairing & `/train_on`).
  - **New Evolution SQLite Tables (initialized in BOTH `app.py` and `core/bot.py`):** `pending_action_confirmations`, `user_sessions`, `deferred_phone_commands`, `phone_context_triggers`, `scheduled_web_workflows`.
- **AI Models & $0 Local Brain:**
  - **Zero-API Local Brain:** `core/local_brain.py` always runs BEFORE cloud LLMs ($0 API).
  - **Primary Agent LLM:** `gemini-3.5-flash-lite` (`core/agent.py`), now paired with Dynamic Tool Routing (`core/tool_router.py`), Plan-and-Execute loop for compound intents, Live Progress Tracking, and Photo-to-Workflow pipelines.
  - **Groq Fast Text/Markdown Engine:** `core/groq_client.py` (`openai/gpt-oss-120b` + `openai/gpt-oss-20b`).
  - **Trained Student LoRA Model:** Private HF Repo `moshvvban/a3mely-qwen2.5-7b-lora` (`core/student_model.py`, Qwen2.5-7B-Instruct QLoRA, auto-trained daily at 03:00 AM Cairo via GitHub Actions -> Kaggle GPU T4 x2 `moshvvban/a3mely-auto-trainer`, **100% PRIVATE**).
  - **Local Voice STT:** `faster-whisper` (`base`, `device="cpu"`, `compute_type="int8"`, `cpu_threads=4`, `language="ar"`) in `voice/local_stt.py`.
- **Android Companion Relay ($0 Forever):** Firebase Realtime Database (`https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay`) using Short REST GET (scales to 1,000+ devices on $0 Spark tier; ZERO HF URL inside the APK). Firebase Rules cover `pair_codes` (6-digit), `devices` (token len >= 20), and `secure_login`.
- **Android Companion App:** Pure Java, Android SDK 34, `minSdk 26`, built with `javac -g:none --release 11`, signed with `a3mely.keystore`.
  - **Source Version:** **v43.0** (`LATEST_APK_VERSION = 43`, `versionCode="43"`, `versionName="43.0"` — 100% Play Protect Enhanced Fraud Protection clean: ZERO `BIND_NOTIFICATION_LISTENER_SERVICE`, ZERO `BIND_ACCESSIBILITY_SERVICE`; sleek custom-drawn vector floating mic with hold/drag-to-dismiss bottom `×` target + muted voice earcons, real phone Notes app integration, universal multi-app `app_search` / `email` / `sms` / `calendar` intents, and zero-overhead event-driven `/phone` card & APK chat cleanup).
  - **Current Signed Binary in `static/a3mely-companion.apk` + `static/apk_meta.json`:** Rebuilt & signed automatically via GitHub Actions on push to `main`, then synced atomically to Hugging Face via `workflow_run`.
- **Secure Login Web Page:** Deployed on Vercel at `https://a3mely-telegram-bot-web-secure-logi.vercel.app` (source in `web-secure-login/{index.html,logo.png}`).
- **Python Environment (Production/Codespace):** `/workspaces/portfolio/instinct-bot/.venv/bin/python`.

---

## 3. Existing Implemented Features (Preserved Intact)
- **Core Productivity & Knowledge:** Tasks, Reminders/Nag Alarms, Daily Briefing, Expenses, Personal Memory, Learned Shortcuts, FTS5 Knowledge Base, Exam Coach, Study Planner, Quiz Maker, Flashcards, Habit Tracker (+ streaks), Pomodoro Timer (SQLite-backed + Android `focus_lock`).
- **Documents & Media Tools:** Rich WeasyPrint RTL PDFs, ATS CV Builder, Formal Letters, Excel/PDF export, Images-to-PDF, PDF Merger, Format Converter, File Compressor, Doc Scanner, Image OCR, QR Maker, Avatar Maker, Password Tools, Video Downloader (`yt-dlp`), Video Montage/Trim, Translator, Weather, Egypt Directory, Gold/Currency, Fridge Chef, Reply Coach, Bills Splitter, Smart Summarizer, Price Hunter, Price Watchdog, Personal Vault, Medication Tracker.
- **Islamic Hub:** Prayer Times (12h Arabic, country selector, auto Adhan alerts), Morning/Evening Azkar windows, interactive Tasbeeh deck (1..33), Hadith, Quran.
- **Google Workspace & Web:** OAuth2 Calendar/Google Meet, Gmail unread summary & compose/send, Zero-Knowledge AES-256-GCM Secure Login Vault, invisible phone `BackgroundWebReader` (`read`, `edit`, `login`, `logout`).
- **Android Phone Control & Security:** Native Alarms/Timers, Screen/Volume/DND/Flashlight/Clipboard/App Launch, Shake-to-Action, GPS Find My Phone, Remote Safety Selfie (with privacy confirmation), Anti-Theft (`onPasswordFailed` only), Focus Lock (5x Volume emergency peek), Activity Log, 1-Tap Disconnect & Wipe.
- **Security Guards:** `core/security.py` (prompt-injection/SQLi/secret redaction) & `core/file_guard.py` (magic bytes, extension blocklist, decompression bomb guard).

---

## 4. New Approved Features & Current Status

| Feature | Phase | Status | Key Modules |
|---|---|---|---|
| **Dynamic Tool Routing** | Phase 1 | ✅ Implemented & Unit-Tested | `core/tool_router.py`, `core/tools.py`, `core/agent.py` |
| **Action Confirmation & Undo Gate** (`web_interact`, `send_gmail`, `lock_phone`, `focus_lock`) | Phase 1 | ✅ Implemented & Unit-Tested | `core/action_confirm.py`, `core/tools.py`, `phone/android_tools.py`, `handlers/bot_callbacks.py` |
| **Unified Multi-Step Live Progress Updates** (`edit_text`) | Phase 1 | ✅ Implemented & Unit-Tested | `core/progress_tracker.py`, `core/agent.py`, `core/tools.py` |
| **Explicit Plan-and-Execute Loop** (compound intents) | Phase 1 | ✅ Implemented (Prompt + Loop) | `core/agent.py` |
| **Smart Disambiguation** (memory-backed quick inline buttons) | Phase 1 | ✅ Implemented & Unit-Tested | `core/disambiguation.py`, `core/local_brain.py`, `handlers/bot_callbacks.py` |
| **Smart Error Recovery & Offline Alarm Fallback + Deferred Queue** | Phase 2 | ✅ Implemented & Unit-Tested | `phone/smart_fallback.py`, `core/tools.py`, `phone/android_tools.py`, `core/local_brain.py`, `phone/firebase_media_sync.py` |
| **Photo-to-Workflow Structured Visual Pipelines** (prescriptions, schedules, bills, cards) | Phase 2 | ✅ Implemented & Unit-Tested | `features/photo_workflows.py`, `features/med_tracker.py`, `features/vault.py`, `core/agent.py`, `core/tools.py` |
| **Proactive Daily Negotiator** (21:30 Cairo 1-tap task reschedule + alarm) | Phase 2 | ✅ Implemented & Unit-Tested | `features/daily_negotiator.py`, `handlers/bot_callbacks.py`, `app.py`, `core/bot.py` |
| **Scheduled Personal Web-Agent Workflows** (phone IP/cookies daily checks) | Phase 2 | ✅ Implemented & Unit-Tested | `features/web_workflows.py`, `core/local_brain.py`, `core/tools.py`, `app.py`, `core/bot.py` |
| **SQLite Session Persistence** (Flashcards, Images-to-PDF, PDF Merger) | Phase 2 | ✅ Implemented & Unit-Tested | `core/session_store.py`, `features/flashcards.py`, `features/images_to_pdf.py`, `features/pdf_merger.py` |
| **Dead Code Cleanup** (removed `FinanceAndFocusService.java` + aligned docstring) | Phase 3 | ✅ Completed | Deleted `FinanceAndFocusService.java`, updated `phone/android_tools.py` |
| **Adaptive Polling + Timed WakeLock** (2.2s active / 10s idle / 20s deep idle) | Phase 3 | ⚠️ Source Implemented (APK rebuild pending) | `android-app/src/ai/vora/a3mely/BridgeService.java` |
| **Android Share-Sheet (`ACTION_SEND`) & Quick Settings Tile** | Phase 3 | ⚠️ Source Implemented (APK rebuild pending) | `ShareReceiverActivity.java`, `A3melyQuickTileService.java`, `AndroidManifest.xml`, `phone/firebase_media_sync.py` |
| **Smart Context Triggers** (Battery/Charging/Wi-Fi zero-sensitive-permission triggers) | Phase 3 | ⚠️ Backend Tested / Android Source Implemented | `ContextTriggerReceiver.java`, `BridgeService.java`, `phone/context_triggers.py`, `phone/firebase_media_sync.py`, `core/local_brain.py` |
| **On-Device Voice Quick-Command & Floating Voice Bubble** ($0 `SpeechRecognizer`) | Phase 3 | ⚠️ Source Implemented (APK rebuild pending) | `VoiceCommandActivity.java`, `FloatingVoiceService.java`, `MainActivity.java`, `AndroidManifest.xml`, `phone/firebase_media_sync.py` |

---

## 5. Development Roadmap & Priorities
1. **Completed in Code:** Phase 1 (Reliability & Trust), Phase 2 (Agentic Workflows & Persistence), Phase 3 (Android Companion v37.0 Native Integration & Battery Efficiency).
2. **Immediate Release Milestone (Next):** Rebuild & sign `static/a3mely-companion.apk` (v37.0) on the Android SDK build host -> smoke-test on physical Android device -> push to Private GitHub -> deploy to Private HF Space.
3. **Future Enhancements (Backlog):** Optional per-step undo support for reversible tasks/expenses; configurable Daily Negotiator hour per user; multi-step confirmation "Edit" flow directly inline before executing `send_gmail`/`web_interact`.

---

## 6. Package Map, Modified & Newly Created Files

### Newly Created Python Modules
- `core/tool_router.py` — Domain keyword classifier (`detect_tool_domains`) & `filter_tools_for_message` (reduces ~35+ tools to ~8–15 relevant tools per turn while preserving unknown tools for forward compatibility).
- `core/action_confirm.py` — SQLite-backed `pending_action_confirmations` (10-min TTL, strict `user_id` isolation, preview card + `✅ تأكيد وتنفيذ الآن` / `❌ إلغاء` buttons for `web_interact`, `send_gmail`, `lock_phone`, `focus_lock`).
- `core/progress_tracker.py` — `LiveProgressTracker` updating a single Telegram message (`edit_message_text`, 0.8s rate throttle, human-friendly Arabic labels, auto-cleanup on finish).
- `core/disambiguation.py` — `try_smart_disambiguation` checks saved `memories` for ambiguous names/emails and offers 1-tap `disamb:*` choice buttons.
- `core/session_store.py` — `user_sessions` SQLite persistence (`save_session_sync`, `load_session_sync`, `delete_session_sync`, base64 byte-list helpers) reading `core.db.DB_PATH` dynamically with clean connection closing.
- `phone/smart_fallback.py` — `deferred_phone_commands` SQLite queue + `set_alarm_with_smart_fallback` (auto-falls back to Telegram Nag Alarm + `.ics` + reconnect auto-delivery) + `flush_deferred_commands_for_user`.
- `phone/context_triggers.py` — `phone_context_triggers` SQLite rules + 10-min cooldown handler (`handle_phone_context_event`) + zero-API Arabic NLU (`try_local_context_trigger_command`).
- `features/photo_workflows.py` — `PHOTO_WORKFLOW_PIPELINE_PROMPT` & `build_photo_workflow_prompt` for structured visual pipelines (prescriptions, exam/class schedules, group bills, business cards).
- `features/daily_negotiator.py` — 21:30 Cairo APScheduler job (`register_daily_negotiator_job`) + 1-tap reschedule (`reschedule_open_tasks_to_tomorrow`) & optional 30-min earlier alarm (`handle_negotiator_action`).
- `features/web_workflows.py` — `scheduled_web_workflows` SQLite table + 15-min APScheduler runner (`run_due_web_workflows`) using phone `web_read` + SHA-256 diff/keyword alerts + local NLU + agent tool.
- `tests/test_evolution.py` — 10-test automated suite covering all new modules with real SQLite execution (works both in full `.venv` and minimal Python 3.11+).

### Modified Python Modules (Backward-Compatible Interfaces Preserved)
- `app.py` & `core/bot.py` — Both initialize all 5 new SQLite tables and register `register_daily_negotiator_job` & `register_web_workflows_job` (Rule 6).
- `core/agent.py` — Wired `LiveProgressTracker`, Dynamic Tool Routing (`user_message`, `has_media`), `_is_compound_request` Plan-and-Execute directive, and Photo-to-Workflow prompt injection.
- `core/tools.py` — Optional params (`user_message`, `has_media`, `progress_tracker`), live step tracking in `_mark`, confirmation gate for direct Gmail send, smart alarm fallback, registered `med_tracker`/`vault`/`web_workflows` tools, and `filter_tools_for_message`.
- `core/google_workspace.py` — Added public `get_valid_google_access_token(user_id)` wrapper delegating to `_get_valid_access_token`.
- `phone/android_tools.py` — Optional params (`bot`, `chat_id`, `tz`), confirmation gate for `web_interact`/`lock_phone`/`focus_lock`, smart alarm fallback for `set_phone_native_alarm`, aligned `toggle_smart_secretary_mode` docstring.
- `phone/android_bridge.py` — Bumped `LATEST_APK_VERSION = 37`.
- `phone/firebase_media_sync.py` — Handles `shared_item`, `voice_command`, `context_event` from Firebase inbox + auto-flushes `deferred_phone_commands` on active devices.
- `core/local_brain.py` — Wired `try_local_web_workflow_command`, `try_local_context_trigger_command`, `try_smart_disambiguation`, and `set_alarm_with_smart_fallback`.
- `handlers/bot_callbacks.py` — Added `act_ok:*`, `act_no:*`, `neg:*`, `disamb:*` callback handlers.
- `features/med_tracker.py` & `features/vault.py` — Exported `build_med_agent_tools` and `build_vault_agent_tools` for agent & Photo-to-Workflow chaining.
- `features/flashcards.py`, `features/images_to_pdf.py`, `features/pdf_merger.py` — Backed in-memory session dicts with `core/session_store.py` so restarts do not lose user progress.

### Android Companion v37.0 Changes (`android-app/`)
- **Deleted:** `src/ai/vora/a3mely/FinanceAndFocusService.java` (unused dead code that contradicted Play Protect rules).
- **Created:**
  - `src/ai/vora/a3mely/ShareReceiverActivity.java` — Handles `ACTION_SEND` (`text/plain`, `image/*`) with action chooser dialog -> sends `shared_item` to Firebase inbox.
  - `src/ai/vora/a3mely/A3melyQuickTileService.java` — Quick Settings Tile launching `VoiceCommandActivity`.
  - `src/ai/vora/a3mely/VoiceCommandActivity.java` — Free on-device `SpeechRecognizer` (`ar-EG`) sending `voice_command` to Firebase inbox (`private static class VoiceListener` — `d8`-safe).
  - `src/ai/vora/a3mely/FloatingVoiceService.java` — Optional draggable overlay voice bubble (`private static class BubbleTouchListener` — `d8`-safe).
  - `src/ai/vora/a3mely/ContextTriggerReceiver.java` — Zero-sensitive-permission receiver for `ACTION_BATTERY_CHANGED` (<=15% / 100%) and `ACTION_POWER_CONNECTED` -> `context_event` in Firebase inbox.
- **Updated:**
  - `src/ai/vora/a3mely/BridgeService.java` — `APP_VERSION_CODE = 37`, Adaptive Polling (2.2s active/screen-ON, 10s idle >90s, 20s deep idle >5m), `ACTION_SCREEN_ON` instant wake, timed `wakeLock.acquire(25_000L)` instead of permanent hold, `ContextTriggerReceiver` registration, Wi-Fi `wifi_connected` event in `ReconnectNetworkCallback`.
  - `src/ai/vora/a3mely/MainActivity.java` — `ver = 37`, optional Mic permission button, Floating Voice Bubble toggle, revokes `RECORD_AUDIO` and stops `FloatingVoiceService` on 1-tap disconnect.
  - `AndroidManifest.xml` — `versionCode="37"`, `versionName="37.0"`, optional `RECORD_AUDIO`, declared all 4 new components (`ShareReceiverActivity`, `A3melyQuickTileService`, `VoiceCommandActivity`, `FloatingVoiceService`). **ZERO `BIND_NOTIFICATION_LISTENER_SERVICE`.**

---

## 7. Important Architectural Decisions & Strict Rules
1. **Modular Code Only:** Keep features in small focused modules; never bloat single files to 600–1000+ lines.
2. **Zero Cost ($0 Forever):** Strictly zero paid subscriptions/services (`SpeechRecognizer` on-device, Firebase Spark REST relay, local Whisper STT, zero-API local brain).
3. **100% Private Everything:** Keep GitHub repo, HF Space, HF Dataset, HF LoRA Model, and Kaggle Kernel **PRIVATE**.
4. **No Play Protect Triggers:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` to `AndroidManifest.xml`.
5. **User-Facing Cleanliness:** NEVER show technical jargon (`AES-256-GCM`, `Zero-Knowledge`, `API`, `Gemini`, `FTS5`, `Bridge`, `$0`, version numbers like `v37.0`, or globe emoji `🌐`) in user-facing UI/messages. Official name is always **`A3MELY | اعملي`**.
6. **DB & Router Sync Rule:** Init ALL DB tables in BOTH `app.py` AND `core/bot.py`, and register slash/owner commands on `dp` BEFORE `@dp.message(F.text)`.
7. **Confirmation-Before-Side-Effect Rule:** Sensitive external/device actions (`web_interact`, direct `send_gmail`, `lock_phone`, `focus_lock`) must ALWAYS pass through `core/action_confirm.py` with strict `user_id` ownership verification and 10-minute expiration.
8. **Java `d8` Build Rule:** `d8` in build-tools `34.0.0` with Java 21 `--release 11` crashes on (a) nested anonymous inner classes AND (b) generic inner classes like `implements ValueCallback<String>` when compiled with `javac -g:none`. Always use `private static class` for non-generic listeners and Java lambdas (`val -> ...`) for `ValueCallback<String>`.
9. **Dual Auto-Deploy Rule (on build host):** After edits on the Codespace/build host, run `compileall`, commit, push to GitHub (`env -u GITHUB_TOKEN git push origin main`), AND run `.venv/bin/python deploy_hf.py`.

---

## 8. Dependencies & Integrations
- **Python (`requirements.txt`):** `aiogram`, `google-genai`, `apscheduler`, `aiosqlite`, `fastapi`, `gradio`, `ddgs`, `openpyxl`, `fpdf2`, `weasyprint`, `arabic-reshaper`, `python-bidi`, `edge-tts`, `faster-whisper`, `yt-dlp`, `pypdf`, `cryptography`, `httpx`, `requests`, `huggingface_hub`. (No new Python dependencies were added!)
- **External Integrations:** Telegram Bot API, Firebase Realtime Database REST Relay, Google OAuth2 (Calendar/Meet/Gmail), Hugging Face Spaces & Private Dataset, GitHub Actions -> Kaggle GPU LoRA trainer, Vercel Secure Login frontend.

---

## 9. Known Bugs & Limitations
- **Automated Cloud Build & HF Sync Ready:** `.github/workflows/build_apk.yml` builds & signs v37.0 APK automatically (uses `KEYSTORE_B64` secret when present, or falls back to `keytool`-generated release key with a warning so CI never blocks), and `.github/workflows/sync-to-huggingface.yml` now uploads via `huggingface_hub` `HfApi.upload_folder` (eliminating raw `git push` LFS/`fatal: expected 'acknowledgments'` errors).
- **Recommended GitHub Repo Secrets:** `HF_TOKEN` (required for Space sync) and `KEYSTORE_B64` (base64 of permanent `a3mely.keystore` so Android updates install in-place over v30.0 without uninstalling).
- **Full-Dependency Integration Test Pending:** System Python in this sandbox lacks third-party packages (`aiogram`, `aiosqlite`, `google-genai`, `apscheduler`); `tests/test_evolution.py` executed real `sqlite3` SQL against all new tables using a lightweight async shim.
- **Live Device E2E Pending:** Android v37.0 features (Share-Sheet, Quick Settings Tile, SpeechRecognizer, Floating Bubble, Context Triggers, Adaptive Polling) require physical Android device verification after GitHub Actions builds the v37.0 APK.

---

## 10. Tests Performed & Exact Results
- **Production Reliability, Modular Refactoring & Enterprise Training Pipeline (Verified):**
  1. **Real Exam/Quiz Update & Delete Tools (`features/exam_coach.py`, `core/tool_router.py`, `core/agent.py`):** Added `update_exam_or_quiz` and `delete_exam_or_quiz` with bilingual Arabic/English subject matching (`بروبابيلتي`/`احتمالات` <-> `probability`), injected `[#id]` into the agent's exam context, replaced the leaky retry prompt so unrelated features/glitches are never mentioned, and fixed swapped Groq arguments + privacy `record_trace=False` in `features/memory_migration.py`.
  2. **Modular File Splits (Zero Monolithic Files, 100% Backward Compatible):** Split `features/islamic_hub.py` -> `islamic_data.py` + `islamic_scheduler.py` + `islamic_hub.py`; `core/tools.py` -> `tools_productivity.py` + `tools_web_docs.py` + `tools.py` (with structured argument capture in `_mark`); `core/local_brain.py` -> `local_brain_helpers.py` + `local_brain.py`; `handlers/bot_feature_handlers.py` -> `islamic_habit_handlers.py` + `bot_feature_handlers.py`.
  3. **Enterprise Student Model Training & Quality-Gate Pipeline (`knowledge/distillation/quality_filter.py`, `trace_store.py`, `exporter.py`, `synthetic_teacher.py`, `training/eval_suite.py`, `training/kaggle/train_a3mely.py`, `core/student_model.py`):** Added strict hallucination/error/leak curation + startup `purge_low_quality_traces()`, Qwen2.5-native `<tool_call>` formatting + parser (`parse_student_tool_calls`), stratified 90/10 train/eval splits, Unsloth QLoRA (`r=32, alpha=64`, NEFTune, cosine LR, assistant-only loss masking via `train_on_responses_only`, best `eval_loss` checkpointing), and a post-training Golden Egyptian Arabic Benchmark Gate (`eval_report.json`) that blocks HF Hub pushes below `MIN_EVAL_PASS_RATE`.
  4. **Universal Semantic Intent Guard & Proactive Custom Exam Reminders (`core/intent_guard.py`, `core/local_brain.py`, `features/exam_reminders.py`, `features/exam_coach.py`):** Added `requires_ai_reasoning()` so conditional, relative, cross-domain, mutation, and multi-clause natural requests NEVER get hijacked by rigid $0 keyword interceptors across ANY domain (exams, prayers, bills, weather, expenses, etc.), fixed word boundaries in `_EXAM_SCHEDULE_QUERY_RE`, and added `configure_exam_lead_reminders` (`user_exam_prefs` + real batch reminders) so requests like `"عايزك تفكرني قبل كل كويز ب يومين ان اذاكرله"` schedule real reminders for ALL existing AND future exams automatically.
  5. **Universal Verified App Launching, Smart Uninstalled-App Handling & Silent Phone Notes (v39.0 — `NoteViewerActivity.java`, `PhoneNotesHelper.java`, `DeviceExecutor.java`, `phone/phone_notes.py`, `phone/android_tools.py`, `core/agent.py`):**
     - Fixed `DeviceExecutor.openApp()` so asking to open ANY uninstalled app (e.g., `TestApp12345`) NEVER silently hijacks to Google Play — returns `NOT_INSTALLED:` and intelligently asks if the user wants to open Google Play. Stripped filler tokens (`اسمه`/`اسمها`/`باسم`) and upgraded bilingual app matching.
     - Upgraded `DeviceExecutor.launchActivityFromBg()` to synchronously verify Activity resolution & main-thread `startActivity()` via `CountDownLatch` so NO phone app or note EVER falsely reports success if overlay permission is off or launch failed.
  6. **Play-Protect-Clean v41.0 Build, Smart Binary-AXML APK Updater & Silent Old-APK Chat Cleanup (`phone/apk_version.py`, `phone/android_bridge.py`, `phone/update_notifier.py`, `handlers/ui_views.py`, `handlers/bot_callbacks.py`, `BridgeService.java`, `.github/workflows/{build_apk,sync-to-huggingface}.yml`):**
     - Removed `BIND_ACCESSIBILITY_SERVICE` (which triggered Google Play Protect Enhanced Fraud Protection on Telegram-sideloaded APKs) and added a permanent CI + unit-test guard blocking BOTH `BIND_NOTIFICATION_LISTENER_SERVICE` and `BIND_ACCESSIBILITY_SERVICE`. Notes & checklists write/save directly on the phone AND open visibly via `NoteViewerActivity` with zero copy/paste and zero manual Save.
     - Added zero-dependency stdlib `phone/apk_version.py` (`read_apk_version_code`) + `build_gate`/`apk_gate` + `--autostash` in GitHub Actions so `build_apk.yml` always pushes the signed `.apk` + `.idsig` + `apk_meta.json`, auto-rebuilds if stale pointers ever overwrite the APK, and `sync-to-huggingface.yml` syncs atomically via `workflow_run`.
     - Added silent SQLite `apk_chat_messages` auto-cleanup so previous APK files and update notices are silently deleted from the user's Telegram chat without any user-facing mention.
- **Python Bytecode Compilation (`python3 -m compileall -q app.py core features phone handlers voice knowledge training tests`):** ✅ **PASSED** (exit 0, zero syntax errors).
- **Automated Unit & Regression Suite (`python3 -m unittest tests/test_evolution.py -v` — 27 tests with real SQLite):** ✅ **PASSED (27/27 OK)** — verified all Phase 1–3 Evolution tests + personal KB isolation/purge, verbatim EELU memory recall, real bilingual exam reschedule/delete, universal semantic intent guard, proactive custom lead-day exam reminders, silent & visible phone notes, uninstalled-app smart check (zero Google Play hijack), binary AXML APK version reader, honest `/phone` states, silent old-APK chat auto-cleanup, and Android v41.0 Play Protect static XML/Java/CI safety audit.
- **Android Manifest, Java & GitHub Workflows Static Audit:** ✅ **PASSED** — `AndroidManifest.xml` parsed cleanly as valid XML, confirmed `versionCode="41"` / `versionName="41.0"`, confirmed `.NoteViewerActivity`, confirmed strict absence of BOTH `BIND_NOTIFICATION_LISTENER_SERVICE` and `BIND_ACCESSIBILITY_SERVICE`, verified balanced braces/parens + `d8` safety across Java sources, and verified atomic CI build/sync workflow guards.
- **Full-Venv Runtime / Live Telegram & Device Tests:** ⏳ **UNVERIFIED** (run after GitHub Actions finishes building v41.0 APK and syncing to Hugging Face Space).

---

## 11. Pending Tasks & Exact Next Build/Deploy Steps
1. **Push to Private GitHub `main` (Triggers Free Cloud APK Build + Auto-Sync to Hugging Face):**
   ```bash
   cd /workspaces/portfolio/instinct-bot && env -u GITHUB_TOKEN git push origin main
   ```
   - GitHub Actions (`Build A3MELY Android APK`) will automatically compile, sign with `secrets.KEYSTORE_B64`, verify, upload the APK artifact, and commit `static/a3mely-companion.apk` (v37.0) to `main`.
   - Upon success, `Sync A3MELY to Hugging Face` automatically triggers via `workflow_run` and pushes the updated repo + signed v37.0 APK to the Private HF Space.
2. **(Optional) Verify `KEYSTORE_B64` Secret in GitHub:** If not already set in GitHub Repo -> Settings -> Secrets and variables -> Actions, add `KEYSTORE_B64` (`base64 -w 0 android-app/a3mely.keystore`).
3. **Manual Smoke Test on Android Device:** Download/install the v37.0 APK from Telegram (`/phone`) or GitHub Actions Artifacts -> verify Share-Sheet (`ACTION_SEND`), Quick Settings Tile, Voice Command, Floating Bubble toggle, low-battery/Wi-Fi context trigger, and confirmation card buttons in Telegram.
