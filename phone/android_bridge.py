import asyncio
import base64
from datetime import datetime
import os
import secrets
import time
from collections import deque
from zoneinfo import ZoneInfo
from aiogram.types import BufferedInputFile
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from core.brain_backup import backup_db_snapshot
from core.db import add_expense, get_db
from phone.firebase_relay import (
    fetch_firebase_device_info,
    publish_pairing_code_to_firebase,
    send_command_via_firebase,
)

import hashlib
import json
import struct
import zipfile
from pathlib import Path

LATEST_APK_VERSION = 40
device_router = APIRouter(prefix="/api/device")
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_apk_info_cache: dict = {"key": None, "info": None}


def _read_apk_version_code(apk_path: Path) -> int:
    """Read android:versionCode directly from binary AndroidManifest.xml inside an APK (stdlib only)."""
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            axml = zf.read("AndroidManifest.xml")
    except Exception:
        return 0
    if len(axml) < 8:
        return 0
    res_type, hdr_size, _ = struct.unpack_from("<HHI", axml, 0)
    if res_type != 0x0003:
        return 0

    pos = hdr_size
    version_code_idx = -1
    n = len(axml)
    while pos + 8 <= n:
        c_type, c_hdr, c_size = struct.unpack_from("<HHI", axml, pos)
        if c_size < 8 or pos + c_size > n:
            break
        if c_type == 0x0180:  # RES_XML_RESOURCE_MAP_TYPE
            count = (c_size - c_hdr) // 4
            for i in range(count):
                rid = struct.unpack_from("<I", axml, pos + c_hdr + i * 4)[0]
                if rid == 0x0101021B:  # android:attr/versionCode
                    version_code_idx = i
                    break
        elif c_type == 0x0102 and version_code_idx >= 0:  # RES_XML_START_ELEMENT_TYPE
            body = pos + c_hdr
            if body + 20 <= pos + c_size:
                _, _, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", axml, body)
                if attr_size >= 20:
                    a_base = body + attr_start
                    for k in range(attr_count):
                        a_off = a_base + k * attr_size
                        if a_off + 20 > pos + c_size:
                            break
                        _, a_name, _, _, _, v_type, v_data = struct.unpack_from("<IIIHBBI", axml, a_off)
                        if a_name == version_code_idx and v_type in (0x10, 0x11) and v_data > 0:
                            return int(v_data)
        pos += c_size
    return 0


def get_available_apk_info() -> dict:
    """Inspect the actual built APK binary & verify static/apk_meta.json SHA-256 on disk."""
    apk_path = _STATIC_DIR / "a3mely-companion.apk"
    meta_path = _STATIC_DIR / "apk_meta.json"
    apk_stat = apk_path.stat() if apk_path.exists() else None
    meta_stat = meta_path.stat() if meta_path.exists() else None
    cache_key = (
        str(apk_path),
        apk_stat.st_mtime_ns if apk_stat else 0,
        apk_stat.st_size if apk_stat else 0,
        meta_stat.st_mtime_ns if meta_stat else 0,
        meta_stat.st_size if meta_stat else 0,
    )
    if _apk_info_cache["key"] == cache_key and _apk_info_cache["info"] is not None:
        return dict(_apk_info_cache["info"])

    size_bytes = apk_stat.st_size if apk_stat else 0
    is_valid_binary = size_bytes >= 20_000
    apk_sha256 = hashlib.sha256(apk_path.read_bytes()).hexdigest() if is_valid_binary else ""

    meta_ver = 0
    ver_name = ""
    if meta_stat is not None:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta_sha = str(meta.get("sha256") or "").strip().lower()
            # Only trust apk_meta.json if it has no sha256 or its sha256 matches the actual APK binary!
            if not meta_sha or (apk_sha256 and meta_sha == apk_sha256):
                meta_ver = int(meta.get("version_code") or 0)
                ver_name = str(meta.get("version_name") or "")
        except Exception:
            pass

    binary_ver = _read_apk_version_code(apk_path) if is_valid_binary else 0
    actual_ver = binary_ver or meta_ver

    info = {
        "path": apk_path,
        "exists": apk_stat is not None,
        "size_bytes": size_bytes,
        "is_valid_binary": is_valid_binary,
        "meta_version": meta_ver,
        "binary_version": binary_ver,
        "actual_version": actual_ver,
        "version_name": ver_name,
    }
    _apk_info_cache["key"] = cache_key
    _apk_info_cache["info"] = info
    return dict(info)


def get_effective_latest_apk_version() -> int:
    """Return the exact version compiled inside static/a3mely-companion.apk so users NEVER get nagged for an already-installed version."""
    info = get_available_apk_info()
    if info["actual_version"] > 0:
        return min(LATEST_APK_VERSION, info["actual_version"])
    return LATEST_APK_VERSION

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


class PhotoUploadRequest(BaseModel):
    image_b64: str
    caption: str = "📸 صورة من موبايلك"
    lat: float = 0.0
    lon: float = 0.0


class SecurityAlertRequest(BaseModel):
    reason: str = "تم رصد حركة أو محاولة فتح!"
    lat: float = 0.0
    lon: float = 0.0
    battery_pct: int = -1
    image_b64: str = ""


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
            app_version INTEGER DEFAULT 0,
            anti_theft_armed INTEGER DEFAULT 0,
            snap_confirmed INTEGER DEFAULT 0,
            paired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_sql in (
        "ALTER TABLE paired_devices ADD COLUMN app_version INTEGER DEFAULT 0",
        "ALTER TABLE paired_devices ADD COLUMN anti_theft_armed INTEGER DEFAULT 0",
        "ALTER TABLE paired_devices ADD COLUMN snap_confirmed INTEGER DEFAULT 0",
    ):
        try:
            await db.execute(col_sql)
        except Exception:
            pass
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


async def create_pairing_code(
    user_id: int, force_new: bool = False, rotate_token: bool = False
) -> str:
    """Return a 6-digit pairing code valid for 10 minutes (synced to Firebase Relay).

    - Reuses the existing `device_token` for already-paired users so opening `/phone`
      never breaks an active phone connection.
    - Reuses an existing unexpired pairing code for the same user unless `force_new=True`.
    """
    now = int(time.time())
    expires = now + 600
    db = await get_db()

    existing_token = ""
    if not rotate_token:
        row = await (
            await db.execute(
                "SELECT device_token FROM paired_devices WHERE user_id = ?",
                (user_id,),
            )
        ).fetchone()
        if row and row["device_token"]:
            existing_token = str(row["device_token"])

    token = existing_token or secrets.token_urlsafe(32)

    code = ""
    if not force_new:
        code_row = await (
            await db.execute(
                "SELECT code FROM pairing_codes WHERE user_id = ? AND expires_at > ?",
                (user_id, now + 30),
            )
        ).fetchone()
        if code_row and code_row["code"]:
            code = str(code_row["code"])

    if not code:
        code = f"{secrets.randbelow(900000) + 100000}"

    await db.execute("DELETE FROM pairing_codes WHERE user_id = ? OR expires_at < ?", (user_id, now))
    await db.execute(
        "INSERT INTO pairing_codes (code, user_id, expires_at) VALUES (?, ?, ?)",
        (code, user_id, expires),
    )
    if not existing_token:
        await db.execute(
            """
            INSERT INTO paired_devices (user_id, device_token, device_name, last_seen)
            VALUES (?, ?, 'Android Phone', 0)
            ON CONFLICT(user_id) DO UPDATE SET device_token = excluded.device_token
            """,
            (user_id, token),
        )
    await db.commit()
    await publish_pairing_code_to_firebase(code, user_id, token, expires)
    if not existing_token:
        asyncio.create_task(backup_db_snapshot())
    return code


async def get_paired_device(user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT device_token, device_name, battery_pct, last_seen, app_version, anti_theft_armed FROM paired_devices WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return None
    dev_name = row["device_name"]
    bat = row["battery_pct"]
    last_seen = int(row["last_seen"] or 0)
    app_ver = int(row["app_version"] or 0)
    armed = bool(row["anti_theft_armed"])
    now = int(time.time())
    effective_latest = get_effective_latest_apk_version()
    if ((now - last_seen) > 25 or app_ver < effective_latest) and row["device_token"]:
        fb_info = await fetch_firebase_device_info(row["device_token"])
        if fb_info:
            dev_name = str(fb_info.get("device_name") or dev_name)
            bat = int(fb_info.get("battery_pct", bat))
            last_seen = int(fb_info.get("last_seen", last_seen))
            app_ver = int(fb_info.get("ver", app_ver))
            armed = bool(fb_info.get("armed", armed))
            await db.execute(
                "UPDATE paired_devices SET device_name=?, battery_pct=?, last_seen=?, app_version=?, anti_theft_armed=? WHERE user_id=?",
                (dev_name[:60], bat, last_seen, app_ver, 1 if armed else 0, user_id),
            )
            await db.commit()
    online = (now - last_seen) < 180
    return {
        "device_token": row["device_token"],
        "device_name": dev_name,
        "battery_pct": bat,
        "last_seen": last_seen,
        "app_version": app_ver,
        "anti_theft_armed": armed,
        "online": online,
    }


async def set_anti_theft_state(user_id: int, armed: bool) -> None:
    db = await get_db()
    await db.execute(
        "UPDATE paired_devices SET anti_theft_armed = ? WHERE user_id = ?",
        (1 if armed else 0, user_id),
    )
    await db.commit()


async def is_snap_confirmed(user_id: int) -> bool:
    db = await get_db()
    row = await (
        await db.execute("SELECT snap_confirmed FROM paired_devices WHERE user_id = ?", (user_id,))
    ).fetchone()
    return bool(row and row["snap_confirmed"])


async def mark_snap_confirmed(user_id: int) -> None:
    db = await get_db()
    await db.execute("UPDATE paired_devices SET snap_confirmed = 1 WHERE user_id = ?", (user_id,))
    await db.commit()
    asyncio.create_task(backup_db_snapshot())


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
    user_id: int, action: str, params: dict | None = None, timeout_sec: float = 25.0
) -> tuple[bool, str]:
    """Dispatch a command to the user's paired Android phone via Firebase Realtime Relay."""
    dev = await get_paired_device(user_id)
    if not dev or not dev.get("device_token"):
        return (
            False,
            "📱 موبايلك لسه مش مربوط بالبوت! ابعت `/phone` عشان تحمل تطبيق A3MELY | اعملي وتربطه بكود من 6 أرقام في ثواني.",
        )
    cmd_id = secrets.token_hex(8)
    return await send_command_via_firebase(
        dev["device_token"], cmd_id, action, params or {}, timeout_sec=timeout_sec
    )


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
            # Persist new device_token immediately so Space restarts NEVER lose phone pairing!
            asyncio.create_task(backup_db_snapshot())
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
    def poll_commands(
        authorization: str = Header(default=""),
        x_device_token: str = Header(default="", alias="X-Device-Token"),
        battery: int = -1,
        charging: int = 0,
        ver: int = 0,
        armed: int = -1,
    ):
        auth_header = x_device_token or authorization
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Bot starting")

        async def _do_poll():
            uid = await _auth_device_token(auth_header)
            db = await get_db()
            if ver > 0:
                await db.execute("UPDATE paired_devices SET app_version = ? WHERE user_id = ?", (ver, uid))
            if armed in (0, 1):
                await db.execute("UPDATE paired_devices SET anti_theft_armed = ? WHERE user_id = ?", (armed, uid))
            if 0 <= battery <= 100:
                await db.execute("UPDATE paired_devices SET battery_pct = ? WHERE user_id = ?", (battery, uid))
            if ver > 0 or armed in (0, 1) or (0 <= battery <= 100):
                await db.commit()
            if 0 <= battery <= 100:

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

    @device_router.post("/photo")
    def upload_remote_photo(req: PhotoUploadRequest, authorization: str = Header(default="")):
        """Receive a remote camera snapshot (base64 JPEG) from phone and send it to Telegram chat."""
        loop = bot_state.get("loop")
        if loop is None or not req.image_b64:
            raise HTTPException(status_code=400, detail="Missing image data")

        async def _send_photo():
            uid = await _auth_device_token(authorization)
            raw = base64.b64decode(req.image_b64)
            bot_inst = bot_state.get("bot")
            if bot_inst and raw:
                await bot_inst.send_photo(
                    chat_id=uid,
                    photo=BufferedInputFile(raw, filename="a3mely_snap.jpg"),
                    caption=req.caption[:300],
                )
                if req.lat != 0.0 or req.lon != 0.0:
                    await bot_inst.send_location(chat_id=uid, latitude=req.lat, longitude=req.lon)
            return {"ok": True}

        return asyncio.run_coroutine_threadsafe(_send_photo(), loop).result(timeout=15)

    @device_router.post("/security_alert")
    def receive_security_alert(req: SecurityAlertRequest, authorization: str = Header(default="")):
        """Receive urgent Anti-Theft / Who-Touched-My-Phone alert with GPS and optional front-camera snap."""
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Bot starting")

        async def _send_alert():
            uid = await _auth_device_token(authorization)
            bot_inst = bot_state.get("bot")
            if not bot_inst:
                return {"ok": True}
            bat_str = f"\n🔋 البطارية: {req.battery_pct}%" if req.battery_pct >= 0 else ""
            loc_str = (
                f"\n📍 الخريطة: https://maps.google.com/?q={req.lat:.6f},{req.lon:.6f}"
                if (req.lat != 0.0 or req.lon != 0.0)
                else ""
            )
            alert_text = f"🚨 تنبيه أمان فوري (وضع ضد السرقة)!\n⚠️ السبب: {req.reason}{bat_str}{loc_str}"
            if req.image_b64:
                try:
                    raw = base64.b64decode(req.image_b64)
                    await bot_inst.send_photo(
                        chat_id=uid,
                        photo=BufferedInputFile(raw, filename="security_snap.jpg"),
                        caption=alert_text[:1000],
                    )
                except Exception:
                    await bot_inst.send_message(chat_id=uid, text=alert_text)
            else:
                await bot_inst.send_message(chat_id=uid, text=alert_text)
            if req.lat != 0.0 or req.lon != 0.0:
                try:
                    await bot_inst.send_location(chat_id=uid, latitude=req.lat, longitude=req.lon)
                except Exception:
                    pass
            return {"ok": True}

        return asyncio.run_coroutine_threadsafe(_send_alert(), loop).result(timeout=15)

    return device_router
