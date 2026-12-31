# A3MELY | اعملي — Master Engineering & AI Handoff Guide

> **AI Quickstart:** Jump directly to the exact file using Section 2 tables + `grep -n`. Keep every `.py` / `.js` module focused and **`< 500` lines** (`< 400` for `pc/` & `pc-agent/`). Communicate with the owner (Mohamed) in concise, natural **Egyptian Arabic** (technical terms & code identifiers in English).

---

## 1. Live System Snapshot (Dec 31, 2026)

| Component | Current Live State |
|---|---|
| **Product** | `A3MELY \| اعملي` (`@A3mely_bot` on Telegram) — by **VORA** |
| **Backend Runtime** | Private HF Space `moshvvban/a3mely-bot` (FastAPI + Gradio 6.33, Python 3.12, ZeroGPU) |
| **Git & CI/CD** | Private GitHub `MOSHVVBAN/a3mely-telegram-bot` — push: `env -u GITHUB_TOKEN git push origin main` |
| **Database & Backup** | Primary: **Supabase PostgreSQL** (`lbaepplqbffazckblkct`, Transaction Pooler `6543`) via per-event-loop `asyncpg` (`core/db.py` + `core/db_pg.py`, `statement_cache_size=0`) & sync `psycopg_pool` (`core/db_pg_sync.py`, `prepare_threshold=None`) — 3,404 historical rows migrated & all 48 sequences synced. Automatic SQLite (`a3mely.db`, WAL) fallback when `DATABASE_URL` is unset; FTS5 kept on local SQLite cache; `core/brain_backup.py` auto-skips when PG is active |
| **Web PWA** | `web-app/` (`version.json: 2026-12-30.21`), Vercel (`https://a3mely-ai.vercel.app/`) |
| **Android APK** | **`v96.0`** (`versionCode=96`, SSoT: `versions.json`), Pure Java SDK 34 (`minSdk=26`, ZERO `androidx.*`), CI: `build_apk.yml` |
| **Windows Desktop** | **`v5.20`** (`version_code=53`, SSoT: `versions.json`, Tauri v2 Rust `desktop-tauri/`), CI: `build_desktop_tauri.yml` |
| **Device Relay ($0)** | Firebase RTDB REST with persistent keep-alive pooling (`phone/firebase_relay.py`, `pc/firebase_relay.py`) |
| **AI & Key Pool** | 6-project Round-Robin pool (`core/api_key_pool.py`). Fast GUI decider: `gemini-3.5-flash-lite` → `3.1-flash-lite` → `3-flash-preview` → `gemini-4-hydrogen` → Groq (`openai/gpt-oss-20b`, `120b`). |
| **User Quotas & Billing** | Free / Pro plans (`core/subscriptions.py`, `core/payment_verifier.py`, `core/web_billing_api.py`, `handlers/billing_handlers.py`, Supabase `billing_subscriptions`/`payment_requests`/`subscription_logs`); 5-hour rolling (`USER_5H_TOKEN_LIMIT=60000`) + Weekly (`USER_WEEKLY_TOKEN_LIMIT=500000`), Pro = 5x (`PRO_5H_TOKEN_LIMIT`, `PRO_WEEKLY_TOKEN_LIMIT`); InstaPay/Vodafone Cash receipt upload + Gemini Vision check + 1-click Telegram Owner approve/reject + HMAC Webhook-ready; percentage-only UI (Owner exempt). |

---

## 2. Clean Directory & Module Map

### A. Entrypoints, Core Agent & AI Infrastructure (`app.py`, `core/`)

| Path | Responsibility |
|---|---|
| `app.py` | HF Spaces FastAPI + Gradio + Telegram bootstrap (DB init #1, `sys.unraisablehook` GC filter, clean `scheduler.shutdown`) |
| `core/bot.py` | Telegram dispatcher, `/start`, `/phone`, `/pc`, scheduler startup (DB init #2) |
| `core/db.py`, `core/db_pg.py`, `core/db_pg_sync.py`, `core/brain_backup.py` | Dual async (`asyncpg`) & sync (`psycopg_pool`) PostgreSQL adapters (`statement_cache_size=0` / `prepare_threshold=None`) + SQLite WAL fallback, SQLite→PG translator (`BIGINT`/`BIGSERIAL`/`RETURNING *`), HF Dataset backup; migrations in `supabase/migrations/` |
| `core/api_key_pool.py` | Thread-safe Gemini/Groq key rotation (`GEMINI_API_KEYS`, `GEMINI_API_KEY_1..15`, `GROQ_API_KEYS`) + 120s/6h/24h cooldowns |
| `core/limiter.py` | Anti-spam burst limiter + 5-hour rolling & weekly token/autonomous quotas (`authorize_ai_request`, `get_user_quota_status`) |
| `core/groq_client.py` | Groq failover (`openai/gpt-oss-20b`, `120b` w/ `reasoning_effort="low"`, `max_tokens >= 1024`, 404 dead-model cache) |
| `core/agent.py`, `core/agent_runtime/` | Main chat ReAct agent (`runner.py`, `helpers.py`, `model_config.py`, `groq_fallback.py`, `post_processors.py`, `distill_hooks.py`, `prompt_modules/core_rules.py`) |
| `core/local_brain.py`, `core/tool_router.py`, `core/tools.py` | Tier-1 `$0` NLU, context-aware dynamic tool router, tool builders (`tools_productivity.py`, `tools_web_docs.py`) |
| `core/skills/`, `core/critic_loop.py`, `core/self_healing_dom.py`, `core/student_model.py` | Voyager `$0` skill replay, Critic quality guard, self-healing DOM store, Student LoRA cascade (`core/student/`) |
| `core/action_confirm.py`, `core/web_session_memory.py`, `core/web_hygiene.py`, `core/speculative_cache.py` | Action confirmation facade, 2h web session memory, edge-first pacing/cache, pre-warmed radar cache |
| `core/scheduler.py`, `core/language_policy.py`, `core/api_usage_tracker.py`, `core/self_hosted_models.py` | Proactive scheduler, language guard, API usage counters, self-hosted model toggles |

### B. Autonomous Device Control & Real-Time Voice (`core/`, `voice/`)

| Path | Responsibility |
|---|---|
| `core/autonomous_device_executor.py` | Unified Android & Windows autonomous task facade + live mid-task steering (`inject_user_steering`) & emergency abort |
| `core/streaming_ui_loop.py` | Observe → Act → Verify streaming loop, `ever_verified` visual done confirmation, `[AUTO-TURN/LLM/EXEC]` diagnostics |
| `core/autonomous_brain.py` | Line-command GUI decider (`gemini-3.5-flash-lite` first, `THINKING_HEADROOM=1536`, exact user text & immediate-stop rules) |
| `core/fast_decision_layer.py`, `core/freefall_commands.py`, `core/freefall_instant.py`, `core/freefall_recovery.py`, `core/som_annotator.py` | Tier-0 instant commands, Tier-1 direct UI resolver, line parser, safety gate, recovery tracker, Set-of-Mark screenshot badges |
| `core/voice_call_ws.py`, `voice_call_protocol.py`, `voice_call_steering.py` | Normal Voice Call (`WS /api/web/call/live`), 350ms instant VAD, `MidTaskVoiceListener` (live mic steering during `tool_busy`) |
| `core/voice_call_tools.py`, `voice_call_executors.py`, `voice_call_mobile.py`, `voice_call_media.py`, `voice_call_prompts.py` | Parallel `asyncio.gather` voice tools, device/web/media executors, silent-by-default prompt |
| `core/study_live_ws.py`, `study_live_protocol.py`, `study_tools.py`, `study_prompts.py`, `study_memory.py`, `study_vision_sync.py`, `study_voice_fallback.py`, `study_voice_stt.py` | Live Study Room WebSocket, whiteboard tools, `StudyPcmVadBuffer` & multi-tier STT (Groq Whisper → Gemini → local) |
| `voice/local_stt.py` | Local CPU `faster-whisper` (`base`, `int8`, `ar`), decodes RIFF WAV via `wave`+`numpy` directly (bypasses PyAV) |

### C. Web PWA Backend & Frontend (`core/web_*`, `web-app/`)

| Path | Responsibility |
|---|---|
| `core/web_api.py`, `core/web_chat_stream.py` | Main `/api/web/*` router (`/chat`, `/chat/stream` SSE — both enforce & record 5h/weekly token quotas via `core/limiter.py`, `/quota`, `/threads`, `/upload`) |
| `core/web_auth.py`, `core/web_security.py`, `core/anti_bot.py`, `core/web_devices_api.py`, `core/email_service.py`, `core/media_storage.py` | Email/password `scrypt v2` auth + Google Sign-In (`/api/web/auth/google`) + EmailJS welcome/reset, Honeypot + Timing + Disposable Email filter + Optional Turnstile + 5-fail Progressive Lockout + 5-try Reset Code Burn + Owner Telegram intrusion alerts (30m cooldown), unified 1-to-1 Email↔Telegram identity, Cloudinary signed storage, HMAC-SHA256 tokens |
| `core/web_threads.py`, `core/thread_titles.py`, `core/media_video_ingest.py`, `core/web_share.py`, `core/web_uploads.py`, `core/web_file_parser.py`, `core/web_bot_adapter.py` | Cloud-synced threads, strict Markdown-free `sanitize_thread_title` + fast async smart titles (`thread_title_updated` SSE), general-purpose full-video (Google Drive streaming to `/tmp` + Gemini Files API + 47h `file_uri` thread cache + auto `LOW` `media_resolution` for >40m/multi-video), public share links, multi-file parser (PDF/DOCX/XLSX/IMG), Telegram-to-Web adapter |
| `core/web_dashboard_api.py`, `core/web_suggestions_api.py`, `core/web_proactive_api.py`, `core/web_billing_api.py`, `core/web_telemetry.py`, `core/web_telemetry_api.py` | Tasks/reminders/monitors API, dynamic personalized `GET /api/web/suggestions`, proactive alerts, Free/Pro billing (`/api/web/billing/plans`, `/submit-receipt`, `/webhook`), internal telemetry & flags |
| `web-app/index.html`, `web-app/version.json`, `web-app/vercel.json` | PWA shell (pre-paint `data-initial-view="settings"` zero-flash guard, guest Login CTA in sidebar/settings header, zero-overflow topbar, Google Sign-In + EmailJS reset, Gemini-style Usage cards, auto-hidden dossier), version manifest, COOP + CSP headers for Google GSI |
| `web-app/js/app.js`, `ui.js`, `api.js`, `auth-modal.js`, `quota-card.js`, `dashboard.js` | Bootstrap, cross-device `syncAccountIdentityFromServer` (hides `tg-link-btn` once linked), auto-recovering connection pill, percentage-only usage cards, auto-hiding dossier card |
| `web-app/js/chat.js`, `chat-bubbles.js`, `chat-suggestions.js`, `chat-extras.js`, `chat-share-export.js`, `threads.js`, `attachments.js` | Thread-bound SSE chat, auto-grow BiDi composer (`240px`), welcome-only suggestions, share/export |
| `web-app/js/call/voice-call.js`, `call-template.js`, `call-actions.js`, `study/audio-engine.js`, `study/room.js` | Floating Voice Call HUD (`SILENT_TEXT_REPLY=true`, `runningWatchdog`), Clean Silence Tail mic engine, Study Room UI |
| `web-app/js/devices.js`, `device-pills.js`, `proactive.js` | Device status/pairing, persistent Settings tab, Android update bridge trigger |
| `web-app/css/` | `tokens.css` (Warm Neutral Light `#F9F8F6` / Dark `#141413`, solid `#0F766E` accent, zero gradients/glows), `layout.css`, `chat.css` (6px arrowless scrollbar), `components.css` (billing bar, upgrade modal, custom file dropzone, interactive quota info popover), `brand-identity.css` (soft segmented tabs), `voice-call.css`, `study-room.css` |

### D. Features, Knowledge, Handlers & Training (`features/`, `knowledge/`, `handlers/`, `training/`)

| Path | Responsibility |
|---|---|
| `features/` — **Documents & Media** | `publication_pdf_builder.py`, `rich_pdf_maker.py`, `pdf_editor.py`, `pdf_structurer.py`, `pdf_merger.py`, `images_to_pdf.py`, `docx_maker.py`, `cv_builder.py`, `doc_exporter.py`, `doc_scanner.py`, `image_ocr.py`, `video_downloader.py`, `video_montage.py`, `qr_maker.py`, `file_compressor.py`, `format_converter.py` |
| `features/` — **Web, Search & Automation** | `cloud_web_reader.py`, `live_search_engines.py`, `live_article_reader.py`, `deep_research.py`, `browser_agent.py`, `playwright_navigator.py`, `playwright_interactive.py`, `web_session_agent.py`, `web_hitl_handoff.py`, `web_cookie_store.py`, `secure_login_vault.py`, `lexmount_client.py`, `web_workflows.py`, `proactive_web_monitor.py`, `vision_screen_agent.py`, `vision_macro_engine.py` |
| `features/` — **Productivity & Life** | `exam_coach.py`, `study_planner.py`, `flashcards.py`, `quiz_maker.py`, `smart_summarizer.py`, `pomodoro.py`, `goal_agent.py`, `freelance_radar.py`, `job_apply_engine.py`, `price_hunter.py`, `price_watchdog.py`, `bills_splitter.py`, `med_tracker.py`, `habits.py`, `daily_negotiator.py`, `islamic_hub.py`, `weather_service.py`, `gold_currency.py`, `user_dossier.py`, `smart_profile.py` |
| `knowledge/` | `semantic_memory_graph.py`, `custom_personas.py`, `episodic_consolidation.py` (`episodic/`), `fts_store.py`, `style_learner.py`, `feedback_trainer.py`, `intent_miner.py`, `distillation/` (LoRA flywheel & exporter) |
| `handlers/` | `bot_callbacks.py`, `billing_handlers.py` (`/upgrade`, `/grant_pro`, `/revoke_pro`, `sub_approve`/`sub_reject`), `bot_feature_handlers.py`, `bot_media_handlers.py`, `islamic_habit_handlers.py`, `ui_views.py` |
| `training/` | `eval_suite.py`, `colab_train_a3mely.ipynb`, `kaggle/` (LoRA training notebooks) |

### E. Android & Windows Companion Apps (`android-app/`, `phone/`, `desktop-tauri/`, `pc/`)

| Path | Responsibility |
|---|---|
| `android-app/.../A3melyWebAppActivity.java` | Main Launcher WebView, `DownloadListener` + `/download/*.apk` external intent, `onShowFileChooser`, `onPause()` WebView freeze when idle, `notifyApkUpdate` bridge |
| `android-app/.../BridgeService.java` | Low-battery/data adaptive polling (`350ms` active → `4s` screen-on → `15-45s` screen-off), `isNetworkAvailable()` guard, adaptive heartbeat (`90s`/`5m`), 15s idle `focusLockGuardLoop`, native APK update notifications |
| `android-app/.../FloatingVoiceService.java` | Floating Call Capsule matching `.vc-pill-bar` (vector mic orb, `⋮⋮` drag grip + freely draggable, `FLAG_KEEP_SCREEN_ON`) |
| `android-app/.../A3melyScreenAgentService.java` | Accessibility UI tree, gestures, PIN unlock, `free_ram`, universal search-bar typing (1.25s `EditText` polling + tap + `ACTION_PASTE`) |
| `android-app/.../TapRippleOverlay.java` | Modern Figma/Skydive curved gliding AI mouse cursor + dual-ring click wave via `TYPE_ACCESSIBILITY_OVERLAY` (`FLAG_NOT_TOUCHABLE`) |
| `android-app/.../DeviceExecutor.java` + Helpers | `DeviceMediaCalendarHelper`, `DeviceFilesHelper`, `DeviceSmsContactsHelper`, `UiMacroExecutor`, `PhoneNotesHelper`, `BackgroundTaskRunner` |
| `phone/` | `android_bridge.py` (`LATEST_APK_VERSION`, `/api/device/poll`, `/api/device/apk-version`), `firebase_relay.py`, `tools/` |
| `desktop-tauri/src-tauri/src/` | Native Rust COM UIA (`win_uia_com.rs`, `win_uia.rs`), workspace/notes/alarms/web (`win_*.rs`), `config.rs`, `lib.rs` |
| `pc/` | `pc_bridge.py`, `device_orchestrator.py`, `firebase_relay.py`, `pc_ui.py` (all `< 400` lines) |

---

## 3. Device Action Catalogs

| Platform | Supported Actions |
|---|---|
| **Android (`DeviceExecutor.java`)** | `screen_read`, `screen_automate`, `screen_capture`, `open_and_read`, `unlock_phone`, `open_app`, `find_apps`, `list_apps`, `open_url`, `web_read`, `web_login`, `web_interact`, `web_hitl_handoff`, `set_alarm`, `dismiss_alarm`, `get_alarms`, `set_timer`, `save_note`/`list_notes`/`read_note`/`delete_note`, `files_*`, `contacts_search`, `sms_read`/`sms_send`, `dial`, `flashlight`, `ringer`, `vol_up`/`vol_down`/`media_control`, `free_ram`, `find_phone`, `lock_phone`, `focus_lock`/`focus_unlock`, `clipboard`, `status`, `ui_macro` |
| **Windows PC (`desktop-tauri` / `pc`)** | `app_launch`, `app_close`, `apps_list`, `windows_list`, `window_control`, `media_control`, `capture_screen`, `mouse_action`, `type_text`, `press_keys`, `uia_read`, `uia_automate`, `web_open`, `web_read`, `web_hitl_handoff`, `alarm_set`/`timer_set`, `notes_action`, `files_*`, `clipboard_*`, `system_stats`, `lock`/`sleep`/`shutdown`/`restart`, `self_update` |

---

## 4. Database Tables (MUST init in BOTH `app.py` AND `core/bot.py`)

- **Core & Devices:** `users`, `messages`, `tasks`, `reminders`, `expenses`, `memories`, `paired_devices`, `paired_pcs`, `pc_pairing_codes`, `pc_copilot_sessions`, `learned_apps`, `user_app_preferences`, `phone_installed_apps_cache`, `pending_app_choices`, `pending_action_confirmations`, `pending_secure_logins`, `user_sessions`, `deferred_phone_commands`, `phone_context_triggers`, `scheduled_web_workflows`, `apk_chat_messages`.
- **Memory & Personas:** `user_smart_profiles`, `semantic_memory_nodes`, `semantic_memory_edges`, `user_custom_personas`, `user_persona_rules`, `daily_episode_buffer`, `episodic_consolidation_runs`.
- **Web, Skills & Automation:** `web_accounts`, `web_user_threads`, `web_shared_chats`, `web_session_state`, `web_session_links`, `web_session_read_pages`, `web_session_cookies`, `web_login_creds`, `lexmount_contexts`, `site_dom_patterns`, `synthesized_skills`, `skill_execution_runs`, `speculative_action_cache`, `critic_eval_logs`, `vision_screen_sessions`, `vision_macro_runs`, `autonomous_goals`, `autonomous_goal_runs`, `proactive_monitors`, `freelance_radar_subs`, `freelance_radar_items`, `web_watchdogs`, `job_applications`, `user_exam_prefs`, `student_settings`, `student_eval_logs`, `training_traces`, `dynamic_eval_cases`.

---

## 5. Non-Negotiable Invariants & Engineering Guardrails

1. **Single Source of Truth Version Bumps (`versions.json` + `scripts/bump_version.py`):** **NEVER** manually edit scattered version numbers across Android, Desktop, Web, or Python files! All backend Python modules read directly from `core/versions.py` (`versions.json`). To bump any release (ONLY when editing `android-app/`, `desktop-tauri/`, or `web-app/`), run `python3 scripts/bump_version.py bump android` (or `desktop` / `web`, with optional `--minor` / `--patch`), which updates `versions.json` and auto-syncs all build/manifest files. Verify with `python3 scripts/bump_version.py --check`.
2. **Pure Android SDK 34 Java & D8 Safety:** ZERO `androidx.*` imports. Target `javac -g:none --release 11` + `d8 --min-api 26`. **NEVER nest an anonymous class (`new Runnable() {}`) inside a `static class`** (D8 8.2.2 NPE on `$StaticInner$1.class` — have the static class `implements Runnable`). Use `TYPE_ACCESSIBILITY_OVERLAY` (not `TYPE_APPLICATION_OVERLAY`) from `AccessibilityService`.
3. **Play Protect & Windows Defender Safety:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `BIND_ACCESSIBILITY_SERVICE` to `AndroidManifest.xml`. On Windows, NEVER use `SetWindowsHookEx`, `WH_KEYBOARD`, `pynput`, `keyboard`, `WriteProcessMemory`, `CreateRemoteThread`, or UPX.
4. **Tauri Desktop ACL & Version Sync (when editing `desktop-tauri/`):** Bump version ONLY via `python3 scripts/bump_version.py bump desktop`. Register every new `#[tauri::command]` in `lib.rs`, `build.rs`, `permissions/allow-a3mely-commands.json`, and `BRIDGE_INIT_JS`.
5. **Facade Dynamic Lookup & Adaptive Fallbacks:** Sub-modules behind facades (`core/agent.py`, `features/freelance_radar.py`, `phone/android_tools.py`) must resolve patchable collaborators dynamically. Always provide multi-source fallbacks; never hardcode brittle single-path assumptions.
6. **Social Anti-Ban & Privacy:** Never allow `browse_website_via_phone(mode="edit")` on Facebook/Instagram/TikTok/X/Snapchat. Keep all repos/datasets strictly private. Never put bare Secure Login Portal URLs in LLM prompts (always call `secure_website_login_and_read`).
7. **Universal Solutions & Clean UI:** NEVER anchor prompts/logic to a single user example, site, or subject. NEVER use raw emoji stickers in UI (use SVG icons). Never expose internal filenames/selectors/jargon in user replies.
8. **Arabic Language Priority (`core_rules.py`):** If a user message contains **ANY Arabic words/question** (even attached to pasted English text/code), reply in natural Egyptian Arabic keeping technical terms in English. Only reply purely in English if the entire message has zero Arabic or requests an English deliverable.
9. **AI Keys, Models & Quotas (`api_key_pool.py`, `autonomous_brain.py`, `groq_client.py`):**
   - `AQ.*` AI Studio keys work with standard `genai.Client(api_key=key)` — **NEVER pass `vertexai=True`** (403 `aiplatform.googleapis.com` disabled).
   - Keep `gemini-3.5-flash-lite` FIRST in `_get_fast_decider_model_chain()`, `THINKING_HEADROOM = 1536`, 6h cooldown on `PerDay`/`limit: 0`, and never retry already-cooled keys in the same loop.
   - Groq uses `("openai/gpt-oss-20b", "openai/gpt-oss-120b")` (NOT `llama-3.3-70b-versatile` → 404); pass `reasoning_effort="low"` and `max_completion_tokens >= 1024`.
10. **Voice Call & Steering (`voice_call_ws.py`, `voice_call_steering.py`, `voice-call.js`, `audio-engine.js`):**
    - Keep `SILENT_TEXT_REPLY = true`, `END_SENSITIVITY_HIGH`, `silenceDurationMs: 350`, `START_OF_ACTIVITY_INTERRUPTS`, `audio_pause_until = 0.0`, and Clean Digital Silence Tail in `audio-engine.js`.
    - Route `tool_busy` mic PCM through `MidTaskVoiceListener` (`rms_threshold=920`, `min_speech_sec=0.42s`, filter standalone `"شكراً"`/`"thanks"` knock hallucinations).
    - Keep `runningWatchdog` in `voice-call.js` and auto-retrying `/health` in `ui.js`.
11. **Web App Security, CSS & DOM Hygiene:**
    - Run `node --check` AND `tests/test_repo_integrity.py` (includes `test_zero_broken_web_app_es_imports`, verifying every ES named import resolves to a real export). Never interpolate untrusted strings into `innerHTML` (use `textContent`). Keep public Admin panel removed from `web-app/index.html`.
    - Clear all thread/account keys on logout/switch; no silent guest downgrade on `401`; thread-bound streaming (`originThreadId`); idempotent retries.
    - **1-to-1 Unified Identity:** Real Telegram UIDs are `1..799_999_999_999`, standalone email accounts are `800B..899B`, guests are `>= 900B`. Always sync `email` + `telegram_linked` + `user_name` from server (`get_account_identity`), hide `tg-link-btn` when linked, and reject cross-email Telegram merges.
    - **Zero-Flash Settings, Clean Header & Unified Cards:** Keep pre-paint `data-initial-view="settings"` in `index.html` `<head>` + `layout.css`; **NEVER display technical server-connection status indicators (`• متصل`) in the header UI** (only show transient alerts if offline); keep header actions as minimal ghost icon-only buttons (`34px × 34px`, no border/background until hover) with `#share-chat-btn` hidden on empty chats; keep "خطتك الحالية" integrated as the top header inside `#user-quota-card` and pre-fetch `/api/web/billing/plans` into `localStorage` for instant Pro modal open; hide `#dossier-settings-card` when it has no facts beyond the user's name.
    - **Chromium Scrollbars:** Wrap `scrollbar-width` inside `@supports not selector(::-webkit-scrollbar)` and hide `::-webkit-scrollbar-button`.
    - **BiDi Composer:** Keep `dir="auto"` + `unicode-bidi: plaintext` with `.composer-input:placeholder-shown { direction: rtl; text-align: right; }`.
    - **Test-Enforced `< 500` Line Files:** `core/autonomous_brain.py`, `core/voice_call_ws.py`, `core/voice_call_executors.py`, `core/voice_call_protocol.py`, `core/voice_call_tools.py`, `core/voice_call_prompts.py`, `web-app/js/call/voice-call.js`.
12. **Startup & Runtime Hygiene (`app.py`):** Guard `if not scheduler.running: scheduler.start()`, shut down `scheduler` & cancel pending tasks in `finally:`, wrap `_register_commands` in `try/except`, and keep the `sys.unraisablehook` filter for Python 3.12 `BaseEventLoop.__del__` fd `-1`.
13. **Security & Anti-Enumeration (Site-Wide):**
    - **Zero Information Disclosure:** NEVER reveal in any API response or UI message whether an email exists, belongs to an admin (`IMMUTABLE_ADMIN_EMAIL`), is linked to Telegram, or failed only on password. Login always returns uniform `401` `"بيانات الدخول غير صحيحة."` (with constant-time dummy `scrypt` check on missing emails); Register always returns uniform `400` `"تعذّر إنشاء الحساب بهذه البيانات، جرّب تسجيل الدخول أو استخدام بريد آخر."`; `/forgot-password` always returns `"إذا كان البريد مسجلاً لدينا فستصلك رسالة قريباً."`.
    - **No Raw Exceptions to Users:** All `core/web_*.py` endpoints log raw exceptions/stack traces server-side only and return clean generic Arabic messages (zero table names, SQL, or exception text).
    - **Strong Password Storage & Policy:** `core/web_auth.py` uses `scrypt(n=2**15, r=8, p=1, dklen=64)` + 32-byte random salt + optional `PASSWORD_PEPPER` (`v2$` prefix) with `hmac.compare_digest` and transparent legacy `v1` re-hash on login; `core/anti_bot.py` enforces strong passwords (`>= 8` chars, letters + digits, anti-repetition, common-password blocklist) on register/change/reset; passwords are NEVER logged or sent to telemetry.
14. **Mobile-First, Multi-Screen Responsiveness & SEO/GEO (`web-app/`):**
    - Every UI change in `web-app/` MUST be fully responsive from `320px` (small mobile) up to `1440px+` (desktop) with **zero horizontal scroll** and **zero fixed-px widths** that overflow narrow viewports.
    - All modals MUST enforce `max-width: min(<desktop_max>, calc(100vw - 24px))` and all embedded third-party widgets (such as Google GSI `renderButton`) MUST calculate width dynamically from their container (`Math.max(220, Math.min(el.clientWidth || 300, 360))`) inside `width: 100%; max-width: 100%; overflow: hidden;`.
    - Always declare FastAPI `BaseModel` request schemas at **module level** (never inside router builder functions when `from __future__ import annotations` is active, otherwise FastAPI treats them as query params and returns `422`).
    - **SEO & GEO/AIO Assets:** Keep `web-app/robots.txt`, `web-app/sitemap.xml`, `web-app/llms.txt`, `web-app/llms-full.txt`, static landing page `web-app/about.html` (`/about` & `/features`), JSON-LD (`Organization` + `SoftwareApplication` + `FAQPage`), and `web-app/assets/og-cover.jpg` in sync with product features/pricing; load Google Fonts & KaTeX asynchronously so hard refresh never blocks First Paint.
    - **Crisp Neutral + Solid Brand Accent (`tokens.css`):** Keep `#FFFFFF`/`#F7F7F8` (light) and `#09090B`/`#111113`/`#18181B` (dark) neutral surfaces with solid Cobalt Blue `--accent` (`#2563EB` light / `#3B82F6` dark, zero gradients), true green `--success` (`#16A34A` / `#22C55E`) for online/connected indicators, `<bdi>` + `\u200F` (RLM) for mixed RTL/LTR greeting punctuation, and rich Markdown (`appendRichInline` + `<br>` splitting) inside table cells (`renderers.js`).
    - **SQLite FTS5 Guard on Postgres:** Always guard `kb_fts` and `semantic_memory_fts` queries/writes with `not is_postgres_enabled()` (`knowledge/fts_store.py`, `knowledge/semantic_memory_graph.py`).
    - **PDF Diagrams & Multi-File Thread Memory:** `features/diagram_renderer.py` renders fenced `plantuml`/`mermaid`/`dot`/`graphviz` blocks via Kroki REST API (10s timeout + SHA-256 cache) and unwraps inline `<svg>` into `.pdf-diagram` figures for both `publication_pdf_builder.py` and `rich_pdf_maker.py`, with post-export `inspect_pdf_bytes` reporting in `core/tools_web_docs.py`. `core/web_uploads.py` retains up to 12 extracted documents per `(user_id, thread_id)` (3h TTL) so multi-turn follow-ups never lose earlier uploaded lectures.
    - **Client-Side History API Routing (`web-app/js/router.js` + `web-app/vercel.json`):** Clean URLs (`/`, `/c/:threadId`, `/settings`, `/settings/devices`, `/study`, `/s/:shareId` + legacy `?share=`), dynamic `document.title`, Back/Forward `popstate` sync, pre-paint `location.pathname` settings guard in `index.html`, absolute `/css/` & `/js/` asset paths, and explicit SPA rewrites in `vercel.json` without overriding `/api/*` or static SEO files.

---

## 6. Verification & Deploy Commands

```bash
# 1. Core + DB + Billing + Security + Voice + Autonomous + Integrity suite (71 tests, ~5s)
python3 -m compileall -q app.py core features phone pc voice handlers && \
python3 -m unittest tests/test_db_pg.py tests/test_subscriptions.py tests/test_security_hardening.py tests/test_voice_call.py tests/test_control_overhaul.py tests/test_freefall_control.py tests/test_study_live_resilience.py tests/test_study_voice_fallback.py tests/test_repo_integrity.py -v

# 2. JS syntax check
node --check web-app/js/app.js web-app/js/chat.js web-app/js/ui.js web-app/js/devices.js web-app/js/quota-card.js web-app/js/call/voice-call.js

# 3. Push to private GitHub (auto-triggers APK/Desktop CI + HF Space sync)
env -u GITHUB_TOKEN git push origin main
```
