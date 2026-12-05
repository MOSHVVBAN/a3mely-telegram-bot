#!/usr/bin/env python3
"""A3MELY | اعملي — Safe Workspace Companion for Laptop/PC (Zero external dependencies!).
Strictly sandboxed to the single workspace folder you choose (`~/A3MELY_Workspace` by default).
Usage: python a3mely_pc.py"""
import json
from pathlib import Path
import platform
import time
import urllib.request
import uuid

SERVER_URL = "https://moshvvban-a3mely-bot.hf.space"
CONFIG_FILE = Path.home() / ".a3mely_pc_config.json"
DEFAULT_WORKSPACE = Path.home() / "A3MELY_Workspace"


def post_json(path: str, data: dict, token: str = "") -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{SERVER_URL}{path}",
        data=json.dumps(data).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def upload_multipart(cmd_id: str, file_path: Path, token: str) -> None:
    boundary = f"----A3melyBoundary{uuid.uuid4().hex}"
    file_bytes = file_path.read_bytes()
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"cmd_id\"\r\n\r\n{cmd_id}\r\n".encode(),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{file_path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        ).encode(),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    body = b"".join(parts)
    req = urllib.request.Request(
        f"{SERVER_URL}/api/pc/upload_file",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def handle_command(cmd: dict, workspace: Path, token: str) -> None:
    cid = cmd["cmd_id"]
    act = cmd["action"]
    params = cmd.get("params", {})

    if act == "list_files":
        files = sorted(
            p.relative_to(workspace).as_posix()
            for p in workspace.rglob("*")
            if p.is_file() and not p.name.startswith(".")
        )[:40]
        msg = (
            f"📂 الملفات المتاحة في مجلد العمل ({workspace}):\n"
            + ("\n".join(f"• {f}" for f in files) if files else "(المجلد فارغ حالياً — ضع ملفات شغلك فيه)")
        )
        post_json("/api/pc/result", {"cmd_id": cid, "ok": True, "message": msg}, token=token)
        return

    if act == "fetch_file":
        query = params.get("query", "").strip().lower()
        matches = [
            p
            for p in workspace.rglob("*")
            if p.is_file()
            and p.resolve().is_relative_to(workspace.resolve())
            and query in p.name.lower()
        ]
        if not matches:
            post_json(
                "/api/pc/result",
                {"cmd_id": cid, "ok": False, "message": f"لم يتم العثور على ملف باسم «{query}» داخل {workspace}"},
                token=token,
            )
            return
        chosen = matches[0]
        if chosen.stat().st_size > 25 * 1024 * 1024:
            post_json(
                "/api/pc/result",
                {"cmd_id": cid, "ok": False, "message": "حجم الملف أكبر من 25 ميجا"},
                token=token,
            )
            return
        upload_multipart(cid, chosen, token)


def main() -> None:
    print("=== A3MELY | اعملي — ربط مجلد العمل للابتوب ===")
    cfg = json.loads(CONFIG_FILE.read_text("utf-8")) if CONFIG_FILE.exists() else {}
    token = cfg.get("pc_token", "")
    ws_str = cfg.get("workspace", "")

    if not token:
        folder_in = input(f"مسار مجلد العمل المسموح مشاركته [Enter للافتراضي {DEFAULT_WORKSPACE}]: ").strip()
        workspace = Path(folder_in).expanduser().resolve() if folder_in else DEFAULT_WORKSPACE.resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        code = input("أدخل كود الربط (6 أرقام من أمر /pc في تليجرام): ").strip()
        res = post_json(
            "/api/pc/pair",
            {"code": code, "pc_name": platform.node() or "Laptop", "shared_folder": str(workspace)},
        )
        token = res["pc_token"]
        CONFIG_FILE.write_text(json.dumps({"pc_token": token, "workspace": str(workspace)}), encoding="utf-8")
        print(f"✅ تم الربط بنجاح! المجلد المشترك: {workspace}")
    else:
        workspace = Path(ws_str).expanduser().resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        print(f"🟢 متصل بالبوت | المجلد المشترك: {workspace}")

    while True:
        try:
            req = urllib.request.Request(
                f"{SERVER_URL}/api/pc/poll",
                headers={"Authorization": f"Bearer {token}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=32) as r:
                data = json.loads(r.read().decode("utf-8"))
            for cmd in data.get("commands", []):
                handle_command(cmd, workspace, token)
        except Exception:
            time.sleep(3)


if __name__ == "__main__":
    main()
