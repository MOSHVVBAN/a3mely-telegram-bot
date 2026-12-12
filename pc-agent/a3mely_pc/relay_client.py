"""Firebase Realtime Database REST Relay client for A3MELY Windows PC Companion ($0 forever).

Communicates exclusively via `a3mely_relay/pc_<user_id>` — ZERO Hugging Face URLs inside the binary.
"""
from __future__ import annotations

import logging
import platform
import re
import secrets
import time
from typing import Any

import requests

from a3mely_pc import PC_AGENT_VERSION
from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.crypto import decrypt_payload, encrypt_payload


def extract_pairing_code(raw_input: str) -> str:
    """Accept either a plain 6-digit code (`482910`) or QR URI (`a3mely-pc://pair?code=482910`)."""
    txt = (raw_input or "").strip()
    m = re.search(r"code=(\d{6})", txt)
    if m:
        return m.group(1)
    digits = re.sub(r"\D+", "", txt)
    return digits if len(digits) == 6 else ""


class FirebasePcRelayClient:
    def __init__(self, cfg: AgentConfig) -> None:
        self.cfg = cfg
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": f"A3MELY-PC/{PC_AGENT_VERSION}"})

    @property
    def base_url(self) -> str:
        return self.cfg.firebase_url.rstrip("/")

    @property
    def node_root(self) -> str:
        return f"pc_{int(self.cfg.user_id)}"

    def _get(self, path: str, timeout: float = 8.0) -> Any:
        try:
            r = self._session.get(f"{self.base_url}/{path}.json", timeout=timeout)
            if r.ok:
                return r.json()
        except Exception:
            logging.debug("Firebase GET failed (%s)", path, exc_info=True)
        return None

    def _put(self, path: str, data: dict[str, Any], timeout: float = 10.0) -> bool:
        try:
            r = self._session.put(f"{self.base_url}/{path}.json", json=data, timeout=timeout)
            return r.ok
        except Exception:
            logging.debug("Firebase PUT failed (%s)", path, exc_info=True)
        return False

    def _delete(self, path: str, timeout: float = 6.0) -> None:
        try:
            self._session.delete(f"{self.base_url}/{path}.json", timeout=timeout)
        except Exception:
            pass

    def pair_with_code(self, code_or_qr: str) -> tuple[bool, str]:
        code = extract_pairing_code(code_or_qr)
        if not code:
            return False, "الكود لازم يكون 6 أرقام أو رابط QR صالح من أمر /pc في تليجرام."

        data = self._get(f"pc_pair_codes/{code}")
        if not isinstance(data, dict):
            return False, "الكود غير صحيح أو منتهي الصلاحية — اطلب كود جديد من /pc في تليجرام."
        if int(data.get("expires_at") or 0) < int(time.time()):
            return False, "انتهت صلاحية الكود (10 دقائق) — اطلب كود جديد من /pc في تليجرام."

        uid = int(data.get("user_id") or 0)
        token = str(data.get("device_token") or "").strip()
        secret = str(data.get("session_secret") or "").strip()
        if not uid or not token or not secret:
            return False, "بيانات الربط غير مكتملة."

        self.cfg.user_id = uid
        self.cfg.device_token = token
        self.cfg.session_secret = secret
        save_config(self.cfg)
        self._delete(f"pc_pair_codes/{code}")
        self.send_heartbeat(active_window="", focus_until=0)
        return True, f"تم ربط جهازك ({self.cfg.device_name}) بحساب تليجرام بنجاح!"

    def send_heartbeat(self, *, active_window: str = "", focus_until: int = 0) -> bool:
        if not self.cfg.is_paired():
            return False
        info = {
            "device_token": self.cfg.device_token,
            "device_name": self.cfg.device_name[:60],
            "os_name": f"{platform.system()} {platform.release()}"[:40],
            "ver": PC_AGENT_VERSION,
            "workspace_dir": self.cfg.workspace_dir[:260],
            "active_window": active_window[:140],
            "clipboard_watch": bool(self.cfg.clipboard_watch),
            "focus_until": int(focus_until),
            "last_seen": int(time.time()),
        }
        return self._put(f"{self.node_root}/info", info)

    def poll_commands(self) -> list[tuple[str, dict[str, Any]]]:
        if not self.cfg.is_paired():
            return []
        raw = self._get(f"{self.node_root}/cmds")
        if not isinstance(raw, dict):
            return []
        out: list[tuple[str, dict[str, Any]]] = []
        for cmd_id, envelope in list(raw.items()):
            self._delete(f"{self.node_root}/cmds/{cmd_id}")
            cmd = decrypt_payload(envelope, self.cfg.session_secret)
            if not isinstance(cmd, dict):
                continue
            if str(cmd.get("device_token") or "") not in ("", self.cfg.device_token):
                continue
            out.append((cmd_id, cmd))
        return out

    def send_result(
        self, cmd_id: str, ok: bool, message: str, data: dict[str, Any] | None = None
    ) -> bool:
        if not self.cfg.is_paired():
            return False
        payload = {
            "cmd_id": cmd_id,
            "device_token": self.cfg.device_token,
            "ok": bool(ok),
            "message": message,
            "data": data or {},
            "ts": int(time.time()),
        }
        env = encrypt_payload(payload, self.cfg.session_secret)
        return self._put(f"{self.node_root}/results/{cmd_id}", env, timeout=20.0)

    def push_inbox(self, item_type: str, body: dict[str, Any]) -> bool:
        if not self.cfg.is_paired():
            return False
        item_id = f"{int(time.time())}_{secrets.token_hex(4)}"
        payload = {
            "type": item_type,
            "device_token": self.cfg.device_token,
            "ts": int(time.time()),
            **body,
        }
        env = encrypt_payload(payload, self.cfg.session_secret)
        return self._put(f"{self.node_root}/inbox/{item_id}", env, timeout=22.0)

    def poll_drops(self) -> list[dict[str, Any]]:
        if not self.cfg.is_paired():
            return []
        raw = self._get(f"{self.node_root}/drops")
        if not isinstance(raw, dict):
            return []
        items: list[dict[str, Any]] = []
        for drop_id, envelope in list(raw.items()):
            self._delete(f"{self.node_root}/drops/{drop_id}")
            item = decrypt_payload(envelope, self.cfg.session_secret)
            if not isinstance(item, dict):
                continue
            if str(item.get("device_token") or "") not in ("", self.cfg.device_token):
                continue
            items.append(item)
        return items
