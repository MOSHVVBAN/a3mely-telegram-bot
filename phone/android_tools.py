import asyncio
import re
from phone.android_bridge import get_paired_device, send_command_to_phone
from phone.intent_filters import (
    extract_whatsapp_phone_from_chat_cmd,
    has_explicit_app_cue,
    is_non_app_open_target,
)
from core.db import get_db, record_local_brain_hit
from knowledge.text_utils import normalize_text

# Built-in seed dictionary + self-learning `learned_apps` table in SQLite!
_SEED_APPS: dict[str, str] = {
    "بيس": "jp.konami.pesam",
    "بيس موبايل": "jp.konami.pesam",
    "ايفوتبول": "jp.konami.pesam",
    "efootball": "jp.konami.pesam",
    "pes": "jp.konami.pesam",
    "ببجي": "com.tencent.ig",
    "ببجي موبايل": "com.tencent.ig",
    "pubg": "com.tencent.ig",
    "فري فاير": "com.dts.freefireth",
    "free fire": "com.dts.freefireth",
    "روبلوكس": "com.roblox.client",
    "كلاش اوف كلانس": "com.supercell.clashofclans",
    "كلاش رويال": "com.supercell.clashroyale",
    "فيفا": "com.ea.gp.fifamobile",
    "اف سي موبايل": "com.ea.gp.fifamobile",
    "يوتيوب": "com.google.android.youtube",
    "youtube": "com.google.android.youtube",
    "واتساب": "com.whatsapp",
    "واتس": "com.whatsapp",
    "الواتس": "com.whatsapp",
    "الواتساب": "com.whatsapp",
    "whatsapp": "com.whatsapp",
    "تليجرام": "org.telegram.messenger",
    "تيليجرام": "org.telegram.messenger",
    "telegram": "org.telegram.messenger",
    "فيسبوك": "com.facebook.katana",
    "فيس": "com.facebook.katana",
    "facebook": "com.facebook.katana",
    "fb": "com.facebook.katana",
    "ماسنجر": "com.facebook.orca",
    "messenger": "com.facebook.orca",
    "انستجرام": "com.instagram.android",
    "انستا": "com.instagram.android",
    "instagram": "com.instagram.android",
    "تيك توك": "com.zhiliaoapp.musically",
    "تيكتوك": "com.zhiliaoapp.musically",
    "tiktok": "com.zhiliaoapp.musically",
    "سناب": "com.snapchat.android",
    "سناب شات": "com.snapchat.android",
    "snapchat": "com.snapchat.android",
    "تويتر": "com.twitter.android",
    "اكس": "com.twitter.android",
    "twitter": "com.twitter.android",
    "x": "com.twitter.android",
    "لينكد": "com.linkedin.android",
    "لينكدان": "com.linkedin.android",
    "linkedin": "com.linkedin.android",
    "ديسكورد": "com.discord",
    "discord": "com.discord",
    "سبوتيفاي": "com.spotify.music",
    "spotify": "com.spotify.music",
    "انغامي": "com.anghami",
    "anghami": "com.anghami",
    "نتفلكس": "com.netflix.mediaclient",
    "netflix": "com.netflix.mediaclient",
    "خرائط": "com.google.android.apps.maps",
    "خرايط": "com.google.android.apps.maps",
    "خرائط جوجل": "com.google.android.apps.maps",
    "مابس": "com.google.android.apps.maps",
    "maps": "com.google.android.apps.maps",
    "جوجل بلاي": "com.android.vending",
    "المتجر": "com.android.vending",
    "متجر": "com.android.vending",
    "play store": "com.android.vending",
    "انستاباي": "com.egyptianbanks.instapay",
    "instapay": "com.egyptianbanks.instapay",
    "انا فودافون": "com.emeint.android.myservices",
    "طلبات": "com.talabat",
    "talabat": "com.talabat",
    "اوبر": "com.ubercab",
    "uber": "com.ubercab",
    "امازون": "com.amazon.mShop.android.shopping",
    "amazon": "com.amazon.mShop.android.shopping",
    "نون": "com.noon.buyerapp",
    "noon": "com.noon.buyerapp",
    "جوميا": "com.jumia.android",
    "jumia": "com.jumia.android",
    "كاميرا": "ST_CAMERA",
    "الكاميرا": "ST_CAMERA",
    "camera": "ST_CAMERA",
    "الاعدادات": "ST_SETTINGS",
    "اعدادات": "ST_SETTINGS",
    "الضبط": "ST_SETTINGS",
    "ضبط": "ST_SETTINGS",
    "settings": "ST_SETTINGS",
    "جيميل": "com.google.android.gm",
    "gmail": "com.google.android.gm",
    "كروم": "com.android.chrome",
    "chrome": "com.android.chrome",
}


async def init_learned_apps_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS learned_apps (
            alias TEXT PRIMARY KEY,
            package_name TEXT NOT NULL,
            hits INTEGER DEFAULT 1,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for alias, pkg in _SEED_APPS.items():
        await db.execute(
            "INSERT OR IGNORE INTO learned_apps (alias, package_name, hits) VALUES (?, ?, 5)",
            (normalize_text(alias), pkg),
        )
    await db.commit()


def _clean_app_lookup_candidates(app_name: str) -> list[str]:
    base = normalize_text(app_name)
    base = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|اسمه|اسمها|باسم)\s+", "", base).strip()
    cands = [base] if base else []
    if base.startswith("ال") and len(base) >= 4 and " " not in base:
        cands.append(base[2:])
    return cands


async def resolve_app_package(app_name: str) -> str | None:
    cands = _clean_app_lookup_candidates(app_name)
    for cand in cands:
        if cand in _SEED_APPS:
            return _SEED_APPS[cand]
    db = await get_db()
    for cand in cands:
        row = await (
            await db.execute("SELECT package_name FROM learned_apps WHERE alias = ?", (cand,))
        ).fetchone()
        if row:
            await db.execute("UPDATE learned_apps SET hits = hits + 1 WHERE alias = ?", (cand,))
            await db.commit()
            return row["package_name"]
    return None


async def _find_saved_contact_phone(user_id: int, person_query: str) -> str | None:
    """Look up a saved phone number for a person name inside the user's personal memories."""
    from core.db import get_memories

    q = normalize_text(person_query)
    if len(q) < 2:
        return None
    phone_re = re.compile(r"(\+?\d[\d\s\-]{8,15}\d)")
    for mem in await get_memories(user_id):
        fact = str(mem.get("fact") or "")
        if q in normalize_text(fact):
            m_ph = phone_re.search(fact)
            if m_ph:
                return re.sub(r"[^\d+]", "", m_ph.group(1))
    return None


_SOCIAL_ANTI_BAN_DOMAINS = (
    "facebook.com", "fb.com", "messenger.com", "instagram.com",
    "tiktok.com", "twitter.com", "x.com", "snapchat.com",
)

# Universal login URL map for freelance, job, study & everyday websites (Arabic normalized + English)
_KNOWN_SITE_LOGIN_URLS: dict[str, tuple[str, str]] = {
    "فايفر": ("Fiverr", "https://www.fiverr.com/login"),
    "fiverr": ("Fiverr", "https://www.fiverr.com/login"),
    "اب وورك": ("Upwork", "https://www.upwork.com/ab/account-security/login"),
    "ابورك": ("Upwork", "https://www.upwork.com/ab/account-security/login"),
    "اب ورك": ("Upwork", "https://www.upwork.com/ab/account-security/login"),
    "upwork": ("Upwork", "https://www.upwork.com/ab/account-security/login"),
    "مستقل": ("مستقل (Mostaql)", "https://mostaql.com/login"),
    "mostaql": ("مستقل (Mostaql)", "https://mostaql.com/login"),
    "خمسات": ("خمسات (Khamsat)", "https://khamsat.com/login"),
    "khamsat": ("خمسات (Khamsat)", "https://khamsat.com/login"),
    "فريلانسر": ("Freelancer", "https://www.freelancer.com/login"),
    "freelancer": ("Freelancer", "https://www.freelancer.com/login"),
    "كفيل": ("كفيل (Kafiil)", "https://kafiil.com/login"),
    "kafiil": ("كفيل (Kafiil)", "https://kafiil.com/login"),
    "نفذلي": ("نفذلي (Nafezly)", "https://nafezly.com/login"),
    "nafezly": ("نفذلي (Nafezly)", "https://nafezly.com/login"),
    "بحر": ("بحر (Bahr)", "https://bahr.sa/login"),
    "bahr": ("بحر (Bahr)", "https://bahr.sa/login"),
    "وظف": ("وظف (Wuzzuf)", "https://wuzzuf.net/login"),
    "ووظف": ("وظف (Wuzzuf)", "https://wuzzuf.net/login"),
    "wuzzuf": ("وظف (Wuzzuf)", "https://wuzzuf.net/login"),
    "لينكد ان": ("LinkedIn", "https://www.linkedin.com/login"),
    "لينكدان": ("LinkedIn", "https://www.linkedin.com/login"),
    "لينكد": ("LinkedIn", "https://www.linkedin.com/login"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/login"),
    "بيت": ("Bayt", "https://www.bayt.com/en/login/"),
    "بيت كوم": ("Bayt", "https://www.bayt.com/en/login/"),
    "bayt": ("Bayt", "https://www.bayt.com/en/login/"),
    "انديد": ("Indeed", "https://secure.indeed.com/auth"),
    "indeed": ("Indeed", "https://secure.indeed.com/auth"),
    "فرصنا": ("فرصنا (Forasna)", "https://forasna.com/login"),
    "forasna": ("فرصنا (Forasna)", "https://forasna.com/login"),
    "بيبول بير اور": ("PeoplePerHour", "https://www.peopleperhour.com/site/login"),
    "peopleperhour": ("PeoplePerHour", "https://www.peopleperhour.com/site/login"),
    "جورو": ("Guru", "https://www.guru.com/login.aspx"),
    "guru": ("Guru", "https://www.guru.com/login.aspx"),
    "وركانا": ("Workana", "https://www.workana.com/login"),
    "workana": ("Workana", "https://www.workana.com/login"),
    "جيت هاب": ("GitHub", "https://github.com/login"),
    "جيتهاب": ("GitHub", "https://github.com/login"),
    "github": ("GitHub", "https://github.com/login"),
    "كانفا": ("Canva", "https://www.canva.com/login"),
    "canva": ("Canva", "https://www.canva.com/login"),
    "نوشن": ("Notion", "https://www.notion.so/login"),
    "notion": ("Notion", "https://www.notion.so/login"),
    "يوديمي": ("Udemy", "https://www.udemy.com/join/login-popup/"),
    "udemy": ("Udemy", "https://www.udemy.com/join/login-popup/"),
    "كورسيرا": ("Coursera", "https://www.coursera.org/?authMode=login"),
    "coursera": ("Coursera", "https://www.coursera.org/?authMode=login"),
    "فيجما": ("Figma", "https://www.figma.com/login"),
    "figma": ("Figma", "https://www.figma.com/login"),
}

_DOMAIN_OR_URL_RE = re.compile(
    r"(https?://[^\s<>\"']+|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|net|org|io|sa|eg|co|ai|app|dev|edu|gov|me|gg)(?:/[^\s<>\"']*)?)",
    re.IGNORECASE,
)


def resolve_website_login_url(site_query: str) -> tuple[str, str] | None:
    """Resolve ANY Arabic/English site name, bare domain, or full URL to `(label, login_url)`."""
    raw = (site_query or "").strip()
    if not raw:
        return None

    # 1. Explicit full URL or bare domain
    m_url = _DOMAIN_OR_URL_RE.search(raw)
    if m_url:
        found = m_url.group(1).rstrip(".,;:!)")
        full_url = found if found.lower().startswith(("http://", "https://")) else f"https://{found}"
        low_full = full_url.lower()
        # If user wrote just bare homepage of a known platform (e.g. fiverr.com), jump straight to its login page
        for key, (lbl, login_u) in _KNOWN_SITE_LOGIN_URLS.items():
            if key.isascii() and f"{key}." in low_full and low_full.rstrip("/").count("/") <= 2:
                return lbl, login_u
        host = re.sub(r"^https?://(?:www\.)?", "", full_url, flags=re.IGNORECASE).split("/", 1)[0]
        return host, full_url

    # 2. Known Arabic / English website alias (longest key match first)
    norm_q = normalize_text(raw)
    norm_q = re.sub(r"^(?:موقع|منصه|حسابي\s+(?:في|ف|علي|ع)|حساب\s+|تطبيق|برنامج)\s+", "", norm_q).strip()
    norm_q = re.sub(r"^ال", "", norm_q).strip()
    if norm_q in _KNOWN_SITE_LOGIN_URLS:
        return _KNOWN_SITE_LOGIN_URLS[norm_q]
    for key in sorted(_KNOWN_SITE_LOGIN_URLS.keys(), key=len, reverse=True):
        if len(key) >= 3 and re.search(rf"(?:^|\s){re.escape(key)}(?:$|\s)", norm_q):
            return _KNOWN_SITE_LOGIN_URLS[key]
    return None


async def _find_saved_social_profile_url(
    user_id: int, person_query: str, domains: tuple[str, ...]
) -> str | None:
    """Look up a saved direct social profile URL for a person in the user's personal memories."""
    from core.db import get_memories

    q = normalize_text(person_query)
    if len(q) < 2:
        return None
    url_re = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
    for mem in await get_memories(user_id):
        fact = str(mem.get("fact") or "")
        if q in normalize_text(fact):
            for match in url_re.findall(fact):
                low = match.lower()
                if any(dom in low for dom in domains):
                    return match.rstrip(".,;:!)")
    return None


async def save_learned_app(alias: str, package_name: str) -> None:
    """Self-learn a new Arabic/slang app alias -> Android package ID permanently!"""
    norm_alias = normalize_text(alias)
    pkg = package_name.strip()
    if len(norm_alias) < 2 or "." not in pkg or " " in pkg:
        return
    db = await get_db()
    await db.execute(
        """
        INSERT INTO learned_apps (alias, package_name, hits)
        VALUES (?, ?, 1)
        ON CONFLICT(alias) DO UPDATE SET
            package_name = excluded.package_name,
            hits = learned_apps.hits + 1,
            updated_at = CURRENT_TIMESTAMP
        """,
        (norm_alias, pkg),
    )
    await db.commit()


async def try_local_android_command(user_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    """Zero-API ($0) local parser for Android hardware, Play Store updates, and self-learned apps."""
    # 1. Smart Secretary / Focus Mode ($0 API!)
    if norm in ("وضع السكرتير", "شغل وضع السكرتير", "شغل السكرتير", "فعل وضع السكرتير", "ابدا وضع السكرتير"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": True})
        return f"🛡️ {msg}"

    if norm in ("اقفل وضع السكرتير", "وقف وضع السكرتير", "انهي وضع السكرتير", "ملخص السكرتير", "ايه اللي فاتني"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": False})
        return f"📋 {msg}"

    # 1b. Lock / Unlock Phone Screen & Cancel Study/Focus Mode
    _UNLOCK_PHRASES = (
        "فك قفل الموبايل", "الغاء قفل الموبايل", "افتح قفل الموبايل", "unlock phone",
        "افتح الموبايل", "افتح الفون", "افتح التليفون", "افتح الشاشه", "افتح الشاشة",
        "فك الموبايل", "فك الفون", "فك التليفون", "فك القفل", "الغاء القفل", "فك قفل الفون",
        "اقفل وضع المذاكره", "اقفل وضع المذاكرة", "وقف وضع المذاكره", "وقف وضع المذاكرة",
        "الغاء وضع المذاكره", "الغاء وضع المذاكرة", "انهي وضع المذاكره", "انهي وضع المذاكرة",
        "اقفل وضع التركيز", "وقف وضع التركيز", "الغاء وضع التركيز", "unlock",
    )
    if norm in _UNLOCK_PHRASES:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "focus_unlock", {})
        return f"🔓 {msg}"

    m_lock_mins = re.match(
        r"^(?:اقفل|امنع\s+(?:ان\s+)?افتح)\s+(?:شاشه\s+)?(?:الموبايل|الفون)\s+(?:لمده\s+|الا\s+بعد\s+)?(\d+|ربع ساعه|نص ساعه|نصف ساعه|ساعه)(?:\s*(?:دقيقه|دقايق|دقائق|ساعه))?$",
        norm,
    )
    if m_lock_mins:
        raw_t = m_lock_mins.group(1)
        mins = 15 if "ربع" in raw_t else (30 if "نص" in raw_t else (60 if raw_t == "ساعه" else int(raw_t)))
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": max(1, min(mins, 240))})
        return f"🔒 {msg}"

    if norm in ("اقفل شاشه الموبايل", "اقفل الموبايل", "اقفل الفون", "قفل الشاشه", "lock phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "lock_phone", {})
        return f"🔒 {msg}"

    # 1c. Flashlight ON / OFF
    if norm in ("افتح الكشاف", "شغل الكشاف", "نور الكشاف", "افتح الفلاش", "شغل الفلاش", "flashlight on", "torch on"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": True})
        return msg

    if norm in ("اطفي الكشاف", "اقفل الكشاف", "طفي الكشاف", "اقفل الفلاش", "اطفي الفلاش", "flashlight off", "torch off"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "flashlight", {"on": False})
        return msg

    # 2. Sound / Ringer Mode
    if norm in ("اعمل الموبايل صامت", "خلي الموبايل صامت", "موبايل صامت", "اقفل صوت الموبايل", "mute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "silent"})
        return msg

    if norm in ("اعمل الموبايل هزاز", "خلي الموبايل هزاز", "وضع الاهتزاز", "vibrate mode"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "vibrate"})
        return msg

    if norm in ("علي صوت الموبايل", "افتح صوت الموبايل", "خلي الموبايل عام", "صوت عالي", "unmute phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "ringer", {"mode": "normal", "max_volume": True})
        return msg

    # 3. Find My Phone (Ring OR Live GPS Map Pin!)
    if any(k in norm for k in (
        "مكان موبايلي", "موقع موبايلي", "لوكيشن موبايلي", "حددلي موبايلي", "حدد موبايلي",
        "حدد موقع موبايلي", "لوكيشن الموبايل", "موقع الموبايل", "مكان الموبايل",
        "موبايلي فين ع الخريطه", "موبايلي فين علي الخريطه", "فين موبايلي ع الخريطه",
    )):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "locate_phone", {})
        return f"📍 {msg}"

    if norm in ("موبايلي فين", "رن علي موبايلي", "دور علي موبايلي", "الاقي موبايلي ازاي", "find my phone"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "find_phone", {})
        return msg

    # 3b. Programmable Shake Hardware Gesture ($0 API!)
    if norm in ("اقفل هزه الموبايل", "الغي هزه الموبايل", "وقف هزه الموبايل", "اطفي هزه الموبايل"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "off"})
        return f"📳 {msg}"

    m_shake = re.match(
        r"^(?:خلي|برمج|اعمل)\s+هزه الموبايل\s+(?:تشغل|تفتح|تعمل|تنور|علي)?\s*(.+)$",
        norm,
    )
    if m_shake:
        target_act = m_shake.group(1).strip()
        await record_local_brain_hit(today_str)
        if any(w in target_act for w in ("كشاف", "فلاش")):
            _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "flashlight"})
            return f"📳 {msg}"
        if "صامت" in target_act:
            _, msg = await send_command_to_phone(user_id, "shake_config", {"mode": "silent_toggle"})
            return f"📳 {msg}"
        app_clean = re.sub(r"^(?:تطبيق|برنامج|لعبه)\s+", "", target_act).strip()
        pkg = await resolve_app_package(app_clean)
        _, msg = await send_command_to_phone(
            user_id, "shake_config", {"mode": "app", "package": pkg or "", "label": app_clean}
        )
        return f"📳 {msg}"

    if norm in ("بطاريه موبايلي كام", "شحن الموبايل كام", "البطاريه كام", "حاله الموبايل", "حاله موبايلي", "phone battery"):
        await record_local_brain_hit(today_str)
        ok, msg = await send_command_to_phone(user_id, "status", {})
        if ok:
            return msg
        dev = await get_paired_device(user_id)
        if dev and dev["battery_pct"] >= 0:
            return f"آخر قراءة لبطارية ({dev['device_name']}): {dev['battery_pct']}%"
        return msg

    # 4. Update or Install App/Game via Google Play (ONLY if known app OR explicit app/store cue!)
    m_upd = re.match(
        r"^(?:عايزك\s+)?(?:تدخل\s+|ادخل\s+)?(?:حدث|حدثلي|تحديث|نزل|نزلي|ثبت|حمل)\s+(?:لعبه\s+|تطبيق\s+|برنامج\s+)?(?:اسمه\s+|اسمها\s+|باسم\s+)?(.+?)(?:\s+علي الموبايل|\s+في الموبايل)?$",
        norm,
    )
    if m_upd:
        app_query = m_upd.group(1).strip()
        pkg = await resolve_app_package(app_query)
        if (pkg or has_explicit_app_cue(norm)) and not is_non_app_open_target(app_query):
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_phone(
                user_id,
                "play_store_open",
                {"package": pkg or "", "query": app_query},
            )
            return msg

    # 4b. Universal Private Website Login ($0 API — works on Fiverr, Upwork, Mostaql, Khamsat, Kafiil, ANY site/URL!)
    _COMPOUND_AFTER_LOGIN = ("وبعدها", "وبعدين", "ثم", "وانشئ", "واعمل", "وقدم", "ودور", "وابحث", "وهل", "ازاي", "كيف")
    if (
        any(k in norm for k in ("سجل دخول", "تسجيل دخول", "تسجيل الدخول", "سجلني دخول", "سجلني في", "سجلني ف", "ادخل علي حسابي", "ادخل على حسابي", "ادخل حسابي", "login to", "sign in to", "log in to"))
        and not any(c in norm for c in _COMPOUND_AFTER_LOGIN)
    ):
        target_site_raw = re.sub(
            r"^(?:عايزك\s+)?(?:تدخل\s+|ادخل\s+|افتح\s+|افتحلي\s+|اعمل\s+|اعملنا\s+)?(?:تسجيل\s+(?:ال)?دخول|سجل\s+دخول|سجلني\s+دخول|سجلني|ادخل\s+(?:علي|على|ع)?\s*حسابي|login|log\s+in|sign\s+in)\s*(?:في|ف|علي|على|ع|ب|ل|لـ|to|into|on)?\s*",
            "",
            clean_raw.strip(),
            flags=re.IGNORECASE,
        ).strip()
        resolved_login = resolve_website_login_url(target_site_raw or clean_raw)
        if resolved_login:
            site_label, login_url = resolved_login
            await record_local_brain_hit(today_str)
            ok, msg = await send_command_to_phone(
                user_id, "web_login", {"url": login_url}, timeout_sec=20.0
            )
            if ok:
                login_reply = (
                    f"🔐 فتحتلك صفحة تسجيل الدخول الخاصة بـ {site_label} مباشرة على موبايلك ({login_url}).\n"
                    f"سجّل دخولك بنفسك بأمان تام (البيانات والجلسة بتفضل محفوظة على موبايلك بس)، وأول ما تخلّص قولي عايزنا نعمل إيه على {site_label} وهكمّل معاك فوراً!"
                )
                try:
                    from knowledge.distillation import record_training_trace

                    await record_training_trace(
                        source="local_tool",
                        user_prompt=clean_raw,
                        assistant_reply=login_reply,
                        tool_calls=[{"name": "browse_website_via_phone", "arguments": {"url": login_url, "mode": "login"}}],
                        model_name="local-teacher",
                        quality_score=2,
                    )
                except Exception:
                    pass
                return login_reply
            return msg

    # 5. Open any app (ONLY if known/learned app OR explicit app cue — never hijack contextual phrases!)
    wa_phone = extract_whatsapp_phone_from_chat_cmd(clean_raw)
    if wa_phone:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(
            user_id, "intent_action", {"type": "whatsapp", "target": wa_phone, "text": ""}
        )
        return msg

    # 5a-0. Safe Facebook Friend Request Helper (100% Anti-Ban & Play-Protect Safe!)
    m_fb_add = re.match(
        r"^(?:عايزك\s+)?(?:ابعت|ارسل|ضيف|اضف|اعمل)\s+(?:طلب صداقه|صداقه|اد|add)?\s*(?:في|ف|علي|على|ع)?\s*(?:الفيس|الفيسبوك|فيس|فيسبوك|facebook|fb)?\s*(?:ل|لـ|ل )?\s*(.+?)(?:\s+(?:في|ف|علي|على|ع)\s+(?:الفيس|الفيسبوك|فيس|فيسبوك|facebook|fb))?$",
        norm,
    )
    if (
        m_fb_add
        and any(k in norm for k in ("فيس", "فيسبوك", "facebook", "fb"))
        and any(k in norm for k in ("صداقه", "ضيف", "اضف", "اد ", "add"))
    ):
        # Extract person cleanly from raw/normalized text
        person_fb = re.sub(
            r"^(?:عايزك\s+)?(?:ابعت|ارسل|ضيف|اضف|اعمل)\s+(?:طلب صداق[هة]\s+|صداق[هة]\s+|اد\s+|add\s+)?(?:(?:في|ف|علي|على|ع)\s+(?:ال)?(?:فيسبوك|فيس|facebook|fb)\s+)?(?:لـ\s*|ل\s+)?",
            "",
            clean_raw.strip(),
            flags=re.IGNORECASE,
        ).strip()
        person_fb = re.sub(
            r"\s+(?:في|ف|علي|على|ع)\s+(?:ال)?(?:فيسبوك|فيس|facebook|fb)$",
            "",
            person_fb,
            flags=re.IGNORECASE,
        ).strip()
        if len(person_fb) >= 2:
            await record_local_brain_hit(today_str)
            saved_profile = await _find_saved_social_profile_url(
                user_id, person_fb, ("facebook.com", "fb.com")
            )
            if saved_profile:
                _, msg = await send_command_to_phone(
                    user_id,
                    "intent_action",
                    {"type": "url", "target": saved_profile, "text": ""},
                )
                return (
                    f"{msg}\n"
                    f"🛡️ فتحتلك بروفايل «{person_fb}» المحفوظ مباشرة — دوس «إضافة صديق» بنفسك عشان حسابك على فيسبوك يفضل آمن 100% ومياخدش أي حظر!"
                )
            _, msg = await send_command_to_phone(
                user_id,
                "intent_action",
                {
                    "type": "app_search",
                    "target": "facebook_people",
                    "package": "com.facebook.katana",
                    "text": person_fb,
                },
            )
            return (
                f"{msg}\n"
                f"🛡️ فتحتلك تبويب «الأشخاص» مباشرة على «{person_fb}» — اختار الشخص الصح ودوس «إضافة صديق» بنفسك عشان فيسبوك ما يعتبرهاش بوت أو يدي حسابك حظر (ولو بعتلي لينك بروفايله مرة واحدة هحفظه وأفتحهولك مباشرة بعد كده)."
            )

    # 5a. Compound Multi-App In-App Search ($0 API!) — e.g. "افتح تطبيق الفيس وابحث عن احمد جمال", "افتح الواتس ودور علي فاطمه"
    if not any(w in norm for w in ("واكتب", "اكتب", "وسجل", "واحفظ", "ودون", "ملاحظه", "الملاحظات", "نوت")):
        m_app_search = re.match(
            r"^(?:عايزك\s+)?(?:(?:افتح|افتحلي|شغل|شغلي|ادخل)\s+(?:تطبيق\s+|برنامج\s+|ابلكيشن\s+)?(.+?)\s+(?:وابحث|و\s*ابحث|ابحث|ودور|و\s*دور|دور|وشغل|و\s*شغل)\s+(?:عن|على|علي|في)?\s*(.+)|(?:ابحث|دور)\s+(?:في|جوه|على|علي)\s+(?:تطبيق\s+|برنامج\s+|ابلكيشن\s+)?(.+?)\s+(?:عن|على|علي)\s+(.+))$",
            clean_raw.strip(),
        )
        if m_app_search:
            raw_app = (m_app_search.group(1) or m_app_search.group(3) or "").strip()
            raw_query = (m_app_search.group(2) or m_app_search.group(4) or "").strip()
            raw_app_clean = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|لعبة)\s+", "", raw_app).strip()
            if (
                raw_app_clean
                and raw_query
                and len(raw_app_clean.split()) <= 3
                and not is_non_app_open_target(normalize_text(raw_app_clean))
            ):
                pkg = await resolve_app_package(raw_app_clean)
                await record_local_brain_hit(today_str)
                # If searching a person on WhatsApp, resolve saved phone number from personal memories first!
                if pkg == "com.whatsapp":
                    saved_ph = await _find_saved_contact_phone(user_id, raw_query)
                    if saved_ph:
                        _, msg = await send_command_to_phone(
                            user_id, "intent_action", {"type": "whatsapp", "target": saved_ph, "text": ""}
                        )
                        return msg
                ok, msg = await send_command_to_phone(
                    user_id,
                    "intent_action",
                    {"type": "app_search", "target": raw_app_clean, "package": pkg or "", "text": raw_query},
                )
                if not ok and msg.startswith("NOT_INSTALLED:"):
                    return msg.replace("NOT_INSTALLED:", "ℹ️", 1).strip()
                return msg

    m_open = re.match(
        r"^(?:عايزك\s+)?(?:افتح|افتحلي|شغل|شغلي)\s+(?:لعبه\s+|تطبيق\s+|برنامج\s+)?(?:اسمه\s+|اسمها\s+|باسم\s+)?(.+?)(?:\s+علي الموبايل|\s+في الموبايل)?$",
        norm,
    )
    if m_open:
        app_key = m_open.group(1).strip()
        if any(
            w in app_key
            for w in (
                "واكتب", "اكتب", "وسجل", "سجل", "واحفظ", "ودون", "قائمه", "نوت", "ملاحظه", "الملاحظه",
                "وابحث", "ابحث", "ودور", "دور", "وشغل", "وابعت", "ابعت", "وارسل", "واتصل", "وضيف",
            )
        ):
            return None
        pkg = await resolve_app_package(app_key)
        if not is_non_app_open_target(app_key) and (pkg or (has_explicit_app_cue(norm) and len(app_key.split()) <= 3)):
            await record_local_brain_hit(today_str)
            ok, msg = await send_command_to_phone(
                user_id, "open_app", {"package": pkg or "", "label": app_key}
            )
            if not ok and msg.startswith("NOT_INSTALLED:"):
                return msg.replace("NOT_INSTALLED:", "ℹ️", 1).strip()
            return msg

    # 6. Instant Clipboard Sync ("انسخ في الموبايل: كذا" / "انسخ ده في الموبايل كذا")
    m_clip = re.match(
        r"^(?:انسخ|نسخ|حط في الحافظه)(?:\s+ده)?(?:\s+في الموبايل|\s+علي الموبايل|\s+للموبايل)?\s*[:\-]?\s*(.+)$",
        clean_raw,
        flags=re.DOTALL,
    )
    if m_clip and any(k in norm for k in ("انسخ", "نسخ", "الحافظه")):
        clip_txt = m_clip.group(1).strip()
        if clip_txt and normalize_text(clip_txt) not in ("في الموبايل", "علي الموبايل", "ده", "ده في الموبايل"):
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_phone(user_id, "clipboard", {"text": clip_txt})
            return f"📋 {msg}"

    # 6b. List all installed apps on phone
    if norm in ("ايه التطبيقات اللي علي موبايلي", "تطبيقات الموبايل", "وريني تطبيقات موبايلي"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "list_apps", {})
        return msg

    # 7. Speak out loud & Dial
    m_tts = re.match(r"^خلي الموبايل يقول\s+(.+)$", norm)
    if m_tts:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "tts", {"text": m_tts.group(1).strip()})
        return msg

    m_dial = re.match(r"^(?:اتصل ب|رن علي رقم)\s*(\+?\d{7,15})$", norm)
    if m_dial:
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_phone(user_id, "dial", {"phone": m_dial.group(1)})
        return msg

    return None


def build_android_agent_tools(user_id: int, _mark, bot=None, chat_id: int = 0, tz=None) -> list:
    """Gemini tools to control the user's paired Android phone AND self-learn new app mappings."""

    async def set_phone_native_alarm(
        hour: int, minute: int = 0, label: str = "منبه", daily: bool = False
    ) -> str:
        """Set a REAL native Clock alarm directly on the user's Android phone (`hour` 0-23, `minute` 0-59).
        ONLY call when the user EXPLICITLY asks for a phone alarm or wake-up ('منبه' / 'صحيني' / 'alarm' / 'wake me up').
        For general reminders ('فكرني بكرة أخلص اللي ورايا' / 'ذكرني...' / 'remind me...'), ALWAYS use `create_reminder` or `create_daily_reminder` (Telegram chat message) instead!"""
        _mark("set_phone_native_alarm")
        if bot is not None and tz is not None:
            from phone.smart_fallback import set_alarm_with_smart_fallback

            _, msg = await set_alarm_with_smart_fallback(
                bot=bot,
                user_id=user_id,
                chat_id=chat_id or user_id,
                tz=tz,
                hour=hour,
                minute=minute,
                message=label,
                daily=daily,
            )
            return msg
        _, msg = await send_command_to_phone(
            user_id, "set_alarm", {"hour": hour, "minute": minute, "message": label, "daily": daily}
        )
        return msg

    async def set_phone_native_timer(seconds: int, label: str = "مؤقت") -> str:
        """Start a native countdown timer on the user's Android Clock app."""
        _mark("set_phone_native_timer")
        _, msg = await send_command_to_phone(
            user_id, "set_timer", {"seconds": max(5, seconds), "message": label}
        )
        return msg

    async def read_phone_alarms_and_reminders(open_clock_screen: bool = False) -> str:
        """Read BOTH the user's REAL Android phone alarms (next system Clock alarm via AlarmManager.getNextAlarmClock()
        + A3MELY-registered phone alarms) AND all active Telegram chat reminders from the database!
        Set `open_clock_screen=True` only when the user explicitly asks to open the Clock alarms screen on their phone."""
        _mark("read_phone_alarms_and_reminders", open_clock_screen=open_clock_screen)
        from core.db import get_user_active_reminders

        sections: list[str] = []
        dev = await get_paired_device(user_id)
        if dev:
            ok, ph_msg = await send_command_to_phone(
                user_id, "get_alarms", {"open_ui": open_clock_screen}, timeout_sec=12.0
            )
            if ok:
                sections.append(ph_msg)
            else:
                sections.append(f"📱 تعذر قراءة منبهات الموبايل الآن ({ph_msg}).")
        else:
            sections.append("📱 لا يوجد موبايل مربوط حالياً لقراءة منبهات الساعة المحلية.")

        rems = await get_user_active_reminders(user_id)
        if rems:
            rem_lines = ["💬 تذكيرات الشات النشطة على تليجرام:"]
            for r in rems[:15]:
                when = f"يومياً {r['cron_expr']}" if r.get("cron_expr") else str(r.get("run_at") or "")[:16].replace("T", " ")
                rem_lines.append(f"• [#{r['id']}] {r['text']} — {when}")
            sections.append("\n".join(rem_lines))
        else:
            sections.append("💬 لا توجد تذكيرات شات نشطة مسجلة حالياً.")
        return "\n\n".join(sections)

    async def update_or_install_phone_app(app_name_spoken: str, android_package_id: str = "") -> str:
        """Open Google Play Store directly on the user's Android phone to the exact app/game page for updating or installing.
        Pass `android_package_id` when known (e.g. 'jp.konami.pesam' for eFootball/PES) so the local DB permanently learns it."""
        _mark("update_or_install_phone_app")
        pkg = android_package_id.strip() or (await resolve_app_package(app_name_spoken) or "")
        if android_package_id.strip():
            await save_learned_app(app_name_spoken, android_package_id.strip())
        _, msg = await send_command_to_phone(
            user_id, "play_store_open", {"package": pkg, "query": app_name_spoken}
        )
        return msg

    async def control_phone_screen_or_hardware(action: str, value: str = "") -> str:
        """Execute Android phone hardware or app-listing actions.
        `action`: 'flashlight_on', 'flashlight_off', 'ringer_silent', 'ringer_vibrate',
        'ringer_loud', 'find_phone', 'lock_phone', 'focus_lock' (value=minutes as string, e.g. '15' — keeps phone locked until timer ends!),
        'focus_unlock', 'status', 'tts' (value=spoken text), or 'list_installed_apps'."""
        _mark("control_phone_screen_or_hardware")
        if action == "focus_lock":
            mins = max(1, min(int(value) if value.strip().isdigit() else 15, 240))
            if bot is not None:
                from core.action_confirm import create_pending_confirmation

                preview = (
                    f"🔒 <b>قفل شاشة الموبايل (وضع التركيز الصارم)</b>\n"
                    f"• المدة: {mins} دقيقة (مع تحويل الصوت لصامت)\n"
                    "• تقدر تفتحه للطوارئ بـ 5 ضغطات على زر الصوت."
                )
                _, status_msg = await create_pending_confirmation(
                    bot,
                    user_id,
                    chat_id or user_id,
                    action_type="focus_lock",
                    payload={"minutes": mins},
                    preview_text=preview,
                )
                return status_msg
            _, msg = await send_command_to_phone(user_id, "focus_lock", {"minutes": mins})
            return msg
        if action == "lock_phone" and bot is not None:
            from core.action_confirm import create_pending_confirmation

            preview = "🔒 <b>قفل شاشة موبايلك فوراً</b>\nسيتم إغلاق الشاشة الآن."
            _, status_msg = await create_pending_confirmation(
                bot,
                user_id,
                chat_id or user_id,
                action_type="lock_phone",
                payload={},
                preview_text=preview,
            )
            return status_msg
        if action == "focus_unlock":
            _, msg = await send_command_to_phone(user_id, "focus_unlock", {})
            return msg
        if action == "list_installed_apps":
            _, msg = await send_command_to_phone(user_id, "list_apps", {})
            return msg

        mapping = {
            "flashlight_on": ("flashlight", {"on": True}),
            "flashlight_off": ("flashlight", {"on": False}),
            "ringer_silent": ("ringer", {"mode": "silent"}),
            "ringer_vibrate": ("ringer", {"mode": "vibrate"}),
            "ringer_loud": ("ringer", {"mode": "normal", "max_volume": True}),
            "find_phone": ("find_phone", {}),
            "lock_phone": ("lock_phone", {}),
            "status": ("status", {}),
            "tts": ("tts", {"text": value}),
        }
        if action not in mapping:
            return "Unsupported action."
        act, params = mapping[action]
        _, msg = await send_command_to_phone(user_id, act, params)
        return msg

    async def launch_phone_app_or_action(
        intent_type: str, target: str, extra_text: str = "", android_package_id: str = ""
    ) -> str:
        """Open an ALREADY-INSTALLED app, perform REAL IN-APP SEARCH across ANY major app, or launch deep actions (YouTube, Maps, Facebook, Instagram, TikTok, X, LinkedIn, Spotify, Amazon/Noon/Jumia, WhatsApp, SMS, Email, Calendar, Dialer).
        CRITICAL RULES (APPLY TO ALL APPS):
        - WHENEVER the user asks to open an app AND search/play/find something inside it (e.g. 'افتح تطبيق الفيس وابحث عن احمد جمال', 'افتح تيك توك ودور على برمجة', 'افتح سبوتيفاي وشغل عمرو دياب', 'افتح امازون وابحث عن سماعات'):
          ALWAYS call `intent_type='app_search'`, `target=<app name>` (e.g. 'facebook' / 'الفيس' / 'tiktok' / 'spotify' / 'amazon'), `extra_text=<search query>` (e.g. 'احمد جمال')!
          NEVER just call `intent_type='app'` and tell the user to search manually!
        - NEVER use this to open a Notes app and tell the user to paste text — use `manage_phone_notes(show_on_screen=True)` instead (it opens the user's real phone Notes app pre-filled!).
        - If this tool returns `NOT_INSTALLED:`, the app is NOT on the user's phone: DO NOT auto-call `update_or_install_phone_app` / Google Play! Tell the user intelligently that the app isn't installed and ask if they want to open Google Play to download it.
        - If this tool returns `FAILED:`, NEVER claim you opened the app on screen — report the exact reason honestly!
        `intent_type` options:
        - `'app_search'`: in-app search (target=app name like 'facebook'/'instagram'/'tiktok'/'twitter'/'linkedin'/'spotify'/'amazon'/'noon'/'jumia'/'youtube'/'maps'/'google'/any app, extra_text=search query)
        - `'app'`: open installed app home screen (target=app name, pass `android_package_id` when known)
        - `'youtube'` (target=search query), `'maps'` (target=place), `'dial'` (target=phone),
        - `'whatsapp'` (target=phone or empty, extra_text=pre-filled message),
        - `'sms'` (target=phone, extra_text=sms body),
        - `'email'` (target=email address, extra_text='subject||body' or body),
        - `'calendar'` (target=event title, extra_text=event description),
        - `'url'` (target=https URL)."""
        _mark("launch_phone_app_or_action")
        clean_target = re.sub(r"^(?:تطبيق|برنامج|ابلكيشن|ابليكيشن|لعبه|لعبة|اسمه|اسمها|باسم)\s+", "", (target or "").strip()).strip()
        pkg = android_package_id.strip() or (await resolve_app_package(clean_target) or "")
        if intent_type == "app":
            if android_package_id.strip():
                await save_learned_app(clean_target, android_package_id.strip())
            ok, msg = await send_command_to_phone(user_id, "open_app", {"package": pkg, "label": clean_target})
            if not ok and not msg.startswith(("FAILED:", "NOT_INSTALLED:")):
                return f"FAILED: {msg}"
            return msg
        if intent_type == "app_search" and pkg == "com.whatsapp" and extra_text.strip():
            saved_ph = await _find_saved_contact_phone(user_id, extra_text.strip())
            if saved_ph:
                ok, msg = await send_command_to_phone(
                    user_id, "intent_action", {"type": "whatsapp", "target": saved_ph, "text": ""}
                )
                return msg if ok else f"FAILED: {msg}"
        ok, msg = await send_command_to_phone(
            user_id, "intent_action", {"type": intent_type, "target": clean_target, "package": pkg, "text": extra_text}
        )
        if not ok and not msg.startswith(("FAILED:", "NOT_INSTALLED:")):
            return f"FAILED: {msg}"
        return msg

    async def copy_to_phone_clipboard(text_to_copy: str) -> str:
        """ONLY call when the user EXPLICITLY asks to copy text into the phone clipboard ('انسخ' / 'copy to clipboard').
        NEVER use this as a workaround to write notes, lists, or tasks (NEVER tell the user to Paste)! Use `manage_phone_notes` instead."""
        _mark("copy_to_phone_clipboard")
        _, msg = await send_command_to_phone(user_id, "clipboard", {"text": text_to_copy})
        return msg

    async def configure_phone_shake_or_find_gps(
        feature: str, shake_mode: str = "", app_name: str = ""
    ) -> str:
        """Use advanced phone sensors:
        - `feature='locate_gps'`: sends the lost phone's live GPS pin directly into Telegram chat!
        - `feature='shake'`: programs what happens physically when the user double-shakes their phone!
          `shake_mode` can be 'flashlight', 'silent_toggle', 'app' (pass `app_name`), or 'off'."""
        _mark("configure_phone_shake_or_find_gps")
        if feature == "locate_gps":
            _, msg = await send_command_to_phone(user_id, "locate_phone", {})
            return msg
        pkg = (await resolve_app_package(app_name) or "") if app_name else ""
        _, msg = await send_command_to_phone(
            user_id, "shake_config", {"mode": shake_mode or "flashlight", "package": pkg, "label": app_name}
        )
        return msg

    async def toggle_smart_secretary_mode(enable: bool) -> str:
        """Enable or disable Focus/Secretary Silent Mode on the user's Android phone.
        Silences phone ringer for uninterrupted focus when enabled and restores normal ringer when disabled (does NOT read private notifications)."""
        _mark("toggle_smart_secretary_mode")
        _, msg = await send_command_to_phone(user_id, "secretary", {"enable": enable})
        return msg

    async def browse_website_via_phone(
        url: str = "",
        mode: str = "read",
        fields_json: str = "",
        submit_button_text: str = "",
        find_text: str = "",
    ) -> str:
        """Browse, read, EDIT/SUBMIT forms, proposals, gigs & job applications, log into, or log out of ANY website
        (Fiverr, Upwork, Mostaql, Khamsat, Freelancer, Kafiil, Nafezly, Bahr, Wuzzuf, LinkedIn Jobs, Indeed, Bayt, university/company portals, etc.)
        DIRECTLY from the user's paired Android phone using their real local IP & saved Cookies — 100% silently in the background!
        - `mode='login'`: 100% SAFE & PRIVATE on EVERY website (Fiverr, Upwork, Mostaql, Khamsat, Freelancer, Wuzzuf, LinkedIn, GitHub, ANY site)! Opens the real website visibly in the user's own private phone WebView so THEY enter their password/2FA safely and cookies stay locally on their phone. NEVER refuse `mode='login'` and NEVER confuse it with Social Anti-Ban Guard!
        - `mode='read'`: SILENTLY reads `url` and returns `TEXT:`, `FORM_FIELDS:` (exact `[selector]` + values including rich editors), `BUTTONS:`, and real clickable `LINKS:`.
          Pass optional `find_text` (e.g. a project/job title or keywords) to automatically surface top `MATCHED_LINKS:` for that item!
        - `mode='edit'`: Shows an interactive 1-tap Preview Confirmation Card to the user before submitting/saving any form, proposal, or job application on the site!
          Pass `fields_json` as a JSON array of objects using the exact `[selector]` from `FORM_FIELDS:`, e.g.
          `[{"target": "input[name=\"period\"]", "value": "10"}, {"target": "input[name=\"cost\"]", "value": "150"}, {"target": "textarea[name=\"details\"]", "value": "تفاصيل العرض"}]`,
          and `submit_button_text` (exact text from `BUTTONS:`).
        - `mode='logout'`: IMMEDIATELY logs out by clearing all saved web cookies & sessions on the phone.
        AUTONOMOUS MULTI-STEP APPLY RULE (ANY SITE):
        NEVER ask the user to manually open a project/job page or send you the link!
        1) Check `Recently Browsed Web Context` for the exact project/job URL. If not there yet, call `mode='read'` on the site's listings/search page with `find_text=<keywords>` (or `web_search`) to find the exact real URL.
        2) MANDATORY WORKFLOW GATE: ALWAYS call `mode='read'` on that exact project/job URL FIRST to read full project details, budget, duration, `FORM_FIELDS:`, and `BUTTONS:` — code blocks `mode='edit'` if you haven't read the listing first!
        3) Review the automatic `JOB_APPLICATION_ANALYSIS` (Project Match, Risk Analyzer, Fair Price & Duration Estimate, Duplicate Check). Skip duplicates; warn clearly if weak match or high risk.
        4) Draft an honest, tailored proposal using ONLY the user's real verified skills/profile (ZERO fabricated skills, years, clients, or fake portfolio links), then call `mode='edit'` so the user receives the full Preview Confirmation Card (with evaluation report) to approve & submit live!"""
        _mark("browse_website_via_phone", mode=mode, url=url[:100])
        from core.web_session_memory import (
            build_canonical_short_url,
            clear_web_session_memory,
            get_read_page_snapshot,
            record_browsed_output,
            sanitize_and_repair_url,
            score_links_against_query,
        )
        from features.job_apply_engine import (
            check_duplicate_application,
            evaluate_project_for_user,
            format_evaluation_for_agent,
            is_job_listing_url,
            run_pre_apply_gates,
        )

        if mode == "logout":
            clear_web_session_memory(user_id)
            _, msg = await send_command_to_phone(user_id, "web_logout", {}, timeout_sec=15.0)
            return msg
        if mode == "edit":
            clean_url = sanitize_and_repair_url(url, user_id=user_id)
            low_url = clean_url.lower()
            if any(dom in low_url for dom in _SOCIAL_ANTI_BAN_DOMAINS):
                return (
                    "ANTI_BAN_BLOCKED: Automated clicking/adding/following on social networks "
                    "(Facebook/Instagram/TikTok/X/Snapchat) is blocked to protect the user's account from bans/checkpoints. "
                    "Use `launch_phone_app_or_action(intent_type='app_search', target='facebook_people', extra_text=...)` "
                    "or open a saved profile URL inside the real app so the user completes the final tap safely."
                )
            clean_fields = fields_json.strip() or "[]"
            clean_btn = submit_button_text.strip()

            # Enforce permanent 8-gate Job/Freelance Application Guards (Duplicate, Workflow Read Gate, Matcher, Risk, Anti-Fabrication)
            allowed_apply, block_msg, job_meta = await run_pre_apply_gates(
                user_id=user_id,
                url=clean_url,
                fields_json=clean_fields,
                click_text=clean_btn,
            )
            if not allowed_apply:
                return block_msg

            if bot is not None:
                from core.action_confirm import create_pending_confirmation, render_confirmation_preview

                payload = {
                    "url": clean_url,
                    "fields_json": clean_fields,
                    "click_text": clean_btn,
                }
                if job_meta:
                    payload.update(job_meta)
                preview = render_confirmation_preview("web_interact", payload)
                _, status_msg = await create_pending_confirmation(
                    bot,
                    user_id,
                    chat_id or user_id,
                    action_type="web_interact",
                    payload=payload,
                    preview_text=preview,
                )
                return status_msg

            # Hard Approval Gate: NEVER silently submit a job/freelance application without interactive user confirmation
            if job_meta.get("job_apply"):
                return (
                    "APPROVAL_GATE_REQUIRED: Job/freelance applications ALWAYS require explicit user confirmation "
                    "via the Telegram Preview Card before submission."
                )
            _, msg = await send_command_to_phone(
                user_id,
                "web_interact",
                {
                    "url": clean_url,
                    "fields_json": clean_fields,
                    "click_text": clean_btn,
                },
                timeout_sec=28.0,
            )
            return msg
        action = "web_login" if mode == "login" else "web_read"
        if mode == "login":
            resolved_login = resolve_website_login_url(url)
            safe_read_url = resolved_login[1] if resolved_login else sanitize_and_repair_url(url, user_id=user_id)
        else:
            safe_read_url = sanitize_and_repair_url(url, user_id=user_id)
        _, msg = await send_command_to_phone(user_id, action, {"url": safe_read_url}, timeout_sec=25.0)
        if action == "web_read":
            from core.self_healing_dom import (
                extract_listings_self_healing_sync,
                extract_price_self_healing_sync,
                is_web_reader_output_sparse_or_failed,
            )

            prefix_blocks: list[str] = []
            if is_web_reader_output_sparse_or_failed(msg or "", find_text=find_text):
                def _heal_url_sync(target_u: str) -> tuple[list[dict], str]:
                    try:
                        import requests as _req
                        from core.tools import _is_safe_public_url

                        ok_s, _ = _is_safe_public_url(target_u)
                        if not ok_s:
                            return [], ""
                        r = _req.get(
                            target_u,
                            headers={"User-Agent": "Mozilla/5.0 Chrome/131.0.0.0 Safari/537.36"},
                            timeout=10,
                            allow_redirects=True,
                        )
                        if not r.ok or not r.text:
                            return [], ""
                        items_h = extract_listings_self_healing_sync(r.text, r.url or target_u, limit=8)
                        price_h = extract_price_self_healing_sync(r.text, r.url or target_u) if not items_h else ""
                        return items_h, price_h
                    except Exception:
                        return [], ""

                healed_items, healed_price = await asyncio.to_thread(_heal_url_sync, safe_read_url)
                if healed_items:
                    h_lines = [f"- {it['title']} -> {it['url']}" for it in healed_items]
                    prefix_blocks.append("SELF_HEALED_LINKS:\n" + "\n".join(h_lines))
                    msg = (msg or "") + "\n\nLINKS:\n" + "\n".join(f"{it['title']} -> {it['url']}" for it in healed_items)
                if healed_price:
                    prefix_blocks.append(f"SELF_HEALED_PRICE: {healed_price}")

            found_links: list[tuple[str, str]] = []
            if msg:
                found_links = record_browsed_output(user_id, safe_read_url, msg)

                # Auto-run Project Matcher + Risk Analyzer + Estimator + Duplicate Check whenever reading a job/project page!
                if is_job_listing_url(safe_read_url):
                    snap = get_read_page_snapshot(user_id, safe_read_url)
                    snap_text = str(snap.get("text") or "") if snap else msg
                    snap_title = str(snap.get("title") or "") if snap else ""
                    ev = await evaluate_project_for_user(user_id, safe_read_url, snap_text, project_title=snap_title)
                    prefix_blocks.append(format_evaluation_for_agent(ev))

                # Surface dedicated Portfolio / Projects / Gigs links and inject anti-hallucination grounding notes
                low_msg = msg.lower()
                has_portfolio_section = any(
                    k in low_msg for k in ("portfolio", "معرض الأعمال", "معرض الاعمال", "showcase", "my projects")
                )
                explicit_empty_portfolio = any(
                    k in low_msg
                    for k in (
                        "0 projects", "no projects yet", "no portfolio", "add your first project",
                        "haven't added any projects", "لا توجد أعمال", "لا يوجد مشاريع", "0 أعمال",
                    )
                )
                port_links = [
                    (t, u)
                    for t, u in found_links
                    if any(tok in u.lower() or tok in t.lower() for tok in ("portfolio", "my_portfolio", "manage_portfolio", "project", "showcase", "معرض"))
                ]
                if port_links and not find_text.strip():
                    p_lines = [
                        f"- {t} -> {build_canonical_short_url(u) if ('%d8%' in u.lower() or '%d9%' in u.lower()) else u}"
                        for t, u in port_links[:6]
                    ]
                    prefix_blocks.append("PORTFOLIO_OR_PROJECT_LINKS:\n" + "\n".join(p_lines))

                inspection_notes: list[str] = [
                    "STRICT VERBATIM GROUNDING: Quote About/Bio/Description, skills, and missing checklist items ONLY verbatim from TEXT: below — NEVER invent or fabricate any sentence or missing item not explicitly written in TEXT:!"
                ]
                if has_portfolio_section and not explicit_empty_portfolio:
                    inspection_notes.append(
                        "VISUAL GALLERY WARNING: Text-only DOM extraction does NOT show image-only Portfolio thumbnail cards (e.g. Fiverr/Behance project images without captions). "
                        "NEVER claim '0 projects' or 'empty Portfolio' unless TEXT: explicitly says '0 projects' / 'No projects yet'! "
                        "If a Portfolio link exists in LINKS/PORTFOLIO_OR_PROJECT_LINKS, open it with browse_website_via_phone(mode='read'); "
                        "otherwise honestly tell the user that Portfolio appears on the page as visual cards/thumbnails whose titles aren't exposed in text-only view."
                    )
                prefix_blocks.append("[PAGE_INSPECTION_NOTE]\n" + "\n".join(f"- {n}" for n in inspection_notes))

                if find_text.strip() and found_links:
                    top_matches = score_links_against_query(found_links, find_text.strip(), limit=8)
                    if top_matches:
                        matched_lines: list[str] = []
                        for t, u in top_matches:
                            emit_u = build_canonical_short_url(u) if ("%d8%" in u.lower() or "%d9%" in u.lower()) else u
                            dup_hit = await check_duplicate_application(user_id, emit_u) if is_job_listing_url(emit_u) else None
                            dup_tag = " [ALREADY_APPLIED — SKIP!]" if dup_hit else ""
                            matched_lines.append(f"- {t} -> {emit_u}{dup_tag}")
                        prefix_blocks.append("MATCHED_LINKS:\n" + "\n".join(matched_lines))

            if prefix_blocks:
                msg = "\n\n".join(prefix_blocks) + ("\n\n" + msg if msg else "")
        return msg

    return [
        set_phone_native_alarm,
        set_phone_native_timer,
        read_phone_alarms_and_reminders,
        update_or_install_phone_app,
        control_phone_screen_or_hardware,
        launch_phone_app_or_action,
        copy_to_phone_clipboard,
        configure_phone_shake_or_find_gps,
        toggle_smart_secretary_mode,
        browse_website_via_phone,
    ]
