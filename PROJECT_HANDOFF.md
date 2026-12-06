# A3MELY | اعملي — Complete Project Handoff & AI Context

> **Purpose:** Give this file to any AI assistant (or in a new chat) to immediately understand the entire architecture, live deployment, build pipeline, and strict rules without re-explaining anything.

## 1. Project Identity & Live Hosting
- **Bot Name:** `A3MELY | اعملي` (`@A3mely_bot` on Telegram) — developed by **VORA** (contact: `01098290657`).
- **Workspace Path:** `/workspaces/portfolio/instinct-bot`
- **Production Host:** Hugging Face Spaces (`moshvvban/a3mely-bot`, Gradio SDK 6.33.0, Python 3.12, ZeroGPU).
  - Public URL: `https://moshvvban-a3mely-bot.hf.space`
- **Persistent DB Backup:** Private HF Dataset `moshvvban/a3mely-brain-db` (`brain_backup.py` restores `instinct.db` on startup and syncs every ~4 minutes).
- **AI Model:** `gemini-3.5-flash-lite` (used only as fallback when local brain cannot handle a request).

---

## 2. Modular Architecture (File Map)

### Core Bot & Entrypoints
- `app.py` — Hugging Face Spaces entrypoint: restores DB, starts Telegram bot polling in background thread, launches Gradio (`ssr_mode=False`), exposes `/health`, `/pc`, `/download/a3mely-companion.apk`, `/oauth/google/callback`, `/api/device/*`, `/api/pc/*`.
- `bot.py` — Aiogram handlers, commands, callbacks, flood/safety shields, and local polling entrypoint.
- `agent.py` — Gemini agent runner, dynamic prompt (user style, memories, open tasks, connected phone/PC state), self-learning hooks, and output secret redaction.
- `tools.py` — Gemini function-calling tools (tasks, expenses, alarms, Meet/Gmail, web search/read, price hunter, quiz maker, Excel/PDF export, price watchdog, PC workspace, Android tools).
- `db.py` — Async SQLite (`instinct.db`, WAL mode) for users, tasks, expenses, reminders, memories, shortcuts, and global usage.
- `ui_views.py` — Inline keyboards and clean user-facing views (`/phone`, `/google`, `/stats`, tasks, reminders, expenses).
- `scheduler.py` — APScheduler for hourly morning briefings and reminders.
- `limiter.py` — Per-user AI rate limit and global daily safety cap.
- `moderation.py` & `security.py` — Local profanity/NSFW shield, 3-strike mute, prompt-injection/SQLi blocker, anti-flood (20 msgs/10s), and secret redaction.

### Hybrid Local-First Brain (`$0` API)
- `local_brain.py` — Deterministic NLU router: greetings, developer info (VORA), shortcuts, alarms, expenses, tasks, smart routines, PC commands, price hunting, Excel/PDF export, Android commands, and FTS5 KB lookup.
- `alarm_parser.py` — Parses Arabic/English relative, daily, and weekday/date alarms.
- `knowledge/` package:
  - `text_utils.py` — Arabic normalization, light stemming, privacy sanitizer (`sanitize_and_validate_qa`), and TTL calculation.
  - `fts_store.py` — SQLite `FTS5` knowledge base (`kb_entries`, `kb_fts`, `kb_votes` for 👍/👎).
  - `intent_miner.py` — Auto-learns new Egyptian slang templates from Gemini tool calls.
  - `style_learner.py` — Passively learns user dialect (`ar_eg`/`ar_msa`/`en`), tone (`casual`/`pampered`/`formal`), and verbosity.
  - `seed_data.py` — Starter slang patterns and Q&As.

### Android Phone Controller (`android-app/` + `android_bridge.py` + `android_tools.py`)
- `android_bridge.py` — HTTP long-polling bridge (`/api/device/pair`, `/poll`, `/result`), battery guardian alerts (<=15% low, 100% full), and live GPS location forwarding.
- `android_tools.py` — Zero-API Arabic Android NLU + Gemini tools + self-learning `learned_apps` table (e.g. `بيس موبايل -> jp.konami.pesam`).
- `smart_routines.py` — Multi-step Android macros (`وضع النوم`, `وضع المذاكرة`, `وضع الخروج`, and user-taught routines).
- `android-app/` (Pure Java, Android SDK 34, `minSdk 26`, signed `APK v10.0` at `static/a3mely-companion.apk`):
  - `MainActivity.java` — Clean light UI (`اعملي`) for 6-digit pairing & permissions (Overlay, DND, Battery Optimization, Location, Device Admin).
  - `BridgeService.java` — Foreground service polling `/api/device/poll` + `focusLockGuardLoop` (enforces `focus_lock` by re-locking screen if unlocked before timer expires).
  - `DeviceExecutor.java` — Executes `set_alarm` (native Clock), `set_timer`, `flashlight`, `ringer`, `find_phone`, `lock_phone`, `focus_lock`, `focus_unlock`, `open_app` (with installed app search), `play_store_open`, `list_apps`, `dial`, `intent_action` (YouTube/Maps/WhatsApp), `tts`, `clipboard`, `shake_config`, `locate_phone`.
  - `ShakeDetectorHelper.java` — Programmable double-shake accelerometer gesture.
  - `A3melyDeviceAdminReceiver.java` — Official `DevicePolicyManager.lockNow()` receiver.
  - `AlarmReceiver.java` & `AlarmRingActivity.java` — Exact alarm fallback UI.

### Productivity & Integrations
- `pc_bridge.py` & `static/a3mely_pc.html` (`static/pc_web.html` served at `/pc`) — Browser File System Access portal (`showDirectoryPicker`) to browse/fetch files from a chosen PC folder/drive with near-zero bandwidth (no Python/firewall issues).
- `price_watchdog.py` — Background 15-min monitor for URLs or auto-discovered product prices by name.
- `price_hunter.py` — Compares live EGP prices across Egyptian stores (Amazon.eg, Noon, B.TECH, Jumia, 2B, Dream2000).
- `quiz_maker.py` — Sends native clickable Telegram Quiz Polls (`type="quiz"`).
- `doc_exporter.py` — Generates RTL `.xlsx` spreadsheets (`=SUM` formulas) and RTL Arabic `.pdf` documents.
- `google_workspace.py` & `calendar_ics.py` — Optional OAuth2 sync for Google Calendar, Meet, and Gmail.

---

## 3. Strict Rules & Forbidden Actions ("الحاجات الممنوعة")
1. **Modular Code Only:** NEVER put 1000 lines in one file. Keep files small, focused, and split into clean modules.
2. **No Play Protect Triggers:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `NotificationListenerService` to `AndroidManifest.xml` — Google Play Protect blocks sideloaded APKs that declare it.
3. **Alarms Go to Phone Only:** Do NOT create chat-based alarm nagging or `.ics` spam when setting alarms; alarms go directly to the paired Android phone's Clock (or prompt `/phone` if unpaired).
4. **Hide Internal Technical Details:** NEVER show `API`, `Gemini`, `FTS5`, `Bridge`, `$0`, or raw direct APK download URLs in user-facing Telegram messages (`/phone`, `/stats`, etc.).
5. **Hugging Face Gradio Rules:** In `app.py`, Gradio MUST own port `7860` with `demo.launch(prevent_thread_lock=True, ssr_mode=False)`, then inject FastAPI routes into `demo.app.router.routes`. ZeroGPU Spaces require at least one `@spaces.GPU` decorated function.
6. **Secrets & Repo Hygiene:** NEVER commit `.env`, `*.db`, `*.keystore`, or API/HF/GitHub tokens to git or Hugging Face public files.
7. **Timeout Safety:** Keep operations fast (< 300s) and never leave hanging background tasks in this chat environment.

---

## 4. Build & Deploy Commands
- **Rebuild & Sign Android APK** (requires Java 21 + Android SDK 34 `build-tools;34.0.0`):
  - `aapt2 compile --dir android-app/res` -> `aapt2 link` -> `javac --release 11` -> `d8 --min-api 26` -> `zip` -> `zipalign` -> `apksigner sign` -> `static/a3mely-companion.apk`.
- **Deploy to Hugging Face Space:**
  - `HF_TOKEN=<write_token> python deploy_hf.py`
