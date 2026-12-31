"""Lightweight Cloudinary signed upload & retrieval with automatic local fallback."""
from __future__ import annotations

import hashlib
import logging
import os
import time
from typing import Any

import requests


def _get_cloudinary_config() -> tuple[str, str, str]:
    return (
        os.getenv("CLOUDINARY_CLOUD_NAME", "").strip(),
        os.getenv("CLOUDINARY_API_KEY", "").strip(),
        os.getenv("CLOUDINARY_API_SECRET", "").strip(),
    )


def is_cloudinary_configured() -> bool:
    cloud_name, api_key, api_secret = _get_cloudinary_config()
    return bool(cloud_name and api_key and api_secret)


def sign_cloudinary_params(params: dict[str, Any], api_secret: str) -> str:
    """Generate Cloudinary SHA-1 signature over sorted non-empty upload parameters."""
    filtered = {k: str(v) for k, v in params.items() if v is not None and str(v) != ""}
    base = "&".join(f"{k}={filtered[k]}" for k in sorted(filtered.keys()))
    return hashlib.sha1((base + api_secret).encode("utf-8")).hexdigest()


def upload_bytes(
    raw_bytes: bytes,
    *,
    folder: str = "a3mely/uploads",
    filename: str = "file.bin",
    mime_type: str = "application/octet-stream",
    public_id: str = "",
) -> dict[str, Any] | None:
    """Upload bytes to Cloudinary via signed REST API. Returns metadata dict or None on fallback."""
    if not raw_bytes:
        return None
    cloud_name, api_key, api_secret = _get_cloudinary_config()
    if not (cloud_name and api_key and api_secret):
        return None

    ts = int(time.time())
    sign_params: dict[str, Any] = {"folder": folder, "timestamp": ts}
    if public_id:
        sign_params["public_id"] = public_id
    signature = sign_cloudinary_params(sign_params, api_secret)

    resource_type = "image" if (mime_type or "").lower().startswith("image/") else "raw"
    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/{resource_type}/upload"
    form_data = {
        **sign_params,
        "api_key": api_key,
        "signature": signature,
    }
    try:
        resp = requests.post(
            url,
            data=form_data,
            files={"file": (filename or "upload.bin", raw_bytes, mime_type or "application/octet-stream")},
            timeout=20,
        )
        if not resp.ok:
            logging.warning("Cloudinary upload failed (%s): %s", resp.status_code, resp.text[:200])
            return None
        data = resp.json()
        secure_url = str(data.get("secure_url") or data.get("url") or "").strip()
        if not secure_url:
            return None
        return {
            "url": secure_url,
            "public_id": str(data.get("public_id") or ""),
            "bytes": int(data.get("bytes") or len(raw_bytes)),
            "provider": "cloudinary",
        }
    except Exception as exc:
        logging.warning("Cloudinary upload error: %s", exc)
        return None


def download_url_bytes(url: str, *, timeout: int = 15) -> bytes | None:
    """Fetch stored file bytes back from a Cloudinary URL (used after Space restarts)."""
    clean = (url or "").strip()
    if not clean.startswith(("https://", "http://")):
        return None
    try:
        resp = requests.get(clean, timeout=timeout)
        if resp.ok and resp.content:
            return resp.content
    except Exception as exc:
        logging.debug("Cloudinary download error: %s", exc)
    return None
