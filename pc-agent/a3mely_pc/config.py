"""Persistent user-mode configuration for A3MELY PC Companion (%APPDATA%/A3MELY/config.json)."""
from __future__ import annotations

import json
import os
import platform
import socket
from dataclasses import asdict, dataclass
from pathlib import Path

from a3mely_pc import DEFAULT_FIREBASE_RELAY_URL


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
                return AgentConfig(**filtered).ensure_defaults()
        except Exception:
            pass
    return AgentConfig().ensure_defaults()


def save_config(cfg: AgentConfig, path: Path | None = None) -> None:
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    os.replace(tmp_path, cfg_path)
