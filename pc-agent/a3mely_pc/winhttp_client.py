"""Pure in-process Microsoft Windows native `WinHTTP` (`winhttp.dll`) HTTPS client.

Zero OpenSSL DLLs, zero `certifi` path issues, zero child processes: uses the exact same
Windows OS Schannel TLS, Windows Root CA auto-update (CTL), Windows Proxy/PAC, and VPN
routing stack used by Microsoft Edge and Windows Update.
"""
from __future__ import annotations

import ctypes
import json
import sys
import urllib.parse
from typing import Any

from a3mely_pc import PC_AGENT_VERSION

_USER_AGENT = f"A3MELY-PC/{PC_AGENT_VERSION}"
_WINHTTP_ACCESS_TYPE_DEFAULT_PROXY = 0
_WINHTTP_ACCESS_TYPE_NO_PROXY = 1
_WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY = 4
_WINHTTP_FLAG_SECURE = 0x00800000
_WINHTTP_QUERY_STATUS_CODE = 19
_WINHTTP_QUERY_FLAG_NUMBER = 0x20000000
_WINHTTP_OPTION_SECURITY_FLAGS = 31
_SECURITY_FLAG_IGNORE_ALL = 0x00003300


def _bind_winhttp():
    wh = ctypes.WinDLL("winhttp", use_last_error=True)
    wh.WinHttpOpen.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    wh.WinHttpOpen.restype = ctypes.c_void_p
    wh.WinHttpSetTimeouts.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    wh.WinHttpSetTimeouts.restype = ctypes.c_bool
    wh.WinHttpConnect.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint16, ctypes.c_uint32]
    wh.WinHttpConnect.restype = ctypes.c_void_p
    wh.WinHttpOpenRequest.argtypes = [
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
        ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32,
    ]
    wh.WinHttpOpenRequest.restype = ctypes.c_void_p
    wh.WinHttpSetOption.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    wh.WinHttpSetOption.restype = ctypes.c_bool
    wh.WinHttpSendRequest.argtypes = [
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t,
    ]
    wh.WinHttpSendRequest.restype = ctypes.c_bool
    wh.WinHttpReceiveResponse.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    wh.WinHttpReceiveResponse.restype = ctypes.c_bool
    wh.WinHttpQueryHeaders.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
    ]
    wh.WinHttpQueryHeaders.restype = ctypes.c_bool
    wh.WinHttpReadData.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
    ]
    wh.WinHttpReadData.restype = ctypes.c_bool
    wh.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]
    wh.WinHttpCloseHandle.restype = ctypes.c_bool
    return wh


def winhttp_json_request(
    method: str,
    url: str,
    body_bytes: bytes | None = None,
    timeout: float = 10.0,
    *,
    bypass_proxy: bool = False,
    insecure: bool = False,
) -> tuple[Any, int, str]:
    """Execute HTTPS JSON request natively via Microsoft `winhttp.dll` on Windows."""
    if sys.platform != "win32":
        return None, 0, "not windows"

    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    port = int(parsed.port or (443 if parsed.scheme == "https" else 80))
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    is_https = parsed.scheme.lower() == "https"

    wh = _bind_winhttp()
    h_session = h_connect = h_req = None
    try:
        access = _WINHTTP_ACCESS_TYPE_NO_PROXY if bypass_proxy else _WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
        h_session = wh.WinHttpOpen(_USER_AGENT, access, None, None, 0)
        if not h_session and not bypass_proxy:
            h_session = wh.WinHttpOpen(_USER_AGENT, _WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, None, None, 0)
        if not h_session:
            return None, 0, f"WinHttpOpen err={ctypes.get_last_error()}"

        ms = max(3000, int(timeout * 1000))
        wh.WinHttpSetTimeouts(h_session, ms, ms, ms, ms)

        h_connect = wh.WinHttpConnect(h_session, host, port, 0)
        if not h_connect:
            return None, 0, f"WinHttpConnect err={ctypes.get_last_error()}"

        flags = _WINHTTP_FLAG_SECURE if is_https else 0
        h_req = wh.WinHttpOpenRequest(h_connect, method.upper(), path, None, None, None, flags)
        if not h_req:
            return None, 0, f"WinHttpOpenRequest err={ctypes.get_last_error()}"

        if is_https and insecure:
            sec_flags = ctypes.c_uint32(_SECURITY_FLAG_IGNORE_ALL)
            wh.WinHttpSetOption(h_req, _WINHTTP_OPTION_SECURITY_FLAGS, ctypes.byref(sec_flags), ctypes.sizeof(sec_flags))

        hdr_str = "Accept: application/json\r\n"
        if body_bytes is not None:
            hdr_str += "Content-Type: application/json\r\n"

        payload_len = len(body_bytes) if body_bytes is not None else 0
        payload_ptr = ctypes.c_char_p(body_bytes) if body_bytes is not None else None
        ok = wh.WinHttpSendRequest(
            h_req, hdr_str, len(hdr_str), payload_ptr, payload_len, payload_len, 0
        )
        if not ok:
            return None, 0, f"WinHttpSend err={ctypes.get_last_error()}"

        if not wh.WinHttpReceiveResponse(h_req, None):
            return None, 0, f"WinHttpRecv err={ctypes.get_last_error()}"

        status = ctypes.c_uint32(0)
        status_size = ctypes.c_uint32(ctypes.sizeof(status))
        wh.WinHttpQueryHeaders(
            h_req,
            _WINHTTP_QUERY_STATUS_CODE | _WINHTTP_QUERY_FLAG_NUMBER,
            None,
            ctypes.byref(status),
            ctypes.byref(status_size),
            None,
        )
        status_code = int(status.value)

        chunks: list[bytes] = []
        buf = ctypes.create_string_buffer(16384)
        read_len = ctypes.c_uint32(0)
        while True:
            if not wh.WinHttpReadData(h_req, buf, len(buf), ctypes.byref(read_len)):
                break
            if read_len.value == 0:
                break
            chunks.append(buf.raw[: read_len.value])

        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if 200 <= status_code < 300:
            return (json.loads(raw) if raw else None), status_code, ""
        return None, status_code, f"HTTP {status_code}"
    except Exception as exc:
        return None, 0, f"winhttp:{type(exc).__name__}:{exc}"
    finally:
        for handle in (h_req, h_connect, h_session):
            if handle:
                try:
                    wh.WinHttpCloseHandle(handle)
                except Exception:
                    pass
