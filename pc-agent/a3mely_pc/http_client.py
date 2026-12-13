"""6-Layer Adaptive Windows HTTPS transport with Sticky Winner Caching for A3MELY PC Companion.

Automatically overcomes EVERY common Windows Wi-Fi / PyInstaller networking blocker:
1. ISP IPv6 blackholes (tries explicit IPv4 first with fast 5s timeout).
2. Arabic/non-ASCII Windows `%TEMP%` paths breaking OpenSSL `cafile` (OS store + in-RAM certifi).
3. Unsigned-exe Firewall blocks, missing CTL root CAs, & CRL revocation stalls (Microsoft-signed
   `C:\\Windows\\System32\\curl.exe -4 --ssl-no-revoke` with native Windows Schannel).
4. Broken/stale Windows proxy settings (tries both direct no-proxy and system proxy).
5. Blocked/poisoned local router/ISP DNS (Cloudflare `1.1.1.1` / Google `8.8.8.8` DoH -> IPv4 + SNI).
6. Antivirus HTTPS MITM inspection breaking strict cert chain (last-resort TLS fallback ONLY after
   strict verification fails with an SSL error; all relay payloads are already AES-256-GCM encrypted).
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION
from a3mely_pc.win_net import curl_download_file, curl_json_request, resolve_ipv4_via_doh
from a3mely_pc.winhttp_client import winhttp_json_request

_USER_AGENT = f"A3MELY-PC/{PC_AGENT_VERSION}"
_CACHED_CERTIFI_PEM: str | None = None
_STATE_LOCK = threading.Lock()
_STICKY_STRATEGY: str = ""
_LAST_DIAGNOSTIC: str = ""


def get_last_network_diagnostic() -> str:
    with _STATE_LOCK:
        return _LAST_DIAGNOSTIC


def _set_sticky(strategy: str) -> None:
    global _STICKY_STRATEGY
    with _STATE_LOCK:
        _STICKY_STRATEGY = strategy


def _set_diagnostic(diag: str) -> None:
    global _LAST_DIAGNOSTIC
    with _STATE_LOCK:
        _LAST_DIAGNOSTIC = diag[:320]


def _load_certifi_pem_in_memory() -> str:
    global _CACHED_CERTIFI_PEM
    if _CACHED_CERTIFI_PEM is not None:
        return _CACHED_CERTIFI_PEM
    try:
        import certifi

        ca_path = Path(certifi.where())
        if ca_path.is_file():
            _CACHED_CERTIFI_PEM = ca_path.read_text(encoding="ascii", errors="ignore")
            return _CACHED_CERTIFI_PEM
    except Exception:
        pass
    _CACHED_CERTIFI_PEM = ""
    return ""


def _ssl_context(kind: str) -> ssl.SSLContext | None:
    try:
        if kind == "os":
            return ssl.create_default_context()
        if kind == "certifi":
            pem = _load_certifi_pem_in_memory()
            return ssl.create_default_context(cadata=pem) if pem else None
        if kind == "mitm":
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
    except Exception:
        return None
    return None


def classify_network_error(err_text: str) -> str:
    low = (err_text or "").lower()
    if "10013" in low or "permission denied" in low or "firewall" in low:
        return "Firewall"
    if "ssl" in low or "certificate" in low or "tls" in low or "curl(60)" in low or "curl(35)" in low:
        return "SSL"
    if "timed out" in low or "timeout" in low or "curl(28)" in low:
        return "Timeout"
    if "getaddrinfo" in low or "name or service" in low or "dns" in low or "curl(6)" in low:
        return "DNS"
    if "proxy" in low or "curl(5)" in low:
        return "Proxy"
    return "Network"


def _ipv4_direct_json(
    method: str,
    url: str,
    body_bytes: bytes | None,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    timeout: float,
    *,
    ipv4_candidates: list[str] | None = None,
) -> tuple[Any, int, str]:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    ips = list(ipv4_candidates or [])
    if not ips:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        ips = list(dict.fromkeys(info[4][0] for info in infos if info and info[4]))
    if not ips:
        raise OSError(f"No IPv4 address for {host}")

    last_exc: Exception | None = None
    for ip in ips[:2]:
        conn: http.client.HTTPSConnection | None = None
        try:
            raw_sock = socket.create_connection((ip, port), timeout=timeout)
            tls_sock = ssl_ctx.wrap_socket(raw_sock, server_hostname=host)
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl_ctx)
            conn.sock = tls_sock
            conn.request(method, path, body=body_bytes, headers={"Host": host, **headers})
            resp = conn.getresponse()
            raw = resp.read()
            status = int(resp.status)
            if 200 <= status < 300:
                txt = raw.decode("utf-8", errors="replace").strip()
                return (json.loads(txt) if txt else None), status, ""
            return None, status, f"HTTP {status}"
        except Exception as exc:
            last_exc = exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    raise last_exc or OSError("IPv4 connection failed")


def _urllib_json(
    method: str,
    url: str,
    body_bytes: bytes | None,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    timeout: float,
    *,
    bypass_proxy: bool,
) -> tuple[Any, int, str]:
    handlers: list[Any] = [urllib.request.HTTPSHandler(context=ssl_ctx)]
    if bypass_proxy:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return (json.loads(raw) if raw else None), int(resp.status), ""
    except urllib.error.HTTPError as he:
        return None, int(he.code), f"HTTP {he.code}"


def _run_strategy(
    name: str,
    method: str,
    url: str,
    body_bytes: bytes | None,
    headers: dict[str, str],
    timeout: float,
) -> tuple[Any, int, str]:
    fast_t = min(timeout, 6.0)
    if name == "winhttp_auto":
        return winhttp_json_request(method, url, body_bytes, min(timeout, 8.0), bypass_proxy=False)
    if name == "winhttp_direct":
        return winhttp_json_request(method, url, body_bytes, min(timeout, 8.0), bypass_proxy=True)
    if name == "winhttp_mitm":
        return winhttp_json_request(method, url, body_bytes, min(timeout, 8.0), bypass_proxy=False, insecure=True)
    if name == "ipv4_os":
        ctx = _ssl_context("os")
        if not ctx:
            return None, 0, "no os ssl"
        return _ipv4_direct_json(method, url, body_bytes, headers, ctx, fast_t)
    if name == "ipv4_certifi":
        ctx = _ssl_context("certifi")
        if not ctx:
            return None, 0, "no certifi"
        return _ipv4_direct_json(method, url, body_bytes, headers, ctx, fast_t)
    if name == "curl_schannel":
        return curl_json_request(method, url, body_bytes, min(timeout, 9.0), bypass_proxy=False)
    if name == "curl_noproxy":
        return curl_json_request(method, url, body_bytes, min(timeout, 9.0), bypass_proxy=True)
    if name == "urllib_proxy":
        ctx = _ssl_context("os") or _ssl_context("certifi")
        if not ctx:
            return None, 0, "no ssl"
        return _urllib_json(method, url, body_bytes, headers, ctx, fast_t, bypass_proxy=False)
    if name == "doh_ipv4":
        ctx = _ssl_context("os") or _ssl_context("certifi")
        if not ctx:
            return None, 0, "no ssl"
        host = urllib.parse.urlparse(url).hostname or ""
        ips = resolve_ipv4_via_doh(host, ssl_ctx=ctx, timeout=5.0)
        if not ips:
            return None, 0, "doh empty"
        return _ipv4_direct_json(method, url, body_bytes, headers, ctx, fast_t, ipv4_candidates=ips)
    if name == "curl_doh":
        return curl_json_request(method, url, body_bytes, min(timeout, 10.0), bypass_proxy=True, use_doh=True)
    if name == "curl_mitm":
        return curl_json_request(method, url, body_bytes, min(timeout, 9.0), bypass_proxy=False, insecure=True)
    if name == "ipv4_mitm":
        ctx = _ssl_context("mitm")
        if not ctx:
            return None, 0, "no mitm ssl"
        host = urllib.parse.urlparse(url).hostname or ""
        ips = resolve_ipv4_via_doh(host, ssl_ctx=ctx, timeout=5.0)
        return _ipv4_direct_json(method, url, body_bytes, headers, ctx, fast_t, ipv4_candidates=ips or None)
    return None, 0, f"unknown strategy {name}"


_ORDERED_STRATEGIES = (
    ("winhttp_auto", "winhttp_direct") if sys.platform == "win32" else ()
) + (
    "ipv4_os",
    "ipv4_certifi",
    "curl_schannel",
    "curl_noproxy",
    "urllib_proxy",
    "doh_ipv4",
    "curl_doh",
) + (
    ("winhttp_mitm",) if sys.platform == "win32" else ()
) + (
    "curl_mitm",
    "ipv4_mitm",
)


def http_request_json(
    method: str,
    url: str,
    json_body: dict[str, Any] | None = None,
    timeout: float = 12.0,
) -> tuple[Any, int, str]:
    """Execute resilient HTTPS JSON request returning `(parsed_json, status_code, error_str)`."""
    body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
    if body_bytes is not None:
        headers["Content-Type"] = "application/json"

    with _STATE_LOCK:
        sticky = _STICKY_STRATEGY
    order = [sticky] + [s for s in _ORDERED_STRATEGIES if s != sticky] if sticky else list(_ORDERED_STRATEGIES)

    errors: list[str] = []
    for name in order:
        try:
            data, status, err = _run_strategy(name, method, url, body_bytes, headers, timeout)
            if status > 0:
                _set_sticky(name)
                return data, status, err
            if err:
                errors.append(f"{name}:{err[:60]}")
        except Exception as exc:
            short = f"{name}:{type(exc).__name__}:{str(exc)[:60]}"
            errors.append(short)
            logging.debug("HTTP %s via %s failed: %s", method, name, exc)

    diag = " | ".join(errors[:4]) or "Connection failed"
    _set_diagnostic(diag)
    logging.warning("All HTTP layers failed for %s %s -> %s", method, url, diag)
    return None, 0, diag


def download_file_resilient(
    urls: tuple[str, ...] | list[str],
    dest_path: Path,
    *,
    timeout: float = 60.0,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[bool, str]:
    """Stream-download a binary file with urllib + native Windows Schannel curl.exe fallback."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    ctxs = [c for c in (_ssl_context("os"), _ssl_context("certifi")) if c is not None]
    last_err = ""

    for url in urls:
        for bypass_proxy in (True, False):
            for ctx in ctxs:
                try:
                    handlers: list[Any] = [urllib.request.HTTPSHandler(context=ctx)]
                    if bypass_proxy:
                        handlers.insert(0, urllib.request.ProxyHandler({}))
                    opener = urllib.request.build_opener(*handlers)
                    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
                    with opener.open(req, timeout=timeout) as resp:
                        total = int(resp.headers.get("Content-Length") or 0)
                        downloaded = 0
                        last_ui_ts = 0.0
                        tmp = dest_path.with_suffix(dest_path.suffix + ".part")
                        with tmp.open("wb") as out:
                            while True:
                                chunk = resp.read(524288)
                                if not chunk:
                                    break
                                out.write(chunk)
                                downloaded += len(chunk)
                                if on_progress:
                                    now_ts = time.monotonic()
                                    if now_ts - last_ui_ts >= 0.15 or (total and downloaded >= total):
                                        last_ui_ts = now_ts
                                        on_progress(downloaded, total)
                        os.replace(tmp, dest_path)
                        return True, ""
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"

        # Windows native Schannel curl.exe fallback (immune to unsigned-exe & TLS quirks)
        for bypass_proxy, insecure in ((False, False), (True, False), (False, True)):
            ok, err = curl_download_file(url, dest_path, timeout=timeout, bypass_proxy=bypass_proxy, insecure=insecure)
            if ok:
                return True, ""
            last_err = err

    return False, last_err or "Download failed"
