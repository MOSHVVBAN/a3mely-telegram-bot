# A3MELY | اعملي — Complete Project Handoff & AI Context (Current Architecture)

> **READ THIS FIRST:** Every file path, import path, model name, and command below reflects the **exact live codebase**. Never guess flat paths like `bot.py` or `db.py` — the project is organized into clean packages (`core/`, `features/`, `phone/`, `handlers/`, `voice/`, `knowledge/`).

---

## 1. Project Identity, Models & Hosting
- **Bot Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — developed by **VORA** (founder: **Mohamed**, Portfolio: `https://vora-portfolio.vercel.app`, WhatsApp: `https://wa.me/201098290657`).
- **Workspace Path:** `/workspaces/portfolio/instinct-bot`
- **Production Host:** Hugging Face Spaces (`moshvvban/a3mely-bot`, **PRIVATE**, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
- **GitHub Repo:** `MOSHVVBAN/a3mely-telegram-bot` (**PRIVATE** — always push with `env -u GITHUB_TOKEN git push origin main`).
- **Persistent DB Backup:** Private HF Dataset `moshvvban/a3mely-brain-db` (`core/brain_backup.py` restores `a3mely.db` on startup, syncs every ~4 minutes, and syncs immediately on phone pairing & `/train_on`).
- **Trained Student LoRA Model:** Private HF Repo `moshvvban/a3mely-qwen2.5-7b-lora` (Qwen2.5-7B-Instruct QLoRA, auto-trained daily at 03:00 AM Cairo via GitHub Actions -> Kaggle GPU T4 x2 `moshvvban/a3mely-auto-trainer`).
- **Android Relay:** Firebase Realtime Database (`https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay`) using Short REST GET (scales to 1,000+ devices on $0 Firebase Spark free tier) — allows HF Space to stay **100% PRIVATE** with ZERO HF URL inside the APK.
- **AI Models:**
  - **Primary Fallback Agent:** `gemini-3.5-flash-lite` (called in `core/agent.py` ONLY when `core/local_brain.py` cannot handle a request locally).
  - **Groq Fast Text/Markdown Engine:** `core/groq_client.py` (`GROQ_API_KEY` secret in `.env` & HF Space) using `openai/gpt-oss-120b` + `openai/gpt-oss-20b` (note: `llama-3.3-70b-versatile` is 404 on this key, and `qwen/qwen3.8-27b` has tiny output token limit).
- **Local Voice STT:** `faster-whisper` (`base`, `device="cpu"`, `compute_type="int8"`, `cpu_threads=4`, `language="ar"`) in `voice/local_stt.py` (`transcribe_audio_bytes_local`).
- **Python Environment:** Always use `/workspaces/portfolio/instinct-bot/.venv/bin/python` for running scripts like `deploy_hf.py`.
- **Auto-Deploy Rule:** ALWAYS run `compileall`, then `.venv/bin/python deploy_hf.py` AND `env -u GITHUB_TOKEN git push origin main` (to `MOSHVVBAN/a3mely-telegram-bot`) automatically after every edit so Hugging Face and GitHub stay 100% identical — NEVER ask the user before deploying! Keep commands short and split so no command hangs in the background.

---

## 2. Exact Package & File Map (Use These Exact Import Paths!)

### Root (`/workspaces/portfolio/instinct-bot/`)
- `app.py` — **Hugging Face Spaces entrypoint** (MUST stay at root): restores DB, starts Telegram polling in background thread, launches Gradio (`demo.launch(prevent_thread_lock=True, ssr_mode=False)`), injects FastAPI routes (`/health`, `/download/a3mely-companion.apk`, `/oauth/google/callback`, `/api/device/*`). Contains `@spaces.GPU` placeholder required by ZeroGPU.
- `deploy_hf.py` — Uploads the Space to `moshvvban/a3mely-bot` and syncs Space Secrets from `.env` (`HF_TOKEN` is already saved in `.env` and auto-loaded!).
- `requirements.txt` — All Python dependencies (`aiogram`, `google-genai`, `apscheduler`, `aiosqlite`, `ddgs`, `openpyxl`, `fpdf2`, `arabic-reshaper`, `python-bidi`, `edge-tts`, `faster-whisper`, `yt-dlp`, `pypdf`).
- `static/a3mely-companion.apk` — Signed Android Companion **v22.0** (`A3MELY | اعملي`, Firebase Short REST Relay, stripped debug symbols `javac -g:none`, sent directly in Telegram via `send_apk` callback).

### `core/` (Core Bot, Agent, Brain, DB, Scheduler, Security)
- `core/bot.py` — `dp` (`Dispatcher`), includes `feature_router`, `callbacks_router`, `media_router`, slash commands (`/start`, `/phone`, `/habits`, `/pomodoro`, `/islamic`, `/briefing`), `handle_text`, `_register_commands`.
- `core/agent.py` — `run_agent(...)`, `BASE_SYSTEM_PROMPT`, `_build_dynamic_system_prompt`, anti-hallucination guard for phone tools, 14-message history, self-learning hooks (`store_knowledge_entry`, `learn_from_gemini_tool_calls`).
- `core/local_brain.py` — `try_local_brain(bot, user_id, chat_id, raw_text, tz)` — **always runs BEFORE Gemini** ($0 API): routes social video downloads, QR, Vault, Watchdog, Price Hunter, Habits, Pomodoro, Islamic Hub, Weather, Egypt Directory, Exam Coach, PDF Merge/Images-to-PDF, Passwords, Translator, Avatar, Video Montage/Trim, Phone Routines, Android Commands, Alarms, Tasks/Expenses, Learned Patterns, and FTS5 KB.
- `core/tools.py` — `build_user_tools(...)` — registers all Gemini function-calling tools (tasks, expenses, reminders, Google Meet/Gmail, web search/read, price hunter/watchdog, quiz maker, Excel/PDF export, ATS CV, Formal Letters, Exam Coach + Web Form Submitter, Android tools, Habits, Pomodoro, Islamic Chat Azkar, QR, Security/Camera).
- `core/db.py` — Async SQLite (`a3mely.db` at repo root, WAL mode): `get_db`, `init_db`, `upsert_user`, `add_task`, `add_expense`, `add_reminder`, `save_message`, `get_recent_messages`, `record_local_brain_hit`.
- `core/scheduler.py` — `scheduler` (`AsyncIOScheduler`), `get_tz()`, `build_briefing_text` (includes Weather + Tasks + Reminders + Expenses + Habits Streak + Upcoming Exams + Upcoming Bills), `_send_reminder`.
- `core/intent_guard.py` — Distinguishes conversational questions/hypotheticals from imperative commands so side-effect actions never misfire.
- `core/humanizer.py` — Zero-API dynamic Egyptian greeting rotation & natural KB answer variation so replies never feel copy-pasted.
- `core/wait_indicator.py` — Auto-deleting animated wait indicator (`⏳`/`🧠`/`⚡` or `WAIT_STICKER_ID`) when a request takes >2.5s.
- `core/groq_client.py` — Lightweight `requests` client for Groq (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`).
- `core/nag_alarm.py`, `core/alarm_parser.py`, `core/limiter.py` (smooth per-user async wait queue), `core/moderation.py`, `core/security.py` (prompt injection + outbound GitHub/HF/token redaction), `core/file_guard.py` (blocks malware, disguised executables/scripts via magic bytes, path traversal & Pillow image bombs), `core/brain_backup.py`, `core/google_workspace.py`, `core/calendar_ics.py`.

### `handlers/` (Aiogram Routers & UI Views)
- `handlers/ui_views.py` — `main_menu_keyboard`, `render_phone_hub_view` (smart single toggle for Anti-Theft + smart `LATEST_APK_VERSION = 12` check + 1-tap copyable `<code>{code}</code>`), `render_tasks_view`, `render_reminders_view`, `render_expenses_view`, `render_google_hub_view`, `render_stats_view`.
- `handlers/bot_callbacks.py` — `callbacks_router`: `menu:*`, `send_apk`, `ics_dl:*`, `kb_vote:*`, `task_done:*`, `rem_cancel:*`, `rem_ack:*`, `rem_snooze:*`.
- `handlers/bot_feature_handlers.py` — `feature_router`: `/habits`, `/pomodoro`, `/islamic`, and callbacks `habit_*`, `pomo_*`, `islamic:*`, `sec_action:*`, `apk_up_to_date`, `pdf_build`, `pdf_cancel`, `pdfm_build`, `pdfm_cancel`, `vm:*`, `pw_gen:*`, `av:*`.
- `handlers/bot_media_handlers.py` — `media_router` + `handle_reply_shortcut`: `handle_voice_or_audio` (local Whisper STT -> `local_brain` -> agent), `handle_photo` (Images-to-PDF, Format Converter, last-photo memory, Vision), `handle_document` (PDF Merger, Image Document Converter, PDF/text analysis), `handle_video` (Video Montage toolbar).

### `features/` (Modular User Features — All Small & Focused)
- `features/habits.py` — Habit Tracker + Streak (`/habits`, `init_habits_tables`, `render_habits_view`, `build_habits_briefing_section`).
- `features/pomodoro.py` — Pomodoro Timer linked with Android `focus_lock` (`/pomodoro`, `init_pomodoro_tables`, `start_pomodoro_session`).
- `features/islamic_hub.py` — Prayer Times (12h Arabic + country selector + automatic adhan alerts `register_prayer_alert_job`), cached Azkar + chat interval scheduler (`restore_azkar_interval_jobs`), Hadith, Quran surahs, and interactive Digital Tasbeeh (`/islamic`).
- `features/exam_coach.py` — Proactive Student Exam Coach (`init_exams_table`, `register_exam_coach_job`, `submit_web_form_and_read` for ASP.NET/HTML university portals, `save_exam_schedule` with past-vs-upcoming date awareness).
- `features/cv_builder.py` — Classic black-and-white Harvard/Overleaf ATS CV PDF generator (`generate_ats_cv_pdf`, sends single message with caption via `__CV_SENT_NO_EXTRA_MSG__` -> `__SILENT__`).
- `features/formal_letters.py` — Executive Cover Letter & Formal Letters PDF generator (`generate_formal_letter_pdf`).
- `features/video_downloader.py` — TikTok / Instagram Reels / YouTube Shorts / FB downloader without watermark (`yt-dlp`, `$0` API).
- `features/video_montage.py` — Local `ffmpeg` Video Montage Studio (MP3, mute, 1.5x/0.75x, compress, Reels 9:16, GIF, auto Jump-Cut silence removal, trim).
- `features/images_to_pdf.py` — Multi-image to single PDF collector/converter (Pillow).
- `features/pdf_merger.py` — Multi-PDF merger (`pypdf`).
- `features/format_converter.py` — Local Voice->MP3 (`ffmpeg`) & Photo->PNG/JPG/WEBP/Compressed/Sticker (`Pillow`) + last-photo memory.
- `features/weather_service.py` — WeatherAPI.com Arabic forecasts (`WEATHER_API_KEY` secret, 30-min cache) + morning briefing line.
- `features/translator.py` — RapidAPI Context-Aware Translator (`RAPIDAPI_KEY` secret) + MyMemory free fallback (direct & Reply).
- `features/qr_maker.py` — QuickChart `POST /qr` styled rounded QR PNG + social handle auto-resolver + `create_qr_code` tool.
- `features/avatar_maker.py` — DiceBear PNG avatars by name + local Pillow identicon fallback.
- `features/password_tools.py` — Cryptographic password generator (`<code>` 1-tap copy) & strength checker.
- `features/vault.py` — Saved Links & Quick Notes Vault (`init_vault_table`, direct & Reply-to-save).
- `features/egypt_directory.py` — Complete 0-API directory of Egyptian emergency, police, hospitals, utilities, telecom, banks, embassies & universities (strictly guarded `len(norm) <= 80`).
- `features/bills_splitter.py` — 0-API group bill splitter & recurring monthly subscriptions/bills tracker (`/bills` + daily 10 AM reminder).
- `features/smart_summarizer.py` & `features/summary_cache.py` — Native YouTube/PDF/Voice/Text summarizer + self-learning SQLite & FTS5 cache (`video_summaries` + `file_unique_id` PDF cache).
- `features/owner_bridge.py` & `features/owner_panel.py` — Human-in-the-Loop escalation strictly locked to `@moshvvban` (`is_verified_owner_async`), supports Reply & `#ticket_id` routing, one-time ticket lock, `/busy`, `/admin_stats`, `/tickets`, and 2-min follow-up.
- `features/smart_reactions.py` — 0-API non-blocking Telegram message reactions across 13+ daily scenarios.
- `features/gold_currency.py` — 0-API live Egypt Sagha gold buy/sell prices (`golden-circle.net/ar/prices`, 3-min cache) + FX rates & converter.
- `features/doc_scanner.py` — Local CamScanner (`DocAligner` ONNX 4-corner warp + LAB CLAHE `Enhance + Details 100` filter -> PDF).
- `features/med_tracker.py` — 0-API medication dose tracker with interactive `✅ أخدت الجرعة` buttons.
- `features/file_compressor.py` — 0-API local image & PDF compressor (`Pillow` + `pypdf`).
- `features/fridge_chef.py` & `features/reply_coach.py` — Self-learning FTS5-cached Budget Fridge Chef & Diplomatic Reply Coach.
- `features/flashcards.py` — Interactive AI Flashcards from Photo/PDF/Text (`👀 إظهار الإجابة` -> `✅ حفظتها` / `🔁 راجعها تاني`).
- `features/study_planner.py` & `features/image_ocr.py` — Weighted backlog-aware Study Planner & formatted Arabic/English Image OCR.
- `features/rich_pdf_maker.py`, `features/pdf_structurer.py`, & `features/pdf_visuals.py` — Multi-message (`/makepdf`) & `.txt`/`.md` -> Claude-grade WeasyPrint HTML/CSS RTL PDF with Flexbox ER cards, tables, callouts, LaTeX cleanup, inline compressed topic images (`pdf_visuals.py`), and Groq+SQLite self-learning structuring.
- `features/price_hunter.py`, `features/price_watchdog.py`, `features/quiz_maker.py`, `features/doc_exporter.py`.

### `phone/` & `android-app/` (Android Companion v22.0 — `A3MELY | اعملي`)
- `phone/firebase_relay.py` — Firebase RTDB REST relay (`publish_pairing_code_to_firebase`, `fetch_firebase_device_info`, `send_command_via_firebase`).
- `phone/firebase_media_sync.py` — Background inbox watcher forwarding remote Camera photos & Anti-Theft alerts from Firebase to Telegram.
- `phone/android_bridge.py` — `LATEST_APK_VERSION = 22`, 3-minute pairing code TTL, dispatches commands via Firebase Relay, immediate `backup_db_snapshot()` on pairing.
- `phone/update_notifier.py` — Safe rate-limited (150ms pacing) background notifier that alerts paired users on older APK versions once per release.
- `phone/android_tools.py` (includes `"افتح الموبايل"` / `"اقفل وضع المذاكرة"` -> `focus_unlock`, excludes phone words from Play Store open), `phone/smart_routines.py`, `phone/security_camera_tools.py`.
- `android-app/src/ai/vora/a3mely/` (Pure Java, Android SDK 34, `minSdk 26`, built with `javac -g:none`, signed with `a3mely.keystore`):
  - `MainActivity.java` (Dark Slate `#222B3A` UI + seamless transparent `a3mely_logo.png`, `EN`/`عربي` toggle without globe emoji, no version numbers in UI, auto-hides pairing box when paired, 1-tap `Paste & Pair` via Firebase).
  - `BridgeService.java` (Firebase Short REST GET every 2.5s for 1,000+ device scale on $0 Spark, `PARTIAL_WAKE_LOCK`, `ReconnectNetworkCallback`, tamper-proof Focus Lock using `elapsedRealtime()` + Lock Screen visible for 3-tap 2-min Emergency Peek, 0ms slam-lock on unlock, lock-only Emergency Peek notification).
  - `BridgeKeepAliveReceiver.java` (`BOOT_COMPLETED`, `MY_PACKAGE_REPLACED`, periodic watchdog + immediate Focus Lock re-lock after reboot).
  - `DeviceExecutor.java`, `CameraSnapActivity.java`, `CameraSnapHelper.java`, `AntiTheftHelper.java`, `ShakeDetectorHelper.java`, `A3melyDeviceAdminReceiver.java`, `AlarmReceiver.java`, `AlarmRingActivity.java`.
  - **IMPORTANT Java `d8` Build Rule:** Never use nested anonymous inner classes (e.g. `new Foo() { new Bar() {} }`) — `d8` in build-tools `34.0.0` with Java 21 `--release 11` crashes on them. Always use `private static class` helpers!

### `voice/`, `knowledge/`, `training/`, & `tests/`
- `voice/local_stt.py` — `faster-whisper` local Arabic STT.
- `voice/voice_reply.py` — `edge-tts` helper (currently NOT auto-sent on voice notes because user prefers clean text replies).
- `knowledge/` — `text_utils.py`, `fts_store.py`, `intent_miner.py`, `style_learner.py`, `feedback_trainer.py`, `seed_data.py`.
- `knowledge/distillation/` — Real Knowledge Distillation package:
  - `trace_store.py` (`training_traces` table with automatic PII/secret redaction), `exporter.py` (ChatML/Tool-Calling JSONL), `web_researcher.py` (`ddgs` web search), `synthetic_teacher.py` (Groq + web self-teaching), `auto_teacher_job.py` (runs 60s after startup + every 6h), `owner_train_commands.py` (owner-only `/test_model`, `/train_status`, `/train_on <topic>` registered directly on `dp` before `F.text`).
- `core/student_model.py` — ZeroGPU 4-bit inference client for `moshvvban/a3mely-qwen2.5-7b-lora` (with `repetition_penalty=1.15`, up to 2000 tokens for multi-page PDFs).
- `training/` & `.github/workflows/auto_train_a3mely.yml` — Automated daily (03:00 AM Cairo) Kaggle GPU T4 x2 Unsloth QLoRA training (`training/kaggle/train_a3mely.py`, `kernel-metadata.json`, `colab_train_a3mely.ipynb`) using GitHub Secrets `KAGGLE_API_TOKEN`, `KAGGLE_USERNAME`, `HF_TOKEN`.
- `tests/qa_stress_test.py` — Pre-launch QA, HTTP load, SQLite WAL concurrency, NLU/anti-hallucination, PDF & privacy test suite.

---

## 3. Strict Rules & Forbidden Actions ("الحاجات الممنوعة")
1. **Modular Code Only:** NEVER put 600–1000 lines in one file. Put new features in small focused files inside `features/`, `phone/`, or `handlers/`.
2. **No Play Protect Triggers:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `NotificationListenerService` to `AndroidManifest.xml`.
3. **Alarms Go to Phone Only (EXCEPT Chat Azkar):** Alarms go to paired Android Clock (or prompt `/phone`). Azkar reminders ALWAYS go to Telegram chat via `set_chat_azkar_schedule` — NEVER set a phone alarm for Azkar.
4. **Hide Internal Technical Details:** NEVER show `API`, `Gemini`, `FTS5`, `Bridge`, `$0`, local caching details, or raw APK URLs in user-facing Telegram messages.
5. **Hugging Face Gradio Rules:** `app.py` MUST stay at repo root, own port `7860` with `demo.launch(prevent_thread_lock=True, ssr_mode=False)`, inject FastAPI routes into `demo.app.router.routes`, and keep `@spaces.GPU`.
6. **Secrets & Repo Hygiene:** NEVER commit `.env`, `*.db`, `*.keystore`, or tokens to git or HF public files.
7. **Honest Execution:** Never let the bot claim it executed a phone action if the tool wasn't called or returned `FAILED:`. Never send fake `"تم التنفيذ ✅"` when the model returns empty text.
8. **Critical Gotchas Remembered:**
   - **Init tables in BOTH `app.py` AND `core/bot.py`:** Hugging Face runs `app.py`, NOT `core/bot.py` directly!
   - **Aiogram 3 Command Priority:** Register owner/slash commands on `dp` in `core/bot.py` BEFORE `@dp.message(F.text)` so `F.text` never hijacks them.
   - **Never ask LLM for raw `<svg>` pixel coordinates:** Use HTML Flexbox `.er-row` / `.er-box` / `.er-rel` cards in WeasyPrint PDFs.
   - **Never use `instinct` branding** anywhere in code/DB (`a3mely.db` only).
   - **Always auto-deploy** (`compileall` then `.venv/bin/python deploy_hf.py`) without asking the user.

---

## 4. Exact Build & Deploy Commands
- **Compile Check (always run before deploy):**
  ```bash
  cd /workspaces/portfolio/instinct-bot && python3 -m compileall -q app.py core features phone handlers voice knowledge
  ```
- **Deploy to Hugging Face Space (`HF_TOKEN` is already in `.env`):**
  ```bash
  cd /workspaces/portfolio/instinct-bot && .venv/bin/python deploy_hf.py
  ```
- **Rebuild & Sign Android APK (SDK is at `/tmp/android-sdk`, build-tools `34.0.0`):**
  - `aapt2 compile` -> `aapt2 link` -> `javac --release 11` -> `d8 --min-api 26` -> `zip` -> `zipalign` -> `apksigner sign --ks android-app/a3mely.keystore --ks-key-alias a3mely --ks-pass pass:a3melypass --key-pass pass:a3melypass --out static/a3mely-companion.apk`.
