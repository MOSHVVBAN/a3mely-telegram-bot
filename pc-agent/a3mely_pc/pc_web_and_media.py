"""Windows Web Browser Opener, Resilient Page Reader, Media Keys, Open Windows & Safe Local Notes."""
from __future__ import annotations

import ctypes
import html as html_lib
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from a3mely_pc.http_client import _ssl_context
from a3mely_pc.win_net import find_system_curl
from a3mely_pc.workspace_rag import resolve_safe_path

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Standard Win32 user-mode Virtual-Key codes for media & volume (NO keyboard hooks!)
_MEDIA_VK_MAP: dict[str, int] = {
    "volume_mute": 0xAD,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "vol_down": 0xAE,
    "volume_up": 0xAF,
    "vol_up": 0xAF,
    "next": 0xB0,
    "next_track": 0xB0,
    "prev": 0xB1,
    "prev_track": 0xB1,
    "stop": 0xB2,
    "play_pause": 0xB3,
    "pause": 0xB3,
    "play": 0xB3,
}


def validate_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("الرابط غير صالح.")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw) and not raw.lower().startswith(("http://", "https://")):
        raise ValueError("بروتوكول الرابط غير مسموح به.")
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("الرابط غير صالح.")
    return raw


def open_url_in_pc_browser(url: str, browser: str = "") -> tuple[bool, str, dict[str, Any]]:
    """Open a webpage visibly in the requested PC browser (Chrome/Brave/Edge) or default."""
    from a3mely_pc.browser_launcher import open_url_in_specific_browser

    safe_url = validate_http_url(url)
    return open_url_in_specific_browser(safe_url, browser=browser)


def fetch_webpage_html(url: str, timeout: float = 12.0) -> tuple[str, str]:
    """Fetch HTML using the PC's real local IP + persistent disk cookie jar with curl.exe Schannel fallback."""
    from a3mely_pc.pc_edge_session import (
        get_cookie_jar_path,
        load_persistent_cookie_jar,
        save_persistent_cookie_jar,
    )

    safe_url = validate_http_url(url)
    headers = {"User-Agent": _BROWSER_UA, "Accept-Language": "ar,en-US;q=0.9,en;q=0.8"}
    jar = load_persistent_cookie_jar()

    import urllib.error

    for ctx in (_ssl_context("os"), _ssl_context("certifi")):
        if ctx is None:
            continue
        try:
            opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar),
                urllib.request.HTTPSHandler(context=ctx),
            )
            req = urllib.request.Request(safe_url, headers=headers)
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read(1_500_000)
                final_url = resp.geturl() or safe_url
                save_persistent_cookie_jar(jar)
                return raw.decode("utf-8", errors="replace"), final_url
        except urllib.error.HTTPError as http_err:
            try:
                err_body = http_err.read(500_000).decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            if http_err.code in (403, 429, 503) and err_body:
                return err_body, (http_err.geturl() or safe_url)
            continue
        except Exception:
            continue

    curl_exe = find_system_curl()
    if curl_exe:
        try:
            cookie_file = str(get_cookie_jar_path())
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                [
                    curl_exe, "-sS", "-L", "-4", "--ssl-no-revoke",
                    "-b", cookie_file, "-c", cookie_file,
                    "--max-time", str(int(timeout)),
                    "-A", _BROWSER_UA,
                    safe_url,
                ],
                capture_output=True,
                timeout=timeout + 4,
                creationflags=flags,
            )
            if res.returncode == 0 and res.stdout:
                return res.stdout.decode("utf-8", errors="replace"), safe_url
        except Exception:
            pass

    raise OSError("تعذر تحميل الصفحة من شبكة الكمبيوتر.")


class _StructuredHtmlExtractor(HTMLParser):
    """Lightweight stdlib DOM extractor matching Android WebView's TEXT/LINKS/FORM_FIELDS/BUTTONS format."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_a_href = ""
        self._a_text: list[str] = []
        self._in_button = False
        self._btn_text: list[str] = []

        self.title_parts: list[str] = []
        self.text_chunks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.form_fields: list[str] = []
        self.buttons: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:", "#")):
                self._in_a_href = urllib.parse.urljoin(self.base_url, href)
                self._a_text = []
        elif t in ("input", "textarea", "select"):
            itype = attr_map.get("type", "text").lower()
            if itype == "hidden":
                return
            name = attr_map.get("name") or attr_map.get("id") or ""
            placeholder = attr_map.get("placeholder") or attr_map.get("aria-label") or ""
            sel = f'{t}[name="{name}"]' if attr_map.get("name") else (f"#{attr_map['id']}" if attr_map.get("id") else t)
            if itype in ("submit", "button"):
                val = attr_map.get("value") or placeholder or "Submit"
                self.buttons.append(val[:60])
            else:
                self.form_fields.append(f"[{sel}] ({itype}) {placeholder}".strip())
        elif t == "button":
            self._in_button = True
            self._btn_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t == "title":
            self._in_title = False
        elif t == "a" and self._in_a_href:
            label = re.sub(r"\s+", " ", " ".join(self._a_text)).strip()
            if label and len(label) >= 2:
                self.links.append((label[:100], self._in_a_href))
            self._in_a_href = ""
            self._a_text = []
        elif t == "button" and self._in_button:
            label = re.sub(r"\s+", " ", " ".join(self._btn_text)).strip()
            if label:
                self.buttons.append(label[:60])
            self._in_button = False
            self._btn_text = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        clean = re.sub(r"\s+", " ", data).strip()
        if not clean:
            return
        if self._in_title:
            self.title_parts.append(clean)
        elif self._in_a_href:
            self._a_text.append(clean)
            self.text_chunks.append(clean)
        elif self._in_button:
            self._btn_text.append(clean)
        else:
            self.text_chunks.append(clean)


def extract_structured_webpage(html_text: str, base_url: str, max_chars: int = 7000) -> str:
    parser = _StructuredHtmlExtractor(base_url)
    parser.feed(html_text or "")
    title = html_lib.unescape(" ".join(parser.title_parts)).strip()[:160]
    body_text = re.sub(r"\s+", " ", " ".join(parser.text_chunks)).strip()[:max_chars]

    seen_u: set[str] = set()
    uniq_links: list[str] = []
    for lbl, u in parser.links:
        if u not in seen_u:
            seen_u.add(u)
            uniq_links.append(f"{lbl} -> {u}")
        if len(uniq_links) >= 40:
            break

    parts = [f"URL: {base_url}"]
    if title:
        parts.append(f"TITLE: {title}")
    parts.append(f"TEXT:\n{body_text}")
    if parser.form_fields:
        parts.append("FORM_FIELDS:\n" + "\n".join(parser.form_fields[:20]))
    if parser.buttons:
        parts.append("BUTTONS:\n" + "\n".join(dict.fromkeys(parser.buttons[:15])))
    if uniq_links:
        parts.append("LINKS:\n" + "\n".join(uniq_links))
    return "\n\n".join(parts)


def read_webpage_from_pc(url: str, max_chars: int = 7000) -> tuple[bool, str, dict[str, Any]]:
    from a3mely_pc.pc_edge_session import detect_blocking_challenge_html

    raw_html, final_url = fetch_webpage_html(url)
    structured = extract_structured_webpage(raw_html, final_url, max_chars=max_chars)
    is_captcha = detect_blocking_challenge_html(raw_html)
    low_html = (raw_html or "").lower()
    body_match = re.search(r"TEXT:\s*(.*?)(?:\n(?:FORM_FIELDS|BUTTONS|LINKS):|\Z)", structured, re.S)
    body_len = len((body_match.group(1) if body_match else "").strip())
    needs_js = (
        not is_captcha
        and body_len < 60
        and any(m in low_html for m in ('id="root"', "id='root'", 'id="app"', 'id="__next"', 'type="module"', "<script"))
    )
    if is_captcha:
        structured = "CAPTCHA_CHALLENGE_DETECTED\n\n" + structured
    elif needs_js:
        structured = "JS_SPA_REQUIRES_BROWSER\n\n" + structured
    return (
        True,
        "تم رصد تحقق أمني على الصفحة 🛡️" if is_captcha else "تمت قراءة الصفحة من الكمبيوتر بنجاح 🌐",
        {"url": final_url, "content": structured, "captcha_detected": is_captcha, "needs_js": needs_js},
    )


def control_pc_media(action: str, steps: int = 3, level: int | None = None) -> tuple[bool, str, dict[str, Any]]:
    """Control Windows volume (relative or exact 0-100%) & media playback via user-mode VK keys."""
    act = (action or "").strip().lower()
    if sys.platform != "win32":
        return False, "التحكم في صوت الكمبيوتر متاح على Windows فقط.", {}

    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002

    if act == "get_volume":
        from a3mely_pc.win_audio import get_master_volume_pct

        cur = get_master_volume_pct()
        if cur is not None:
            return True, f"صوت الكمبيوتر الحالي هو {cur}%.", {"action": "get_volume", "level": cur}
        return False, "تعذر قراءة نسبة الصوت حالياً.", {}

    if act == "set_volume" and level is not None:
        from a3mely_pc.win_audio import set_master_volume_pct

        pct = max(0, min(100, int(level)))
        if not set_master_volume_pct(pct):
            for _ in range(50):
                user32.keybd_event(0xAE, 0, 0, 0)
                user32.keybd_event(0xAE, 0, KEYEVENTF_KEYUP, 0)
            for _ in range(round(pct / 2)):
                user32.keybd_event(0xAF, 0, 0, 0)
                user32.keybd_event(0xAF, 0, KEYEVENTF_KEYUP, 0)
        return True, f"تم ضبط صوت الكمبيوتر على {pct}%.", {"action": "set_volume", "level": pct}

    vk = _MEDIA_VK_MAP.get(act)
    if vk is None:
        return False, f"أمر صوت/ميديا غير معروف: {act}", {}

    repeat = max(1, min(int(steps or 3), 25)) if act in ("volume_up", "volume_down", "vol_up", "vol_down") else 1
    for _ in range(repeat):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    labels = {
        "volume_up": f"تم رفع صوت الكمبيوتر ({repeat} درجات).",
        "vol_up": f"تم رفع صوت الكمبيوتر ({repeat} درجات).",
        "volume_down": f"تم خفض صوت الكمبيوتر ({repeat} درجات).",
        "vol_down": f"تم خفض صوت الكمبيوتر ({repeat} درجات).",
        "mute": "🔇 تم كتم/تشغيل صوت الكمبيوتر.",
        "volume_mute": "🔇 تم كتم/تشغيل صوت الكمبيوتر.",
        "play_pause": "⏯️ تم تشغيل/إيقاف الميديا على الكمبيوتر.",
        "play": "▶️ تم تشغيل الميديا على الكمبيوتر.",
        "pause": "⏸️ تم إيقاف الميديا مؤقتاً على الكمبيوتر.",
        "next": "⏭️ تم الانتقال للتراك التالي.",
        "next_track": "⏭️ تم الانتقال للتراك التالي.",
        "prev": "⏮️ تم الرجوع للتراك السابق.",
        "prev_track": "⏮️ تم الرجوع للتراك السابق.",
        "stop": "⏹️ تم إيقاف التشغيل.",
    }
    return True, labels.get(act, "✅ تم تنفيذ أمر الميديا."), {"action": act}


def manage_pc_notes(
    workspace_dir: str | Path,
    action: str,
    title: str = "",
    content: str = "",
) -> tuple[bool, str, dict[str, Any]]:
    """Safe sandboxed local notes inside `workspace_dir/A3mely_Notes`."""
    act = (action or "list").strip().lower()
    notes_root = resolve_safe_path(workspace_dir, "A3mely_Notes")
    notes_root.mkdir(parents=True, exist_ok=True)

    if act == "list":
        files = sorted(notes_root.glob("*.txt")) + sorted(notes_root.glob("*.md"))
        notes = [{"title": f.stem, "filename": f.name, "size_bytes": f.stat().st_size} for f in files[:40]]
        return True, "تم عرض ملاحظات الكمبيوتر 📝", {"notes": notes}

    safe_title = re.sub(r'[\\/:*?"<>|]+', "_", (title or "ملاحظة").strip())[:80] or "ملاحظة"
    note_path = resolve_safe_path(notes_root, f"{safe_title}.md")

    if act == "read":
        if not note_path.is_file():
            alt = resolve_safe_path(notes_root, f"{safe_title}.txt")
            note_path = alt if alt.is_file() else note_path
        if not note_path.is_file():
            return False, f"📝 ملقتش ملاحظة باسم «{safe_title}» على الكمبيوتر.", {}
        txt = note_path.read_text(encoding="utf-8", errors="replace")[:6000]
        return True, f"📝 محتوى ملاحظة «{safe_title}»:", {"title": safe_title, "content": txt}

    if act in ("write", "create", "save"):
        note_path.write_text(content, encoding="utf-8")
        return True, f"📝 تم حفظ الملاحظة «{safe_title}» على الكمبيوتر ✅", {"title": safe_title, "path": str(note_path)}

    if act == "append":
        existing = note_path.read_text(encoding="utf-8", errors="replace") if note_path.is_file() else ""
        sep = "\n" if existing and not existing.endswith("\n") else ""
        note_path.write_text(existing + sep + content, encoding="utf-8")
        return True, f"📝 تم إضافة النص لملاحظة «{safe_title}» على الكمبيوتر ✅", {"title": safe_title}

    if act == "delete":
        if note_path.is_file():
            note_path.unlink()
            return True, f"🗑️ تم حذف ملاحظة «{safe_title}» من الكمبيوتر.", {"title": safe_title}
        return False, f"📝 ملقتش ملاحظة باسم «{safe_title}» لحذفها.", {}

    return False, f"أمر ملاحظات غير معروف: {act}", {}


def list_open_windows(limit: int = 25) -> list[str]:
    """List currently visible desktop window titles using safe Win32 EnumWindows."""
    if sys.platform != "win32":
        return []
    titles: list[str] = []
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    t = buf.value.strip()
                    if t and t not in ("Program Manager",) and t not in titles:
                        titles.append(t[:120])
            return len(titles) < limit

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return titles
