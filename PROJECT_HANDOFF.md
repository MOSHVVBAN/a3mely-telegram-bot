# A3MELY | اعملي — Complete Project Handoff & AI Context (Current Architecture)

> **READ THIS FIRST:** Every file path, import path, model name, and command below reflects the **exact live codebase**. Never guess flat paths like `bot.py` or `db.py` — the project is organized into clean packages (`core/`, `features/`, `phone/`, `handlers/`, `voice/`, `knowledge/`, `web-secure-login/`).

---

## 1. Project Identity, Models & Hosting
- **Bot & App Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — developed by **VORA** (founder: **Mohamed**, Portfolio: `https://vora-portfolio.vercel.app`, WhatsApp: `https://wa.me/201098290657`).
- **Workspace Path:** `/workspaces/portfolio/instinct-bot`
- **Production Host:** Hugging Face Spaces (`moshvvban/a3mely-bot`, **100% PRIVATE**, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
- **GitHub Repo:** `MOSHVVBAN/a3mely-telegram-bot` (**100% PRIVATE** — ALWAYS push with `env -u GITHUB_TOKEN git push origin main` so `gh`'s stored user token is used instead of Codespace's limited `GITHUB_TOKEN`).
- **Persistent DB Backup:** Private HF Dataset `moshvvban/a3mely-brain-db` (`core/brain_backup.py` restores `a3mely.db` on startup, syncs every ~4 minutes, and syncs immediately on phone pairing & `/train_on`).
- **Trained Student LoRA Model:** Private HF Repo `moshvvban/a3mely-qwen2.5-7b-lora` (Qwen2.5-7B-Instruct QLoRA, auto-trained daily at 03:00 AM Cairo via GitHub Actions -> Kaggle GPU T4 x2 `moshvvban/a3mely-auto-trainer`, **100% PRIVATE**).
- **Android Relay ($0 Forever):** Firebase Realtime Database (`https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay`) using Short REST GET (scales to 1,000+ devices on $0 Firebase Spark free tier) — keeps HF Space **100% PRIVATE** with ZERO HF URL inside the APK. Firebase Rules cover `pair_codes` (6-digit), `devices` (token len >= 20), and `secure_login`.
- **Secure Login Web Page:** Deployed on Vercel at `https://a3mely-telegram-bot-web-secure-logi.vercel.app` (source in `web-secure-login/{index.html,logo.png}`).
- **AI Models:**
  - **Primary Fallback Agent:** `gemini-3.5-flash-lite` (called in `core/agent.py` ONLY when `core/local_brain.py` cannot handle a request locally).
  - **Groq Fast Text/Markdown Engine:** `core/groq_client.py` (`GROQ_API_KEY` secret in `.env` & HF Space) using `openai/gpt-oss-120b` + `openai/gpt-oss-20b`.
  - **Trained Student Model:** `core/student_model.py` (ZeroGPU 4-bit inference for `moshvvban/a3mely-qwen2.5-7b-lora`, `repetition_penalty=1.15`, up to 2000 tokens).
- **Local Voice STT:** `faster-whisper` (`base`, `device="cpu"`, `compute_type="int8"`, `cpu_threads=4`, `language="ar"`) in `voice/local_stt.py`.
- **Python Environment:** Always use `/workspaces/portfolio/instinct-bot/.venv/bin/python`.
- **Dual Auto-Deploy Rule:** After EVERY edit, ALWAYS run `compileall`, commit, push to **GitHub** (`env -u GITHUB_TOKEN git push origin main`), AND deploy to **Hugging Face** (`.venv/bin/python deploy_hf.py`) automatically without asking!

---

## 2. Exact Package & File Map (Use These Exact Import Paths!)

### Root (`/workspaces/portfolio/instinct-bot/`)
- `app.py` — **Hugging Face Spaces entrypoint** (MUST stay at root): restores DB, initializes all tables (including `active_pomodoro_sessions`), restores active Pomodoro/Azkar/Exam jobs, starts Telegram polling + Firebase media sync watcher in background, launches Gradio (`demo.launch(prevent_thread_lock=True, ssr_mode=False)`), injects FastAPI routes (`/health`, `/download/a3mely-companion.apk`, `/oauth/google/callback`, `/api/device/*`). Contains `@spaces.GPU` placeholder required by ZeroGPU.
- `deploy_hf.py` — Uploads the Space to `moshvvban/a3mely-bot` and syncs Space Secrets from `.env`.
- `requirements.txt` — All Python dependencies (`aiogram`, `google-genai`, `apscheduler`, `aiosqlite`, `ddgs`, `openpyxl`, `fpdf2`, `weasyprint`, `arabic-reshaper`, `python-bidi`, `edge-tts`, `faster-whisper`, `yt-dlp`, `pypdf`, `cryptography`, etc.).
- `static/a3mely-companion.apk` — Signed Android Companion **v30.0** (`A3MELY | اعملي`, Firebase Short REST Relay, stripped debug symbols `javac -g:none`, sent directly in Telegram via `send_apk` callback).

### `core/` (Core Bot, Agent, Brain, DB, Scheduler, Security)
- `core/bot.py` — `dp` (`Dispatcher`), registers owner commands (`/test_model`, `/train_status`, `/train_on`) directly on `dp` BEFORE `@dp.message(F.text)`, includes `feature_router`, `callbacks_router`, `media_router`, slash commands (`/start`, `/phone`, `/habits`, `/pomodoro`, `/islamic`, `/briefing`), `handle_text`, startup restore of Pomodoro & Azkar jobs.
- `core/agent.py` — `run_agent(...)`, `BASE_SYSTEM_PROMPT`, strict language-matching rule (always reply in user's latest message language), anti-hallucination guard for phone tools, 14-message history, self-learning hooks.
- `core/local_brain.py` — `try_local_brain(...)` — **always runs BEFORE Gemini** ($0 API): routes social video downloads, QR, Vault, Watchdog, Price Hunter, Habits (time-scheduled habits pass through to AI Agent), Pomodoro, Islamic Hub, Weather, Egypt Directory, Exam Coach, PDF Merge/Images-to-PDF, Passwords, Translator, Avatar, Video Montage/Trim, Phone Routines, Android Commands, Alarms, Tasks/Expenses, Learned Patterns, and FTS5 KB.
- `core/tools.py` — `build_user_tools(...)` — registers all Gemini function-calling tools (tasks, expenses, reminders, Google Meet/Gmail, web search/read, on-device phone browsing/editing, price hunter/watchdog, quiz maker, Excel/PDF export, ATS CV, Formal Letters, Exam Coach, Android tools, Habits, Pomodoro, Islamic Chat Azkar, QR, Security/Camera).
- `core/db.py` — Async SQLite (`a3mely.db`, WAL mode).
- `core/scheduler.py` — `scheduler` (`AsyncIOScheduler`), `get_tz()`, `build_briefing_text`, `_send_reminder`.
- `core/security.py` — Prompt injection/SQLi/GitHub-HF link extraction guard (lazy-imports `normalize_text` to avoid circular import) + outbound secret/token/URL redaction.
- `core/file_guard.py` — Wired into `handlers/bot_media_handlers.py`: blocks dangerous extensions, verifies magic bytes (`%PDF-`, blocks `MZ`/`\x7fELF`/`#!/`/`PK\x03\x04`/`<script`/`<svg`), enforces `Image.MAX_IMAGE_PIXELS = 25_000_000` against decompression bombs.
- `core/student_model.py`, `core/groq_client.py`, `core/intent_guard.py`, `core/humanizer.py`, `core/wait_indicator.py`, `core/nag_alarm.py`, `core/alarm_parser.py`, `core/limiter.py`, `core/moderation.py`, `core/brain_backup.py`, `core/google_workspace.py`, `core/calendar_ics.py`.

### `handlers/` (Aiogram Routers & UI Views)
- `handlers/ui_views.py` — `main_menu_keyboard` (no Google Services button, no version numbers anywhere in UI), `render_phone_hub_view` (clean Step 3: `"3️⃣ بعدها اطلب مني اللي تحتاجه بس!"`, smart `LATEST_APK_VERSION` badge, single Anti-Theft toggle, Safety Selfie button, 1-tap copyable `<code>{code}</code>`), `render_tasks_view`, `render_reminders_view`, `render_expenses_view`, `render_stats_view`.
- `handlers/bot_callbacks.py` — `callbacks_router`: `menu:*`, `send_apk` / `send_apk_update` (removes update button immediately on tap & skips re-sending APK if device is already on `LATEST_APK_VERSION`), `ics_dl:*`, `kb_vote:*`, `task_done:*`, `rem_cancel:*`, `rem_ack:*`, `rem_snooze:*`.
- `handlers/bot_feature_handlers.py` — `feature_router`: `/habits`, `/pomodoro`, `/islamic`, `sec_action:*` (with explicit privacy confirmation `✅ تأكيد التصوير` / `❌ إلغاء` before taking a Safety Selfie), `habit_*`, `pomo_*`, `islamic:*`, `azkar_deck:*`, `apk_up_to_date`, `pdf_build`, `pdfm_build`, `vm:*`, `pw_gen:*`, `av:*`.
- `handlers/bot_media_handlers.py` — `media_router` (protected by `core/file_guard.py`): voice/audio (local Whisper STT), photos, documents, videos.

### `features/` (Modular User Features)
- `features/habits.py` — Habit Tracker + Streak, 5 lifestyle packs, progress bar, 1-tap delete.
- `features/pomodoro.py` — Pomodoro Timer linked with Android `focus_lock` + `active_pomodoro_sessions` SQLite persistence & `restore_active_pomodoro_sessions` on startup.
- `features/islamic_hub.py` & `features/azkar_cards.py` — Prayer Times (12h Arabic + country selector + auto adhan alerts), Morning Azkar button shown ONLY `Fajr→Sunrise`, Evening ONLY `Asr→Maghrib`, interactive per-Zikr Tasbeeh deck (filtering out `stop` entries), exact `1..33` Tasbeeh counter (no `+10`), hideable Islamic Hub (`hide_hub`), Hadith, Quran.
- `features/secure_login_vault.py`, `features/browser_agent.py`, `features/web_session_agent.py` — Zero-Knowledge AES-256-GCM vault + Vercel login helper + `requests.Session` web agent with SSRF & CAPTCHA guards.
- `features/smart_reactions.py` — 0-API non-blocking Telegram reactions (including `😢` for problem cues).
- `features/rich_pdf_maker.py`, `features/pdf_structurer.py`, `features/pdf_visuals.py` — WeasyPrint HTML/CSS RTL PDFs with Flexbox ER cards, tables, callouts, LaTeX cleanup, and auto-fetched compressed topic images.
- `features/exam_coach.py`, `features/cv_builder.py`, `features/formal_letters.py`, `features/video_downloader.py`, `features/video_montage.py`, `features/images_to_pdf.py`, `features/pdf_merger.py`, `features/format_converter.py`, `features/weather_service.py`, `features/translator.py`, `features/qr_maker.py`, `features/avatar_maker.py`, `features/password_tools.py`, `features/vault.py`, `features/egypt_directory.py`, `features/bills_splitter.py`, `features/smart_summarizer.py`, `features/summary_cache.py`, `features/owner_bridge.py`, `features/owner_panel.py`, `features/gold_currency.py`, `features/doc_scanner.py`, `features/med_tracker.py`, `features/file_compressor.py`, `features/fridge_chef.py`, `features/reply_coach.py`, `features/flashcards.py`, `features/study_planner.py`, `features/image_ocr.py`, `features/price_hunter.py`, `features/price_watchdog.py`, `features/quiz_maker.py`, `features/doc_exporter.py`.

### `phone/` & `android-app/` (Android Companion v30.0 — `A3MELY | اعملي`)
- `phone/firebase_relay.py` — Firebase RTDB REST relay (`publish_pairing_code_to_firebase`, `fetch_firebase_device_info`, `send_command_via_firebase`).
- `phone/firebase_media_sync.py` — Background inbox watcher forwarding remote Camera photos, Anti-Theft alerts, and automatic `web_login_done` confirmations from Firebase to Telegram.
- `phone/android_bridge.py` — `LATEST_APK_VERSION = 30`, 3-minute pairing TTL, `get_paired_device` always refreshes `ver` from Firebase when `app_ver < LATEST_APK_VERSION` (or `> 25s` stale) so `/phone` immediately flips to `✅ التطبيق على أحدث إصدار`, immediate `backup_db_snapshot()` on pairing.
- `phone/update_notifier.py` — Safe rate-limited (150ms) background APK update broadcaster.
- `phone/android_tools.py` — Includes `browse_website_via_phone(url, mode, fields_json, submit_button_text)` supporting `read`, `edit`, `login`, `logout` with anti-404 rules; `"افتح الموبايل"` / `"اقفل وضع المذاكرة"` -> `focus_unlock`; excludes phone words from Play Store open.
- `phone/smart_routines.py`, `phone/security_camera_tools.py`.
- `android-app/src/ai/vora/a3mely/` (Pure Java, Android SDK 34, `minSdk 26`, built with `javac -g:none --release 11`, signed with `a3mely.keystore`):
  - `MainActivity.java` — Dark Slate `#222B3A` UI + seamless transparent `a3mely_logo.png` + `ic_launcher.png` (`hdpi`..`xxxhdpi`), `EN`/`عربي` toggle (no globe emoji, no version numbers), auto-hides pairing box when paired, 1-tap `Paste & Pair`.
  - `BridgeService.java` — Firebase Short REST GET every 2.5s ($0 Spark, 1,000+ devices), `PARTIAL_WAKE_LOCK`, `ReconnectNetworkCallback`, tamper-proof Focus Lock (`elapsedRealtime()`, Lock Screen stays visible, 0ms slam-lock on unlock, **5x Volume button** within 4s for 2-min Emergency Peek, lock-only Emergency Peek notification).
  - `BackgroundWebReader.java` — **100% invisible background WebView** using the phone's real local IP & locally saved Cookies:
    - `readSilently`: extracts `TEXT:`, `FORM_FIELDS:` (`[selector] label: value` for textareas/inputs/selects — skips passwords/CSRF), `BUTTONS:`, and dropdown-aware prioritized `LINKS:`.
    - `interactSilently`: fills form fields (React/Vue/standard native value setter + `input`/`change` events), clicks Save/Submit button, waits 3.2s, and returns updated page state to verify save.
    - `clearAllSessions`: wipes `CookieManager` & `WebStorage` on `web_logout`.
  - `WebPortalActivity.java` — Visible Chrome WebView **ONLY** for one-time manual login; saves cookies locally and sends `web_login_done` to Firebase `inbox/` when user taps `تم التسجيل ✓`.
  - `CameraSnapHelper.java` & `CameraSnapActivity.java` — Acquires `PARTIAL_WAKE_LOCK` (works even when screen is locked!), tries 100% invisible direct background capture first (4s fast cap), falls back on strict OEMs to isolated `taskAffinity=""` + `noHistory="true"` 1x1 transparent lock-screen-safe window (never brings `MainActivity` up).
  - `AntiTheftHelper.java` & `A3melyDeviceAdminReceiver.java` — Triggers **EXCLUSIVELY** on wrong lock-screen password/PIN/pattern (`onPasswordFailed` with `goAsync()` + 15s cooldown — zero accelerometer false alarms!), sends front-camera photo + GPS + battery to Telegram.
  - `DeviceExecutor.java`, `BridgeKeepAliveReceiver.java`, `ShakeDetectorHelper.java`, `AlarmReceiver.java`, `AlarmRingActivity.java`.
  - **CRITICAL Java `d8` Build Rule:** `d8` in build-tools `34.0.0` with Java 21 `--release 11` crashes on (1) nested anonymous inner classes AND (2) generic inner classes like `implements ValueCallback<String>` when compiled with `javac -g:none`. Always use `private static class` for non-generic listeners and Java lambdas (`val -> ...`) for `ValueCallback<String>`.

### `web-secure-login/`, `voice/`, `knowledge/`, `training/`, & `tests/`
- `web-secure-login/` — Clean Arabic RTL Vercel Secure Login page (`index.html`, transparent `logo.png`, Cairo font, CSP header, zero technical jargon).
- `knowledge/distillation/` — `trace_store.py`, `exporter.py`, `web_researcher.py`, `synthetic_teacher.py`, `auto_teacher_job.py`, `owner_train_commands.py`.
- `training/` & `.github/workflows/auto_train_a3mely.yml` — Daily 03:00 AM Cairo Kaggle GPU QLoRA training (`training/kaggle/train_a3mely.py` using `processing_class=tokenizer` + `SFTConfig`, `kaggle six huggingface_hub` installed in workflow).
- `tests/qa_stress_test.py` — Pre-launch QA, HTTP load, SQLite WAL concurrency, WeasyPrint PDF, and PII redaction test suite.

---

## 3. Strict Rules & Forbidden Actions
1. **Modular Code Only:** NEVER put 600–1000 lines in one file. Keep features in small focused modules.
2. **Zero Cost ($0 Forever):** Strictly zero paid subscriptions/services.
3. **100% Private Everything:** Keep GitHub repo, HF Space, HF Dataset, HF LoRA Model, and Kaggle Kernel **PRIVATE**.
4. **No Play Protect Triggers:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` to `AndroidManifest.xml`.
5. **User-Facing Cleanliness:** NEVER show technical jargon (`AES-256-GCM`, `Zero-Knowledge`, `API`, `Gemini`, `FTS5`, `Bridge`, `$0`, version numbers like `v30.0`, or globe emoji `🌐`) in user-facing UI/messages. Official name is always **`A3MELY | اعملي`**.
6. **Init DB tables in BOTH `app.py` AND `core/bot.py`**, and register slash/owner commands on `dp` BEFORE `@dp.message(F.text)`.
7. **Dual Auto-Deploy:** Always run `compileall`, push to GitHub (`env -u GITHUB_TOKEN git push origin main`), AND run `.venv/bin/python deploy_hf.py`.

---

## 4. Exact Build & Deploy Commands
- **Compile Check:**
  ```bash
  cd /workspaces/portfolio/instinct-bot && .venv/bin/python -m compileall -q app.py core features phone handlers voice knowledge
  ```
- **Push to GitHub (PRIVATE) & Deploy to Hugging Face (PRIVATE):**
  ```bash
  cd /workspaces/portfolio/instinct-bot && env -u GITHUB_TOKEN git push origin main && .venv/bin/python deploy_hf.py
  ```
- **Rebuild & Sign Android APK (SDK at `/tmp/android-sdk`, build-tools `34.0.0`, keystore pass `a3melypass`):**
  - `aapt2 compile` -> `aapt2 link` -> `javac -g:none --release 11` -> `d8 --min-api 26` -> `zip` -> `zipalign` -> `apksigner sign --ks android-app/a3mely.keystore --ks-key-alias a3mely --ks-pass pass:a3melypass --key-pass pass:a3melypass --out static/a3mely-companion.apk` -> `apksigner verify`.
