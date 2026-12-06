#!/usr/bin/env python3
"""A3MELY | اعملي — Safe Workspace Companion for Laptop/PC (Zero external dependencies!).
Includes automatic Windows Firewall / WinError 10013 fallback using built-in `curl`.
Strictly sandboxed to the single workspace folder you choose (`~/A3MELY_Workspace` by default).
Usage: python a3mely_pc.py"""
import json
from pathlib import Path
import platform
import shutil
import subprocess
import time
import urllib.request
import uuid

SERVER_URL = "https://moshvvban-a3mely-bot.hf.space"
CONFIG_FILE = Path.home() / ".a3mely_pc_config.json"
DEFAULT_WORKSPACE = Path.home() / "A3MELY_Workspace"

# Bypass broken Windows system proxies that often trigger WinError 10013
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_USE_CURL = False


def _curl_bin() -> str | None:
    return shutil.which("curl.exe") or shutil.which("curl")


def _http_request(method: str, path: str, data: dict | None = None, token: str = "", timeout: int = 15) -> dict:
    global _USE_CURL
    url = f"{SERVER_URL}{path}"

    if not _USE_CURL:
        headers = {"User-Agent": "A3MELY-PC/2.0"}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode("utf-8")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with _DIRECT_OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:
            err_s = str(exc)
            if ("10013" in err_s or isinstance(exc, PermissionError)) and _curl_bin():
                print("⚠️ جدار الحماية مانع بايثون (WinError 10013) — جاري التحويل التلقائي للاتصال الآمن عبر curl...")
                _USE_CURL = True
            else:
                raise

    curl = _curl_bin()
    if not curl:
        raise RuntimeError("Windows Firewall blocked python.exe (WinError 10013). Allow python.exe in Firewall/Antivirus.")

    cmd = [curl, "-sS", "-4", "--max-time", str(timeout), "-X", method, url]
    if token:
        cmd += ["-H", f"Authorization: Bearer {token}"]
    if data is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(data)]
    out = subprocess.check_output(cmd, text=True, encoding="utf-8", errors="replace")
    return json.loads(out or "{}")


def upload_multipart(cmd_id: str, file_path: Path, token: str) -> None:
    if _USE_CURL and _curl_bin():
        cmd = [
            _curl_bin(), "-sS", "-4", "--max-time", "40",
            "-H", f"Authorization: Bearer {token}",
            "-F", f"cmd_id={cmd_id}",
            "-F", f"file=@{file_path}",
            f"{SERVER_URL}/api/pc/upload_file",
        ]
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL)
        return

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
    with _DIRECT_OPENER.open(req, timeout=30) as r:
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
        _http_request("POST", "/api/pc/result", {"cmd_id": cid, "ok": True, "message": msg}, token=token)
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
            _http_request(
                "POST",
                "/api/pc/result",
                {"cmd_id": cid, "ok": False, "message": f"لم يتم العثور على ملف باسم «{query}» داخل {workspace}"},
                token=token,
            )
            return
        chosen = matches[0]
        if chosen.stat().st_size > 25 * 1024 * 1024:
            _http_request(
                "POST",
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
        try:
            res = _http_request(
                "POST",
                "/api/pc/pair",
                {"code": code, "pc_name": platform.node() or "Laptop", "shared_folder": str(workspace)},
            )
        except Exception as exc:
            print(f"\n❌ تعذر الربط بالسيرفر: {exc}")
            print("💡 لو شغال عندك برنامج حماية (Antivirus) أو جدار الحماية قافل الاتصال، اسمح لـ python.exe بالاتصال بالإنترنت أو شغل CMD كـ Administrator.")
            return
        if not res.get("ok") or not res.get("pc_token"):
            print(f"❌ الكود غير صحيح أو انتهت صلاحيته: {res}")
            return
        token = res["pc_token"]
        CONFIG_FILE.write_text(json.dumps({"pc_token": token, "workspace": str(workspace)}), encoding="utf-8")
        print(f"✅ تم الربط بنجاح! المجلد المشترك: {workspace}")
    else:
        workspace = Path(ws_str).expanduser().resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        print(f"🟢 متصل بالبوت | المجلد المشترك: {workspace}")

    while True:
        try:
            data = _http_request("GET", "/api/pc/poll", token=token, timeout=32)
            for cmd in data.get("commands", []):
                handle_command(cmd, workspace, token)
        except Exception:
            time.sleep(3)


if __name__ == "__main__":
    main()
