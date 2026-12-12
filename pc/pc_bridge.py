"""SQLite state, 6-digit/QR pairing, command dispatch, and Instant Drop bridge for A3MELY PC Companion."""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time
from pathlib import Path
from typing import Any

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from pc.firebase_relay import (
    clear_pc_firebase_node,
    fetch_pc_device_info,
    publish_pc_pairing_code,
    push_pc_drop_via_firebase,
    send_pc_command_via_firebase,
)

LATEST_PC_AGENT_VERSION = 1
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


async def init_pc_tables() -> None:
    """Create persistent SQLite tables for paired Windows PCs, pairing codes, and Co-Pilot/Clipboard sessions."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS paired_pcs (
            user_id INTEGER PRIMARY KEY,
            device_token TEXT UNIQUE NOT NULL,
            session_secret TEXT NOT NULL DEFAULT '',
            device_name TEXT DEFAULT 'Windows PC',
            os_name TEXT DEFAULT 'Windows',
            agent_version INTEGER DEFAULT 0,
            workspace_dir TEXT DEFAULT '',
            active_window TEXT DEFAULT '',
            clipboard_watch INTEGER DEFAULT 0,
            instant_drop_auto INTEGER DEFAULT 0,
            focus_until INTEGER DEFAULT 0,
            last_seen INTEGER DEFAULT 0,
            paired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pc_pairing_codes (
            code TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pc_copilot_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'screen',
            window_title TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            suggested_text TEXT NOT NULL DEFAULT '',
            raw_content TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_pc_copilot_user ON pc_copilot_sessions(user_id, id DESC)"
    )
    await db.commit()


def get_available_pc_exe_info() -> dict[str, Any]:
    """Inspect static/A3MELY-PC-Agent.exe & static/pc_agent_meta.json on disk."""
    exe_path = _STATIC_DIR / "A3MELY-PC-Agent.exe"
    meta_path = _STATIC_DIR / "pc_agent_meta.json"
    size_bytes = exe_path.stat().st_size if exe_path.exists() else 0
    is_valid_binary = size_bytes >= 100_000
    meta_ver = 0
    ver_name = "1.0"
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta_ver = int(meta.get("version_code") or 0)
            ver_name = str(meta.get("version_name") or "1.0")
        except Exception:
            pass
    return {
        "path": exe_path,
        "exists": exe_path.exists(),
        "size_bytes": size_bytes,
        "is_valid_binary": is_valid_binary,
        "version_code": meta_ver or LATEST_PC_AGENT_VERSION,
        "version_name": ver_name,
    }


def build_pc_qr_payload(code: str) -> str:
    """Build compact QR URI scanned or pasted into the Windows PC Agent."""
    return f"a3mely-pc://pair?code={code.strip()}"


async def create_pc_pairing_code(
    user_id: int, force_new: bool = False, rotate_token: bool = False
) -> str:
    """Return a 6-digit PC pairing code valid for 10 minutes (published to Firebase `pc_pair_codes`)."""
    await init_pc_tables()
    now = int(time.time())
    expires = now + 600
    db = await get_db()

    existing_token = ""
    existing_secret = ""
    if not rotate_token:
        row = await (
            await db.execute(
                "SELECT device_token, session_secret FROM paired_pcs WHERE user_id = ?",
                (int(user_id),),
            )
        ).fetchone()
        if row and row["device_token"]:
            existing_token = str(row["device_token"])
            existing_secret = str(row["session_secret"] or "")

    token = existing_token or secrets.token_urlsafe(32)
    secret = existing_secret or secrets.token_urlsafe(32)

    code = ""
    if not force_new:
        code_row = await (
            await db.execute(
                "SELECT code FROM pc_pairing_codes WHERE user_id = ? AND expires_at > ?",
                (int(user_id), now + 30),
            )
        ).fetchone()
        if code_row and code_row["code"]:
            code = str(code_row["code"])

    if not code:
        code = f"{secrets.randbelow(900000) + 100000}"

    await db.execute(
        "DELETE FROM pc_pairing_codes WHERE user_id = ? OR expires_at < ?",
        (int(user_id), now),
    )
    await db.execute(
        "INSERT INTO pc_pairing_codes (code, user_id, expires_at) VALUES (?, ?, ?)",
        (code, int(user_id), expires),
    )
    if not existing_token:
        await db.execute(
            """
            INSERT INTO paired_pcs (user_id, device_token, session_secret, device_name, last_seen)
            VALUES (?, ?, ?, 'Windows PC', 0)
            ON CONFLICT(user_id) DO UPDATE SET
                device_token = excluded.device_token,
                session_secret = excluded.session_secret
            """,
            (int(user_id), token, secret),
        )
    elif not existing_secret:
        await db.execute(
            "UPDATE paired_pcs SET session_secret = ? WHERE user_id = ?",
            (secret, int(user_id)),
        )
    await db.commit()
    await publish_pc_pairing_code(code, int(user_id), token, secret, expires)
    if not existing_token:
        asyncio.create_task(backup_db_snapshot())
    return code


async def get_paired_pc(user_id: int) -> dict[str, Any] | None:
    """Return user's paired PC record, refreshing live heartbeat info from Firebase when needed."""
    try:
        await init_pc_tables()
        db = await get_db()
        row = await (
            await db.execute(
                """
                SELECT device_token, session_secret, device_name, os_name, agent_version,
                       workspace_dir, active_window, clipboard_watch, instant_drop_auto,
                       focus_until, last_seen
                FROM paired_pcs WHERE user_id = ?
                """,
                (int(user_id),),
            )
        ).fetchone()
        if not row:
            return None
    except Exception:
        return None

    dev_name = str(row["device_name"] or "Windows PC")
    os_name = str(row["os_name"] or "Windows")
    ver = int(row["agent_version"] or 0)
    workspace_dir = str(row["workspace_dir"] or "")
    active_window = str(row["active_window"] or "")
    clip_watch = bool(row["clipboard_watch"])
    drop_auto = bool(row["instant_drop_auto"])
    focus_until = int(row["focus_until"] or 0)
    last_seen = int(row["last_seen"] or 0)
    now = int(time.time())

    if (now - last_seen) > 20 and row["device_token"]:
        fb_info = await fetch_pc_device_info(int(user_id))
        if fb_info and str(fb_info.get("device_token") or "") in ("", str(row["device_token"])):
            dev_name = str(fb_info.get("device_name") or dev_name)[:60]
            os_name = str(fb_info.get("os_name") or os_name)[:40]
            ver = int(fb_info.get("ver", ver) or ver)
            workspace_dir = str(fb_info.get("workspace_dir") or workspace_dir)[:260]
            active_window = str(fb_info.get("active_window") or active_window)[:140]
            if "clipboard_watch" in fb_info:
                clip_watch = bool(fb_info.get("clipboard_watch"))
            if "focus_until" in fb_info:
                focus_until = int(fb_info.get("focus_until") or 0)
            last_seen = int(fb_info.get("last_seen", last_seen) or last_seen)
            await db.execute(
                """
                UPDATE paired_pcs
                SET device_name=?, os_name=?, agent_version=?, workspace_dir=?,
                    active_window=?, clipboard_watch=?, focus_until=?, last_seen=?
                WHERE user_id=?
                """,
                (
                    dev_name,
                    os_name,
                    ver,
                    workspace_dir,
                    active_window,
                    1 if clip_watch else 0,
                    focus_until,
                    last_seen,
                    int(user_id),
                ),
            )
            await db.commit()

    return {
        "user_id": int(user_id),
        "device_token": str(row["device_token"]),
        "session_secret": str(row["session_secret"] or ""),
        "device_name": dev_name,
        "os_name": os_name,
        "agent_version": ver,
        "workspace_dir": workspace_dir,
        "active_window": active_window,
        "clipboard_watch": clip_watch,
        "instant_drop_auto": drop_auto,
        "focus_until": focus_until,
        "focus_active": focus_until > now,
        "last_seen": last_seen,
        "online": (now - last_seen) < 120,
    }


async def set_pc_preferences(
    user_id: int,
    *,
    clipboard_watch: bool | None = None,
    instant_drop_auto: bool | None = None,
    focus_until: int | None = None,
) -> None:
    await init_pc_tables()
    db = await get_db()
    if clipboard_watch is not None:
        await db.execute(
            "UPDATE paired_pcs SET clipboard_watch = ? WHERE user_id = ?",
            (1 if clipboard_watch else 0, int(user_id)),
        )
    if instant_drop_auto is not None:
        await db.execute(
            "UPDATE paired_pcs SET instant_drop_auto = ? WHERE user_id = ?",
            (1 if instant_drop_auto else 0, int(user_id)),
        )
    if focus_until is not None:
        await db.execute(
            "UPDATE paired_pcs SET focus_until = ? WHERE user_id = ?",
            (int(focus_until), int(user_id)),
        )
    await db.commit()


async def unpair_pc(user_id: int) -> None:
    await init_pc_tables()
    db = await get_db()
    await db.execute("DELETE FROM paired_pcs WHERE user_id = ?", (int(user_id),))
    await db.execute("DELETE FROM pc_pairing_codes WHERE user_id = ?", (int(user_id),))
    await db.commit()
    await clear_pc_firebase_node(int(user_id))
    asyncio.create_task(backup_db_snapshot())


async def send_command_to_pc(
    user_id: int,
    action: str,
    params: dict[str, Any] | None = None,
    timeout_sec: float = 28.0,
) -> tuple[bool, str, dict[str, Any]]:
    """Dispatch an encrypted command to the user's paired Windows PC via Firebase RTDB."""
    dev = await get_paired_pc(user_id)
    if not dev or not dev.get("device_token"):
        return (
            False,
            "💻 جهاز الكمبيوتر لسه مش مربوط — ابعت /pc عشان تربطه في ثواني بكود 6 أرقام أو QR.",
            {},
        )
    cmd_id = secrets.token_hex(8)
    return await send_pc_command_via_firebase(
        user_id=int(user_id),
        device_token=dev["device_token"],
        session_secret=dev["session_secret"],
        cmd_id=cmd_id,
        action=action,
        params=params or {},
        timeout_sec=timeout_sec,
    )


async def push_instant_drop_to_pc(
    user_id: int,
    *,
    filename: str = "",
    raw_bytes: bytes = b"",
    url: str = "",
    text: str = "",
) -> tuple[bool, str]:
    """Push a file, image, link, or text snippet straight into `Downloads/A3mely` on the user's PC."""
    dev = await get_paired_pc(user_id)
    if not dev or not dev.get("device_token"):
        return False, "💻 اربط جهاز الكمبيوتر الأول من /pc عشان تستقبل الملفات تلقائياً."
    if raw_bytes and len(raw_bytes) > 4_000_000:
        return False, "⚠️ حجم الملف أكبر من 4 ميجا للنقل المباشر الفوري."

    drop_id = secrets.token_hex(8)
    payload: dict[str, Any] = {
        "filename": (filename or "").strip()[:120],
        "url": (url or "").strip()[:1000],
        "text": (text or "").strip()[:4000],
    }
    if raw_bytes:
        payload["file_b64"] = base64.b64encode(raw_bytes).decode("ascii")
        payload["size_bytes"] = len(raw_bytes)

    ok = await push_pc_drop_via_firebase(
        int(user_id), dev["device_token"], dev["session_secret"], drop_id, payload
    )
    if ok:
        target_label = payload["filename"] or (payload["url"][:50] if payload["url"] else "النص")
        return True, f"📥 تم إرسال «{target_label}» لفولدر Downloads/A3mely على الكمبيوتر فوراً ✅"
    return False, "⚠️ تعذر إرسال الملف للكمبيوتر حالياً، جرب تاني بعد لحظة."


from pc.pc_sessions import get_pc_copilot_session, save_pc_copilot_session  # noqa: E402, F401
