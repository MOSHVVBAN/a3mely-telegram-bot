import asyncio
from datetime import datetime
import os
import secrets
import time
from collections import deque
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from db import add_expense, get_db

device_router = APIRouter(prefix="/api/device")

# In-memory command queues and result waiters for instant (<100ms) execution
_cmd_queues: dict[int, deque[dict]] = {}
_wake_events: dict[int, asyncio.Event] = {}
_pending_results: dict[str, asyncio.Future] = {}
_battery_alert_state: dict[int, str] = {}


class PairRequest(BaseModel):
    code: str
    device_name: str = "Android Phone"


class AutoExpenseRequest(BaseModel):
    amount: float
    currency: str = "EGP"
    provider: str = "InstaPay"


class CommandResultRequest(BaseModel):
    cmd_id: str
    ok: bool = True
    message: str = ""
    battery_pct: int = -1
    lat: float = 0.0
    lon: float = 0.0


async def init_device_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS paired_devices (
            user_id INTEGER PRIMARY KEY,
            device_token TEXT UNIQUE NOT NULL,
            device_name TEXT DEFAULT 'Android Phone',
            battery_pct INTEGER DEFAULT -1,
            last_seen INTEGER DEFAULT 0,
            paired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pairing_codes (
            code TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    await db.commit()


async def create_pairing_code(user_id: int) -> str:
    """Generate a 6-digit one-time pairing code valid for 10 minutes."""
    code = f"{secrets.randbelow(900000) + 100000}"
    expires = int(time.time()) + 600
    db = await get_db()
    await db.execute("DELETE FROM pairing_codes WHERE user_id = ? OR expires_at < ?", (user_id, int(time.time())))
    await db.execute(
        "INSERT INTO pairing_codes (code, user_id, expires_at) VALUES (?, ?, ?)",
        (code, user_id, expires),
    )
    await db.commit()
    return code


async def get_paired_device(user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT device_name, battery_pct, last_seen FROM paired_devices WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return None
    online = (int(time.time()) - int(row["last_seen"] or 0)) < 90
    return {
        "device_name": row["device_name"],
        "battery_pct": row["battery_pct"],
        "last_seen": row["last_seen"],
        "online": online,
    }


async def _auth_device_token(authorization: str) -> int:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization[7:].strip()
    db = await get_db()
    row = await (
        await db.execute("SELECT user_id FROM paired_devices WHERE device_token = ?", (token,))
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid device token")
    uid = int(row["user_id"])
    await db.execute("UPDATE paired_devices SET last_seen = ? WHERE user_id = ?", (int(time.time()), uid))
    await db.commit()
    return uid


async def send_command_to_phone(
    user_id: int, action: str, params: dict | None = None, timeout_sec: float = 18.0
) -> tuple[bool, str]:
    """Dispatch a command to the user's paired Android phone and await live confirmation."""
    dev = await get_paired_device(user_id)
    if not dev:
        return (
            False,
            "📱 موبايلك لسه مش مربوط بالبوت! ابعت `/phone` عشان تحمل تطبيق A3MELY الخفيف وتربطه بكود من 6 أرقام في ثواني.",
        )

    cmd_id = secrets.token_hex(8)
    payload = {"cmd_id": cmd_id, "action": action, "params": params or {}}

    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _pending_results[cmd_id] = fut

    _cmd_queues.setdefault(user_id, deque()).append(payload)
    ev = _wake_events.get(user_id)
    if ev:
        ev.set()

    try:
        res: CommandResultRequest = await asyncio.wait_for(fut, timeout=timeout_sec)
        return res.ok, res.message or ("تم التنفيذ على الموبايل ✅" if res.ok else "تعذر التنفيذ على الموبايل ⚠️")
    except asyncio.TimeoutError:
        if not dev["online"]:
            return False, f"📴 موبايلك ({dev['device_name']}) مش متصل حالياً — افتح تطبيق A3MELY على الموبايل وجرب تاني."
        return True, f"📤 بعتت الأمر لموبايلك ({dev['device_name']}) وهيتنفذ فوراً!"
    finally:
        _pending_results.pop(cmd_id, None)


def register_device_routes(bot_state: dict) -> APIRouter:
    """Attach HTTP long-polling endpoints executed inside the bot's asyncio loop."""

    @device_router.post("/pair")
    async def pair_device(req: PairRequest):
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Bot starting")

        async def _do_pair():
            now = int(time.time())
            db = await get_db()
            row = await (
                await db.execute(
                    "SELECT user_id FROM pairing_codes WHERE code = ? AND expires_at >= ?",
                    (req.code.strip(), now),
                )
            ).fetchone()
            if not row:
                return None
            uid = int(row["user_id"])
            token = secrets.token_urlsafe(32)
            await db.execute("DELETE FROM pairing_codes WHERE code = ?", (req.code.strip(),))
            await db.execute(
                """
                INSERT INTO paired_devices (user_id, device_token, device_name, last_seen)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    device_token = excluded.device_token,
                    device_name = excluded.device_name,
                    last_seen = excluded.last_seen
                """,
                (uid, token, req.device_name[:60], now),
            )
            await db.commit()
            if bot_state.get("bot"):
                try:
                    await bot_state["bot"].send_message(
                        chat_id=uid,
                        text=f"📱 تم ربط موبايلك ({req.device_name}) بنجاح! دلوقتي أقدر أظبط منبه الساعة الأصلي، أفتح الكشاف، أتحكم في الصوت، وأفتح أي تطبيق مباشرة 🚀",
                    )
                except Exception:
                    pass
            return token

        tok = asyncio.run_coroutine_threadsafe(_do_pair(), loop).result(timeout=10)
        if not tok:
            raise HTTPException(status_code=400, detail="Invalid or expired pairing code")
        return {"ok": True, "device_token": tok}

    @device_router.get("/poll")
    def poll_commands(authorization: str = Header(default=""), battery: int = -1, charging: int = 0):
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Bot starting")

        async def _do_poll():
            uid = await _auth_device_token(authorization)
            if 0 <= battery <= 100:
                db = await get_db()
                await db.execute("UPDATE paired_devices SET battery_pct = ? WHERE user_id = ?", (battery, uid))
                await db.commit()

                # Proactive Battery Guardian: auto-alert at <=15% (discharging) and 100% (charging)
                prev_alert = _battery_alert_state.get(uid, "")
                bot_inst = bot_state.get("bot")
                if bot_inst:
                    if 1 <= battery <= 15 and charging == 0 and prev_alert != "low":
                        _battery_alert_state[uid] = "low"
                        try:
                            await bot_inst.send_message(
                                chat_id=uid,
                                text=f"🪫 تنبيه تلقائي من موبايلك: الشحن نزل لـ {battery}%! إلحق حطه في الشاحن قبل ما يفصل 🔌",
                            )
                        except Exception:
                            pass
                    elif battery == 100 and charging == 1 and prev_alert != "full":
                        _battery_alert_state[uid] = "full"
                        try:
                            await bot_inst.send_message(
                                chat_id=uid,
                                text="🔋 موبايلك شحن 100% بالكامل! تقدر تفصل الشاحن دلوقتي للحفاظ على البطارية ✨",
                            )
                        except Exception:
                            pass
                    elif (battery >= 20 and prev_alert == "low") or (battery <= 95 and prev_alert == "full"):
                        _battery_alert_state[uid] = ""

            q = _cmd_queues.setdefault(uid, deque())
            if not q:
                ev = _wake_events.setdefault(uid, asyncio.Event())
                ev.clear()
                try:
                    await asyncio.wait_for(ev.wait(), timeout=22.0)
                except asyncio.TimeoutError:
                    pass

            items = []
            while q and len(items) < 5:
                items.append(q.popleft())
            await db.execute("UPDATE paired_devices SET last_seen = ? WHERE user_id = ?", (int(time.time()), uid))
            await db.commit()
            return {"commands": items}

        return asyncio.run_coroutine_threadsafe(_do_poll(), loop).result(timeout=28)

    @device_router.post("/result")
    def report_result(req: CommandResultRequest, authorization: str = Header(default="")):
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Bot starting")

        async def _do_res():
            uid = await _auth_device_token(authorization)
            if 0 <= req.battery_pct <= 100:
                db = await get_db()
                await db.execute(
                    "UPDATE paired_devices SET battery_pct = ? WHERE user_id = ?",
                    (req.battery_pct, uid),
                )
                await db.commit()
            if (req.lat != 0.0 or req.lon != 0.0) and bot_state.get("bot"):
                try:
                    await bot_state["bot"].send_location(
                        chat_id=uid, latitude=req.lat, longitude=req.lon
                    )
                except Exception:
                    pass
            fut = _pending_results.get(req.cmd_id)
            if fut and not fut.done():
                fut.set_result(req)
            return {"ok": True}

        return asyncio.run_coroutine_threadsafe(_do_res(), loop).result(timeout=10)

    @device_router.post("/auto_expense")
    def report_auto_expense(req: AutoExpenseRequest, authorization: str = Header(default="")):
        """Receive privacy-safe parsed transaction totals (amount + provider only) from phone."""
        loop = bot_state.get("loop")
        if loop is None or req.amount <= 0 or req.amount > 10_000_000:
            raise HTTPException(status_code=400, detail="Invalid amount")

        async def _save_exp():
            uid = await _auth_device_token(authorization)
            tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
            today = datetime.now(tz).strftime("%Y-%m-%d")
            prov = req.provider.strip()[:40] or "معاملة بنكية"
            curr = req.currency.strip().upper()[:6] or "EGP"
            exp_id = await add_expense(uid, req.amount, prov, "تسجيل تلقائي", curr, today)
            if bot_state.get("bot"):
                try:
                    await bot_state["bot"].send_message(
                        chat_id=uid,
                        text=f"💳 محاسب اعملي التلقائي (#{exp_id}):\nسجلتلك مصروف {req.amount:g} {curr} عبر ({prov}) تلقائياً ✅",
                    )
                except Exception:
                    pass
            return {"ok": True}

        return asyncio.run_coroutine_threadsafe(_save_exp(), loop).result(timeout=10)

    return device_router
