"""Persistent user-mode configuration for A3MELY PC Companion (%APPDATA%/A3MELY/config.json)."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import platform
import socket
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from a3mely_pc import DEFAULT_FIREBASE_RELAY_URL

_DPAPI_PREFIX = "dpapi:"
_SENSITIVE_FIELDS = ("device_token", "session_secret")


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(plaintext: str) -> str:
    """Encrypt a secret at rest using Windows DPAPI (bound to the current Windows user account)."""
    if not plaintext or sys.platform != "win32":
        return plaintext
    if plaintext.startswith(_DPAPI_PREFIX):
        return plaintext
    try:
        raw = plaintext.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DataBlob(len(raw), buf)
        blob_out = _DataBlob()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        # CRYPTPROTECT_UI_FORBIDDEN = 0x01
        if not crypt32.CryptProtectData(
            ctypes.byref(blob_in), "A3MELY", None, None, None, 0x01, ctypes.byref(blob_out)
        ):
            return plaintext
        try:
            enc = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return plaintext


def _dpapi_unprotect(stored: str) -> str:
    """Decrypt a DPAPI-protected secret on Windows; passes through legacy plaintext for seamless migration."""
    if not stored or not stored.startswith(_DPAPI_PREFIX):
        return stored
    if sys.platform != "win32":
        return ""
    try:
        raw = base64.b64decode(stored[len(_DPAPI_PREFIX) :].encode("ascii"))
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DataBlob(len(raw), buf)
        blob_out = _DataBlob()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if not crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)
        ):
            return ""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return ""


def get_config_dir() -> Path:
    appdata = os.getenv("APPDATA", "").strip()
    if appdata:
        base = Path(appdata) / "A3MELY"
    else:
        base = Path.home() / ".a3mely_pc"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def default_workspace_dir() -> Path:
    ws = Path.home() / "Documents" / "A3mely_Workspace"
    try:
        ws.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return ws


def default_drop_dir() -> Path:
    dl = Path.home() / "Downloads" / "A3mely"
    try:
        dl.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return dl


@dataclass
class AgentConfig:
    user_id: int = 0
    device_token: str = ""
    session_secret: str = ""
    device_name: str = ""
    firebase_url: str = DEFAULT_FIREBASE_RELAY_URL
    workspace_dir: str = ""
    drop_dir: str = ""
    clipboard_watch: bool = False
    auto_copy_copilot: bool = True
    privacy_mode: bool = False

    def is_paired(self) -> bool:
        return bool(
            self.user_id
            and self.device_token
            and self.device_token.startswith("pc_")
            and len(self.device_token) >= 24
            and self.session_secret
        )

    def ensure_defaults(self) -> "AgentConfig":
        if not self.device_name:
            self.device_name = socket.gethostname()[:50] or f"{platform.system()} PC"
        if not self.firebase_url or not str(self.firebase_url).strip().startswith("https://"):
            self.firebase_url = DEFAULT_FIREBASE_RELAY_URL
        if not self.workspace_dir:
            self.workspace_dir = str(default_workspace_dir())
        if not self.drop_dir:
            self.drop_dir = str(default_drop_dir())
        Path(self.workspace_dir).mkdir(parents=True, exist_ok=True)
        Path(self.drop_dir).mkdir(parents=True, exist_ok=True)
        return self


def load_config(path: Path | None = None) -> AgentConfig:
    cfg_path = path or get_config_path()
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                known = {f for f in AgentConfig.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in known}
                needs_migrate = False
                for field in _SENSITIVE_FIELDS:
                    val = str(filtered.get(field) or "")
                    if val.startswith(_DPAPI_PREFIX):
                        filtered[field] = _dpapi_unprotect(val)
                    elif val and sys.platform == "win32":
                        needs_migrate = True
                cfg = AgentConfig(**filtered).ensure_defaults()
                if needs_migrate:
                    try:
                        save_config(cfg, path=cfg_path)
                    except Exception:
                        pass
                return cfg
        except Exception:
            pass
    return AgentConfig().ensure_defaults()


def save_config(cfg: AgentConfig, path: Path | None = None) -> None:
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(cfg)
    if sys.platform == "win32":
        for field in _SENSITIVE_FIELDS:
            val = str(payload.get(field) or "")
            if val:
                payload[field] = _dpapi_protect(val)
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    os.replace(tmp_path, cfg_path)
