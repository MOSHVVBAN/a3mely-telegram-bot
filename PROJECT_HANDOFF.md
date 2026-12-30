# A3MELY | اعملي — Master Project Handoff & AI Architecture Guide

> **AI QUICKSTART & TOKEN-SAVER RULES:**
> 1. **Single Source of Truth:** Every path, version, table, Android/PC action, and invariant below reflects the exact live codebase (**APK `v81.0`**, **Windows Desktop App `v5.19` (`ver=52`, Tauri v2 Rust `~6.4 MB`)**, **154 automated tests**).
> 2. **Zero Wasteful Reading:** Use the Directory Map below to jump directly to the exact file, and use `grep -n` for exact line numbers — NEVER read unrelated files.
> 3. **Strict Modularity Rule:** Keep every new or modified module small and focused (~150–350 lines; **strictly `< 500` lines for ALL production `.py` files**, `< 400` enforced by test for `pc/` & `pc-agent/`). NEVER build monoliths! When splitting an existing module, keep a thin backward-compatible facade at the original path so imports and tests never break.

---

## 1. Quick System Snapshot

| Property | Value |
|---|---|
| **Bot & Companion Name** | `A3MELY \| اعملي` (`@A3mely_bot` on Telegram) — by **VORA** (Founder: Mohamed) |
| **Production Runtime** | Private Hugging Face Space `moshvvban/a3mely-bot` (Gradio SDK 6.33.0, Python 3.12, ZeroGPU) |
| **Git Repository** | Private GitHub `MOSHVVBAN/a3mely-telegram-bot` (push: `env -u GITHUB_TOKEN git push origin main`) |
| **Database & Backup** | Async SQLite (`a3mely.db`, WAL mode) via `core/db.py` -> Private HF Dataset `moshvvban/a3mely-brain-db` |
| **Android Companion APK** | **`v81.0`** (`versionCode=81`), Pure Java + Android SDK 34 (`minSdk=26`, ZERO AndroidX, **A3MELY itself as main Launcher** `A3melyWebAppActivity` w/ **Ultra-Compact Foreground `MICROPHONE` Floating Interactive Call Capsule (`FLAG_NOT_TOUCH_MODAL`, clean `stopForeground(true)` mic release) + Auto-Fading Overlay Toast/Question Banner over ALL apps** (`FloatingVoiceService`, shown strictly `onPause` when leaving A3MELY, NEVER launches `VoiceCommandActivity` on tap) + **Auto-Swipe Screen Wake, Keyguard PIN/Password Unlock & On-Device Local PIN Vault** (`unlock_phone`, 3x adaptive swipe-up + local saved PIN in `A3melyScreenAgentService`) + **Set-of-Mark (SoM) Visual Badge Grounding (`core/som_annotator.py`) + Live Gemini 4 GUI Vision Chain (`gemini-4-hydrogen` / `gemini-3.5-flash-lite` w/ `ThinkingLevel.LOW`) + 1-Hop `open_and_read` + Live `#N` Handle Cache & `stale_target` Verification + Destructive Button SafetyGate** (`core/freefall_commands.py` + `core/freefall_instant.py` + `core/autonomous_brain.py` + `core/autonomous_device_executor.py`) + **Pull-to-Refresh, Auto-Deploy ETag Reload, Offline Auto-Resume (`net-resilience.js`) & 75% Lower Mic Bandwidth (`silenceGate: true`)** + **Deep 28-level/120-node Accessibility UI Tree (`[focused]`, `[checked]`) & Full Gestures** (`A3melyScreenAgentService`) + 80ms hot-burst `BridgeService` / 60ms server poll + Zero-Code auto-pair + `DeviceMediaCalendarHelper`) |
| **Windows Desktop App** | **`v5.19`** (`version_code=52`, `desktop-tauri/` Tauri v2 Rust native binary, built by `.github/workflows/build_desktop_tauri.yml`), hosts live `https://a3mely-ai.vercel.app/` with **Freefall-Grade Native Rust COM Windows UI Automation (`win_uia_com.rs` + `win_uia.rs`: ZERO PowerShell, single `IUIAutomationCacheRequest` ~8–25ms, direct UIA Pattern `Invoke`/`Toggle`/`Select`/`Expand`/`SetFocus`, `ensure_target_window_focused` foreground focus before keyboard/type, 1-hop inline `image_b64` screenshot return, `[focused]`/`val`/`(in dialog)`/`IsPassword` redaction, Double-Esc Kill Switch + User Mouse Yield `>48px` with zero hooks)** + **Guaranteed Mic Release on Call End (`state.native_mic.stop()` + `StudyAudioEngine` async race guard)** + **0-LLM Instant Commands & Universal Web-App Fallback (`core/freefall_instant.py`)** + **Auto-Shrinking Screenshot-Friendly Floating Control Pill (zero chat-box, `WDA_NONE`)** + **Unified PC Autonomous Executor (`computer_action(action='run_task')`)** + **full server PC action parity** (`win_workspace.rs`, `win_notes_clip.rs`, `win_alarms.rs`, `win_web_edge.rs`), **Chromium WebView2 WebRTC primary mic** + WASAPI fallback, **non-blocking `async` commands**, **safe Win32 `ShellExecuteW`**, **256-bit `pair_tickets` Auto-Pair**, **DPI-aware Win32 GDI `BitBlt` `<35ms` `see_screen` capture**, **Core Audio `IAudioEndpointVolume`**, **clipboard-preserving `SendInput(KEYEVENTF_UNICODE)`**, **multi-monitor Call Pill**, **PID-safe SHA-256 self-updater**, DPAPI-encrypted `config.json`, Encrypt-then-MAC Firebase RTDB relay, `Ctrl+Shift+A` shortcut, Autostart & Single-Instance |
| **Device Relay ($0 Forever)** | Firebase RTDB REST with persistent HTTP keep-alive connection pooling (`requests.Session` + `HTTPAdapter`) & adaptive result polling (`phone/firebase_relay.py` + `pc/firebase_relay.py` on `pair_codes/{code}` & `devices/{pc_token}`) — ZERO HF URLs inside binaries |
| **AI Cascade Stack** | Tier 1: `$0` Local Brain + Voyager Skills -> Tier 2: Student LoRA (`moshvvban/a3mely-qwen2.5-7b-lora`) -> Tier 3: Cloud Gemini + Groq Failover |
| **Voice STT (Local)** | `faster-whisper` (`base`, `int8`, `ar`) in `voice/local_stt.py` |
| **Verify Command** | `python3 -m compileall -q app.py core features phone pc pc-agent handlers voice knowledge training tests && python3 -m unittest tests/test_spa_autonomous_nav.py tests/test_pc_companion.py tests/test_pc_smart_v15.py tests/test_edge_hitl_hygiene.py tests/test_evolution.py -v` |

---

## 2. Visual Directory Tree & Module Map

```text
/
├── app.py                              # HF Spaces FastAPI + Gradio + Telegram webhook/polling bootstrap (DB init #1)
├── PROJECT_HANDOFF.md                  # THIS FILE — master path & invariant map
│
├── core/                               # Bot dispatcher, Agent runtime, routing, safety gates, skills, DOM healing
│   ├── admin_identity.py               # Single canonical admin identity with one-time permanent lock (`GET /api/web/admin/me`, `POST /api/web/admin/claim`)
│   ├── api_usage_tracker.py            # Per-provider API usage counters (`api_usage_log`) & instant Admin error notifications (Web OS + Telegram)
│   ├── self_hosted_models.py           # Admin-toggleable Self-Hosted LLM/Vision (`SELF_HOSTED_LLM_URL`) & local CPU `faster-whisper` STT + LoRA distillation flywheel
│   ├── study_live_ws.py / study_live_protocol.py / study_tools.py / study_prompts.py / study_memory.py / study_vision_sync.py / study_voice_fallback.py / study_voice_stt.py  # Modular Live Study Room (<500 lines each)
│   ├── voice_call_ws.py / voice_call_protocol.py / voice_call_tools.py / voice_call_executors.py / voice_call_mobile.py / voice_call_media.py / voice_call_prompts.py  # Ultra-low-latency Normal Voice Call (`WS /api/web/call/live`, Silent-by-Default control mode, parallel `asyncio.gather` multi-command, Emergency Abort on interrupt/disconnect, mobile relay fallback)
│   ├── autonomous_device_executor.py / streaming_ui_loop.py / fast_decision_layer.py / freefall_recovery.py / control_telemetry.py / autonomous_brain.py  # 3-Tier Freefall-Grade Autonomous Control Engine for BOTH Android (`phone_screen_action`) & Windows (`computer_action(action='run_task')`): Tier 0 Instant (<5ms), Tier 1 Deterministic Direct UI Resolver + Adaptive Visual Gating + Structural Diff + Done Verification (`fast_decision_layer.py`), Tier 2 Incremental Streaming Execution (`StreamGuard` + `IncrementalLineParser` + `RecoveryTracker` in `freefall_recovery.py` + `streaming_ui_loop.py`) w/ stale-plan stop, stage-level `ControlTrace` telemetry, and instant `request_abort_autonomous_task`
│   ├── web_devices_api.py              # Telegram-free PC/Android pairing & status router (`/api/web/devices/status`, `/api/web/devices/pair`)
│   ├── web_telemetry.py                # Lightweight SQLite Telemetry, Error Tracking & Feature Flags (`web_feature_flags`, `web_telemetry_events`)
│   ├── web_telemetry_api.py            # FastAPI router (`/api/web/flags`, `/api/web/telemetry*`) for live feature toggles & click/error analytics
│   ├── web_chat_stream.py              # SSE router `POST /api/web/chat/stream` (live reaction/status/token deltas + server-side cancel on Stop)
│   ├── web_dashboard_api.py            # Modular FastAPI router (`/api/web/*`) for Tasks, Reminders, Proactive Monitors & 1-click Excel Table Export
│   ├── web_proactive_api.py            # FastAPI router (`/api/web/proactive/*`) serving OS/banner proactive alerts & per-user Daily Digest prefs
│   ├── web_auth.py                     # Email + Password auth router (`/api/web/auth/*`, stdlib `scrypt`) as non-Telegram sync option alongside Telegram
│   ├── web_security.py                 # HMAC-SHA256 signed session tokens (anti-IDOR), sliding-window rate limiter, 12MB upload cap & client history sanitizer for `/api/web/*`
│   ├── web_uploads.py                  # Authenticated temporary upload store for `/api/web/upload` -> `/api/web/chat`
│   ├── web_threads.py                  # Cloud-synced Web App conversation threads (`web_user_threads` with `pinned` & `archived`) across Laptop & Mobile
│   ├── web_share.py                    # SQLite store for shareable read-only Web App conversations (`/api/web/share`)
│   ├── web_bot_adapter.py              # Full-parity `WebBotAdapter` implementing all 20+ Telegram Bot API methods (`send_document`, `send_photo`, `send_audio`, `send_video`, `send_poll`, `send_location`, etc.) for Web UI
│   ├── web_file_parser.py              # Single-source parser for Web App uploaded files (Images, PDF via `pypdf`/Vision, Word `.docx` stdlib XML, Excel `.xlsx`, CSV/TXT — 28K char extraction limit)
│   ├── web_api.py                      # Slim FastAPI `/api/web/*` router (CORS-enabled) powering the standalone Vercel PWA (`chat` with active-thread `history_override`, multi-file upload & unified STT, `dashboard`, `tasks`, `monitors`, 1-click Telegram pairing)
│   ├── bot.py                          # Main Telegram dispatcher, clean AI-first `/start` & minimal `/` menu (`/start`, `/phone`, `/pc`) + scheduler startup (DB init #2)
│   ├── agent.py                        # Backward-compatible Agent facade (re-exports runtime + patchable hooks)
│   ├── agent_runtime/
│   │   ├── prompt_modules/             # Modular on-demand prompt playbooks (`core_rules`, `phone_rules`, `pc_rules`, `web_and_jobs_rules`, `study_docs_rules`)
│   │   ├── prompts.py                  # Backward-compatible facade over `prompt_modules/` (`BASE_SYSTEM_PROMPT`, `assemble_modular_system_prompt`)
│   │   ├── context_gates.py            # Strict OPT-IN web/PDF/profile relevance gates, precision domain selector & top-K User Facts ranker
│   │   ├── context_sections.py         # Modular SQLite & session section builders (time, schedule, goals/radar, memory, overlays)
│   │   ├── context_builder.py          # Slim dynamic prompt orchestrator combining `prompt_modules/` + `context_gates` + `context_sections`
│   │   ├── helpers.py                  # Gemini client, Smart Model Router (`select_smart_model_for_turn`: `gemini-4-hydrogen` for all real commands/tool turns, `flash-lite` only for casual chitchat), model fallback chain, Telegram sanitizer
│   │   ├── model_config.py             # Gemini 4 vs 3.x config (`ThinkingConfig`, safe `max_output_tokens`, starvation detector, DB-preserving Groq fallback)
│   │   ├── groq_fallback.py            # Tool-capable multi-round Groq fallback executor (OpenAI schema bridge + safe async tool execution)
│   │   ├── post_processors.py          # Post-generation grounding, anti-claim (reply-only, zero user-keyword hijacking), intent-coherence, language drift & Critic guards
│   │   ├── distill_hooks.py            # Post-turn shadow eval, LoRA flywheel capture, FTS5 KB storage, Voyager & memory ingestion
│   │   └── runner.py                   # Slim `run_agent` orchestrator: Voyager -> Student Cascade -> Smart Complexity Gemini/Groq Tools -> Regex Intent Guards -> Distill
│   ├── skills/                         # Voyager-style multi-step skill distillation & $0 Python replay
│   │   ├── store.py                    # `synthesized_skills` & `skill_execution_runs` CRUD + matching
│   │   ├── distiller.py                # Auto-distills safe multi-step tool chains (guards single-URL reads)
│   │   └── executor.py                 # Sub-second `$0` direct replay + `manage_synthesized_skills` tool
│   ├── facade_utils.py                 # Sync-facade helper (`install_sync_facade`) so monkeypatching on facades propagates to sub-modules
│   ├── action_confirm.py               # Backward-compatible facade over `core/action_execution/` (`ui_and_edit`, `store_and_dispatch`, `web_self_healing`)
│   ├── critic_loop.py                  # Backward-compatible facade over `core/critic/` (`checks`, `llm_eval`, `refiner_and_guards`)
│   ├── self_healing_dom.py             # Backward-compatible facade over `core/dom_healing/` (`store`, `parser`, `extractors`)
│   ├── speculative_cache.py            # 15-min zero-latency pre-warmed radar proposal/DOM cache
│   ├── tool_router.py / tool_router_context.py  # Zero-API Context-Aware Dynamic Tool Router (history-inherited follow-ups, SPA/dashboard/products nav & lean chitchat)
│   ├── tools.py / tools_productivity.py / tools_web_docs.py   # Agent tool builders (`read_webpage` auto-upgrades empty JS/SPA shells to Playwright!)
│   ├── local_brain.py / local_brain_helpers.py / alarm_parser.py / reminder_cancel.py / intent_guard.py  # Tier-1 $0 NLU, compound scheduling & smart Arabic cancel
│   ├── student_model.py                # Backward-compatible facade over `core/student/` (`config_and_store`, `inference`, `confidence_and_tools`, `executor_and_eval`)
│   ├── web_session_memory.py           # Persistent 2-hour SQLite web session/link/snapshot memory (auto-resolves empty & relative follow-up URLs from active `last_url`)
│   ├── web_hygiene.py                  # Edge-First execution (user Phone/PC residential IP first), human-like pacing/jitter, challenge cooldowns & RAM TTL response cache
│   └── groq_client.py / language_policy.py / message_coalescer.py / progress_tracker.py / scheduler.py (Proactive Morning Briefing + 1-tap keyboard) / db.py / brain_backup.py
│
├── knowledge/                          # Long-term memory, custom personas, episodic dreams & LoRA distillation
│   ├── semantic_memory_graph.py        # 1-hop associative memory graph (`semantic_memory_nodes`, `semantic_memory_edges`) + Smart Profile auto-sync
│   ├── custom_personas.py              # ChatGPT Custom GPTs-style switchable personas + real-time signal capture (`user_custom_personas`)
│   ├── episodic_consolidation.py       # Backward-compatible facade over `knowledge/episodic/` (`store.py`, `extractors.py`) + Dawn "Bot Dreams" consolidation runner
│   ├── fts_store.py / style_learner.py / feedback_trainer.py / intent_miner.py / text_utils.py
│   └── distillation/                   # `regression_flywheel.py`, `hard_negative_miner.py`, `exporter.py`, `owner_train_commands.py`
│
├── features/                           # High-level autonomous & productivity capabilities
│   ├── publication_pdf_builder.py      # Editorial 2–4 page PDF builder (stat cards, inline SVG diagrams, timelines, tables & callouts via WeasyPrint)
│   ├── docx_maker.py                   # Zero-dependency Arabic RTL Word (`.docx`) generator (stdlib `zipfile` + OOXML)
│   ├── cloud_web_reader.py             # Zero-Install Cloud-First public web reader (direct HTTP -> Jina Reader -> Lexmount Cloud Browser) for HF Spaces
│   ├── lexmount_context_store.py       # Persistent SQLite Lexmount Context IDs (`lexmount_contexts`) & warm 90s live session pool per `(user_id, root_host)`
│   ├── lexmount_client.py              # Lexmount Cloud Browser wrapper (`LEXMOUNT_API_KEY`+`PROJECT_ID`+`BASE_URL` / auto-downloaded static `browser-cli`) with warm sessions, `click_text` SPA nav & single-eval React login
│   ├── lexmount_agent_tool.py          # Interactive ReAct browser tool (`browser_interact`: `open`/`snapshot`/`click`/`fill`/`submit`/`screenshot`/`scroll`/`back`) + deterministic `maybe_fulfill_missed_screenshot` safety net (Telegram & Web App)
│   ├── proactive_alerts_store.py       # Universal SQLite proactive queue (`proactive_alerts`, `web_digest_prefs`), Daily Digest builder & dynamic Groq 8B follow-up nudge generator
│   ├── proactive_web_monitor.py        # Background Proactive Web & Store Monitor (`proactive_monitors`, Lexmount + auto-login, diff-only Telegram alerts)
│   ├── user_dossier.py                 # Compact <=8-line Zero-API User Dossier (`profile` + connected sites + active monitors + top facts) injected in `context_builder.py`
│   ├── web_cookie_store.py             # Encrypted SQLite persistence (`web_session_cookies` & `web_login_creds`, Encrypt-then-MAC) surviving HF restarts
│   ├── secure_login_vault.py           # Zero-knowledge AES-256-GCM Firebase login vault (resilient 0.9s polling against transient errors)
│   ├── web_session_agent.py            # HTTP cookie login agent with automatic `<a href>` link discovery & common auth-route probing (`/login`, `/signin`, `/auth`, `/account/login`, etc.)
│   ├── playwright_navigator.py         # Universal JS/SPA Playwright Chromium reader (aborts image/media/font to save HF RAM), `is_js_spa_empty_shell`, `click_text` in-page SPA navigator (Arabic/English synonyms + route probing) & automatic login-form / OAuth-only discovery
│   ├── login_diagnostics.py            # False-positive-free CAPTCHA vs credential-error classifier, body-only auth-wall detector & RAM + encrypted SQLite web cookie store (7d TTL)
│   ├── web_hitl_handoff.py             # Interactive Human-in-the-Loop (HITL) CAPTCHA/OAuth handoff & auto-resume coordinator across Android (`web_hitl_done`), Windows (`pc_hitl_done`) & Telegram (`hitl_done:*`)
│   ├── browser_agent.py                # Non-blocking tokenized Vercel Secure Login Portal (`PORTAL_BUTTON_ALREADY_SENT`, restart-resilient via `pending_login_store.py`, saved-session check first, SPA login discovery, auto-retry, HITL on CAPTCHA/OAuth)
│   ├── vision_screen_agent.py          # Gemini Vision UI screen analyzer (0..1000 coords, 1-tap buttons, `analyze_mobile_screen_ui`, `execute_mobile_ui_macro`)
│   ├── vision_macro_engine.py          # Adaptive cross-app Tap & Type Macro planner, variable chaining & zero-stall self-recovery (`vision_macro_runs`)
│   ├── goal_agent.py                   # Backward-compatible facade over `features/goals/` (`store_and_parser`, `crud`, `runner_and_tools`)
│   ├── goal_planner.py                 # Dynamic universal goal planner, multi-source fallback observer, LLM condition evaluator & phone action executor
│   ├── deep_research.py                # Parallel live multi-source Deep Research browser dossier (`deep_research_web`)
│   ├── live_search_engines.py          # Resilient multi-engine live search (Bing News RSS + DDGS + Google News + Live Wikipedia) & universal anti-stale-knowledge grounding guard
│   ├── live_article_reader.py          # Parallel full-article <p> excerpt extraction, context-aware follow-up query builder, & anti-speculation guard
│   ├── freelance_radar.py              # Backward-compatible facade over `features/radar/{store,fetcher,evaluator,scanner}.py` (with ±2.5m jitter, domain pacing & TTL feed cache)
│   ├── job_apply_engine.py             # Backward-compatible facade over `features/job_apply/` (`constants`, `storage`, `skills_and_pricing`, `proposal_and_gates`)
│   ├── price_watchdog.py               # Universal any-site price/keyword/event/job watchdog (Edge-First residential IP + ±3m jitter + domain pacing)
│   ├── photo_workflows.py              # 5-Pipeline photo router (includes Vision UI Reasoning)
│   ├── pdf_structurer.py / pdf_markdown_normalizer.py (auto pipe-to-table + HTML BiDi isolation) / rich_pdf_maker.py / pdf_editor.py / exam_coach.py / smart_profile.py / memory_migration.py / ...
│
├── phone/                              # Server-side Android bridge & modular phone tools
│   ├── android_bridge.py               # `LATEST_APK_VERSION = 54`, FastAPI device routes, Firebase dispatch, APK binary verification
│   ├── android_tools.py                # Backward-compatible facade over `phone/tools/`
│   ├── tools/
│   │   ├── apps_and_sites.py           # App package resolver (`learned_apps`), universal site login URLs, Anti-Ban list
│   │   ├── app_cache.py                # 6h SQLite cache (`phone_installed_apps_cache`) for instant app discovery with APK-version auto-invalidation
│   │   ├── app_discovery.py            # Universal installed-app discovery across categories/queries + `user_app_preferences` memory
│   │   ├── app_picker_ui.py            # 1-tap Telegram Inline App Picker (`pending_app_choices`, `apick:*`) + $0 auto-resume
│   │   ├── local_commands.py           # `$0` local Android hardware/app/login NLU
│   │   ├── alarm_helpers.py            # Android `Calendar` weekday parser (`EXTRA_DAYS`), formatter & wrong-day guard
│   │   ├── device_tools.py             # Alarms (`set_phone_native_alarm` with anti-cancel-hijack guard -> auto-redirects to `dismiss_phone_native_alarm`), `find_installed_phone_apps`, timers, apps, hardware, sensors
│   │   ├── extended_device_tools.py    # `manage_phone_local_files`, `manage_phone_sms_and_contacts`, `manage_phone_background_tasks`
│   │   └── web_browser_tool.py         # `browse_website_via_phone` multi-hop stealth reader & form submitter (saved sessions + PC visual/failover + HITL CAPTCHA handoff!)
│   └── firebase_relay.py / firebase_media_sync.py (handles `web_login_done` & `web_hitl_done`) / phone_notes.py / smart_fallback.py / apk_version.py / update_notifier.py
│
├── handlers/                           # Telegram UI handlers & callbacks
│   ├── bot_callbacks.py                # Inline callbacks: `menu:*`, `act_*`, `fr_*`, `vis:*`, `apick:*`, `pc:*`, `hitl_done:*`
│   ├── bot_media_handlers.py           # Photos/docs/voice ingestion + Vision screen LRU cache + semantic indexing
│   └── ui_views.py / bot_feature_handlers.py / islamic_habit_handlers.py
│
├── android-app/                        # Companion APK v54.0 (Pure Java, Android SDK 34, Play Protect clean)
│   ├── AndroidManifest.xml             # `versionCode="54"`, `versionName="54.0"` (ZERO Accessibility/NotificationListener)
│   └── src/ai/vora/a3mely/
│       ├── DeviceExecutor.java         # Master command router for ALL Android bridge actions (includes `open_url`, BAL-proof `web_hitl_handoff`, `set_alarm` EXTRA_DAYS, `dismiss_alarm`, `find_apps`)
│       ├── InstalledAppsHelper.java    # Universal category/intent/query installed-app discovery across ALL launcher & intent apps
│       ├── UiMacroExecutor.java        # Tap/Type/Swipe/Back/Wait executor + Floating Visual Tap Beacon overlay fallback
│       ├── DeviceFilesHelper.java      # Safe canonical local file browser, recursive + MediaStore search, text preview, mkdir/rename/share
│       ├── DeviceSmsContactsHelper.java# Arabic-normalized Contacts search, SMS inbox reader & SMS sender (with safe composer fallback)
│       ├── BackgroundTaskRunner.java   # Local conditional delayed/periodic multi-step automation runner (`battery_below`, `charging`, `wifi_connected`)
│       ├── BackgroundWebReader.java    # Stealth mobile Chrome WebView DOM reader/filler + shared `CAPTCHA_CHECK_JS` + instant `CAPTCHA_CHALLENGE_DETECTED` HITL fast-return
│       ├── WebPortalActivity.java      # Interactive login/read/autofill/**HITL (`hitl`)** WebView portal with automatic challenge-cleared watcher, persistent `CookieManager.flush()` & `web_hitl_done` Firebase push
│       ├── BridgeService.java          # `APP_VERSION_CODE = 54`, Firebase REST poller, clean single-owner HITL coordination & Focus Lock guard
│       ├── MainActivity.java           # `info.put("ver", 54)`, pairing UI & status dashboard
│       └── PhoneNotesHelper.java / NoteViewerActivity.java / FloatingVoiceService.java / VoiceCommandActivity.java / ...
│
├── desktop-tauri/                      # Primary Native Windows Desktop App v5.8 (`ver=41`, Tauri v2 Rust, ZERO hooks, all `.rs` files `< 500` lines, `ShellExecuteW`, GDI `BitBlt`, Core Audio COM, `cpal` anti-aliased mic)
│   └── src-tauri/
│       ├── Cargo.toml / build.rs / tauri.conf.json  # Tauri v2 (`version = "5.8.0"`, `transparent: true`, `cpal = "0.15"`, `jpeg-encoder = "0.6"`, `capabilities: ["default"]`, `AppManifest::new().commands(...)`)
│       ├── capabilities/default.json / permissions/allow-a3mely-commands.json  # Strict remote-origin ACL locked to `https://a3mely-ai.vercel.app` (17 allowed commands)
│       └── src/
│           ├── main.rs / lib.rs / logger.rs  # Rotating `desktop.log` + panic hook, WebView2 runtime check, HKCU AUMID registration, safe PID-verified older-version replacement, `js_init_script` + `on_navigation` lock, Tray w/ clean exit & toast feedback, `Ctrl+Shift+A`
│           ├── commands.rs             # Origin-locked non-blocking `async` `#[tauri::command]` handlers (`spawn_blocking`), multi-monitor `set_call_mode` w/ geometry restore & `WDA_EXCLUDEFROMCAPTURE`, native WinRT Toast notifications
│           ├── win_apps.rs / win_app_catalog.rs  # Universal Windows app index (`+`/`#`-preserving `compact_alnum`, exact `BUILTINS`, `ms-stickynotes:`, single-flight 5m TTL cache + miss refresh, canonical `resolve_close_targets`)
│           ├── win_shell.rs / win_files.rs / win_actions.rs / win_uia.rs / win_workspace.rs / win_notes_clip.rs / win_alarms.rs / win_web_edge.rs  # Safe Win32 `ShellExecuteW`, Freefall-inspired Windows UI Automation (`ui_read`/`ui_automate`), fuzzy file finder & canonical Workspace RAG (`files_list/search/read/fetch`), Win32 clipboard w/ secret filter + `A3mely_Notes` + power/focus, persistent `alarms.json` ticker, SSRF-hardened `web_read` + HITL, hardened Instant Drop & full 35+ action router
│           ├── win_input.rs / win_hid.rs / win_media.rs / win_capture.rs  # Win32 `EnumWindows` canonical `WM_CLOSE`, multi-monitor `MonitorFromWindow` snap & `AttachThreadInput` focus, clipboard-free `SendInput(KEYEVENTF_UNICODE)` typing, Core Audio `IAudioEndpointVolume` exact volume, DPI-aware GDI `BitBlt` JPEG screen capture
│           ├── native_mic.rs           # Native WASAPI mic (`cpal = "0.15"`, chunk-level active channel mix, DC filter, speech-gated noise-floor AGC, anti-alias low-pass FIR, auto-reconnect + WebView error alert)
│           ├── updater.rs              # Vercel `/download/*` self-updater with single-flight lock, mandatory 64-hex SHA-256 + `MZ` check, clean tray removal & PowerShell swap
│           └── config.rs / crypto.rs / relay.rs  # Windows DPAPI-encrypted `%APPDATA%\A3MELY\config.json`, Encrypt-then-MAC, 256-bit `pair_tickets` + 6-digit `pair_codes` w/ rate-limit, mandatory `ts` freshness, worker pool & true exponential backoff
│
├── pc/                                 # Server-side Windows Desktop App & Smart Cross-Device Orchestrator (`v5.8`, `LATEST_PC_AGENT_VERSION = 41`, `pc_update_notifier.py`)
│   ├── crypto.py                       # Zero-dependency Encrypt-then-MAC (nonce + SHA-256 CTR + HMAC-SHA256)
│   ├── firebase_relay.py               # Encrypted $0 Firebase RTDB relay (`pair_codes/{code}`, `devices/{pc_token}/{info,cmds,results,inbox,drops}`, fast 0.12s result poll)
│   ├── pc_bridge.py / pc_sessions.py   # `paired_pcs` (with legacy auto-migration), `pc_pairing_codes`, `pc_copilot_sessions`, 6-digit pairing & Instant Drop
│   ├── device_orchestrator.py          # Live PC+Phone availability check & `choose_best_device` smart cross-device router + failover
│   ├── pc_web_auth_helper.py           # Unified `execute_smart_web_read` (saved session -> `click_text` SPA nav -> PC/Phone edge -> Playwright JS upgrade), logged-in PC visual reader, auto CAPTCHA->HITL & Vercel Secure Portal fallback
│   ├── pc_inbox_sync.py                # Alt+Space Screen Co-Pilot -> `vision_screen_agent`, `pc_quick_cmd`, Smart Clipboard, PC->Telegram Drop, `pc_paired`, `pc_alarm_fired` & `pc_hitl_done` auto-resume
│   ├── pc_tools.py                     # Core 5 PC tools (`inspect_pc_screen_copilot`, `search_or_fetch_pc_workspace_files`, `control_pc_session_and_power`, `activate_unified_focus_mode`, `send_instant_drop_to_pc`) + re-exports `pc_smart_tools`
│   ├── pc_smart_tools.py               # 5 smart parity tools (`find_installed_pc_apps`, `launch_or_close_pc_app`, `browse_or_open_website_smart` with `open`/`read`/`hitl` + `click_text` SPA navigation, `manage_pc_alarms_and_timers`, `control_pc_media_notes_and_study`)
│   └── pc_ui.py                        # Clean AI-first `/pc` Control Hub (smart hide download when online & up-to-date, show download when offline, 1-tap `pc:self_update`, minimal buttons)
│
├── pc-agent/                           # Native Windows Desktop App v4.5 (`ver=29`, `pywebview` Edge WebView2 + `pystray`, single `.exe`, ZERO hooks, mandatory SHA-256 Vercel auto-updater, ALL files `< 400` lines)
│   ├── main.py / build_windows.spec    # Main-thread WebView2 app + daemon Tray + RotatingFileHandler + offline exponential backoff + concurrent command threads + startup app catalog warmup (`upx=False`, BMP `.ico`)
│   ├── assets/ / scripts/build_icon.py # Branded A3MELY logo + multi-size BMP Windows `.ico` generator
│   └── a3mely_pc/
│       ├── ui_webapp_window.py / desktop_bridge_api.py  # Native Edge WebView2 host (`https://a3mely-ai.vercel.app/`), origin-locked `DesktopBridgeApi` (`execute_local_command` `<10ms`, desktop settings, auto-pair), DPI-aware frameless Voice Call pill, saved geometry & `WM_SETICON`
│       ├── win_deep_control.py / win_audio.py / win_native_ux.py  # Deep Windows controls (WMI brightness, window snap/focus/pin/minimize_all, Win32 CPU/RAM/Disk/Battery stats, active-window capture), Core Audio `IAudioEndpointVolume`, Run-on-Startup, branded Offline screen & Offline local command parser
│       ├── ui_dashboard.py / ui_modals.py / ui_action_hud.py / ui_tray.py / ui_update_dialog.py / ui_dialogs.py  # Fallback Light dashboard, single-thread Toplevel modals, draggable white floating pill HUD (offline-capable), Tray w/ Startup/Privacy/Workspace/Unpair items
│       ├── browser_launcher.py / file_launcher.py  # `<1ms` exact browser targeting (Chrome/Brave/Edge/Firefox/Opera), `.lnk` -> `.exe` IDE project/file opener & PID/process-safe Win32 `WM_CLOSE`
│       ├── winhttp_client.py / http_client.py / win_net.py  # Native WinHTTP + 6-layer adaptive HTTPS (IPv4, OS/certifi, Schannel `curl.exe`, Cloudflare/Google DoH)
│       ├── single_instance.py / updater.py  # Version-aware mutex (`agent.ver`), Vercel `/download/*` mandatory SHA-256 updater + 10x retry invisible PowerShell swap
│       ├── pc_edge_session.py          # Real-default-browser-first HITL (`open_url_for_hitl_on_pc`, fallback persistent `%APPDATA%\A3MELY\BrowserProfile`), disk `LWPCookieJar`, blocking challenge detector & `launch_pc_hitl_handoff`
│       ├── app_discovery.py            # Start Menu `.lnk`, Registry `Uninstall`, UWP `Get-StartApps` discovery + Arabic/English fuzzy launch & instant `WM_CLOSE` close
│       ├── pc_alarms.py                # Persistent `%APPDATA%\A3MELY\alarms.json` alarms/timers/study scheduler + chime + snooze popup + Telegram push
│       ├── pc_web_and_media.py         # Strict URL validator, exact browser opener, cookie-persistent `web_read` DOM extractor, Core Audio exact `set_volume`/`get_volume`, open windows, sandboxed `A3mely_Notes`
│       └── config.py (Windows DPAPI at-rest encryption + `privacy_mode`) / crypto.py / relay_client.py (256-cmd replay guard + 5m freshness) / screen_capture.py (Multi-Monitor + `Alt+Space` & `Ctrl+Shift+A` hotkeys) / workspace_rag.py / system_control.py (hardened Instant Drop) / clipboard_watcher.py (secret/API-key/JWT filter) / command_router.py
│
├── proxy/                              # `cloudflare_worker.js` — $0 Universal Edge Proxy (HTTP + Downloads + WebSockets + `HF_TOKEN` Private Space auth via `X-User-Authorization`)
├── training/                           # Daily Kaggle QLoRA trainer (`training/kaggle/train_a3mely.py`) & `eval_suite.py`
├── web-app/                            # Standalone Responsive Vercel PWA (`https://a3mely-ai.vercel.app/`, `/api/*` + `/download/*` Vercel rewrites hiding `hf.space`, 0ms synchronous theme/name hydration, Email-First `auth-modal.js` + Logout, Telegram-free `devices.js` w/ live Desktop bridge detection & auto-resync + Desktop Settings card + zero-click auto-pair, `proactive.js` native Windows Toast hook, transparent `Talk or type` Voice Call pill `js/call/*` w/ native mic + `ready` gate & `silenceGate: false`, Live Study Room `js/study/*`, KaTeX + PDF/Excel export — Root Directory=`web-app`)
├── web-secure-login/                   # Clean A3MELY-branded Vercel Secure Login Portal (`index.html`, navy/blue/teal brand palette, flat non-AI UI, auto-locks & hides form on submit, AES-256-GCM)
├── .github/workflows/                  # `build_apk.yml`, `build_desktop_tauri.yml` (Primary Tauri v2 Rust `static/A3MELY-PC-Agent.exe` `6.3 MB` + `static/pc_agent_meta.json`), `build_pc_agent.yml` (legacy Python), `sync-to-huggingface.yml`, `repo_integrity.yml`
└── tests/                              # `test_evolution.py` (82) + `test_pc_companion.py` (10) + `test_pc_smart_v15.py` (8) + `test_edge_hitl_hygiene.py` (5) + `test_spa_autonomous_nav.py` (3) + `test_study_live_resilience.py` (6) + `test_study_voice_fallback.py` (6) + `test_threads_and_admin_usage.py` (5) + `test_repo_integrity.py` (4) + `test_voice_call.py` (7) = 136 tests
```

---

## 3. Complete Android Bridge Action Catalog (`DeviceExecutor.java` v54.0)

| Category | Android Action | Java Handler | Python Entrypoint / Tool | Execution Mode |
|---|---|---|---|---|
| **Vision UI Macros** | `ui_macro` | `UiMacroExecutor.java` | `execute_mobile_ui_macro` (`vision_macro_engine.py`) | Direct + Auto-Recovery |
| **Local Files** | `files_list`, `files_search`, `files_read_info`, `files_manage` (`mkdir`/`rename`/`share`) | `DeviceFilesHelper.java` | `manage_phone_local_files` (`extended_device_tools.py`) | Direct (canonical root guard) |
| **SMS & Contacts** | `contacts_search`, `sms_read`, `sms_send` | `DeviceSmsContactsHelper.java` | `manage_phone_sms_and_contacts` (`extended_device_tools.py`) | Direct (instant) |
| **Background Runner** | `bg_task_run`, `bg_task_list`, `bg_task_cancel` | `BackgroundTaskRunner.java` | `manage_phone_background_tasks` (`extended_device_tools.py`) | Direct (bounded steps) |
| **Web Automation & HITL** | `open_url`, `web_login`, `web_read`, `web_interact`, `web_autofill`, `web_hitl_handoff` (BAL-proof heads-up notification), `web_logout` | `DeviceExecutor.java` / `BackgroundWebReader.java` / `WebPortalActivity.java` | `browse_website_via_phone` / `web_hitl_handoff.py` | Direct + Self-Healing + HITL Auto-Resume |
| **Alarms & Notes** | `set_alarm` (`EXTRA_DAYS`), `dismiss_alarm`, `get_alarms`, `set_timer`, `save_note` (`target_package`/`target_app`), `list_notes`, `read_note`, `open_note`, `delete_note` | `DeviceExecutor.java` / `PhoneNotesHelper.java` | `device_tools.py` / `phone_notes.py` | Direct (Real-App-First) |
| **Apps & Hardware** | `find_apps`, `open_app`, `play_store_open`, `list_apps`, `intent_action`, `dial`, `flashlight`, `ringer`, `find_phone`, `urgent_ring`, `status`, `tts`, `clipboard`, `shake_config`, `locate_phone`, `secretary`, `lock_phone`, `focus_lock`, `focus_unlock`, `take_photo`, `anti_theft` | `DeviceExecutor.java` / `InstalledAppsHelper.java` | `device_tools.py` / `app_discovery.py` / `local_commands.py` | Direct (instant) |

### 3B. Windows PC Companion Action Catalog (`command_router.py` v1.7)

| Category | PC Action | Windows Handler (`a3mely_pc/`) | Server Tool / Orchestrator |
|---|---|---|---|
| **Installed Apps & Windows** | `apps_list`, `apps_search`, `app_launch`, `app_close`, `windows_list` | `app_discovery.py` / `pc_web_and_media.py` | `find_installed_pc_apps`, `launch_or_close_pc_app`, `control_pc_media_notes_and_study` |
| **Smart Web, Profile & HITL** | `web_open`, `web_read` (persistent cookie jar + fast 403/503 CAPTCHA detect), `web_hitl_handoff` (real default browser + `already_open` + 3-min 1-click resume popup) | `pc_web_and_media.py` / `pc_edge_session.py` | `browse_or_open_website_smart`, `pc_web_auth_helper.py`, `web_hitl_handoff.py` |
| **Alarms, Timers & Study** | `alarm_set`, `timer_set`, `alarm_list`, `alarm_cancel`, `study_session`, `focus_mode` | `pc_alarms.py` / `system_control.py` | `manage_pc_alarms_and_timers`, `control_pc_media_notes_and_study`, `activate_unified_focus_mode` |
| **Media, Notes & Workspace** | `media_control`, `notes_action`, `files_list`, `files_search`, `files_read`, `files_fetch` | `pc_web_and_media.py` / `workspace_rag.py` | `control_pc_media_notes_and_study`, `search_or_fetch_pc_workspace_files` |
| **Co-Pilot, Session & Update** | `capture_screen`, `copilot_popup`, `clipboard_*`, `lock`, `sleep`, `shutdown`, `restart`, `cancel_power`, `status`, `self_update` | `screen_capture.py` / `system_control.py` / `updater.py` | `inspect_pc_screen_copilot`, `control_pc_session_and_power`, `/pc` UI |

---

## 4. Database Schema Index (MUST initialize in BOTH `app.py` AND `core/bot.py`)

- **Core & Sessions:** `users`, `messages`, `tasks`, `reminders`, `expenses`, `memories`, `paired_devices`, `paired_pcs`, `pc_pairing_codes`, `pc_copilot_sessions`, `learned_apps`, `user_app_preferences`, `phone_installed_apps_cache`, `pending_app_choices`, `pending_action_confirmations`, `pending_secure_logins`, `user_sessions`, `deferred_phone_commands`, `phone_context_triggers`, `scheduled_web_workflows`, `apk_chat_messages`.
- **Memory & Personas:** `user_smart_profiles`, `semantic_memory_nodes`, `semantic_memory_edges`, `user_custom_personas`, `user_persona_rules`, `daily_episode_buffer`, `episodic_consolidation_runs`.
- **Web, Research & Skills:** `web_session_state`, `web_session_links`, `web_session_read_pages`, `web_session_cookies` (encrypted Playwright storage_state), `web_login_creds` (encrypted per-user/per-host auto-login vault), `lexmount_contexts` (persistent Lexmount cloud contexts), `site_dom_patterns`, `synthesized_skills`, `skill_execution_runs`, `speculative_action_cache`, `critic_eval_logs`.
- **Autonomous Automation & Vision:** `vision_screen_sessions`, `vision_macro_runs`, `autonomous_goals` (with `goal_type`, `plan_json`, `step_state_json`, `phone_actions_json`), `autonomous_goal_runs`, `proactive_monitors` (Lexmount authenticated store/dashboard change alerts), `freelance_radar_subs`, `freelance_radar_items`, `web_watchdogs`, `job_applications`, `user_exam_prefs`.
- **LoRA Distillation:** `student_settings`, `student_eval_logs`, `training_traces`, `dynamic_eval_cases`.

---

## 5. Strict Non-Negotiable Invariants (NEVER Violate!)

1. **4-Place APK Version Bump Rule (ONLY when editing `android-app/`):** Update ALL 4 places + tests together:
   - `android-app/AndroidManifest.xml` (`versionCode` & `versionName`)
   - `android-app/src/ai/vora/a3mely/BridgeService.java` (`APP_VERSION_CODE`)
   - `android-app/src/ai/vora/a3mely/MainActivity.java` (`info.put("ver", N)`)
   - `phone/android_bridge.py` (`LATEST_APK_VERSION`)
   - `tests/test_evolution.py` (Test #25 assertions)
   *(Skip APK version bump for Python-only changes.)*
2. **Play Protect Zero-Risk Rule:** NEVER add `BIND_NOTIFICATION_LISTENER_SERVICE` or `BIND_ACCESSIBILITY_SERVICE` to `AndroidManifest.xml`.
3. **Pure Android SDK 34 Java Rule:** ZERO `androidx.*` imports! Compile target is `javac -g:none --release 11` + `d8 --min-api 26`. Avoid nested anonymous inner classes or generic inner classes; use `private static class` or lambdas. Every `.java` file MUST have balanced `{}` and `()`.
4. **Adaptive Zero-Stall Design:** NEVER hardcode brittle single-path scenarios that fail when a website changes, a permission is missing, or an app lacks an official API. Always provide dynamic LLM planning/evaluation + multi-source fallbacks (`cloud DOM -> phone web_read -> live search`, `direct SMS -> composer Intent`, `direct tap -> visual overlay beacon`).
5. **Facade Dynamic Lookup Rule:** When splitting modules behind facades (`core/agent.py`, `features/freelance_radar.py`, `phone/android_tools.py`), sub-modules MUST resolve patchable collaborators dynamically via the facade so unit tests and runtime hooks stay 100% compatible.
6. **Clean User-Facing UI:** Never expose raw CSS selectors, `ACTION_LOG:`, `LINKS:`, `[synthetic_teacher]`, internal filenames, `a3mely-pc://` URIs, or technical/security jargon (`System Tray`, `Keyloggers`, `Injections`, `GitHub`, `pip install`, `AES-256-GCM`, `FTS5`, `API`) in Telegram replies or `/pc` UI. Reply to the owner in concise, natural Egyptian Arabic.
7. **Social Anti-Ban Rule:** Never allow automated `browse_website_via_phone(mode="edit")` on Facebook/Instagram/TikTok/X/Snapchat.
8. **Windows PC Companion Rules:**
   - **4-Place Tauri Desktop Version Bump Rule (when editing `desktop-tauri/`):** Bump `PC_AGENT_VERSION` & `PC_AGENT_VERSION_NAME` in `desktop-tauri/src-tauri/src/config.rs`, `version_code`/`version_name` & commit message in `.github/workflows/build_desktop_tauri.yml`, `LATEST_PC_AGENT_VERSION` in `pc/pc_bridge.py`, and fallback label in `pc/pc_ui.py` (CI compiles `static/A3MELY-PC-Agent.exe` & `static/pc_agent_meta.json` with SHA-256 and pushes without `[skip ci]` so `sync-to-huggingface.yml` deploys it).
   - **3-Place Tauri v2 Remote-Origin ACL Rule:** Every new `#[tauri::command]` invoked from `https://a3mely-ai.vercel.app` MUST be registered in ALL 3 places: `tauri::generate_handler![...]` (`desktop-tauri/src-tauri/src/lib.rs`), `AppManifest::new().commands(&[...])` (`desktop-tauri/src-tauri/build.rs`), and `desktop-tauri/src-tauri/permissions/allow-a3mely-commands.json` (plus exposed in `BRIDGE_INIT_JS`).
   - **Zero Defender False Positives & Modularity Audit:** NEVER use `SetWindowsHookEx`, `WH_KEYBOARD`, `pynput`, `import keyboard`, `WriteProcessMemory`, `CreateRemoteThread`, or UPX (`upx=False`). Every `.py` file under `pc/` and `pc-agent/` MUST stay strictly `< 400` lines (enforced by `test_pc_companion.py`).
9. **100% Private & Zero Paid Relays:** GitHub repo, HF Space, HF Dataset, HF LoRA model, and Kaggle trainer remain strictly private.
10. **Zero Bare Login Portal Links in Prompts/Chat:** NEVER put the raw Vercel Secure Login Portal URL (`a3mely-telegram-bot-web-secure-logi.vercel.app`) inside LLM system prompts — the LLM must ALWAYS invoke `secure_website_login_and_read(...)` (or `mode='login'`) so the server sends a real 1-time AES-256-GCM `#s=...&k=...` Telegram inline button non-blockingly (`PORTAL_BUTTON_ALREADY_SENT`).
11. **Zero Hardcoded Examples / Subject or Site Anchoring Rule:** NEVER put specific sites, subjects, or user-mentioned examples (e.g. `Probability / Statistics`, a specific domain, or a single form name) inside LLM prompts or production logic! When the owner gives an example, always treat it as **one instance of a general class of problems** and build a universal solution that works across ALL websites, subjects, and users — never hardcode or anchor the AI to that single example.

---

## 6. Verification & Deploy Commands

```bash
# 1. Core Study Room, Admin, Thread & Repo-Integrity fast suite (zero-dependency, 21 tests)
python3 -m compileall -q app.py core features phone pc pc-agent handlers voice knowledge training tests && python3 -m unittest tests/test_study_live_resilience.py tests/test_study_voice_fallback.py tests/test_threads_and_admin_usage.py tests/test_repo_integrity.py -v

# 2. Full legacy evolution + PC/SPA/HITL suite (in full dependency env)
python3 -m unittest tests/test_spa_autonomous_nav.py tests/test_pc_companion.py tests/test_pc_smart_v15.py tests/test_edge_hitl_hygiene.py tests/test_evolution.py -v

# 3. Push to private GitHub (triggers build_apk.yml if android-app/ changed, build_pc_agent.yml if pc-agent/ changed -> sync-to-huggingface.yml)
env -u GITHUB_TOKEN git push origin main
```

---

## 7. Web App & Live Study Room (`web-app/` + `core/study_*`, Latest Dec 2026)

### Recent Milestones (`6117e30` → `71fe539`)
- **Chat-First Web App (`6117e30`, `a0e5933`):** Removed separate Tasks/Monitors tabs and mobile bottom nav; added live SSE streaming (`core/web_chat_stream.py`) + Stop cancellation; moved sidebar search trigger to a compact icon button next to the collapse toggle.
- **Browser Notifications Fix (`71fe539`):** `web-app/js/proactive.js` now syncs permission automatically on `focus`/`visibilitychange`, shows clear Arabic guidance when denied/dismissed, and turns into a live test notification button once granted.
- **Modular Live Study Room (`188d2bd` → `c9f31d3`):** Real-time **Google Meet / Zoom / Webex**–style voice & visual tutoring call backed by **Gemini Multimodal Live API** (`WS /api/web/study/live`) and `POST /api/web/study/recap`.
  - **Backend (`core/`):**
    - `core/study_prompts.py` — Spoken Egyptian Arabic tutor prompts (keeps English academic terms), 3 modes (`explain`, `quiz`, `review`), recap builder, **human turn-taking & addressee awareness**, and instructions for `laser_point`, `draw_on_board`, `write_whiteboard`, `flag_weak_point`, and `mark_concept_mastered`.
    - `core/study_memory.py` — Per-user SQLite table `study_weak_points` recording struggled concepts and mastery status, injected into new sessions so A3MELY gently reviews past weak points.
    - `core/study_live_ws.py` — Authenticated WebSocket proxy (`?token=...&mode=...&topic=...`) with `websockets>=12.0`, automatic Live model fallback + `_LAST_GOOD_MODEL` cache (`gemini-2.5-flash-native-audio-preview-12-25` → `gemini-2.0-flash-live-001` → `gemini-2.0-flash-exp`), tuned `realtimeInputConfig.automaticActivityDetection` (`START_HIGH` / `END_LOW` / `900ms` silence), strict filtering of internal `thought` parts, `inputAudioTranscription` / `outputAudioTranscription` streaming, `GET /api/web/study/weak-points`, and `toolCall`/`toolResponse` bridge for all 5 interactive tools.
  - **Frontend (`web-app/css/study-room.css` + `web-app/js/study/`):**
    - `room.js` — Clean Meet/Webex 2-tile call UI (brand avatar ring, speaker equalizer, parallel mic start, student mute badge on user tile, circular bottom dock, phone hangup icon, explicit `إغلاق العرض ×` button, dedicated blank-whiteboard toggle, live camera toggle, auto-save recap & quiz as a sidebar Thread, and `تصدير Notebook PDF` button).
    - `audio-engine.js` — True **16kHz PCM resampler** (`downsampleBuffer`) for mic input across all devices + 24kHz gapless playback + instant `interruptPlayback()` for human barge-in.
    - `board.js` — Image slide upload, `getDisplayMedia` screen share with periodic JPEG frames, and transcript collector.
    - `pdf-viewer.js` — Lazy-loaded PDF.js lecture viewer with `cMapUrl`, `standardFontDataUrl`, HiDPI rendering, clear toolbar spacing, `السابقة / صفحة X من Y / التالية` + keyboard arrows; auto-sends each flipped page to Gemini Live.
    - `canvas-board.js` — Samsung Notes–style interactive annotation canvas (Pen, Highlighter, Eraser, 4 colors, Undo, Save PNG, Clear; mouse/touch/stylus) + animated AI `draw_on_board` strokes (`circle`, `underline`, `arrow`, `highlight`, `text`) with live moving pen cursor.
    - `laser-pointer.js` — Smooth glowing red laser pointer (`laser_point`) with optional sweep & tiny label that fades out automatically after ~2.4s.
    - `camera-feed.js` — Optional live rear/laptop camera feed sending periodic frames so A3MELY reviews handwritten notebook work step by step.
    - `board-export.js` — Composites visible board/PDF/image/camera + drawing overlay into PNG (`captureAnnotatedBoardDataUrl` & `exportAnnotatedBoardPng`).
    - `notebook-export.js` — 1-click full-session A4 RTL printable **Notebook Sheet / PDF** (annotated board snapshot + KaTeX formula cards + recap & quiz).
    - `whiteboard.js` — Side-panel **«الملاحظات والمعادلات»** cards rendered with KaTeX math.
    - `idle-guard.js` — 90s gentle silence check-in nudge + 180s auto-hangup with recap.

### Latest Session Updates (`7fa9740` → `0ba5c93`, Dec 24, 2026)
- **Web Agent & Form Automation Fixes (`7fa9740` → `9608e35`):**
  - Tightened `_is_captcha_screen_vision_result` in `pc/pc_web_auth_helper.py` to stop bare footer/negation false positives (`cloudflare`/`recaptcha`/`لا يوجد كابتشا`).
  - Added Playwright/HTTP fallback in `features/lexmount_agent_tool.py` when `is_lexmount_available()` is `False` (never dead-end with `BROWSER_UNAVAILABLE`).
  - Added missing `get_last_web_url(user_id)` in `core/web_session_memory.py` (fixed runtime `ImportError` on server).
  - Fixed CDP `TypeError: Illegal invocation` in `_eval_fill_field` (`features/lexmount_agent_tool.py`) for `<select>`, `checkbox`, `radio`, `<label for=...>`, and `closest('label')`.
  - Tuned timeouts (`chat_timeout`: `120s` for web/tool turns & `150s` for long docs; Lexmount acquire/open `14s`; context/session create `8s`/`12s`; Playwright goto `12s`).
- **Universal CI Integrity & Error Telemetry (`555c77d`, `4a4cfba`):**
  - Removed retired Groq model `llama-3.1-8b-instant` from `core/web_threads.py`, `features/proactive_alerts_store.py`, and `features/smart_reactions.py` (now `model=None` with automatic failover).
  - Added zero-dependency repo-wide smoke test `tests/test_repo_integrity.py` + GitHub Actions workflow `.github/workflows/repo_integrity.yml` (syntax, `<400` PC modularity, zero broken internal imports across the entire repo, Vision CAPTCHA filter regression test).
  - Wired automatic server-side error telemetry logging (`record_telemetry_batch` -> `web_telemetry_events`) into `core/web_chat_stream.py` and `core/web_api.py`.
- **Web App & Live Study Room Mobile UX + Prompt Hygiene (`3c03d4f` → `0ba5c93`):**
  - Removed dead unused `[محادثة | وكيل ويب]` pill in `web-app/index.html`.
  - Restyled header `ميتنج مذاكرة` button to crisp **Monochrome Obsidian** (`web-app/css/study-room.css`).
  - Fixed mobile Study Room layout (`100dvh`, `safe-area-inset-bottom`, icon-only `42×42` hangup button, `40×40` dock buttons with zero clipping, smartboard `.sr-notes-bar` below `إغلاق العرض ×`, hidden cramped status pill in mini tile).
  - Added mobile attach menu (`📸 تصوير بكاميرا` / `🖼️ معرض الصور` / `📄 ملف PDF`), end-call confirmation modal, and hid unsupported screen-share buttons on mobile / browsers without `getDisplayMedia`.
  - Fixed PDF page-flip (`audioEngine.interruptPlayback()` + `activePresentation === 'pdf'` guard), raised VAD `silenceDurationMs` to `900ms`, strictly enforced `laser_point`/`draw_on_board` calls, stopped leaking past `weak_points` into topicless sessions, and removed the `Probability / Statistics` example from `core/study_prompts.py` that caused subject hallucination.
- **Study Room Vision Grounding, Media-Rect Alignment & Silent 1011 Failover (`3be85d5` → `595778e`):**
  - Redesigned post-call recap sheet (`web-app/css/study-room.css`, `web-app/js/study/room.js`) in Monochrome Obsidian with fixed `*italic*` markdown rendering.
  - Added `web-app/js/study/media-rect.js` to map AI laser/highlight coordinates (`0..1000`) strictly inside the actual rendered `<img>`/`<video>`/`<canvas>` rectangle (ignoring `object-fit: contain` letterboxing) and clamped highlight boxes in `canvas-board.js`.
  - Created `core/study_vision_sync.py` (Vision-to-Live-Tutor bridge using `GEMINI_VISION_MODEL`=`gemini-3.5-flash-lite` -> `gemini-3.8-flash` -> `gemini-4-hydrogen`, AFC disabled, SHA-1 cache, `REGIONS:` `0..1000` bounding boxes, explicit no-guessing guard).
  - Runs Vision OCR in a non-blocking background task (`asyncio.create_task` + `busy` guard + 10s throttle) so audio/pings NEVER freeze during screen share.
  - Hardened `core/study_live_ws.py` with `contextWindowCompression.slidingWindow`, upstream WS ping keepalive, transparent silent server-side reconnect on Google Preview `code=1011` (up to 4x, 15s cooldown rotating between `09-2025` & `12-2025`), and dropped dead `2.0-flash-live-001` / `2.0-flash-exp` (`1008`).
  - Hardened `web-app/js/study/room.js` with auto-reconnect (up to 3x), stale WebSocket handler isolation (`if (socket !== ws) return;`), and relaxed `idleGuard` (`90s/180s/300s`).
  - Added clear negative-number Arabic pronunciation & sign-verification rules in `core/study_prompts.py`.
- **Zero-1011 Study Voice Mode, `sessionResumption` & `Aoede` REST TTS (`ddbdfea` → `e8699c5`, Dec 25, 2026):**
  - Added `core/study_voice_fallback.py` (`STUDY_FORCE_FALLBACK=1` default in `core/study_live_ws.py`) using `gemini-3.5-flash-lite` REST (failover: `gemini-3.8-flash` -> `gemini-4-hydrogen` -> `Groq`) + natural human Egyptian Arabic **`gemini-2.5-flash-preview-tts` (`Aoede`)** streaming 24kHz PCM directly to `audioEngine.playPcmBase64` (with `edge-tts` `ar-EG-SalmaNeural` emergency fallback). Zero `code=1011` drops!
  - Implemented official Gemini Live `sessionResumption` (`newHandle`) + `tool_busy` audio-pause gate + silent `recent_turns` & `vision_state["desc"]` context restoration in `core/study_live_ws.py` (when running Gemini Live via `STUDY_FORCE_FALLBACK=0`).
  - Relaxed VAD start sensitivity (`START_SENSITIVITY_HIGH`, `prefixPaddingMs=300`, `silenceDurationMs=700`) and made `contextWindowCompression` opt-in (`STUDY_LIVE_COMPRESSION=1`).
  - Added 4s HF Spaces rolling-deploy grace wait before `start_polling` in `app.py` (eliminates startup `TelegramConflictError`).
  - Fixed `web-app/js/study/room.js` to skip empty recap screens when the student hasn't spoken/typed yet and to stop/prevent overlapping fallback MP3 audio on new messages or hangup.

- **Full Study Room Hardening, Master-Teacher Pedagogy, Admin Identity & Bandwidth Optimization (`add16d1` → `17e3f19`, Dec 25–26, 2026):**
  - **Strict Modularity (<500 lines):** Split `core/study_live_ws.py` (`487` lines) + `core/study_live_protocol.py` (`332` lines) + `core/study_tools.py` (`202` lines); split `web-app/js/study/room.js` (`486` lines) + `room-template.js` + `room-events.js` + `room-recap.js`.
  - **Gemini Live Primary + Rock-Solid Fallback:** Restored Gemini Live Native Audio (`STUDY_FORCE_FALLBACK=0`, voice `Aoede`) with model chain `12-2025` → `gemini-3.1-flash-live-preview` → `09-2025`, per-model `handle_model` `sessionResumption` (prevents `1008 session not found`), never mixing `resume_handle` with `clientContent` restore (prevents `1007 CONTENT_TYPE_AUDIO`), clean `goAway` end-of-turn reconnect, 9s `silence_watchdog`, and seamless failover to `core/study_voice_fallback.py` (with `core/study_voice_stt.py` PCM16 VAD + 3-tier STT, 8s Vision timeout, 12s TTS timeout, and ElevenLabs/Edge fallback).
  - **Master-Teacher Pedagogy (`core/study_prompts.py`):** Upgraded tutoring loop to teach 1 concept deeply at a time: everyday analogy first → why + live numeric example + active `write_whiteboard` KaTeX cards → exam traps → 5-second active-recall check-in (instead of generic "فاهم؟").
  - **PDF Viewer & Tooling:** Fixed Chromium RTL `<canvas>` text/kerning scrambling (`dir="ltr"`, `ctx.direction='ltr'`, `useSystemFonts: false`) in `web-app/js/study/pdf-viewer.js`; added `navigate_pdf_page` AI tool (`next`/`prev`/`goto`); removed imprecise AI `draw_on_board`/`laser_point` scribbling while keeping user manual Samsung Notes drawing + `write_whiteboard`.
  - **~70% Bandwidth Reduction:** Added client-side mic silence gate (`audio-engine.js`, speech + 1.6s tail only) + 32×18 pixel-diff change detection for screen share (`board.js`) & camera (`camera-feed.js`, 0 KB/s on static pages) + `unlockAudio()` inside user click gestures + `GainNode(0)` mic sink (zero loopback hum).
  - **Recap & UX Polish:** KaTeX LaTeX rendering in recaps/exports/chat (`room-recap.js`, `notebook-export.js`, `renderers.js`), expressive `TITLE:` auto-naming, `NO_STUDY_CONTENT` filter + «خروج بدون ملخص» quick exit, muted-by-default start (`isMuted=true`), mobile responsive CSS, and reconnect frame/timer preservation.
  - **Admin Panel, Notifications & Platform Stability:**
    - Canonical one-time permanent admin claim (`core/admin_identity.py`), `data-admin-only` gating, 0ms localStorage-cached Admin panel (`web-app/js/telemetry.js`), grouped Arabic Feature Flags (`web-app/js/admin-labels.js`), and `core/api_usage_tracker.py` with instant Web/Telegram error alerts.
    - Deleted-thread tombstones (`deleted_at` server + client + `keepalive: true`) preventing resurrection on refresh; distinct connected site keys in `features/login_diagnostics.py`.
    - Clean HF Spaces ops: `import spaces` + hidden `@spaces.GPU` binding in `app.py`, `SIGTERM` `dp.stop_polling()` + `_wait_for_free_polling_slot` (fixes `TelegramConflictError`), `AiohttpSession` NAT keepalive tuning (fixes `Errno 104`), root log level `WARNING` + disabled tqdm/HF progress bars, and serialized UUID snapshots (`_BACKUP_LOCK`) in `core/brain_backup.py` (fixes `os error 2`).
    - Self-hosted toggleable stack (`core/self_hosted_models.py`) supporting dedicated `SELF_HOSTED_LLM_URL` + $0 local CPU `faster-whisper` (abandoned free HF ZeroGPU 50s/day IP quota & paid HF Router).
  - **Automated Tests:** Added `tests/test_study_live_resilience.py` (6), `tests/test_study_voice_fallback.py` (6), and `tests/test_threads_and_admin_usage.py` (5) — 21/21 passing alongside `test_repo_integrity.py`.

- **Normal Voice Call, Native WebView2 Desktop App (`v4.4`), Android Light Identity (`v56.0`) & Email-First Auth (`b71e85d` → `8f56690`, Dec 26, 2026):**
  - **Ultra-Low-Latency Normal Voice Call (`core/voice_call_*` + `web-app/js/call/*`):** Dedicated general assistant voice call (`WS /api/web/call/live`, snappy `450ms` VAD, parallel `asyncio.gather` multi-command execution, Innertube direct YouTube `watch?v=...` playback, exact browser targeting, exact 0–100% Windows `set_volume`, `.lnk`-resolving IDE file/project opener, call-history-aware `deep_action`, auto typo/pronoun resolution, and compact floating white `Talk or type` pill HUD w/ `ResizeObserver`).
  - **Native Windows Desktop App (`pc-agent/` `v4.4`, `ver=28`, ALL files `< 400` lines):** Upgraded from tray-only agent to a native Edge WebView2 Desktop App (`pywebview` hosting live `https://a3mely-ai.vercel.app/` so web updates arrive automatically), zero-click auto-pairing (`DesktopBridgeApi` + `syncDesktopAppAutoPair`), frameless Win32 Always-On-Top floating pill morph during calls (`WS_CAPTION` strip + Windows 11 DWM rounded corners), `<5ms` `WM_CLOSE` for Java/IDE/GUI apps, sub-second adaptive polling (`0.45s` active), concurrent command threads, replay/staleness protection, atomic `0o600` config save, LFS per-mirror MZ updater w/ invisible PowerShell swap, version-aware single-instance auto-replace (`agent.ver`), and quiet Windows toast update alerts.
  - **Android Companion Security & Light Identity (`android-app/` `v56.0`, `versionCode=56`):** Redesigned `MainActivity.java` & `WebPortalActivity.java` to match the exact A3MELY Web App Light identity (`#FFFFFF`, `#F9F9FB`, `#18181B`, light status bar); added `android:allowBackup="false"`, WebView file/content access lockdown + `isSafeHttpUrl`, and `BridgeService` socket cleanup + exponential backoff.
  - **Email-First Auth, Zero Backend URL Leaks & 0ms Web Hydration:** Added `web-app/js/auth-modal.js` (1-click Email+Password login/signup modal + Logout, Telegram optional), `core/web_devices_api.py` (Telegram-free PC/Android pairing + Web↔Telegram `user_id` device migration in `core/web_api.py`), Vercel `/download/*` rewrite in `web-app/vercel.json` hiding the `hf.space` backend URL, and 0ms inline `localStorage` hydration + logo preload in `web-app/index.html`.
  - **Automated Tests:** Added `tests/test_voice_call.py` (7 tests) + `TestPcAgentSecurityStandalone` in `tests/test_pc_companion.py` (3 zero-dependency PC security/bridge/UX tests) — 136 total tests.

- **Windows Desktop App `v4.5` (`ver=29`) Security Hardening, `<10ms` Local Bridge & Full Native Desktop UX (Dec 26, 2026):**
  - **5 Security Fixes:** Origin-locked `DesktopBridgeApi` (`https://a3mely-ai.vercel.app/` only) + external link bounce-out to real browser; Windows DPAPI at-rest encryption (`CryptProtectData`) for `device_token`/`session_secret` in `config.py`; Vercel `/download/pc-agent-meta.json` + `/download/a3mely-pc-agent.exe` updater with mandatory 64-hex `SHA-256` verification & 10x retry swap; hardened Instant Drop (`validate_http_url`, 10MB cap, `.download` neutralization of executables/scripts); secret/API-key/JWT/PEM/tokenized-URL filter in `clipboard_watcher.py`.
  - **`<10ms` Local WebView2 Execution & Voice Call Fast Path:** Added origin-locked, allowlisted `execute_local_command` in `desktop_bridge_api.py`, `runLocalPcAction` in `web-app/js/devices.js`, and `?desktop=1` fast path in `voice_call_ws.py`/`voice_call_tools.py`/`voice_call_executors.py` (`pc_local_exec` over open WS bypassing Firebase).
  - **Deep Windows Controls & Core Logic Fixes:** Created `win_deep_control.py` (WMI brightness, window snap/focus/pin/minimize_all, Win32 CPU/RAM/Disk/Battery stats, active-window capture) + `win_audio.py` (Core Audio `IAudioEndpointVolume` exact volume without OSD spam); wired into `pc_smart_tools.py` & Voice Call; added `Ctrl+Shift+A` global Quick-Open hotkey + multi-monitor active-window screen capture (`screen_capture.py`); fixed 2-Pill overlap, DPI-aware Call Pill centering, PID/process-safe `WM_CLOSE` (`file_launcher.py`), `RotatingFileHandler`, offline exponential backoff, and missing Tray items.
  - **Full Native Desktop UX:** Created `win_native_ux.py` (HKCU Run-on-Startup, saved window geometry, `WM_SETICON` taskbar icon, branded Offline HTML screen, zero-internet offline command parser for Floating Pill), Privacy Mode (`privacy_mode` blocking clipboard & screen captures), and in-app **«إعدادات تطبيق الكمبيوتر»** card in `web-app/index.html` + `web-app/js/devices.js`.

- **Tauri v2 Native Rust Desktop App (`v5.0` → `v5.4`, `ver=37`, ~5.8 MB), Hidden Backend URLs & Smart Fuzzy File Search (`69a6e26` → `6b8b2a9`, Dec 26, 2026):**
  - **Backend URL Hiding:** Added `/api/:path*` + `/download/:file*` Vercel rewrites in `web-app/vercel.json`, switched `getApiBase()` in `web-app/js/config.js` to same-origin (`''`) with separate `getWsBase()`, upgraded `proxy/cloudflare_worker.js` for full HTTP+Downloads+WebSocket+`HF_TOKEN` proxying, and added `X-User-Authorization` support in `core/web_security.py`.
  - **Tauri v2 Rust Desktop App (`desktop-tauri/`):** Migrated primary Windows `.exe` from 23 MB PyInstaller to a **5.8 MB Native Rust Tauri v2 binary** built via `.github/workflows/build_desktop_tauri.yml` with TRUE 32-bit Per-Pixel Alpha transparent floating pill + dark glossy toast (zero white/black corners), `unmaximize()` before call-mode morph, strict remote-origin ACL (`AppManifest` + `permissions/allow-a3mely-commands.json` + `capabilities/default.json`), `window.pywebview.api` JS shim, DPAPI encryption, Encrypt-then-MAC Firebase RTDB relay, external/Telegram link auto-opener, `Ctrl+Shift+A` global shortcut, Autostart & Single-Instance.
  - **Honest `<40ms` Voice Call Round-Trip, Mic Fix & VS-Code-Style Fuzzy File Search:** Added `local_exec_result` WS round-trip in `core/voice_call_ws.py` so AI voice never contradicts real PC results; added proactive web fallback in `core/voice_call_prompts.py`; disabled client `silenceGate` in Voice Call (`web-app/js/study/audio-engine.js`, `voice-call.js`) + set `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` for quiet laptop mics; upgraded `win_actions.rs` with 4-level recursive + `Windows Recent` fuzzy file/PDF search (ordered subsequence matching + extension hints + `app_launch -> file_open` fallback); routed client telemetry errors strictly to HF Space server logs in `core/web_telemetry.py`.

- **Tauri v2 Native Desktop `v5.6` (`ver=39`) — Native WASAPI Mic, Windows Toast, Auto-Replace & Live Vision (Dec 26, 2026):**
  - **Native Rust WASAPI Microphone (`desktop-tauri/src-tauri/src/native_mic.rs`):** Captures mic directly via `cpal = "0.15"` (F32/I16/U16 -> 16kHz Int16 LE PCM + RMS), bypassing WebView2 `getUserMedia` limits completely; wired in `web-app/js/call/voice-call.js` with fallback to `StudyAudioEngine`.
  - **Reliable Portable Windows Toast Notifications:** Updated `show_notification` in `commands.rs` to invoke `Windows.UI.Notifications.ToastNotificationManager` via hidden PowerShell (works from portable `.exe` without MSI AppUserModelID) using env vars (`A3MELY_TOAST_TITLE`/`A3MELY_TOAST_BODY`) + XML escaping; wired directly in `web-app/js/proactive.js`.
  - **Auto-Replace Older Tray Instances & SHA-256 Self-Updater:** Added `replace_older_instance_if_needed()` in `lib.rs` (`%APPDATA%\A3MELY\agent.ver` & `agent.pid`) so launching a newer binary cleanly replaces stale pre-existing tray instances; added `updater.rs` (mandatory 64-hex SHA-256 + `MZ` + size check + hidden PowerShell swap & relaunch) plus Tray update menu item & `check_update` command; seeded WebView2 permissions in both `%APPDATA%` and `%LOCALAPPDATA%`.
  - **Live Multimodal Screen Vision (`see_screen` + `capture_screen`):** Added `capture_screen` JPEG (`<=1280px`, q70, respecting `privacy_mode`) in `win_actions.rs` and `ALLOWED_LOCAL_ACTIONS`; added `see_screen` tool in `core/voice_call_tools.py`, `data` forwarding in `call-actions.js`/`voice-call.js`, Gemini Live `realtimeInput.mediaChunks` image injection in `core/voice_call_ws.py`, and vision-first Egyptian Arabic prompt rule in `core/voice_call_prompts.py`.

- **Tauri v2 Native Desktop `v5.7` (`ver=40`, `6.3 MB`, CI `11463a2` + web fix `8fcfb38`) — Universal App Index, Mic AGC & Handshake Fix, Live Bridge Detection (Dec 26, 2026):**
  - **Universal Windows App Index (`desktop-tauri/src-tauri/src/win_apps.rs` + `win_actions.rs`):** Fixed `"افتح النوتباد"` failures with Arabic/English filler stripping, diacritics/space-insensitive matching, 25+ Windows built-ins, 40+ popular app aliases, background-cached `Get-StartApps` (MSIX/UWP + Win32) + Start Menu/Desktop `.lnk` + `where.exe` fallback; upgraded `app_close` & implemented `window_control("focus")` using alias process terms and targeting the window behind A3MELY (plus `F1–F12`, `Home/End/PgUp/PgDn/Insert/PrintScreen`).
  - **Bulletproof Native WASAPI Mic (`native_mic.rs` + `voice-call.js` + `voice_call_ws.py`):** Added multi-channel active-voice mono mixing, DC-offset high-pass filter, smooth AGC (`[1x..14x]`) with `tanh` soft-limiter, and `app.run_on_main_thread()` WebView eval; gated audio streaming strictly on `ready_ev` / `msg.type === 'ready'` to eliminate pre-`setupComplete` floods.
  - **Smart Action-First Voice Call (`core/voice_call_*`):** Switched `see_screen` injection from deprecated `mediaChunks` to `realtimeInput.video`, tuned VAD (`END_SENSITIVITY_LOW`, `silenceDurationMs=550`, `prefixPaddingMs=250`), added sequential `open -> type/click` execution chaining (`0.45s` gap), added desktop `system_stats` fast path, and refocused `voice_call_tools.py` & `voice_call_prompts.py` on canonical app names and crisp 1-sentence confirmations.
  - **Live Desktop Bridge Status & Auto-Resync (`web-app/js/devices.js`, `8fcfb38`):** Fixed false «غير مربوط» inside the desktop app by detecting `window.pywebview.api.execute_local_command` immediately (`متصل الآن` / `متصل محلياً`), refreshing status on `pywebviewready` + `2500ms` fallback, auto-resyncing stale `config.json` tokens via `syncDesktopAppAutoPair({ force: true })` (60s throttle), and wiring the in-app Update button to `check_update(true)` with toast feedback.

- **Tauri v2 Native Desktop `v5.8` (`ver=41`) — Security Hardening, Non-Blocking `async` UI, Pure Win32/COM, Anti-Aliased Echo-Suppressed Mic & Voice Call Speedups (Dec 26, 2026):**
  - **Security & Zero-Injection (`win_shell.rs`, `win_files.rs`, `lib.rs`, `relay.rs`, `pc/pc_bridge.py`, `core/web_devices_api.py`):** Replaced ALL `cmd.exe /C start` calls with safe Win32 `ShellExecuteW` (`&`-safe URLs & zero shell injection); added 256-bit `pair_tickets/pt_...` (90s TTL) for Desktop Auto-Pair; blocked executable/script extensions (incl. `.exe.lnk`) in `file_open`; locked main WebView navigation via `on_navigation` + `js_init_script` and removed `--use-fake-ui-for-media-stream`; enforced mandatory `ts` freshness & rate-limiting in `relay.rs`.
  - **Zero UI Freezes & Native Win32/COM (`commands.rs`, `win_capture.rs`, `win_media.rs`, `win_input.rs`, `win_hid.rs`, `win_apps.rs`, `win_app_catalog.rs`, `logger.rs`):** Converted blocking Tauri commands to `async` (`spawn_blocking`); replaced PowerShell screen capture with DPI-aware Win32 GDI `BitBlt` + `jpeg-encoder` (`~25ms`) and `WDA_EXCLUDEFROMCAPTURE` on Call Pill; replaced 50x key volume with COM `IAudioEndpointVolume` (`<1ms`); added clipboard-free `SendInput(KEYEVENTF_UNICODE)` typing, canonical process-safe `WM_CLOSE`, multi-monitor Call Pill geometry save/restore, `HKCU` AUMID branded notifications, rotating `desktop.log`, and WebView2 runtime check; kept ALL `.rs` files strictly `< 500` lines + `cargo test` & `Cargo.lock` tracking in CI.
  - **Voice Call Understanding & Echo Fix (`core/voice_call_ws.py`, `voice_call_tools.py`, `voice_call_media.py`, `voice_call_executors.py`, `native_mic.rs`, `web-app/js/call/voice-call.js`):** Fixed `_load_call_context(is_desktop=True)` so Gemini always knows Desktop PC is online locally (`<20ms`); added echo suppression in `voice-call.js` + speech-gated noise-floor AGC & triangular anti-alias FIR filter + auto-reconnect in `native_mic.rs`; routed `play_media_or_video` & `focus_mode` through `pc_local_exec`; fixed parallel `call_id` result matching and increased `open -> type` window-ready wait to `1.15s`.

- **Desktop `v5.10` (`ver=43`) Full Server Parity + Android `v57.0` (`versionCode=57`) All-in-One App & Native Bridge (Dec 27, 2026):**
  - **Desktop Tauri Full Parity (`win_workspace.rs`, `win_notes_clip.rs`, `win_alarms.rs`, `win_web_edge.rs`, `win_apps.rs`, `win_input.rs`, `win_actions.rs`, `commands.rs`, `lib.rs`):** Closed every server-to-PC action gap (`files_list/search/read/fetch` w/ canonical root & sensitive-file containment, Win32 `clipboard_get/set` w/ API-key/JWT/PEM secret filter, `copilot_popup`, sandboxed `A3mely_Notes`, safe `sleep/shutdown/restart/cancel_power/focus_mode`, persistent `alarms.json` background ticker + `study_session`, SSRF-hardened `web_read` + `web_hitl_handoff`, `apps_list/search`, `windows_list`, `self_update`). All `.rs` files remain `< 500` lines.
  - **Android `v57.0` All-in-One Web App + Media/Brightness/Calendar (`A3melyWebAppActivity.java`, `DeviceMediaCalendarHelper.java`, `DeviceExecutor.java`, `MainActivity.java`, `phone/tools/extended_device_tools.py`, `web-app/js/devices.js`):** Added hardened origin-locked `A3melyWebAppActivity` hosting `https://a3mely-ai.vercel.app/` with `<20ms` allowlisted `window.A3melyAndroid` JS bridge (`runLocalAndroidAction` in `devices.js`), plus `media_control`, `brightness_control`, `calendar_add`/`calendar_open`, and `device_stats` (zero `androidx.*`, zero Play Protect risk). Added static Desktop parity & Android security/version-sync/Java-hygiene tests in `tests/test_repo_integrity.py`.

- **Desktop `v5.13` (`ver=46`) Freefall-Inspired Windows UIA + Unified PC/Mobile Autonomous Executor + Android `v69.0` Foreground Call Capsule (Dec 27–28, 2026):**
  - **Windows UI Automation (`desktop-tauri/src-tauri/src/win_uia.rs`):** Added Freefall-inspired `ui_read` & `ui_automate` actions targeting `find_window_behind_a3mely()` HWND via env var `A3MELY_UIA_HWND` (zero shell injection), normalized semantic roles (`button`, `field`, `link`, `tab`, `menuitem`, `row`, `checkbox`, `text`), `IsPassword` redaction, `0..1000` multi-monitor normalized coords, Win32 HID execution (`mouse_action`, `type_unicode_text`, `press_key_combo`), and `SCREEN_CHANGED` diffing.
  - **Unified Autonomous Device Executor (`core/autonomous_device_executor.py`, `core/voice_call_tools.py`, `core/voice_call_prompts.py`, `core/voice_call_ws.py`):** Ported Freefall's **Adaptive Screen Settle** (`_wait_until_settled` polling instead of fixed sleeps), unified `_run_unified_ui_loop` powering BOTH Android (`phone_screen_action(action='run_task')`) and Windows (`computer_action(action='run_task')`), bilingual Arabic↔English search, anti-repeat single-shot guard, and instant **Emergency Abort** (`request_abort_autonomous_task(uid)`) wired into Voice Call `interrupted` and WebSocket disconnect.
  - **Critical Live Execution Bugfixes (`core/voice_call_tools.py`, `core/voice_call_ws.py`, `core/autonomous_device_executor.py`, `core/autonomous_brain.py`):** Fixed `UnboundLocalError: pc_act` crash in `computer_action(action='run_task')` that caused `"تعذر تنفيذ computer_action حالياً."`; wired `<20ms` direct WebSocket `register_pc_local_runner` for Desktop `run_task` (bypassing Firebase); switched autonomous loop to Fast-First (`<600ms` Decider immediately, Strategic Planner ONLY on stuck/replan) + added semantic `extract_send_signature` anti-repeat guard preventing duplicate message sends; removed `"phone_screen_action"` & `"open_app"` from `_INFO_SPEAKING_TOOLS` so Drive Mode is 100% silent (zero "تم" audio).
  - **Web App AI OS UI Upgrades (`web-app/js/device-pills.js`, `artifacts-drawer.js`, `search-modal.js`, `thinking.js`, `renderers.js`, `chat.js`, `devices.js`, `app.js`, `index.html`, `css/ui-upgrades.css`):** Added Live Header Device Status Pills (PC/Phone online dots + 1-tap Quick Control Popover + device-aware Smart Hero suggestions), upgraded `Ctrl+K` into a full keyboard-navigable Command Palette (quick commands + thread search), upgraded `thinking.js` into a Collapsible Live Agent Stepper fed by SSE `status` events, added Sandboxed Live Artifacts Side Drawer (`allow-scripts` HTML/SVG preview + Copy/Download/Fullscreen) on code blocks in `renderers.js`, and added a persistent Persona Mode Chip (`عام` / `مبرمج` / `مذاكرة` / `مختصر`) in the composer.
  - **Live Action Trail & Drive/Guide Mode (`core/autonomous_device_executor.py`, `core/voice_call_ws.py`, `core/voice_call_tools.py`, `core/voice_call_prompts.py`, `web-app/js/call/*`, `web-app/css/voice-call.css`):** Streams live Arabic step progress (`call_progress`: opening app -> planning -> Vision inspection -> executing step `N` -> done) directly to BOTH the Web/Desktop Call Capsule and Android's native `FloatingVoiceService`; added compact `نفّذ` (Drive) / `وجّهني` (Guide) toggle with hard server-side mutation guard (`filter_guide_mode_calls`) so Guide Mode inspects screen & instructs verbally without ever clicking or typing.
  - **User Input Yield & Emergency Kill Switch (Desktop `v5.14` + Android `v71.0`):** Added Defender-safe `InputGuard` in `win_uia.rs` polling `GetAsyncKeyState(VK_ESCAPE)` (Double-Esc within 1s -> `USER_ABORTED`) and `GetCursorPos` (manual mouse move `>48px` -> `USER_YIELDED`) every 40ms with ZERO `SetWindowsHookEx`; added `TYPE_TOUCH_INTERACTION_START` User Touch Yield + `requestEmergencyStop()` (wired into `FloatingVoiceService` Stop button) in `A3melyScreenAgentService.java`; propagated instant abort in `core/autonomous_device_executor.py`.
  - **Dual-Model Brain (`core/autonomous_brain.py` + `core/autonomous_device_executor.py`):** Split autonomous execution into **Strategic Planner** (smart model `GEMINI_PLANNER_MODEL`/`GEMINI_COMPLEX_MODEL`, runs ONCE upfront for multi-step goals and on-demand `replan` when stuck, skipped automatically for trivial 1-step goals) + **Ultra-Fast Decider** (`GEMINI_FAST_DECIDER_MODEL`/`gemini-3.5-flash-lite` + Groq fallback, executes every UI step in `<600ms` or Hybrid Vision when attached).
  - **Hybrid UI Tree + Automatic Vision Fallback (`core/autonomous_device_executor.py`, `core/voice_call_vision.py`, `A3melyScreenAgentService.java` `v70.0`):** Fast text-only UI tree by default, automatically capturing a live JPEG screenshot (`capture_screen` on Windows `<30ms`, API 30+ `takeScreenshot` `screen_capture` on Android) whenever the UI tree is sparse (`<3` elements: games/Canvas/Electron/icon-only) OR a step stagnates, with `vision_tap` normalized `0..1000` -> exact platform coordinate translation; deduplicated Vision model chains and removed legacy `ELEMENTS:` manual-loop nudge in `voice_call_ws.py`.
  - **Freefall-Grade Native COM UIA & Line-Command Engine (Desktop `v5.15` `ver=48` + Android `v72.0`, Dec 28, 2026):** Replaced PowerShell UIA in `desktop-tauri/src-tauri/src/win_uia.rs` with native Rust COM `IUIAutomation` (`win_uia_com.rs`, `windows = "=0.62.2"`, single `IUIAutomationCacheRequest`, ~8–25ms reads, direct UIA Pattern `Invoke`/`Toggle`/`Select`/`Expand`/`SetFocus`, `[focused]`/`val`/`(in dialog)`/`IsPassword` redaction); ported Freefall's compact line-command grammar & lenient parser (`core/freefall_commands.py`, `core/autonomous_brain.py`), simultaneous Visual+UI-Tree grounding on Windows from Turn 1, inline `open "App"` with 30s anti-reopen guard (`core/autonomous_device_executor.py`), 160ms hot-burst Android `BridgeService.java`, and `[focused]`/`[checked]` + `drag`/`scroll_xy`/`double_xy`/`long_xy` in `A3melyScreenAgentService.java`. Added 5 unit tests in `tests/test_freefall_control.py`.
  - **Complete Computer & Android Control System Overhaul — 3-Tier Streaming Engine, Fast Decision Layer & Pooled/Event-Driven Clients (Dec 29, 2026):**
    - **Tier 1 Deterministic Fast Decision Layer (`core/fast_decision_layer.py`):** Resolves unambiguous English/Arabic click, focus, and type intents directly against live UIA/Accessibility trees in `<2ms` (0 LLM calls, 0 screenshots), gates visual screenshots+SoM via `needs_visual_grounding` (only for sparse trees, visual cues, or recovery), computes structural UI diffs (`compute_screen_diff`), and enforces premature-`done` rejection (`verify_done_claim`, adapted from Freefall `brain/done_recheck.py`, MIT).
    - **Tier 2 True Streaming Incremental Execution & Recovery (`core/streaming_ui_loop.py`, `core/freefall_recovery.py`, `core/autonomous_brain.py`, `core/control_telemetry.py`):** Added Gemini `stream_next_ui_action_chunks` + Freefall-derived `StreamGuard` & `IncrementalLineParser` so line 1 dispatches immediately on TTFT without waiting for the full plan, cancels stale remaining actions when a screen-changing op mutates the UI while preserving trailing `done`/`say` metadata, tracks dead actions & `A,B,A,B` oscillations via `RecoveryTracker` (hard-stopping infinite loops), and records stage-level `ControlTrace` latency metrics.
    - **Transport & Native Client Speedups:** Added persistent keep-alive `requests.Session` pooling + adaptive `25ms→55ms→100ms` result polling in `phone/firebase_relay.py` & `pc/firebase_relay.py`; added opt-in `include_screenshot` (`ui_read_opts`/`ui_automate_opts`) + faster post-action settle (`70–95ms`) in `desktop-tauri/src-tauri/src/win_uia.rs` & `win_actions.rs`; made Android `BridgeService.java` command `DELETE` non-blocking async with `seenCmdIds` dedup + `450ms` active poll (`90s` 80ms burst); added event-driven `waitForUiSettle` (`uiChangeSeq`/`lastUiChangeMs`), 100-node cap, and `#N` handle-cache `.refresh()` verification for `typeIntoMatchingNode` in `A3melyScreenAgentService.java`.
    - **Benchmarks & Tests (`tests/bench_control_pipeline.py`, `tests/test_control_overhaul.py`):** 10-scenario Windows+Android benchmark suite measured **-80.5% to -87.2% Windows median latency**, **-84.9% to -94.1% Android median latency**, **-40% LLM calls**, **0 unnecessary screenshots on UIA/A11y-rich screens**, and **-33.3% Android round-trips** at 100% success rate. Added 9 new tests (`tests/test_control_overhaul.py`); 22/22 passing across `test_freefall_control.py`, `test_control_overhaul.py`, and `test_repo_integrity.py`.
  - **Strict Verification, `TaskState` Machine & Blind-Vision Fix (`0bac68f` → `b321700`, Dec 29, 2026):**
    - **Explicit `TaskState` Machine & Per-Step `StepTrace` (`core/control_telemetry.py`):** Tracks `PLANNING` → `OBSERVING` → `EXECUTING` → `VERIFYING` → `RECOVERING` → `COMPLETED`/`FAILED`/`NEEDS_CLARIFICATION`/`CANCELLED` with per-step observation source, element count, target, expected vs actual transition, and stage timings.
    - **Zero False-Success & Evidence-Based Verification (`core/fast_decision_layer.py`, `core/streaming_ui_loop.py`):** Added `verify_action_outcome`, `is_screen_loading` settle wait, and `needs_visual_grounding` (restoring SoM screenshots on dense `>12`-element / social / feed / unfamiliar UIs + inline GDI screenshots on Windows `ui_read`/`ui_automate`); exhausting `max_steps` or `deadline` now returns `TaskState.FAILED` (never `True`).
    - **Gemini Streaming & Android Feed Fixes (`core/autonomous_brain.py`, `DeviceExecutor.java`, `A3melyScreenAgentService.java`, `BridgeService.java`):** Added `_extract_chunk_text` + HTTP `400` `ThinkingConfig` retry in `stream_next_ui_action_chunks`; `open_and_read` waits for `>=4` elements before returning; `collectVisibleNodes` prioritizes interactive `EDIT`/`BTN`/`checkable` nodes over static `TXT`; replaced anonymous inner class in `BridgeService.seenCmdIds` with `LinkedHashSet` to fix D8 `8.2.2-dev` build crash.
  - **Study Recap Formatting Overhaul & Signature A3MELY Brand Identity UI (Dec 30, 2026):**
    - **Clean Study Recap, Inline Code BiDi & Notebook PDF (`core/study_prompts.py`, `web-app/js/renderers.js`, `web-app/css/chat.css`, `web-app/js/study/room-recap.js`, `web-app/css/study-room.css`, `web-app/js/study/notebook-export.js`):** Upgraded `build_recap_prompt` to structure recaps with `## ` headings, short inline backticks, and separate fenced code blocks; added LTR-isolated inline code (`<code class="msg-inline-code" dir="ltr">`, `unicode-bidi: isolate`), nested bullets, and `*italic*` to `renderers.js`; added fenced code blocks + pre-markdown code stashing to `room-recap.js` and formatted HTML + code-safe KaTeX rendering to `notebook-export.js`.
    - **A3MELY Brand Identity Layer & UX Polish (`web-app/css/tokens.css`, `web-app/css/brand-identity.css`, `web-app/index.html`, `web-app/js/chat.js`, `web-app/js/threads.js`, `core/web_threads.py`):** Restored A3MELY's signature **Navy + Electric Blue (`#0070F3`) + Mint Teal (`#14B8A6`)** palette across Light and Midnight Navy Dark themes with subtle ambient glow (desktop-pill-safe), hidden native OS scrollbars, uniform `34px` Topbar controls, horizontal 3-tile Attach popover, wide `1080px` horizontal Hero & 4-column Suggestion grid, per-chat contextual follow-up chips, inline sidebar thread rename (`renameThread` + pencil/double-click + `dir="auto"`), and concise `<=28`-char filler-stripped auto thread titles.

### Quick Next Ideas (High Impact)
1. **Pre-join Lobby** (choose topic, mode, and mic test before entering the call — just like Meet/Zoom).
2. **Auto Flowchart / Diagram Drawer** (A3MELY draws boxes & arrows step-by-step on the whiteboard when explaining flows/comparisons).
3. **Weak-Points Management UI** (show saved concepts from `/api/web/study/weak-points` inside Settings or the Study Room).
4. **Study Together / Shareable Session Link** (share interactive recap + board + quiz link with classmates).
