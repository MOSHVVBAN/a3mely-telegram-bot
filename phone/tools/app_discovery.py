"""Universal Installed-App Discovery & Per-User App Preference Memory (v52.0).

Discovers REAL apps installed on the user's Android phone for ANY category
(notes, music, browser, email, maps, calendar, chat, pdf, video, files, shopping)
or free-text app name query — automatically picking a single match, remembering
the user's preferred app per category, or returning a clean selection list when
multiple installed apps match!
"""
from __future__ import annotations

import json
import re
import time

from core.db import get_db
from knowledge.text_utils import normalize_text

# Canonical category keywords (used for both generic-request detection & legacy APK <52 filtering)
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "notes": (
        "note", "notes", "keep", "memo", "notepad", "colornote", "notion",
        "onenote", "evernote", "obsidian", "simplenote",
        "ملاحظ", "مفكر", "نوت", "نوته", "نوتس",
    ),
    "music": (
        "spotify", "anghami", "music", "soundcloud", "deezer", "tidal",
        "audio", "موسيقي", "اغاني", "انغامي", "سبوتيفاي",
    ),
    "browser": (
        "chrome", "firefox", "opera", "brave", "edge", "sbrowser",
        "samsung internet", "duckduckgo", "browser", "متصفح", "كروم",
    ),
    "email": (
        "gmail", "outlook", "mail", "email", "proton", "yahoo", "بريد", "ايميل",
    ),
    "maps": (
        "maps", "waze", "uber", "careem", "indrive", "navigation", "خرائط", "خرايط",
    ),
    "calendar": (
        "calendar", "agenda", "schedule", "تقويم", "التقويم",
    ),
    "chat": (
        "whatsapp", "telegram", "messenger", "signal", "viber", "discord",
        "slack", "teams", "messages", "واتساب", "تليجرام", "رسائل", "ماسنجر",
    ),
    "pdf": (
        "pdf", "adobe", "acrobat", "wps", "office", "word", "docs", "drive",
        "reader", "xodo", "camscanner", "مستند", "قارئ",
    ),
    "video": (
        "youtube", "vlc", "mxplayer", "netflix", "shahid", "watchit", "فيديو", "يوتيوب",
    ),
    "files": (
        "files", "myfiles", "filemanager", "zarchiver", "explorer", "ملفات", "مدير الملفات",
    ),
    "shopping": (
        "amazon", "noon", "jumia", "talabat", "breadfast", "instashop", "امازون", "نون", "جوميا", "طلبات",
    ),
}

# Generic category phrases (when user asks for a category rather than a specific brand)
_GENERIC_TARGET_TO_CATEGORY: dict[str, str] = {
    "ملاحظات": "notes",
    "الملاحظات": "notes",
    "نوته": "notes",
    "نوتة": "notes",
    "نوت": "notes",
    "نوتس": "notes",
    "النوت": "notes",
    "النوته": "notes",
    "مفكره": "notes",
    "المفكره": "notes",
    "notes": "notes",
    "notepad": "notes",
    "موسيقي": "music",
    "الموسيقي": "music",
    "اغاني": "music",
    "الاغاني": "music",
    "music": "music",
    "متصفح": "browser",
    "المتصفح": "browser",
    "browser": "browser",
    "بريد": "email",
    "البريد": "email",
    "ايميل": "email",
    "الايميل": "email",
    "email": "email",
    "mail": "email",
    "خرائط": "maps",
    "خرايط": "maps",
    "الخرائط": "maps",
    "تقويم": "calendar",
    "التقويم": "calendar",
    "calendar": "calendar",
    "pdf": "pdf",
    "قارئ pdf": "pdf",
    "ملفات": "files",
    "الملفات": "files",
    "مدير الملفات": "files",
    "files": "files",
    "فيديو": "video",
    "الفيديو": "video",
}

_LIST_LINE_RE = re.compile(r"^[•\-\*]\s*(.+?)\s*\(([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)\)\s*$")


async def init_app_preferences_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_app_preferences (
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            app_label TEXT NOT NULL,
            package_name TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (user_id, category)
        )
        """
    )
    await db.commit()


async def get_preferred_app(user_id: int, category: str) -> dict | None:
    cat = normalize_category(category)
    if not cat:
        return None
    await init_app_preferences_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT category, app_label, package_name FROM user_app_preferences WHERE user_id = ? AND category = ?",
            (user_id, cat),
        )
    ).fetchone()
    if not row:
        return None
    return {"category": row["category"], "label": row["app_label"], "package": row["package_name"]}


async def set_preferred_app(user_id: int, category: str, app_label: str, package_name: str) -> None:
    cat = normalize_category(category)
    pkg = (package_name or "").strip()
    lbl = (app_label or pkg).strip()
    if not cat or not pkg:
        return
    await init_app_preferences_table()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_app_preferences (user_id, category, app_label, package_name, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, category) DO UPDATE SET
            app_label = excluded.app_label,
            package_name = excluded.package_name,
            updated_at = excluded.updated_at
        """,
        (user_id, cat, lbl, pkg, int(time.time())),
    )
    await db.commit()


def normalize_category(raw: str) -> str:
    norm = normalize_text(raw or "")
    if not norm:
        return ""
    if norm in CATEGORY_KEYWORDS:
        return norm
    if norm in _GENERIC_TARGET_TO_CATEGORY:
        return _GENERIC_TARGET_TO_CATEGORY[norm]
    for alias, cat in _GENERIC_TARGET_TO_CATEGORY.items():
        if norm == normalize_text(alias):
            return cat
    return norm if norm in CATEGORY_KEYWORDS else ""


def detect_generic_app_category(target_text: str) -> str:
    """Return canonical category if `target_text` refers to a generic app category rather than a specific brand."""
    norm = normalize_text(target_text or "")
    norm = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|اب)\s+", "", norm).strip()
    if not norm:
        return ""
    if norm in _GENERIC_TARGET_TO_CATEGORY:
        return _GENERIC_TARGET_TO_CATEGORY[norm]
    for alias, cat in _GENERIC_TARGET_TO_CATEGORY.items():
        if norm == normalize_text(alias):
            return cat
    return ""


def parse_apps_response(raw_msg: str) -> list[dict[str, str]]:
    """Parse either v52 `APPS_JSON:{...}` payload OR legacy `• Label (com.pkg)` lines."""
    text = (raw_msg or "").strip()
    if not text:
        return []
    if "APPS_JSON:" in text:
        first_line = text.split("APPS_JSON:", 1)[1].splitlines()[0].strip()
        try:
            data = json.loads(first_line)
            apps = data.get("apps") or []
            out: list[dict[str, str]] = []
            seen: set[str] = set()
            for item in apps:
                pkg = str(item.get("package") or "").strip()
                lbl = str(item.get("label") or pkg).strip()
                if pkg and pkg not in seen and pkg != "ai.vora.a3mely":
                    seen.add(pkg)
                    out.append({"label": lbl, "package": pkg})
            return out
        except Exception:
            pass

    out = []
    seen = set()
    for line in text.splitlines():
        m = _LIST_LINE_RE.match(line.strip())
        if not m:
            continue
        lbl, pkg = m.group(1).strip(), m.group(2).strip()
        if pkg and pkg not in seen and pkg != "ai.vora.a3mely":
            seen.add(pkg)
            out.append({"label": lbl, "package": pkg})
    return out


def filter_apps_locally(apps: list[dict[str, str]], category: str = "", query: str = "") -> list[dict[str, str]]:
    """Client-side filter used when falling back to legacy `list_apps` on APK < 52."""
    cat = normalize_category(category)
    q_norm = normalize_text(query or "")
    q_compact = q_norm.replace(" ", "")
    kws = CATEGORY_KEYWORDS.get(cat, ())

    matched: list[dict[str, str]] = []
    for app in apps:
        lbl_norm = normalize_text(app.get("label", ""))
        lbl_compact = lbl_norm.replace(" ", "")
        pkg_low = (app.get("package") or "").lower()
        if q_norm:
            if q_norm in lbl_norm or q_compact in lbl_compact or q_compact in pkg_low:
                matched.append(app)
        elif kws:
            if any(kw in lbl_norm or kw in lbl_compact or kw in pkg_low for kw in kws):
                matched.append(app)
        else:
            matched.append(app)
    return matched


async def discover_phone_apps_for_task(
    user_id: int,
    category: str = "",
    query: str = "",
    respect_saved_preference: bool = True,
    force_refresh: bool = False,
) -> dict:
    """Discover real installed apps on the user's phone for `category` or `query`.

    Uses instant SQLite cache (`phone_installed_apps_cache`, 6h TTL) before hitting Firebase,
    auto-invalidating on APK upgrade or `force_refresh=True`.

    Returns a dict:
      - `status`: 'no_device' | 'offline' | 'none' | 'preferred' | 'single' | 'multiple'
      - `apps`: list[{'label': str, 'package': str}]
      - `chosen`: dict | None (set when status in ('preferred', 'single'))
      - `from_cache`: bool
      - `message`: human-readable Arabic summary (or CHOOSE_APP_REQUIRED prompt)
    """
    import phone.android_tools as _at
    from phone.tools.app_cache import get_cached_apps, set_cached_apps

    dev = await _at.get_paired_device(user_id)
    if not dev:
        return {
            "status": "no_device",
            "apps": [],
            "chosen": None,
            "from_cache": False,
            "message": "📱 مفيش موبايل مربوط حالياً عشان أفحص التطبيقات المثبتة عليه.",
        }

    cat = normalize_category(category)
    q = (query or "").strip()
    dev_ver = int(dev.get("app_version") or 0)
    cache_key = f"cat:{cat}" if (cat and not q) else ("all" if (not cat and not q) else "")

    apps: list[dict[str, str]] | None = None
    from_cache = False

    if not force_refresh:
        if cache_key:
            apps = await get_cached_apps(user_id, cache_key, device_ver=dev_ver)
            if apps is not None:
                from_cache = True
        if apps is None:
            all_cached = await get_cached_apps(user_id, "all", device_ver=dev_ver)
            if all_cached is not None:
                apps = filter_apps_locally(all_cached, category=cat, query=q)
                from_cache = True

    if apps is None:
        # Try v52 `find_apps` first; gracefully fall back to `list_apps` on legacy APKs (<52)
        if dev_ver == 0 or dev_ver >= 52:
            ok, raw = await _at.send_command_to_phone(
                user_id,
                "find_apps",
                {"category": cat, "query": q, "limit": 25},
                timeout_sec=12.0,
            )
            if ok:
                apps = parse_apps_response(raw)
                if cache_key:
                    await set_cached_apps(user_id, cache_key, apps, device_ver=dev_ver)
            elif "أمر غير معروف" in (raw or ""):
                ok2, raw2 = await _at.send_command_to_phone(user_id, "list_apps", {}, timeout_sec=12.0)
                if not ok2:
                    return {"status": "offline", "apps": [], "chosen": None, "from_cache": False, "message": raw2}
                all_parsed = parse_apps_response(raw2)
                await set_cached_apps(user_id, "all", all_parsed, device_ver=dev_ver)
                apps = filter_apps_locally(all_parsed, category=cat, query=q)
            else:
                return {"status": "offline", "apps": [], "chosen": None, "from_cache": False, "message": raw}
        else:
            ok2, raw2 = await _at.send_command_to_phone(user_id, "list_apps", {}, timeout_sec=12.0)
            if not ok2:
                return {"status": "offline", "apps": [], "chosen": None, "from_cache": False, "message": raw2}
            all_parsed = parse_apps_response(raw2)
            await set_cached_apps(user_id, "all", all_parsed, device_ver=dev_ver)
            apps = filter_apps_locally(all_parsed, category=cat, query=q)

    if not apps:
        target_desc = q or cat or "المهمة دي"
        return {
            "status": "none",
            "apps": [],
            "chosen": None,
            "from_cache": from_cache,
            "message": f"ملقتش تطبيق مناسب مثبت على موبايلك لـ «{target_desc}». تحب أفتحلك متجر Google Play عشان تختار وتحمّل واحد؟",
        }

    # Exact single match -> auto-select immediately!
    if len(apps) == 1:
        chosen = apps[0]
        return {
            "status": "single",
            "apps": apps,
            "chosen": chosen,
            "from_cache": from_cache,
            "message": f"لقيت تطبيق واحد مناسب مثبت على موبايلك: {chosen['label']} ({chosen['package']}).",
        }

    # Multiple matches: if a saved preference exists for this category (and user didn't pass a different query)
    if respect_saved_preference and cat and not q:
        pref = await get_preferred_app(user_id, cat)
        if pref:
            for item in apps:
                if item["package"] == pref["package"]:
                    return {
                        "status": "preferred",
                        "apps": apps,
                        "chosen": item,
                        "from_cache": from_cache,
                        "message": f"تطبيقك المفضل لـ {cat}: {item['label']} ({item['package']}).",
                    }

    # Multiple matches & no saved choice -> ask the user to choose!
    lines = [f"{idx}. {a['label']}" for idx, a in enumerate(apps[:8], 1)]
    return {
        "status": "multiple",
        "apps": apps,
        "chosen": None,
        "from_cache": from_cache,
        "message": (
            "CHOOSE_APP_REQUIRED: لقيت أكتر من تطبيق مناسب مثبت على موبايلك:\n"
            + "\n".join(lines)
            + "\nقولي تحب أستخدم أنهي واحد فيهم؟ (وهحفظ اختيارك للمرات الجاية تلقائياً)"
        ),
    }
