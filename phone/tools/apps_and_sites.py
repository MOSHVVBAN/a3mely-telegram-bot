"""App package resolution, self-learning app mappings, site login URLs, and contact lookups."""
from __future__ import annotations

import re

from core.db import get_db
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
    "colornote": "com.socialnmobile.dictapps.notepad.color.note",
    "color note": "com.socialnmobile.dictapps.notepad.color.note",
    "كلر نوت": "com.socialnmobile.dictapps.notepad.color.note",
    "كولور نوت": "com.socialnmobile.dictapps.notepad.color.note",
    "كالور نوت": "com.socialnmobile.dictapps.notepad.color.note",
    "samsung notes": "com.samsung.android.app.notes",
    "سامسونج نوتس": "com.samsung.android.app.notes",
    "google keep": "com.google.android.keep",
    "keep": "com.google.android.keep",
    "جوجل كيب": "com.google.android.keep",
    "كيب": "com.google.android.keep",
    "notion": "notion.id",
    "نوشن": "notion.id",
    "onenote": "com.microsoft.office.onenote",
    "وان نوت": "com.microsoft.office.onenote",
    "evernote": "com.evernote",
}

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


def resolve_website_homepage_url(site_query: str) -> str:
    """Resolve an Arabic/English site name (e.g. 'فايفر', 'مستقل', 'اب وورك') to its clean homepage URL,
    preserving any explicit full URL or deep path unchanged."""
    raw = (site_query or "").strip()
    if not raw:
        return ""
    m_url = _DOMAIN_OR_URL_RE.search(raw)
    if m_url:
        found = m_url.group(1).rstrip(".,;:!)")
        return found if found.lower().startswith(("http://", "https://")) else f"https://{found}"
    resolved = resolve_website_login_url(raw)
    if resolved:
        from urllib.parse import urlparse

        p = urlparse(resolved[1])
        if p.scheme and p.netloc:
            return f"{p.scheme}://{p.netloc}/"
    return raw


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