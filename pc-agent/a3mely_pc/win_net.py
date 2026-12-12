"""Windows native Schannel (`System32\\curl.exe`) and DNS-over-HTTPS (`1.1.1.1` / `8.8.8.8`) helpers.

Why this exists:
- On Windows 10/11, `C:\\Windows\\System32\\curl.exe` is Microsoft-signed, uses native Windows
  Schannel TLS (auto-fetches Google Trust Services root CAs & trusts antivirus root certs),
  supports `--ssl-no-revoke` (no OCSP/CRL hangs), and is never blocked by unsigned-exe Firewall rules.
- Cloudflare `1.1.1.1` / Google `8.8.8.8` DoH resolves Firebase IPv4s over pure IP when local
  router/ISP DNS is broken or poisoning `*.firebaseio.com`.
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from a3mely_pc import PC_AGENT_VERSION

_USER_AGENT = f"A3MELY-PC/{PC_AGENT_VERSION}"
_DOH_CACHE: dict[str, tuple[float, list[str]]] = {}


def find_system_curl() -> str:
    """Prefer Microsoft-signed `C:\\Windows\\System32\\curl.exe` on Windows."""
    if sys.platform == "win32":
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        candidate = Path(sys_root) / "System32" / "curl.exe"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("curl") or ""


def resolve_ipv4_via_doh(hostname: str, ssl_ctx: ssl.SSLContext | None = None, timeout: float = 5.0) -> list[str]:
    """Resolve IPv4 `A` records via pure-IP DNS-over-HTTPS (`1.1.1.1` then `8.8.8.8`)."""
    host = (hostname or "").strip().lower()
    if not host:
        return []
    cached = _DOH_CACHE.get(host)
    if cached and (time.monotonic() - cached[0]) < 600.0 and cached[1]:
        return list(cached[1])

    ctx = ssl_ctx or ssl.create_default_context()
    endpoints = (
        (f"https://1.1.1.1/dns-query?name={host}&type=A", {"Accept": "application/dns-json", "User-Agent": _USER_AGENT}),
        (f"https://8.8.8.8/resolve?name={host}&type=A", {"Accept": "application/json", "User-Agent": _USER_AGENT}),
    )
    for ep_url, hdrs in endpoints:
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx),
            )
            req = urllib.request.Request(ep_url, headers=hdrs)
            with opener.open(req, timeout=timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8", errors="replace"))
            ips = [
                str(ans.get("data")).strip()
                for ans in (doc.get("Answer") or [])
                if isinstance(ans, dict) and int(ans.get("type") or 0) == 1 and ans.get("data")
            ]
            if ips:
                _DOH_CACHE[host] = (time.monotonic(), ips)
                return ips
        except Exception:
            continue
    return []


def parse_curl_http_output(stdout_bytes: bytes) -> tuple[Any, int, str]:
    """Parse stdout from `curl ... -w '\\n%{http_code}'` into `(parsed_json, status_code, err)`."""
    text = stdout_bytes.decode("utf-8", errors="replace")
    if "\n" in text:
        body_part, code_part = text.rsplit("\n", 1)
    else:
        body_part, code_part = "", text
    code_str = code_part.strip()
    if not code_str.isdigit():
        return None, 0, f"Invalid curl HTTP code: {code_str[:40]}"
    status = int(code_str)
    if status == 0:
        return None, 0, "curl HTTP 000"
    if 200 <= status < 300:
        raw = body_part.strip()
        try:
            return (json.loads(raw) if raw else None), status, ""
        except Exception as exc:
            return None, status, f"JSON decode error: {exc}"
    return None, status, f"HTTP {status}"


def curl_json_request(
    method: str,
    url: str,
    body_bytes: bytes | None = None,
    timeout: float = 9.0,
    *,
    bypass_proxy: bool = False,
    use_doh: bool = False,
    insecure: bool = False,
) -> tuple[Any, int, str]:
    """Execute an HTTPS JSON request via OS native `curl.exe` (Windows Schannel)."""
    curl_bin = find_system_curl()
    if not curl_bin:
        return None, 0, "curl not found"

    cmd = [
        curl_bin,
        "-sS",
        "-4",
        "-X",
        method.upper(),
        "--connect-timeout",
        str(max(3, int(min(timeout, 8)))),
        "--max-time",
        str(max(5, int(timeout))),
        "-A",
        _USER_AGENT,
        "-H",
        "Accept: application/json",
        "-w",
        "\n%{http_code}",
    ]
    if sys.platform == "win32":
        cmd.append("--ssl-no-revoke")
    if bypass_proxy:
        cmd.extend(["--noproxy", "*"])
    if use_doh:
        cmd.extend(["--doh-url", "https://1.1.1.1/dns-query"])
    if insecure:
        cmd.append("-k")
    if body_bytes is not None:
        cmd.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
    cmd.append(url)

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            input=body_bytes,
            capture_output=True,
            timeout=timeout + 4.0,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            err_msg = proc.stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
            return None, 0, f"curl({proc.returncode}): {err_msg[:140]}"
        return parse_curl_http_output(proc.stdout)
    except Exception as exc:
        return None, 0, f"curl_exc: {type(exc).__name__}: {exc}"


def curl_download_file(
    url: str,
    dest_path: Path,
    timeout: float = 90.0,
    *,
    bypass_proxy: bool = False,
    insecure: bool = False,
) -> tuple[bool, str]:
    """Resilient binary file download using native `System32\\curl.exe` (Windows Schannel)."""
    curl_bin = find_system_curl()
    if not curl_bin:
        return False, "curl not found"
    tmp = dest_path.with_suffix(dest_path.suffix + ".part")
    cmd = [
        curl_bin,
        "-fsSL",
        "-4",
        "--connect-timeout",
        "10",
        "--max-time",
        str(max(30, int(timeout))),
        "-A",
        _USER_AGENT,
        "-o",
        str(tmp),
    ]
    if sys.platform == "win32":
        cmd.append("--ssl-no-revoke")
    if bypass_proxy:
        cmd.extend(["--noproxy", "*"])
    if insecure:
        cmd.append("-k")
    cmd.append(url)

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 10.0, creationflags=creationflags)
        if proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, dest_path)
            return True, ""
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
        tmp.unlink(missing_ok=True)
        return False, f"curl({proc.returncode}): {err_msg[:140]}"
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        return False, f"curl_dl: {type(exc).__name__}: {exc}"
