# A3MELY | اعملي — Master Engineering & AI Handoff Guide

> **AI TOKEN-SAVER RULES:**
> 1. **Jump Direct:** Use the Module Map below + `grep -n` for exact line numbers — NEVER read unrelated files.
> 2. **Strict Modularity:** Keep every `.py` / `.js` module focused and **`< 500` lines** (`< 400` enforced for `pc/` & `pc-agent/`). Split behind thin facades so imports/tests never break.
> 3. **Reply Language:** Communicate with the owner (Mohamed) in concise, natural **Egyptian Arabic** (technical terms & code identifiers in English).

---

## 1. Live System Snapshot (Dec 30, 2026)

| Component | Current Live State |
|---|---|
| **Product** | `A3MELY \| اعملي` (`@A3mely_bot`) — by **VORA** |
| **Backend Host** | Private HF Space `moshvvban/a3mely-bot` (FastAPI + Gradio 6.33, Python 3.12, ZeroGPU) |
| **Git & Deploy** | Private GitHub `MOSHVVBAN/a3mely-telegram-bot` — push via `env -u GITHUB_TOKEN git push origin main` |
| **Database** | Async SQLite (`a3mely.db`, WAL) via `core/db.py` -> Private HF Dataset `moshvvban/a3mely-brain-db` |
| **Web PWA** | `web-app/` (`version.json: 2026-12-30.18`), hosted on Vercel (`https://a3mely-ai.vercel.app/`) |
| **Android APK** | **`v94.0`** (`versionCode=94`), Pure Java SDK 34 (`minSdk=26`, ZERO `androidx.*`), built by `.github/workflows/build_apk.yml` |
| **Windows App** | **`v5.19`** (`version_code=52`, Tauri v2 Rust `desktop-tauri/`), built by `.github/workflows/build_desktop_tauri.yml` |
| **Device Relay** | `$0` Firebase RTDB REST with persistent keep-alive pooling (`phone/firebase_relay.py`, `pc/firebase_relay.py`) |
| **AI & Key Pool** | Multi-project Round-Robin pool (`core/api_key_pool.py`: `GEMINI_API_KEYS` / `GEMINI_API_KEY_1..15`, `GROQ_API_KEYS`). Fast GUI decider: `gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite` -> `gemini-3-flash-preview` -> `gemini-4-hydrogen` -> Groq (`openai/gpt-oss-20b`, `120b`). |
| **User Quotas** | 5-hour rolling (`USER_5H_TOKEN_LIMIT=60000`) + Weekly (`USER_WEEKLY_TOKEN_LIMIT=500000`) via `core/limiter.py` & `GET /api/web/quota` (Owner exempt). |

---

## 2. Fast Module Map

### Entrypoints & Core (`app.py`, `core/`)
- `app.py` — HF Spaces FastAPI + Gradio + Telegram bootstrap (DB init #1, `sys.unraisablehook` GC filter, clean `scheduler.shutdown` on restart).
- `core/bot.py` — Telegram dispatcher, `/start`, `/phone`, `/pc`, scheduler startup (DB init #2).
- `core/api_key_pool.py` — Thread-safe Gemini/Groq key rotation + 120s/6h/24h cooldowns (`make_genai_client`, `iter_gemini_api_keys`, `report_key_error`).
- `core/limiter.py` — Per-minute anti-spam + 5-hour rolling & weekly token/autonomous quotas (`authorize_ai_request`, `check_user_daily_quota`, `get_user_quota_status`).
- `core/groq_client.py` — Groq failover (`openai/gpt-oss-20b`, `openai/gpt-oss-120b` with `reasoning_effort="low"`, `max_tokens >= 1024`, 404 dead-model cache).
- `core/agent.py` + `core/agent_runtime/` — Main chat ReAct agent (`helpers.py`, `model_config.py`, `runner.py`, `prompt_modules/core_rules.py`).
- `core/autonomous_device_executor.py` + `core/streaming_ui_loop.py` + `core/autonomous_brain.py` + `core/fast_decision_layer.py` + `core/freefall_commands.py` + `core/freefall_instant.py` + `core/freefall_recovery.py` + `core/som_annotator.py` — 3-tier Freefall autonomous UI control engine for Android & Windows, with live mid-task steering (`inject_user_steering`), `[AUTO-TURN/LLM/EXEC]` diagnostics, and `ever_verified` visual done confirmation.
- `core/voice_call_ws.py` + `voice_call_protocol.py` + `voice_call_steering.py` + `voice_call_tools.py` + `voice_call_executors.py` + `voice_call_prompts.py` — Normal Voice Call (`WS /api/web/call/live`), instant 350ms VAD, `MidTaskVoiceListener` (mic steering/abort during `tool_busy`), silent-by-default text replies.
- `core/study_live_ws.py` + `study_live_protocol.py` + `study_tools.py` + `study_prompts.py` + `study_memory.py` + `study_vision_sync.py` + `study_voice_fallback.py` + `study_voice_stt.py` — Live Study Room & shared `StudyPcmVadBuffer` / multi-tier STT.
- `core/web_api.py` + `web_chat_stream.py` + `web_auth.py` + `web_security.py` + `web_devices_api.py` + `web_dashboard_api.py` + `web_proactive_api.py` + `web_threads.py` + `web_uploads.py` + `web_share.py` + `web_file_parser.py` + `web_bot_adapter.py` — Standalone Web PWA REST/SSE backend.
- `voice/local_stt.py` — Local CPU `faster-whisper` (`base`, `int8`, `ar`), decodes RIFF WAV via `wave`+`numpy` directly (bypasses PyAV `metadata_errors`).

### Web PWA (`web-app/`)
- `web-app/index.html` + `version.json` + `server.ts` (CSP `frame-ancestors 'none'`, `X-Frame-Options: DENY`).
- `web-app/js/app.js` — App bootstrap, view restore across refresh (`a3mely_active_view`), Settings wiring (public Admin panel intentionally removed).
- `web-app/js/chat.js` + `chat-bubbles.js` + `chat-suggestions.js` + `chat-extras.js` + `chat-share-export.js` + `threads.js` — Thread-bound SSE chat, auto-growing composer (`240px`), BiDi `dir="auto"` + `:placeholder-shown` RTL, welcome-only suggestions.
- `web-app/js/quota-card.js` — User 5-hour & weekly token progress bars + Arabic reset countdown (`GET /api/web/quota`).
- `web-app/js/call/voice-call.js` + `call-template.js` + `call-actions.js` — Floating Voice Call HUD (`SILENT_TEXT_REPLY = true`, `runningWatchdog`, Clean Silence Tail via `study/audio-engine.js`).
- `web-app/js/devices.js` + `device-pills.js` + `auth-modal.js` + `ui.js` + `proactive.js` + `attachments.js` + `study/room.js` — Devices pairing/status, auto-recovering connection pill, auth modal, Study Room UI.
- `web-app/css/` — `tokens.css`, `layout.css`, `chat.css` (6px arrowless webkit scrollbar), `components.css`, `brand-identity.css`, `voice-call.css`, `study-room.css`.

### Android Companion (`android-app/src/ai/vora/a3mely/`) & Server Bridge (`phone/`)
- `A3melyWebAppActivity.java` — Main Launcher WebView hosting live PWA, `DownloadListener` + `/download/*.apk` external intent, `onShowFileChooser`, `onPause()` WebView timer freeze when not in call, `notifyApkUpdate` JS bridge.
- `BridgeService.java` — Foreground service with adaptive low-battery/data polling (`350ms` active -> `4s` screen-on idle -> `15-45s` screen-off/power-save), `isNetworkAvailable()` offline guard, adaptive heartbeat (`90s`/`5m`), 15s idle `focusLockGuardLoop`, and background native APK update notifications (`GET /api/device/apk-version`).
- `FloatingVoiceService.java` — Native overlay Call Capsule matching `.vc-pill-bar` (vector mic orb with idle/running/muted states, `⋮⋮` drag grip + freely draggable from grip/orb/pill, `FLAG_KEEP_SCREEN_ON`).
- `A3melyScreenAgentService.java` — Deep Accessibility UI tree, gestures, PIN unlock, `free_ram` (`GLOBAL_ACTION_RECENTS` + clear all), and universal search-bar typing (1.25s `EditText` polling + tap fallback + `Clipboard + ACTION_PASTE`).
- `TapRippleOverlay.java` — Modern Figma/Skydive curved gliding AI mouse cursor + dual-ring click wave using `TYPE_ACCESSIBILITY_OVERLAY` (`FLAG_NOT_TOUCHABLE`).
- `DeviceExecutor.java` + `DeviceMediaCalendarHelper.java` + `DeviceFilesHelper.java` + `DeviceSmsContactsHelper.java` + `UiMacroExecutor.java` + `PhoneNotesHelper.java` + `BackgroundTaskRunner.java` — Hardware/media/files/SMS/notes/macros.
- `phone/android_bridge.py` + `phone/firebase_relay.py` + `phone/tools/` — Device auth, `/api/device/poll`, `/api/device/apk-version`, `LATEST_APK_VERSION`.

### Windows PC Companion (`desktop-tauri/`, `pc/`, `pc-agent/`)
- `desktop-tauri/src-tauri/src/` — Tauri v2 Rust native app (`win_uia_com.rs`, `win_uia.rs`, `win_workspace.rs`, `win_notes_clip.rs`, `win_alarms.rs`, `win_web_edge.rs`, `config.rs`, `lib.rs`).
- `pc/` — `pc_bridge.py`, `device_orchestrator.py`, `firebase_relay.py`, `pc_ui.py` (`< 400` lines each).

---

## 3. Device Action Catalogs

| Platform | Key Actions |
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

1. **5-Place APK Version Bump (ONLY when editing `android-app/`):** Update ALL 5 together: `android-app/AndroidManifest.xml` (`versionCode`/`versionName`), `BridgeService.java` (`APP_VERSION_CODE`), `A3melyWebAppActivity.java` (`APP_VERSION_CODE`), `MainActivity.java` (`info.put("ver", N)`), and `phone/android_bridge.py` (`LATEST_APK_VERSION`).
2. **Pure Android SDK 34 Java & D8 Safety:** ZERO `androidx.*` imports. Target `javac -g:none --release 11` + `d8 --min-api 26`. **NEVER put an anonymous inner class (`new Runnable() {}`) inside a `static class`** — D8 8.2.2 crashes with NPE on `$StaticInner$1.class` (have the static class `implements Runnable` instead). Use `TYPE_ACCESSIBILITY_OVERLAY` (NOT `TYPE_APPLICATION_OVERLAY`) from `AccessibilityService` contexts.
3. **Play Protect & Defender Zero-Risk:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `BIND_ACCESSIBILITY_SERVICE` to `AndroidManifest.xml`. On Windows, NEVER use `SetWindowsHookEx`, `WH_KEYBOARD`, `pynput`, `keyboard`, `WriteProcessMemory`, `CreateRemoteThread`, or UPX.
4. **4-Place Tauri Desktop Bump & 3-Place ACL (when editing `desktop-tauri/`):** Bump `config.rs`, `build_desktop_tauri.yml`, `pc/pc_bridge.py`, `pc/pc_ui.py`. Register every new `#[tauri::command]` in `lib.rs`, `build.rs`, `permissions/allow-a3mely-commands.json`, and `BRIDGE_INIT_JS`.
5. **Universal Zero-Anchoring & Clean UI:** NEVER hardcode specific websites, subjects, or user examples in prompts/logic. NEVER use raw emoji stickers in UI (use SVG icons). Never expose internal jargon/paths/URLs in user replies.
6. **Language Priority (`core_rules.py`):** If a user message contains **ANY Arabic words/question** (even attached to pasted English text/code), reply in natural Egyptian Arabic keeping technical terms in English. Only reply purely in English if the ENTIRE message has zero Arabic or requests an English deliverable.
7. **AI Keys, Models & Quotas (`api_key_pool.py`, `autonomous_brain.py`, `groq_client.py`):**
   - `AQ.*` AI Studio keys work with standard `genai.Client(api_key=key)` — **NEVER pass `vertexai=True`** (causes 403 `aiplatform.googleapis.com` disabled).
   - Keep `gemini-3.5-flash-lite` FIRST in `_get_fast_decider_model_chain()` (sub-second TTFT; `gemini-4-hydrogen` takes >12s and has 20/day Free Tier limit). Keep `THINKING_HEADROOM = 1536`, 6h cooldown on `PerDay`/`limit: 0`, and never retry already-cooled keys in the same loop.
   - Groq only has `openai/gpt-oss-20b` & `120b` (NOT `llama-3.3-70b-versatile` -> 404); pass `reasoning_effort="low"` and `max_completion_tokens >= 1024` for `gpt-oss-*`.
8. **Voice Call & Steering (`voice_call_ws.py`, `voice_call_steering.py`, `voice-call.js`, `audio-engine.js`):**
   - Keep `SILENT_TEXT_REPLY = true`, `END_SENSITIVITY_HIGH`, `silenceDurationMs: 350`, `START_OF_ACTIVITY_INTERRUPTS`, `audio_pause_until = 0.0`, and Clean Digital Silence Tail in `audio-engine.js`.
   - Route `tool_busy` mic PCM through `MidTaskVoiceListener` (`rms_threshold=920`, `min_speech_sec=0.42s`, filter standalone `"شكراً"`/`"thanks"` knock hallucinations).
   - Keep `runningWatchdog` in `voice-call.js` and auto-retrying `/health` in `ui.js`.
9. **Web App Security, CSS & DOM Hygiene:**
   - Run `node --check` on edited `web-app/js/**/*.js`. Never interpolate untrusted strings into `innerHTML` (use `textContent`). Keep public Admin panel removed from `web-app/index.html`.
   - Strict logout/account-switch cleanup (`a3mely_web_threads_v1`, `a3mely_active_thread_id`, `a3mely_deleted_thread_ids_v1`), no silent guest downgrade on `401`, thread-bound streaming (`originThreadId`), idempotent retries.
   - **Chromium Scrollbars:** NEVER set `scrollbar-width` outside `@supports not selector(::-webkit-scrollbar)` (Chrome 121+ ignores `::-webkit-scrollbar` otherwise); hide `::-webkit-scrollbar-button`.
   - **BiDi Composer:** Keep `dir="auto"` + `unicode-bidi: plaintext` with `.composer-input:placeholder-shown { direction: rtl; text-align: right; }`.
   - **Strict `< 500` Line Files (test-enforced):** `core/autonomous_brain.py`, `core/voice_call_ws.py`, `core/voice_call_executors.py`, `core/voice_call_protocol.py`, `core/voice_call_tools.py`, `core/voice_call_prompts.py`, `web-app/js/call/voice-call.js`.
10. **Startup & Runtime Hygiene (`app.py`):** Guard `if not scheduler.running: scheduler.start()`, shut down `scheduler` & cancel pending tasks in `finally:`, wrap `_register_commands` in `try/except`, and keep the `sys.unraisablehook` filter for Python 3.12 `BaseEventLoop.__del__` fd `-1`.

---

## 6. Verification & Deploy Commands

```bash
# 1. Fast Core + Voice + Autonomous + Integrity suite (41 tests, ~4s)
python3 -m compileall -q app.py core features phone pc voice && \
python3 -m unittest tests/test_voice_call.py tests/test_control_overhaul.py tests/test_freefall_control.py tests/test_study_live_resilience.py tests/test_study_voice_fallback.py tests/test_repo_integrity.py -v

# 2. JS syntax check
node --check web-app/js/app.js web-app/js/chat.js web-app/js/ui.js web-app/js/devices.js web-app/js/quota-card.js web-app/js/call/voice-call.js

# 3. Push to private GitHub (auto-triggers APK/Desktop CI + HF Space sync)
env -u GITHUB_TOKEN git push origin main
```
