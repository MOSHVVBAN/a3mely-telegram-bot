"""Fast playable media URL resolver & executor for A3MELY Normal Voice Call.

Resolves any audio/video/recitation/song/lecture request into a direct playable
URL in ~250-400ms and launches it on the user's online PC, Phone, or Browser.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

logger = logging.getLogger("a3mely.voice_call_media")

_YT_VIDEO_ID_RE = re.compile(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _fetch_first_youtube_watch_url_sync(query: str, timeout: float = 4.0) -> str:
    """Resolve the first playable YouTube `watch?v=...` URL via Innertube API (immune to cloud consent walls)."""
    import json

    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    # Tier 1: YouTube Innertube JSON API (~200-500ms, never blocked by EU/cloud consent page)
    try:
        payload = json.dumps({
            "context": {"client": {"clientName": "WEB", "clientVersion": "2.20240726.00.00", "hl": "ar", "gl": "EG"}},
            "query": query,
        }).encode("utf-8")
        api_req = Request(
            "https://www.youtube.com/youtubei/v1/search?prettyPrint=false",
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": _UA},
        )
        with urlopen(api_req, timeout=timeout) as resp:
            raw = resp.read(320_000).decode("utf-8", errors="ignore")
        match = _YT_VIDEO_ID_RE.search(raw)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
    except Exception as exc:
        logger.debug("voice_call youtube innertube fallback: %s", exc)

    # Tier 2: HTML search with CONSENT cookie bypass
    try:
        req = Request(
            search_url,
            headers={
                "User-Agent": _UA,
                "Accept-Language": "ar,en;q=0.9",
                "Cookie": "CONSENT=YES+cb; SOCS=CAI",
            },
        )
        with urlopen(req, timeout=timeout) as resp:
            html = resp.read(350_000).decode("utf-8", errors="ignore")
        match = _YT_VIDEO_ID_RE.search(html)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
    except Exception as exc:
        logger.debug("voice_call youtube html fallback: %s", exc)
    return search_url


async def resolve_playable_media_url(query: str, platform: str = "youtube") -> tuple[str, str]:
    """Return `(direct_url, label)` for any spoken media/audio/video query."""
    clean = (query or "").strip()[:160]
    if not clean:
        return "", ""
    plat = (platform or "youtube").strip().lower()
    if plat == "spotify":
        return f"https://open.spotify.com/search/{quote_plus(clean)}", f"Spotify: {clean[:34]}"
    if plat in ("soundcloud", "sound_cloud"):
        return f"https://soundcloud.com/search?q={quote_plus(clean)}", f"SoundCloud: {clean[:34]}"

    url = await asyncio.to_thread(_fetch_first_youtube_watch_url_sync, clean, 3.5)
    return url, clean[:42]


async def exec_play_media(
    user_id: int, args: dict[str, Any], *, is_desktop: bool = False
) -> tuple[dict[str, Any] | None, str]:
    """Resolve and launch playable media on the user's online PC (specific browser if requested), Phone, or Browser."""
    query = str(args.get("query") or args.get("title") or "").strip()
    platform = str(args.get("platform") or "youtube").strip().lower()
    target = str(args.get("target") or "auto").strip().lower()
    browser = str(args.get("browser") or "").strip()
    if not query:
        return None, "حدد اسم الفيديو أو الصوت المطلوب تشغيله."

    url, label = await resolve_playable_media_url(query, platform=platform)
    if not url:
        return None, "تعذر تجهيز رابط التشغيل."

    if is_desktop and target in ("auto", "pc", "browser"):
        pc_params: dict[str, Any] = {"url": url}
        if browser:
            pc_params["browser"] = browser
        br_txt = f" في {browser}" if browser else ""
        return (
            {
                "type": "call_action",
                "action": "pc_local_exec",
                "pc_action": "web_open",
                "params": pc_params,
                "label": f"تشغيل: {label}{br_txt}",
            },
            f"تمام، شغّلتلك {label}{br_txt} على الكمبيوتر.",
        )

    if target == "browser":
        return (
            {"type": "call_action", "action": "open_url", "url": url, "label": f"تشغيل: {label}"},
            f"تمام، شغّلتلك {label} في المتصفح.",
        )

    from pc.device_orchestrator import choose_best_device

    choice = await choose_best_device(user_id, "web_open", preferred=target, hint=url)
    chosen = choice.get("chosen", "none")

    if chosen in ("pc", "both") and (choice.get("pc_online") or choice.get("pc_paired")):
        from pc.pc_bridge import send_command_to_pc

        params: dict[str, Any] = {"url": url}
        if browser:
            params["browser"] = browser
        ok, _, _ = await send_command_to_pc(user_id, "web_open", params, timeout_sec=10.0)
        if ok:
            br_txt = f" في {browser}" if browser else ""
            return (
                {"type": "call_action", "action": "badge", "url": url, "label": f"تشغيل: {label}{br_txt}"},
                f"تمام، شغّلتلك {label}{br_txt} على الكمبيوتر.",
            )

    if chosen in ("phone", "both") and choice.get("phone_online"):
        from phone.android_bridge import send_command_to_phone

        ok, _ = await send_command_to_phone(user_id, "open_url", {"url": url}, timeout_sec=10.0)
        if ok:
            return (
                {"type": "call_action", "action": "badge", "url": url, "label": f"تشغيل: {label} (الموبايل)"},
                f"تمام، شغّلتلك {label} على الموبايل.",
            )

    # Fallback: open directly in the active browser tab
    return (
        {"type": "call_action", "action": "open_url", "url": url, "label": f"تشغيل: {label}"},
        f"تمام، شغّلتلك {label}.",
    )
