"""Hugging Face Spaces entrypoint: runs Telegram bot + Gradio status + Google OAuth + Android Device Bridge."""
import asyncio
import logging
import os
from pathlib import Path
import threading

import gradio as gr
from aiogram import Bot
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from android_bridge import init_device_tables, register_device_routes
from android_tools import init_learned_apps_table
import bot as bot_module
from brain_backup import backup_db_snapshot, periodic_backup_loop, restore_db_on_startup
from db import init_db
from google_workspace import exchange_google_code, init_google_tables, verify_oauth_state
from knowledge import init_knowledge_tables, seed_starter_knowledge
from pc_bridge import init_pc_tables, register_pc_routes
from price_watchdog import init_watchdog_table, register_watchdog_job
from scheduler import load_pending_reminders, scheduler
from smart_routines import init_routines_table

logging.basicConfig(level=logging.INFO)
STATE: dict = {"loop": None, "bot": None, "status": "starting..."}
APK_PATH = Path(__file__).parent / "static" / "a3mely-companion.apk"
PC_WEB_PATH = Path(__file__).parent / "static" / "pc_web.html"

try:
    import spaces

    @spaces.GPU
    def _zero_gpu_placeholder() -> str:
        return "ok"
except Exception:
    pass


async def _run_bot() -> None:
    restore_db_on_startup()
    tg_bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    STATE["bot"] = tg_bot
    await init_db()
    await init_knowledge_tables()
    await init_google_tables()
    await init_device_tables()
    await init_pc_tables()
    await init_watchdog_table()
    await init_learned_apps_table()
    await init_routines_table()
    await seed_starter_knowledge()
    asyncio.create_task(periodic_backup_loop(240))
    scheduler.start()
    register_watchdog_job(scheduler, tg_bot)
    await load_pending_reminders(tg_bot)
    await bot_module._register_commands(tg_bot)
    await tg_bot.delete_webhook(drop_pending_updates=False)
    STATE["status"] = "running ✅"
    await bot_module.dp.start_polling(tg_bot, handle_signals=False)


def _bot_thread() -> None:
    loop = asyncio.new_event_loop()
    STATE["loop"] = loop
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run_bot())
    except Exception as exc:
        logging.exception("Bot crashed")
        STATE["status"] = f"crashed ❌: {exc}"


async def _finish_oauth(uid: int, code: str) -> str:
    email = await exchange_google_code(uid, code)
    await STATE["bot"].send_message(
        chat_id=uid,
        text=f"✅ تم ربط حساب جوجل ({email}) بنجاح! Calendar و Meet و Gmail بقوا مربوطين 🚀",
    )
    return email


api = FastAPI()
api.include_router(register_device_routes(STATE))
api.include_router(register_pc_routes(STATE))


@api.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"status": STATE["status"], "service": "A3MELY"})


@api.get("/pc")
def pc_web_portal() -> HTMLResponse:
    if PC_WEB_PATH.exists():
        return HTMLResponse(PC_WEB_PATH.read_text(encoding="utf-8"))
    return HTMLResponse("PC Portal loading...", status_code=404)


@api.get("/download/a3mely-companion.apk")
def download_apk():
    if APK_PATH.exists():
        return FileResponse(
            APK_PATH,
            media_type="application/vnd.android.package-archive",
            filename="A3MELY-Companion.apk",
        )
    return HTMLResponse("APK is currently building — try again in a moment.", status_code=404)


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
    demo.load(lambda: STATE["status"], outputs=status_box)

threading.Thread(target=_bot_thread, daemon=True).start()

demo.launch(prevent_thread_lock=True, ssr_mode=False)
for route in reversed(api.router.routes):
    demo.app.router.routes.insert(0, route)
demo.block_thread()
