"""Bulletproof Windows HTTPS transport for A3MELY PC Companion.

Avoids classic Windows + PyInstaller `--onefile` failures:
1. Arabic/non-ASCII Windows `%TEMP%` paths breaking OpenSSL `cafile` loading (uses Windows CryptoAPI
   store via `ssl.create_default_context()` and in-memory `cadata` from `certifi`).
2. Broken/stale Windows WinINet proxy settings (`ProxyHandler({})` direct fallback).
3. ISP IPv6 blackholes (explicit IPv4-only fallback via `socket.AF_INET` + SNI).
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION

_USER_AGENT = f"A3MELY-PC/{PC_AGENT_VERSION}"
_CACHED_CERTIFI_PEM: str | None = None


def _load_certifi_pem_in_memory() -> str:
    """Read certifi CA bundle into RAM so OpenSSL never touches a non-ASCII `%TEMP%` path."""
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


def _build_ssl_contexts() -> list[tuple[str, ssl.SSLContext]]:
    """Return ordered SSL contexts: Windows OS store first, then in-RAM certifi bundle."""
    contexts: list[tuple[str, ssl.SSLContext]] = []
    try:
        contexts.append(("os_ssl", ssl.create_default_context()))
    except Exception:
        pass
    pem = _load_certifi_pem_in_memory()
    if pem:
        try:
            contexts.append(("ram_certifi", ssl.create_default_context(cadata=pem)))
        except Exception:
            pass
    return contexts


def classify_network_error(err_text: str) -> str:
    low = (err_text or "").lower()
    if "ssl" in low or "certificate" in low or "tls" in low:
        return "SSL"
    if "timed out" in low or "timeout" in low:
        return "Timeout"
    if "getaddrinfo" in low or "name or service" in low or "dns" in low:
        return "DNS"
    if "proxy" in low:
        return "Proxy"
    return "Network"


def _ipv4_https_request(
    method: str,
    url: str,
    body_bytes: bytes | None,
    headers: dict[str, str],
    ssl_ctx: ssl.SSLContext,
    timeout: float,
) -> tuple[int, bytes]:
    """Direct IPv4 HTTPS request with proper SNI `server_hostname` (bypasses IPv6 blackholes)."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or 443
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"No IPv4 address for {host}")
    ipv4_addr = infos[0][4][0]

    raw_sock = socket.create_connection((ipv4_addr, port), timeout=timeout)
    tls_sock = ssl_ctx.wrap_socket(raw_sock, server_hostname=host)
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl_ctx)
    conn.sock = tls_sock
    try:
        req_headers = {"Host": host, **headers}
        conn.request(method, path, body=body_bytes, headers=req_headers)
        resp = conn.getresponse()
        return int(resp.status), resp.read()
    finally:
        try:
            conn.close()
        except Exception:
            pass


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

    contexts = _build_ssl_contexts()
    last_err = ""

    # Strategies 1..N: urllib (direct no-proxy first, then system env proxy) x SSL contexts
    attempts: list[tuple[str, bool, ssl.SSLContext]] = []
    for ctx_name, ctx in contexts:
        attempts.append((f"direct_{ctx_name}", True, ctx))
    for ctx_name, ctx in contexts:
        attempts.append((f"env_{ctx_name}", False, ctx))

    for label, bypass_proxy, ctx in attempts:
        try:
            handlers: list[Any] = [urllib.request.HTTPSHandler(context=ctx)]
            if bypass_proxy:
                handlers.insert(0, urllib.request.ProxyHandler({}))
            opener = urllib.request.build_opener(*handlers)
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw) if raw else None
                return parsed, int(resp.status), ""
        except urllib.error.HTTPError as he:
            return None, int(he.code), f"HTTP {he.code}"
        except Exception as exc:
            last_err = f"{label}: {type(exc).__name__}: {exc}"
            logging.debug("HTTP %s failed via %s: %s", method, label, exc)

    # Final fallback: explicit IPv4-only direct TLS connection (fixes ISP IPv6 blackholes)
    for ctx_name, ctx in contexts:
        try:
            status, raw_bytes = _ipv4_https_request(method, url, body_bytes, headers, ctx, timeout)
            if 200 <= status < 300:
                txt = raw_bytes.decode("utf-8", errors="replace").strip()
                return (json.loads(txt) if txt else None), status, ""
            return None, status, f"HTTP {status}"
        except Exception as exc:
            last_err = f"ipv4_{ctx_name}: {type(exc).__name__}: {exc}"
            logging.debug("HTTP %s IPv4 fallback failed (%s): %s", method, ctx_name, exc)

    return None, 0, last_err or "Connection failed"


def download_file_resilient(
    urls: tuple[str, ...] | list[str],
    dest_path: Path,
    *,
    timeout: float = 45.0,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[bool, str]:
    """Stream-download a binary file using our resilient OS-SSL / direct-proxy transport."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    contexts = _build_ssl_contexts()
    last_err = ""
    for url in urls:
        for bypass_proxy in (True, False):
            for _, ctx in contexts:
                try:
                    handlers: list[Any] = [urllib.request.HTTPSHandler(context=ctx)]
                    if bypass_proxy:
                        handlers.insert(0, urllib.request.ProxyHandler({}))
                    opener = urllib.request.build_opener(*handlers)
                    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
                    with opener.open(req, timeout=timeout) as resp:
                        total = int(resp.headers.get("Content-Length") or 0)
                        downloaded = 0
                        tmp = dest_path.with_suffix(dest_path.suffix + ".part")
                        with tmp.open("wb") as out:
                            while True:
                                chunk = resp.read(65536)
                                if not chunk:
                                    break
                                out.write(chunk)
                                downloaded += len(chunk)
                                if on_progress:
                                    on_progress(downloaded, total)
                        os.replace(tmp, dest_path)
                        return True, ""
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                    logging.debug("Download failed (%s): %s", url, exc)
    return False, last_err or "Download failed"
