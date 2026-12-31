"""Hugging Face Spaces entrypoint: runs Telegram bot + Gradio status + Google OAuth + Android Device Bridge."""
import os
import sys

_ORIG_UNRAISABLEHOOK = sys.unraisablehook


def _quiet_loop_del_unraisablehook(args) -> None:
    if (
        isinstance(args.exc_value, ValueError)
        and "Invalid file descriptor: -1" in str(args.exc_value)
        and "BaseEventLoop.__del__" in str(getattr(args, "object", ""))
    ):
        return
    _ORIG_UNRAISABLEHOOK(args)


sys.unraisablehook = _quiet_loop_del_unraisablehook

os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
os.environ["HF_HUB_VERBOSITY"] = "error"

try:
    import spaces
except Exception:
    spaces = None

import asyncio
import json
import logging
from pathlib import Path
import signal
import threading

import gradio as gr
from aiogram import Bot
from aiogram.exceptions import TelegramConflictError
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from features.memory_migration import init_migrated_memory_table
from features.smart_profile import init_smart_profile_table
from phone.android_bridge import init_device_tables, register_device_routes
from phone.android_tools import init_learned_apps_table
from phone.tools.app_cache import init_app_cache_table
from phone.tools.app_discovery import init_app_preferences_table
from phone.tools.app_picker_ui import init_pending_app_choices_table
from phone.update_notifier import init_update_notifier_table, notify_users_of_new_apk_update
from phone.firebase_media_sync import firebase_inbox_poll_loop
from pc.pc_bridge import init_pc_tables
from pc.pc_inbox_sync import pc_firebase_inbox_poll_loop
import core.bot as bot_module
from core.brain_backup import backup_db_snapshot, periodic_backup_loop, restore_db_on_startup
from core.db import init_db
from core.google_workspace import exchange_google_code, init_google_tables, verify_oauth_state
from features.exam_coach import init_exams_table, register_exam_coach_job
from features.bills_splitter import init_bills_table, register_bills_reminder_job
from features.freelance_radar import init_freelance_radar_table, register_freelance_radar_job
from features.goal_agent import init_goal_agent_tables, register_goal_agent_job
from features.vision_macro_engine import init_vision_macro_tables
from features.vision_screen_agent import init_vision_screen_tables
from features.job_apply_engine import init_job_applications_table
from features.med_tracker import init_med_tracker_table, register_med_tracker_job
from features.summary_cache import init_summary_cache_table
from features.owner_bridge import init_owner_bridge_tables
from knowledge.feedback_trainer import init_feedback_trainer_table
from core.critic_loop import init_critic_loop_tables
from core.self_healing_dom import init_self_healing_dom_table
from core.skills import init_synthesized_skills_tables
from core.speculative_cache import init_speculative_cache_tables
from core.student_model import init_student_model_tables
from core.web_session_memory import init_web_session_memory_tables
from knowledge.episodic_consolidation import init_episodic_memory_tables, register_episodic_consolidation_job
from knowledge.custom_personas import init_custom_personas_tables
from knowledge.semantic_memory_graph import init_semantic_memory_tables
from knowledge.distillation import (
    init_regression_flywheel_tables,
    init_training_traces_table,
    purge_low_quality_traces,
    register_auto_teacher_job,
)
from features.habits import init_habits_tables
from features.islamic_hub import (
    ensure_azkar_cached,
    ensure_hadith_cached,
    init_islamic_tables,
    register_prayer_alert_job,
    restore_azkar_interval_jobs,
)
from knowledge import init_knowledge_tables, seed_starter_knowledge
from features.pomodoro import init_pomodoro_tables, restore_active_pomodoro_sessions
from features.price_watchdog import init_watchdog_table, register_watchdog_job
from core.action_confirm import init_action_confirmations_table
from core.scheduler import get_tz, load_pending_reminders, scheduler
from core.session_store import init_user_sessions_table
from features.daily_negotiator import register_daily_negotiator_job
from features.web_workflows import init_web_workflows_table, register_web_workflows_job
from phone.context_triggers import init_context_triggers_table
from phone.smart_fallback import init_deferred_commands_table
from phone.smart_routines import init_routines_table
from features.vault import init_vault_table

logging.basicConfig(level=logging.WARNING, force=True)
for _quiet_logger in (
    "httpx",
    "httpx2",
    "httpcore",
    "apscheduler",
    "matplotlib",
    "huggingface_hub",
    "huggingface_hub.utils._http",
    "transformers",
    "urllib3",
    "primp", "google_genai.types",
):
    logging.getLogger(_quiet_logger).setLevel(logging.ERROR)


class _TransientPollingFilter(logging.Filter):
    """Suppress single-blip HF NAT `Connection reset by peer` retries; keep real persistent errors."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "Connection reset by peer" in msg or "ServerDisconnectedError" in msg:
            return False
        if "Sleep for 1.000000 seconds and try again... (tryings = 0" in msg:
            return False
        return True


logging.getLogger("aiogram.dispatcher").addFilter(_TransientPollingFilter())
STATE: dict = {"loop": None, "bot": None, "status": "starting..."}
_SHUTTING_DOWN = threading.Event()
_BOT_THREAD_LOCK = threading.Lock()
_BOT_THREAD_STARTED = False
APK_PATH = Path(__file__).parent / "static" / "a3mely-companion.apk"
PC_EXE_PATH = Path(__file__).parent / "static" / "A3MELY-PC-Agent.exe"
PC_META_PATH = Path(__file__).parent / "static" / "pc_agent_meta.json"


async def _wait_for_free_polling_slot(tg_bot: Bot, max_wait_sec: float = 24.0) -> None:
    """Wait quietly during HF Spaces rolling deploys until the old container releases `getUpdates`."""
    deadline = asyncio.get_running_loop().time() + max_wait_sec
    attempt = 0
    while not _SHUTTING_DOWN.is_set():
        attempt += 1
        try:
            await tg_bot.get_updates(limit=1, timeout=0)
            if attempt > 1:
                logging.info("Telegram polling slot acquired cleanly after %d probes.", attempt)
            return
        except TelegramConflictError:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                logging.warning("Polling slot still busy after %.0fs; proceeding to start_polling.", max_wait_sec)
                return
            await asyncio.sleep(min(2.0, remaining))
        except Exception as exc:
            logging.warning("Polling pre-check skipped (%s); proceeding to start_polling.", exc)
            return


def _install_graceful_shutdown() -> None:
    """Release Telegram `getUpdates` immediately when HF Spaces sends SIGTERM to the old container."""
    prev_sigterm = signal.getsignal(signal.SIGTERM)

    def _on_sigterm(signum, frame):
        _SHUTTING_DOWN.set()
        loop = STATE.get("loop")
        if loop and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(bot_module.dp.stop_polling(), loop)
            except Exception:
                pass
        if callable(prev_sigterm):
            prev_sigterm(signum, frame)

    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except Exception:
        pass

if spaces is not None:
    @spaces.GPU
    def _zero_gpu_placeholder() -> str:
        return "ok"
else:
    def _zero_gpu_placeholder() -> str:
        return "ok"


async def _run_bot() -> None:
    restore_db_on_startup()
    from aiogram.client.session.aiohttp import AiohttpSession

    tg_session = AiohttpSession(timeout=35)
    tg_session._connector_init["keepalive_timeout"] = 15
    tg_bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"], session=tg_session)
    STATE["bot"] = tg_bot
    await init_db()
    await init_knowledge_tables()
    await init_google_tables()
    await init_device_tables()
    await init_pc_tables()
    await init_smart_profile_table()
    await init_migrated_memory_table()
    await init_update_notifier_table()
    await init_watchdog_table()
    await init_learned_apps_table()
    await init_app_preferences_table()
    await init_app_cache_table()
    await init_pending_app_choices_table()
    await init_routines_table()
    await init_habits_tables()
    await init_pomodoro_tables()
    await init_islamic_tables()
    await init_vault_table()
    await init_exams_table()
    await init_bills_table()
    await init_freelance_radar_table()
    await init_job_applications_table()
    await init_med_tracker_table()
    await init_summary_cache_table()
    await init_owner_bridge_tables()
    await init_feedback_trainer_table()
    await init_training_traces_table()
    await init_regression_flywheel_tables()
    await init_student_model_tables()
    await purge_low_quality_traces()
    await init_action_confirmations_table()
    await init_deferred_commands_table()
    await init_web_workflows_table()
    await init_context_triggers_table()
    await init_user_sessions_table()
    await init_web_session_memory_tables()
    await init_self_healing_dom_table()
    await init_critic_loop_tables()
    await init_synthesized_skills_tables()
    await init_speculative_cache_tables()
    await init_semantic_memory_tables()
    await init_episodic_memory_tables()
    await init_custom_personas_tables()
    await init_goal_agent_tables()
    await init_vision_screen_tables()
    await init_vision_macro_tables()
    asyncio.create_task(ensure_azkar_cached())
    asyncio.create_task(ensure_hadith_cached())
    await seed_starter_knowledge()
    asyncio.create_task(periodic_backup_loop(240))
    if not scheduler.running:
        scheduler.start()
    register_watchdog_job(scheduler, tg_bot)
    await load_pending_reminders(tg_bot)
    from features.pending_login_store import init_pending_secure_logins_table
    from features.browser_agent import resume_pending_secure_logins

    await init_pending_secure_logins_table()
    await resume_pending_secure_logins(tg_bot)
    await restore_active_pomodoro_sessions(tg_bot, get_tz())
    await restore_azkar_interval_jobs(scheduler, tg_bot)
    register_prayer_alert_job(scheduler, tg_bot)
    register_exam_coach_job(scheduler, tg_bot)
    register_bills_reminder_job(scheduler, tg_bot)
    register_freelance_radar_job(scheduler, tg_bot)
    register_goal_agent_job(scheduler, tg_bot)
    register_med_tracker_job(scheduler, tg_bot)
    register_daily_negotiator_job(scheduler, tg_bot)
    register_web_workflows_job(scheduler, tg_bot)
    from features.proactive_web_monitor import register_proactive_monitors_job

    register_proactive_monitors_job(scheduler, tg_bot)
    register_episodic_consolidation_job(scheduler, tg_bot)
    register_auto_teacher_job(scheduler)
    try:
        await bot_module._register_commands(tg_bot)
    except Exception as exc:
        logging.warning("Telegram _register_commands skipped on transient error: %s", exc)
    asyncio.create_task(notify_users_of_new_apk_update(tg_bot))
    asyncio.create_task(firebase_inbox_poll_loop(tg_bot))
    asyncio.create_task(pc_firebase_inbox_poll_loop(tg_bot))
    await tg_bot.delete_webhook(drop_pending_updates=False)
    if os.getenv("SPACE_ID"):
        await _wait_for_free_polling_slot(tg_bot, max_wait_sec=24.0)
    if _SHUTTING_DOWN.is_set():
        return
    STATE["status"] = "running ✅"
    await bot_module.dp.start_polling(tg_bot, handle_signals=False, polling_timeout=10)


def _bot_thread() -> None:
    import time

    while not _SHUTTING_DOWN.is_set():
        loop = asyncio.new_event_loop()
        STATE["loop"] = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_run_bot())
            if _SHUTTING_DOWN.is_set():
                break
        except Exception as exc:
            if _SHUTTING_DOWN.is_set():
                break
            logging.exception("Bot crashed; auto-restarting in 5s")
            STATE["status"] = f"restarting... ({exc})"
            time.sleep(5)
        finally:
            try:
                if scheduler.running:
                    scheduler.shutdown(wait=False)
            except Exception:
                pass
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass


async def _finish_oauth(uid: int, code: str) -> str:
    email = await exchange_google_code(uid, code)
    await STATE["bot"].send_message(
        chat_id=uid,
        text=f"✅ تم ربط حساب جوجل ({email}) بنجاح! Calendar و Meet و Gmail بقوا مربوطين 🚀",
    )
    return email


api = FastAPI()
_EXTRA_ORIGIN = os.getenv("WEB_APP_ORIGIN", "").strip()
_MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MB limit for JSON API requests
_UPLOAD_EXEMPT_PREFIXES = ("/api/web/upload", "/api/web/billing/submit-receipt", "/api/device/", "/api/pc/")


@api.middleware("http")
async def _security_and_body_limit_middleware(request, call_next):
    path = request.url.path or ""
    ctype = (request.headers.get("content-type") or "").lower()
    if (
        request.method in ("POST", "PUT", "PATCH")
        and "application/json" in ctype
        and not any(path.startswith(p) for p in _UPLOAD_EXEMPT_PREFIXES)
    ):
        cl_raw = request.headers.get("content-length", "").strip()
        if cl_raw.isdigit() and int(cl_raw) > _MAX_JSON_BODY_BYTES:
            return JSONResponse({"detail": "Payload Too Large"}, status_code=413)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(self), geolocation=()")
    return resp


api.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in [_EXTRA_ORIGIN] if o],
    allow_origin_regex=r"^https://[a-z0-9-]+\.vercel\.app$|^https://moshvvban-a3mely-bot\.hf\.space$|^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
api.include_router(register_device_routes(STATE))
from core.web_api import build_web_api_router
from core.web_auth import build_web_auth_router
from core.web_chat_stream import build_web_chat_stream_router
from core.web_dashboard_api import build_web_dashboard_router
from core.web_proactive_api import build_web_proactive_router
from core.web_telemetry_api import build_web_telemetry_router
from core.study_live_ws import build_study_live_router
from core.voice_call_ws import build_voice_call_router
from core.web_devices_api import build_web_devices_router
from core.web_suggestions_api import build_web_suggestions_router
from core.web_billing_api import build_web_billing_router
api.include_router(build_web_api_router())
api.include_router(build_web_chat_stream_router())
api.include_router(build_web_auth_router())
api.include_router(build_web_dashboard_router())
api.include_router(build_web_proactive_router())
api.include_router(build_web_telemetry_router())
api.include_router(build_study_live_router())
api.include_router(build_voice_call_router())
api.include_router(build_web_devices_router())
api.include_router(build_web_suggestions_router())
api.include_router(build_web_billing_router())


@api.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"status": STATE["status"], "service": "A3MELY"})


@api.get("/download/a3mely-companion.apk")
def download_apk():
    if APK_PATH.exists():
        ver_tag = ""
        try:
            meta_p = Path(__file__).resolve().parent / "static" / "apk_meta.json"
            if meta_p.exists():
                vn = str(json.loads(meta_p.read_text(encoding="utf-8")).get("version_name") or "").strip()
                if vn:
                    ver_tag = f"-v{vn}"
        except Exception:
            pass
        return FileResponse(
            APK_PATH,
            media_type="application/vnd.android.package-archive",
            filename=f"A3MELY-Companion{ver_tag}.apk",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return HTMLResponse("APK is currently building — try again in a moment.", status_code=404)


@api.get("/download/a3mely-pc-agent.exe")
def download_pc_agent():
    if PC_EXE_PATH.exists():
        ver_tag = ""
        try:
            if PC_META_PATH.exists():
                vn = str(json.loads(PC_META_PATH.read_text(encoding="utf-8")).get("version_name") or "").strip()
                if vn:
                    ver_tag = f"-v{vn}"
        except Exception:
            pass
        return FileResponse(
            PC_EXE_PATH,
            media_type="application/octet-stream",
            filename=f"A3MELY-PC-Agent{ver_tag}.exe",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return HTMLResponse("Windows PC Agent is currently building — try again in a moment.", status_code=404)


@api.get("/download/pc-agent-meta.json")
def download_pc_agent_meta():
    if PC_META_PATH.exists():
        return FileResponse(
            PC_META_PATH,
            media_type="application/json",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return JSONResponse({"error": "metadata_unavailable"}, status_code=404)


@api.get("/oauth/google/callback")
def google_callback(code: str = "", state: str = "") -> HTMLResponse:
    uid = verify_oauth_state(state)
    if not code or not uid or STATE["loop"] is None:
        return HTMLResponse("Invalid or expired link.", status_code=400)
    try:
        fut = asyncio.run_coroutine_threadsafe(_finish_oauth(uid, code), STATE["loop"])
        fut.result(timeout=30)
        return HTMLResponse("<h2>✅ Google connected! Return to Telegram.</h2>")
    except Exception:
        logging.exception("OAuth callback failed")
        return HTMLResponse("Failed to connect Google account.", status_code=500)


with gr.Blocks(title="A3MELY | اعملي") as demo:
    gr.Markdown(
        "# 🤖 A3MELY | اعملي — OS & Android Controller\n"
        "Telegram: [@A3mely_bot](https://t.me/A3mely_bot) • [📥 Download Android Companion APK](/download/a3mely-companion.apk) • Developed by **VORA**"
    )
    status_box = gr.Textbox(label="Bot status", interactive=False)
    gr.Button("Refresh").click(lambda: STATE["status"], outputs=status_box)
    gr.Button("ZeroGPU Health", visible=False).click(_zero_gpu_placeholder, outputs=status_box)
    demo.load(lambda: STATE["status"], outputs=status_box)

_install_graceful_shutdown()
with _BOT_THREAD_LOCK:
    if not _BOT_THREAD_STARTED:
        _BOT_THREAD_STARTED = True
        threading.Thread(target=_bot_thread, daemon=True).start()

demo.launch(prevent_thread_lock=True, ssr_mode=False)
for route in reversed(api.router.routes):
    demo.app.router.routes.insert(0, route)
demo.block_thread()
