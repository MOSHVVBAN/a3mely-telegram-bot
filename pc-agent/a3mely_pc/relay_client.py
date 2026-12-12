"""Firebase Realtime Database REST Relay client for A3MELY Windows PC Companion ($0 forever).

Communicates exclusively via Firebase RTDB:
    a3mely_relay/pair_codes/<6-digit-code>
    a3mely_relay/devices/<pc_device_token>/{info,cmds,results,inbox,drops}
"""
from __future__ import annotations

import logging
import os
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
    """Extract a 6-digit pairing code from user input (handles Arabic/Hindi numerals and whitespace)."""
    txt = (raw_input or "").strip()
    arabic_digits = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    txt = txt.translate(arabic_digits)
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
        try:
            import certifi

            ca_bundle = certifi.where()
            if ca_bundle and os.path.isfile(ca_bundle):
                self._session.verify = ca_bundle
        except Exception:
            pass

    @property
    def base_url(self) -> str:
        return self.cfg.firebase_url.rstrip("/")

    @property
    def node_root(self) -> str:
        return f"devices/{self.cfg.device_token.strip()}"

    def _get_status(self, path: str, timeout: float = 10.0) -> tuple[Any, int, str]:
        try:
            r = self._session.get(f"{self.base_url}/{path}.json", timeout=timeout)
            if r.ok:
                return r.json(), r.status_code, ""
            return None, r.status_code, f"HTTP {r.status_code}"
        except Exception as exc:
            logging.debug("Firebase GET failed (%s)", path, exc_info=True)
            return None, 0, str(exc)

    def _get(self, path: str, timeout: float = 8.0) -> Any:
        data, _, _ = self._get_status(path, timeout=timeout)
        return data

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

    def pair_with_code(self, raw_code: str) -> tuple[bool, str]:
        code = extract_pairing_code(raw_code)
        if not code:
            return False, "اكتب كود الربط المكوّن من 6 أرقام من تليجرام."

        data, status_code, err = self._get_status(f"pair_codes/{code}", timeout=12.0)
        if status_code == 0 and err:
            return False, "تعذر الاتصال بالإنترنت — تأكد من الشبكة وجرب تاني."
        if status_code in (401, 403):
            return False, "تعذر التحقق من صلاحية الربط — حدّث تطبيق الكمبيوتر لآخر نسخة."
        if not isinstance(data, dict):
            return False, "الكود غير صحيح أو انتهت صلاحيته — اطلب كود جديد من تليجرام."

        if int(data.get("expires_at") or 0) < int(time.time()):
            return False, "انتهت صلاحية الكود — اضغط تحديث في تليجرام وجرب كود جديد."

        uid = int(data.get("user_id") or 0)
        token = str(data.get("device_token") or "").strip()
        secret = str(data.get("session_secret") or "").strip()
        dev_type = str(data.get("device_type") or "").strip().lower()
        if dev_type and dev_type != "pc" and not token.startswith("pc_"):
            return False, "هذا الكود خاص بالموبايل — افتح قسم الكمبيوتر في تليجرام."
        if not uid or not token or not secret:
            return False, "بيانات الربط غير مكتملة — اطلب كود جديد من تليجرام."

        self.cfg.user_id = uid
        self.cfg.device_token = token
        self.cfg.session_secret = secret
        save_config(self.cfg)
        self._delete(f"pair_codes/{code}")

        hb_ok = self.send_heartbeat(active_window="", focus_until=0)
        if not hb_ok:
            return False, "تم قبول الكود لكن تعذر تأكيد الاتصال — تأكد من الإنترنت وجرب تاني."

        self.push_inbox(
            "pc_paired",
            {
                "device_name": self.cfg.device_name[:60],
                "workspace_dir": self.cfg.workspace_dir[:260],
            },
        )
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
