"""Permanent Job & Freelance Application Intelligence & Guardrails Engine for A3MELY.

Enforces 8 code-level invariants across EVERY chat session and restart (backed by SQLite):
1. Project Matcher — Evaluates job fit against the user's real Skills Profile & Migrated Memory.
2. Risk Analyzer — Classifies project scope/size and flags red flags (vague specs, low budget, tight deadline, scams).
3. Skills Profile + Validation — Blocks fabricated skills, unverified years of experience, fake URLs, and placeholders.
4. Estimator — Parses stated budget/duration and estimates fair price & timeline.
5. Workflow Gate — Requires reading full project details BEFORE drafting/submitting any application.
6. Approval Gate — Enriches the Telegram Preview Confirmation Card with the full evaluation report (zero silent submit).
7. Submission Verification — Verifies real site submission and distinguishes verified success vs already-applied vs failure.
8. Duplicate Prevention — Persists applied canonical project keys in SQLite (`job_applications`) to block re-applying forever.
"""
from __future__ import annotations

import asyncio
import html as _html
import json
import re
from urllib.parse import urlparse

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from core.web_session_memory import (
    build_canonical_short_url,
    format_short_display_url,
    get_read_page_snapshot,
    sanitize_and_repair_url,
)
from knowledge.text_utils import normalize_text

# Known freelance & job-board domains
_JOB_DOMAINS: tuple[str, ...] = (
    "mostaql.com",
    "khamsat.com",
    "fiverr.com",
    "wuzzuf.net",
    "upwork.com",
    "freelancer.com",
    "nafezly.com",
    "kafiil.com",
    "bahr.sa",
    "bayt.com",
    "indeed.com",
    "linkedin.com",
    "glassdoor.com",
    "wellfound.com",
    "remoteok.com",
    "forasna.com",
    "tanqeeb.com",
    "workana.com",
    "peopleperhour.com",
    "guru.com",
)

_JOB_PATH_SEGMENTS: tuple[str, ...] = (
    "/project/",
    "/projects/",
    "/requests/",
    "/job/",
    "/jobs/",
    "/vacancy/",
    "/vacancies/",
    "/opportunity/",
    "/opportunities/",
    "/career/",
    "/careers/",
    "/apply",
    "/gig/",
    "/bid/",
)

_APPLY_BUTTON_CUES: tuple[str, ...] = (
    "اضف عرضك",
    "أضف عرضك",
    "اضف تعليق",
    "أضف تعليق",
    "ارسال العرض",
    "إرسال العرض",
    "تقديم العرض",
    "قدم الان",
    "قدم الآن",
    "تقديم",
    "apply",
    "submit proposal",
    "place bid",
    "send proposal",
    "submit application",
)

# Canonical skill name -> lowercase/normalized aliases (Arabic & English)
_SKILL_CATALOG: dict[str, tuple[str, ...]] = {
    "Python": ("python", "بايثون", "بيثون"),
    "JavaScript": ("javascript", "js", "جافاسكريبت", "جافا سكريبت"),
    "TypeScript": ("typescript", "ts", "تايب سكريبت"),
    "React": ("react", "reactjs", "react.js", "رياكت"),
    "Next.js": ("next.js", "nextjs", "نكست"),
    "Vue": ("vue", "vuejs", "vue.js", "فيو"),
    "Angular": ("angular", "انجولار", "أنجولار"),
    "Node.js": ("node.js", "nodejs", "express.js", "expressjs", "نود جي اس", "نود"),
    "FastAPI": ("fastapi", "fast api", "فاست اي بي اي"),
    "Django": ("django", "جانجو", "دجانجو"),
    "Flask": ("flask", "فلاسك"),
    "PHP": ("php", "بي اتش بي"),
    "Laravel": ("laravel", "لارافيل", "لارافل"),
    "WordPress": ("wordpress", "ووردبريس", "وردبريس", "woocommerce", "ووكومرس"),
    "Shopify": ("shopify", "شوبيفاي"),
    "HTML/CSS": ("html", "css", "tailwind", "bootstrap", "تيلويند", "بوتستراب"),
    "Flutter": ("flutter", "فلاتر", "dart", "دارت"),
    "React Native": ("react native", "رياكت نيتف"),
    "Android": ("android", "اندرويد", "أندرويد", "kotlin", "كوتلن"),
    "iOS/Swift": ("swift", "ios", "ايفون", "سويفت", "xcode"),
    "Java": ("java", "جافا", "spring boot", "springboot"),
    "C#/.NET": ("c#", "csharp", "asp.net", "dotnet", ".net", "سي شارب"),
    "C++": ("c++", "cpp", "سي بلس بلس"),
    "Go": ("golang", "لغة go", "go developer"),
    "Rust": ("rust", "لغة rust", "rust developer"),
    "SQL": ("sql", "mysql", "postgresql", "postgres", "sqlite", "قواعد بيانات", "قواعد البيانات"),
    "MongoDB": ("mongodb", "mongo", "مونجو"),
    "Firebase": ("firebase", "firestore", "فايربيز", "فايربيس"),
    "AI/ML": (
        "ai", "machine learning", "deep learning", "llm", "langchain", "openai", "gemini",
        "nlp", "rag", "computer vision", "pytorch", "tensorflow", "ذكاء اصطناعي", "تعلم الاله",
        "تعلم عميق", "نماذج لغويه", "وكيل ذكاء", "ai agent",
    ),
    "Data Science": ("data science", "data analysis", "pandas", "numpy", "power bi", "powerbi", "tableau", "تحليل بيانات", "تحليل البيانات"),
    "Web Scraping": ("scraping", "scraper", "selenium", "playwright", "beautifulsoup", "scrapy", "استخراج بيانات", "سحب بيانات"),
    "Automation/Bots": ("telegram bot", "whatsapp bot", "chatbot", "بوت تليجرام", "بوت واتساب", "شات بوت", "n8n", "zapier", "make.com", "اتمته", "أتمتة"),
    "DevOps/Docker": ("docker", "kubernetes", "k8s", "ci/cd", "devops", "aws", "gcp", "azure", "linux", "سيرفر", "دوكر"),
    "UI/UX": ("ui/ux", "ui ux", "figma", "فيجما", "تصميم واجهات", "تجربه المستخدم", "تجربة المستخدم"),
    "Graphic Design": ("photoshop", "illustrator", "canva", "فوتوشوب", "اليستريتور", "تصميم جرافيك", "لوجو", "هويه بصريه", "هوية بصرية"),
    "Video Editing": ("premiere", "after effects", "capcut", "davinci", "مونتاج", "تعديل فيديو", "تحرير فيديو", "موشن جرافيك", "motion graphics", "فيديو"),
    "Content/Copywriting": ("copywriting", "content writing", "كتابه محتوي", "كتابة محتوى", "كتابه مقالات", "مقالات", "سيناريو"),
    "SEO/Marketing": ("seo", "سيو", "تسويق الكتروني", "اعلانات مموله", "إعلانات ممولة", "meta ads", "google ads", "سوشيال ميديا", "digital marketing"),
    "Translation": ("translation", "ترجمه", "ترجمة", "مترجم", "تدقيق لغوي"),
    "Excel/Office": ("excel", "اكسيل", "اكسل", "google sheets", "word", "powerpoint", "بوربوينت", "ادخال بيانات", "إدخال بيانات"),
    "Odoo/ERP": ("odoo", "اودو", "أودو", "erp", "sap", "crm"),
    "Cybersecurity": ("cybersecurity", "penetration testing", "pentest", "امن سيبراني", "أمن سيبراني"),
    "Unity/Games": ("unity", "unreal", "يونيتي", "تطوير العاب", "تطوير ألعاب"),
    "Backend/API": ("backend", "باك اند", "باك إند", "rest api", "graphql", "microservices"),
    "Frontend": ("frontend", "فرونت اند", "فرونت إند", "تطوير واجهات"),
    "Full-Stack": ("full stack", "fullstack", "full-stack", "فول ستاك"),
}

# Skills that need strict word boundaries in English to avoid false matches (e.g. "ai" in "email", "js" in "objs")
_SHORT_ASCII_ALIASES = frozenset({"ai", "js", "ts", "go", "c#", "c++", "ml", "ui", "ux", "seo", "erp", "crm", "sap", "aws", "gcp", "sql", "php", "rag", "nlp", "k8s", "ios"})

_ENTERPRISE_SCOPE_CUES = (
    "erp", "نظام متكامل", "منصه متكامله", "منصة متكاملة", "multi-vendor", "متعدد التجار",
    "تطبيق ios و android", "اندرويد وايفون", "أندرويد وآيفون", "ios و android",
    "microservices", "لوحه تحكم وتطبيقين", "تطبيق للعميل وتطبيق للمندوب",
    "بوابه دفع وشحن وتتبع", "بوابة دفع وشحن وتتبع", "saas",
)

_LARGE_SCOPE_CUES = (
    "متجر الكتروني", "متجر إلكتروني", "ecommerce", "e-commerce", "تطبيق موبايل", "mobile app",
    "نظام اداره", "نظام إدارة", "crm", "منصه تعليميه", "منصة تعليمية", "lms",
    "داشبورد", "لوحه تحكم", "لوحة تحكم", "تدريب نموذج", "ai platform", "موقع كامل",
    "full stack", "fullstack", "backend و frontend",
)

_MEDIUM_SCOPE_CUES = (
    "موقع تعريفي", "landing page", "صفحه هبوط", "صفحة هبوط", "بوت", "bot", "api",
    "تكامل", "integration", "scraping", "استخراج بيانات", "لوحه", "سكربت", "script",
    "20 فيديو", "10 فيديو", "تعديل موقع", "تطوير ميزه", "تطوير ميزة", "اتمته", "أتمتة",
)

_SCAM_OR_RED_FLAG_CUES: tuple[tuple[str, str], ...] = (
    ("مجان", "يطلب عملاً مجانياً أو عينة مجانية قبل التعاقد"),
    ("بدون مقابل", "يطلب عملاً بدون مقابل مالي واضح"),
    ("free sample", "يطلب عينة مجانية قبل التعاقد"),
    ("free test", "يطلب اختباراً مجانياً غير مدفوع"),
    ("نسبه من الارباح", "الدفع مشروط بنسبة من الأرباح بدون أجر مضمون"),
    ("شراكه فقط", "المقابل شراكة فقط بدون ميزانية واضحة"),
    ("equity only", "المقابل حصة مستقبلية بدون أجر مضمون"),
    ("تعديلات غير محدوده", "يشترط تعديلات غير محدودة (خطر استنزاف الوقت)"),
    ("unlimited revisions", "يشترط تعديلات غير محدودة (Scope Creep)"),
    ("خارج الموقع", "يطلب التواصل أو الدفع خارج المنصة (خطر ضياع الحقوق والحظر)"),
    ("خارج مستقل", "يطلب التعامل خارج مستقل (خطر حظر الحساب وضياع الضمان)"),
    ("pay outside", "يطلب الدفع خارج المنصة بدون حماية"),
    ("تواصل واتساب", "يطلب التواصل المباشر على واتساب قبل التعاقد"),
)

_TIGHT_DEADLINE_CUES = (
    "خلال يوم", "خلال 24 ساعه", "في نفس اليوم", "فورا اليوم", "قبل بكره",
    "عاجل جدا", "within 24 hours", "in 1 day", "today urgently", "asap today",
)

_PLACEHOLDER_PATTERNS = (
    re.compile(r"\[[^\]]*(?:رابط|معرض|اسمك|بورتفوليو|portfolio|your name|link|url|company)[^\]]*\]", re.IGNORECASE),
    re.compile(r"\b(?:example\.com|yourportfolio\.com|yoursite\.com|placeholder)\b", re.IGNORECASE),
    re.compile(r"\{\{[^}]+\}\}"),
)

_YEARS_CLAIM_RE = re.compile(
    r"(?:(?:خبر[هة]|منذ|لمد[هة]|لأكثر\s+من|لاكثر\s+من)\s+(?:أكثر\s+من\s+|اكثر\s+من\s+|تزيد\s+عن\s+|تتجاوز\s+|لمد[هة]\s+)?"
    r"(\d{1,2})\s*(?:\+?\s*)?(?:سنوات|سنين|سنة|سنه|عام|أعوام|اعوام))"
    r"|(?:(?:for\s+(?:over\s+)?|with\s+)?(\d{1,2})\+?\s*(?:years?|yrs?)\s*(?:of\s+experience|experience)?)",
    re.IGNORECASE,
)

_HUGE_COUNT_CLAIM_RE = re.compile(
    r"(?:نفذت|أنجزت|انجزت|قدمت|سلمت|عملت\s+على|completed|delivered|built)\s+"
    r"(?:أكثر\s+من\s+|اكثر\s+من\s+|over\s+|more\s+than\s+)?(\d{2,4})\+?\s*"
    r"(?:مشروع|مشاريع|عميل|عملاء|تطبيق|موقع|projects?|clients?)",
    re.IGNORECASE,
)

_EXPERIENCE_CLAIM_CUES = (
    "لدي خبره", "عندي خبره", "خبره في", "خبير في", "خبير ", "متخصص في", "متخصص ", "مختص ", "محترف ",
    "اتقن", "أجيد", "اجيد", "استخدمت", "اشتغلت ب", "عملت ب", "عملت علي", "نفذت باستخدام", "مطور ", "مبرمج ",
    "i have experience", "experienced in", "expert in", "expert ", "proficient in", "skilled in",
    "specialized in", "senior ", "specialist ",
)

_URL_RE = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 1. Persistent SQLite Table: `job_applications` (Duplicate Prevention)
# ---------------------------------------------------------------------------

async def init_job_applications_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS job_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            canonical_key TEXT NOT NULL,
            platform TEXT DEFAULT '',
            url TEXT NOT NULL,
            project_title TEXT DEFAULT '',
            proposed_cost TEXT DEFAULT '',
            proposed_days TEXT DEFAULT '',
            match_score INTEGER DEFAULT 0,
            risk_level TEXT DEFAULT 'low',
            status TEXT NOT NULL DEFAULT 'submitted',
            notes TEXT DEFAULT '',
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, canonical_key)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_apps_user_key ON job_applications(user_id, canonical_key)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_apps_user_time ON job_applications(user_id, applied_at DESC)"
    )
    await db.commit()


def canonicalize_project_key(url: str, user_id: int = 0) -> str:
    """Return a stable canonical identifier for a job/project URL (e.g. `mostaql.com/project/1297704`)."""
    u = sanitize_and_repair_url(url, user_id=user_id) if user_id else (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return u.lower().strip()
    canon = build_canonical_short_url(u)
    parsed = urlparse(canon)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    path = (parsed.path or "").rstrip("/")
    # Keep distinguishing query IDs on sites like Indeed/Upwork/LinkedIn when path alone isn't unique
    q_keep = ""
    if parsed.query:
        for param in parsed.query.split("&"):
            k = param.split("=", 1)[0].lower()
            if k in ("jk", "jobid", "job_id", "id", "vjk", "currentjobid"):
                q_keep = f"?{param}"
                break
    return f"{host}{path}{q_keep}".lower()


def detect_platform_name(url: str) -> str:
    host = (urlparse(url or "").netloc or "").lower().removeprefix("www.")
    for dom in _JOB_DOMAINS:
        if dom in host:
            return dom.split(".")[0].capitalize()
    return host or "Web"


def is_job_listing_url(url: str, fields_json: str = "", click_text: str = "") -> bool:
    """Detect whether a URL/form interaction is a freelance bid or job application."""
    low_u = (url or "").lower()
    host = (urlparse(low_u).netloc or "").removeprefix("www.")
    is_job_dom = any(dom in host for dom in _JOB_DOMAINS)
    has_job_path = any(seg in low_u for seg in _JOB_PATH_SEGMENTS)
    if is_job_dom and has_job_path:
        return True
    # Also detect generic company/portal application forms by button/field cues
    norm_btn = normalize_text(click_text or "")
    if any(normalize_text(cue) in norm_btn for cue in _APPLY_BUTTON_CUES):
        return True
    low_fields = (fields_json or "").lower()
    if has_job_path and any(tok in low_fields for tok in ("proposal", "cover_letter", "coverletter", "cost", "period", "details", "resume")):
        return True
    return False


async def check_duplicate_application(user_id: int, url: str) -> dict | None:
    """Return the existing application record if `user_id` already applied to this project/job."""
    await init_job_applications_table()
    ckey = canonicalize_project_key(url, user_id=user_id)
    if not ckey:
        return None
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
                   match_score, risk_level, status, applied_at
            FROM job_applications
            WHERE user_id = ? AND canonical_key = ? AND status IN ('submitted', 'already_on_site')
            LIMIT 1
            """,
            (user_id, ckey),
        )
    ).fetchone()
    return dict(row) if row else None


async def record_job_application(
    user_id: int,
    url: str,
    project_title: str = "",
    proposed_cost: str = "",
    proposed_days: str = "",
    match_score: int = 0,
    risk_level: str = "low",
    status: str = "submitted",
    notes: str = "",
) -> None:
    """Persist a verified job/freelance application in SQLite + trigger async cloud DB backup."""
    await init_job_applications_table()
    clean_url = sanitize_and_repair_url(url, user_id=user_id)
    ckey = canonicalize_project_key(clean_url, user_id=user_id)
    if not ckey:
        return
    platform = detect_platform_name(clean_url)
    db = await get_db()
    await db.execute(
        """
        INSERT INTO job_applications
            (user_id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
             match_score, risk_level, status, notes, applied_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, canonical_key) DO UPDATE SET
            url = excluded.url,
            project_title = CASE WHEN excluded.project_title != '' THEN excluded.project_title ELSE job_applications.project_title END,
            proposed_cost = CASE WHEN excluded.proposed_cost != '' THEN excluded.proposed_cost ELSE job_applications.proposed_cost END,
            proposed_days = CASE WHEN excluded.proposed_days != '' THEN excluded.proposed_days ELSE job_applications.proposed_days END,
            match_score = CASE WHEN excluded.match_score > 0 THEN excluded.match_score ELSE job_applications.match_score END,
            risk_level = excluded.risk_level,
            status = excluded.status,
            notes = excluded.notes,
            applied_at = CURRENT_TIMESTAMP
        """,
        (
            user_id,
            ckey,
            platform,
            clean_url[:400],
            (project_title or "").strip()[:180],
            str(proposed_cost or "").strip()[:40],
            str(proposed_days or "").strip()[:40],
            int(match_score or 0),
            (risk_level or "low").strip()[:20],
            (status or "submitted").strip()[:30],
            (notes or "").strip()[:240],
        ),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass


async def get_user_applied_jobs(user_id: int, limit: int = 20) -> list[dict]:
    await init_job_applications_table()
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, canonical_key, platform, url, project_title, proposed_cost, proposed_days,
                   match_score, risk_level, status, applied_at
            FROM job_applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, max(1, min(limit, 50))),
        )
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 2. Skills Profile Loader + Skill Extractor
# ---------------------------------------------------------------------------

def _alias_in_text(alias: str, raw_low: str, norm_txt: str) -> bool:
    if alias in _SHORT_ASCII_ALIASES:
        # Require strict token boundary for short ASCII tokens like "ai", "js", "go"
        escaped = re.escape(alias)
        return bool(re.search(rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])", raw_low))
    if alias.isascii():
        escaped = re.escape(alias)
        return bool(re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", raw_low))
    return normalize_text(alias) in norm_txt


def extract_skills_from_text(text: str) -> set[str]:
    """Extract canonical skill tags from any Arabic/English text."""
    if not text:
        return set()
    raw_low = text.lower()
    norm_txt = normalize_text(text)
    found: set[str] = set()
    for skill_name, aliases in _SKILL_CATALOG.items():
        if any(_alias_in_text(al, raw_low, norm_txt) for al in aliases):
            found.add(skill_name)
    return found


def _extract_max_years(text: str) -> int | None:
    vals: list[int] = []
    for m in _YEARS_CLAIM_RE.finditer(text or ""):
        num_str = m.group(1) or m.group(2)
        if num_str and num_str.isdigit():
            vals.append(int(num_str))
    return max(vals) if vals else None


async def load_user_skills_profile(user_id: int) -> dict:
    """Aggregate the user's real verified profile from Smart Profile, Migrated Memory, and DB Memories."""
    from core.db import get_memories
    from features.smart_profile import get_smart_profile

    parts: list[str] = []
    try:
        smart = await get_smart_profile(user_id)
    except Exception:
        smart = None
    if smart:
        for k in ("full_name", "role_title", "skills", "portfolio_url", "bio_summary"):
            if smart.get(k):
                parts.append(smart[k])

    # Migrated memory (core_digest + professional/technical/projects sections)
    try:
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT core_digest, sections_json FROM user_migrated_memories WHERE user_id = ?",
                (user_id,),
            )
        ).fetchone()
        if row:
            if row["core_digest"]:
                parts.append(str(row["core_digest"]))
            try:
                secs = json.loads(row["sections_json"] or "{}")
                if isinstance(secs, dict):
                    for title, body in secs.items():
                        tl = normalize_text(title)
                        if any(
                            h in tl
                            for h in (
                                "professional", "skill", "tech", "project", "education", "work", "career",
                                "مهني", "مهار", "تقني", "مشاريع", "تعليم", "خبره", "عمل",
                            )
                        ):
                            parts.append(str(body))
            except Exception:
                pass
    except Exception:
        pass

    # Long-term saved memories
    try:
        mems = await get_memories(user_id)
        for m in mems:
            if m.get("fact"):
                parts.append(str(m["fact"]))
    except Exception:
        pass

    raw_combined = "\n".join(p for p in parts if p).strip()
    known_skills = extract_skills_from_text(raw_combined)
    # Also include raw skill comma-separated tokens from Smart Profile
    explicit_tokens: set[str] = set()
    if smart and smart.get("skills"):
        for tok in re.split(r"[,،/|•\n]+", smart["skills"]):
            t = normalize_text(tok)
            if len(t) >= 2:
                explicit_tokens.add(t)

    portfolio_urls = [u.rstrip(".,;:!)").lower() for u in _URL_RE.findall(raw_combined)]
    max_years = _extract_max_years(raw_combined)
    is_student = any(
        cue in normalize_text(raw_combined)
        for cue in ("طالب", "كليه", "جامعه", "student", "undergraduate", "fresh grad")
    )

    return {
        "has_profile": bool(raw_combined and (known_skills or explicit_tokens or (smart and (smart.get("role_title") or smart.get("bio_summary"))))),
        "smart_profile": smart or {},
        "raw_text": raw_combined,
        "known_skills": known_skills,
        "explicit_tokens": explicit_tokens,
        "portfolio_urls": portfolio_urls,
        "max_years": max_years,
        "is_student": is_student,
    }


# ---------------------------------------------------------------------------
# 3. Project Matcher
# ---------------------------------------------------------------------------

def match_project_to_skills(project_text: str, profile: dict) -> dict:
    """Evaluate how well a job/project fits the user's real Skills Profile."""
    req_skills = extract_skills_from_text(project_text)
    if not profile.get("has_profile"):
        return {
            "score": None,
            "verdict": "profile_missing",
            "label_ar": "⚠️ ملف مهاراتك غير مكتمل بعد (أضف مهاراتك عبر /profile لتقييم أدق)",
            "required_skills": sorted(req_skills),
            "matched_skills": [],
            "missing_skills": sorted(req_skills),
        }

    user_skills: set[str] = set(profile.get("known_skills") or set())
    matched = sorted(req_skills & user_skills)
    missing = sorted(req_skills - user_skills)

    if req_skills:
        base_ratio = len(matched) / len(req_skills)
        # Small boost if user's role title or explicit custom skills appear in project text
        proj_norm = normalize_text(project_text)
        extra_hits = sum(1 for tok in (profile.get("explicit_tokens") or set()) if tok in proj_norm)
        score = min(100, int(round(base_ratio * 100)) + min(15, extra_hits * 5))
        if not matched and extra_hits == 0:
            score = min(score, 20)
    else:
        # General non-technical project: compare token overlap with user's role + bio + explicit skills
        proj_norm = normalize_text(project_text)
        role_bio = normalize_text(
            f"{profile.get('smart_profile', {}).get('role_title', '')} "
            f"{profile.get('smart_profile', {}).get('skills', '')}"
        )
        role_tokens = [w for w in re.findall(r"\w{3,}", role_bio) if len(w) >= 3]
        hits = sum(1 for w in set(role_tokens) if w in proj_norm)
        score = min(90, 40 + hits * 15) if hits else 35

    if score >= 75:
        verdict = "strong_match"
        badge = "🟢 مناسب جداً"
    elif score >= 45:
        verdict = "partial_match"
        badge = "🟡 مناسب جزئياً"
    else:
        verdict = "weak_match"
        badge = "🔴 غير مناسب لمهاراتك الحالية"

    return {
        "score": score,
        "verdict": verdict,
        "label_ar": f"{score}% ({badge})",
        "required_skills": sorted(req_skills),
        "matched_skills": matched,
        "missing_skills": missing,
    }


# ---------------------------------------------------------------------------
# 4. Budget/Duration Parser & Estimator
# ---------------------------------------------------------------------------

def parse_stated_budget_and_duration(project_text: str) -> tuple[dict | None, dict | None]:
    """Extract stated client budget range (min/max/currency) and duration (days) from project text."""
    txt = project_text or ""
    budget: dict | None = None

    # Patterns: "$50 - $100", "25 - 50 دولار", "50$ - 100$", "5000 - 10000 جنيه", "الميزانية 100 دولار"
    m_range_usd = re.search(
        r"(?:\$\s*(\d{1,6})\s*[-–إلىالى]+\s*\$?\s*(\d{1,6}))"
        r"|(?:(\d{1,6})\s*\$?\s*[-–إلىالى]+\s*(\d{1,6})\s*(?:\$|دولار|usd))",
        txt,
        re.IGNORECASE,
    )
    if m_range_usd:
        a = int(m_range_usd.group(1) or m_range_usd.group(3))
        b = int(m_range_usd.group(2) or m_range_usd.group(4))
        budget = {"min": min(a, b), "max": max(a, b), "currency": "USD"}
    else:
        m_range_egp = re.search(
            r"(\d{2,7})\s*[-–إلىالى]+\s*(\d{2,7})\s*(?:جنيه|ج\.م|egp|ريال|sar|درهم|aed)",
            txt,
            re.IGNORECASE,
        )
        if m_range_egp:
            a, b = int(m_range_egp.group(1)), int(m_range_egp.group(2))
            cur = "SAR" if any(k in m_range_egp.group(0).lower() for k in ("ريال", "sar")) else (
                "AED" if any(k in m_range_egp.group(0).lower() for k in ("درهم", "aed")) else "EGP"
            )
            budget = {"min": min(a, b), "max": max(a, b), "currency": cur}
        else:
            m_single_usd = re.search(
                r"(?:الميزاني[هة]|السعر|budget|price)\s*[:\-]?\s*\$?\s*(\d{1,6})\s*(?:\$|دولار|usd)?",
                txt,
                re.IGNORECASE,
            )
            if m_single_usd:
                val = int(m_single_usd.group(1))
                budget = {"min": val, "max": val, "currency": "USD"}

    duration: dict | None = None
    m_days = re.search(
        r"(?:مد[هة]\s+التنفيذ|المد[هة]|التسليم|duration|deadline)?\s*[:\-]?\s*(\d{1,3})\s*(?:يوم|أيام|ايام|يوما|يوماً|days?)",
        txt,
        re.IGNORECASE,
    )
    if m_days:
        d = int(m_days.group(1))
        if 1 <= d <= 365:
            duration = {"days": d}
    elif re.search(r"أسبوعين|اسبوعين|2\s*weeks?", txt, re.IGNORECASE):
        duration = {"days": 14}
    elif re.search(r"أسبوع|اسبوع|1\s*week", txt, re.IGNORECASE):
        duration = {"days": 7}
    elif re.search(r"شهر|1\s*month", txt, re.IGNORECASE):
        duration = {"days": 30}

    return budget, duration


def classify_project_scope(project_text: str) -> str:
    """Classify project size into `small`, `medium`, `large`, or `enterprise`."""
    norm = normalize_text(project_text)
    if any(normalize_text(c) in norm for c in _ENTERPRISE_SCOPE_CUES):
        return "enterprise"
    large_hits = sum(1 for c in _LARGE_SCOPE_CUES if normalize_text(c) in norm)
    if large_hits >= 2 or (large_hits >= 1 and len(norm) > 650):
        return "large"
    if large_hits == 1 or any(normalize_text(c) in norm for c in _MEDIUM_SCOPE_CUES) or len(norm) > 400:
        return "medium"
    return "small"


def estimate_project_price_and_duration(
    project_text: str,
    scope_size: str,
    stated_budget: dict | None,
    stated_duration: dict | None,
) -> dict:
    """Compute realistic price & duration estimates, reconciled with any stated client range."""
    # Baseline USD ranges by scope size
    baselines = {
        "small": (35, 100, 2, 5),
        "medium": (100, 350, 5, 14),
        "large": (350, 1000, 14, 30),
        "enterprise": (900, 2500, 30, 60),
    }
    est_min, est_max, days_min, days_max = baselines.get(scope_size, baselines["medium"])
    currency = "USD"
    budget_note = ""

    if stated_budget:
        currency = stated_budget.get("currency") or "USD"
        s_min = int(stated_budget["min"])
        s_max = int(stated_budget["max"])
        if currency == "USD":
            # Check if client's max budget is severely below fair scope minimum
            if s_max < int(est_min * 0.65):
                budget_note = f"الميزانية المعلنة (${s_min}–${s_max}) أقل من القيمة العادلة لحجم المشروع (${est_min}–${est_max})"
                rec_cost = s_max
            else:
                # Target sweet spot inside client's stated range (~65% of range)
                rec_cost = max(s_min, min(s_max, int(round(s_min + (s_max - s_min) * 0.65))))
                est_min, est_max = s_min, s_max
        else:
            rec_cost = max(s_min, min(s_max, int(round(s_min + (s_max - s_min) * 0.65))))
            est_min, est_max = s_min, s_max
    else:
        rec_cost = int(round((est_min + est_max) / 2))

    if stated_duration and stated_duration.get("days"):
        s_days = int(stated_duration["days"])
        rec_days = max(1, s_days)
        if s_days < days_min and scope_size in ("large", "enterprise"):
            days_note = f"المدة المطلوبة ({s_days} يوم) ضيقة جداً مقارنة بحجم المشروع (المتوقع {days_min}–{days_max} يوم)"
        else:
            days_note = ""
            days_min, days_max = max(1, s_days - 2), s_days + 2
    else:
        rec_days = int(round((days_min + days_max) / 2))
        days_note = ""

    scope_ar = {
        "small": "صغير",
        "medium": "متوسط",
        "large": "كبير",
        "enterprise": "ضخم / متكامل",
    }.get(scope_size, "متوسط")

    sym = "$" if currency == "USD" else f" {currency}"
    return {
        "scope_size": scope_size,
        "scope_ar": scope_ar,
        "currency": currency,
        "est_cost_min": est_min,
        "est_cost_max": est_max,
        "recommended_cost": rec_cost,
        "est_days_min": days_min,
        "est_days_max": days_max,
        "recommended_days": rec_days,
        "stated_budget": stated_budget,
        "stated_duration": stated_duration,
        "budget_note": budget_note,
        "days_note": days_note,
        "summary_ar": f"{est_min}–{est_max}{sym} • {days_min}–{days_max} يوم",
    }


# ---------------------------------------------------------------------------
# 5. Risk Analyzer
# ---------------------------------------------------------------------------

def analyze_project_risks(
    project_text: str,
    scope_size: str,
    stated_budget: dict | None,
    stated_duration: dict | None,
    estimate: dict,
) -> dict:
    """Detect concrete scope, budget, deadline, vagueness, and scam red flags."""
    norm = normalize_text(project_text)
    risks: list[str] = []
    severity_points = 0

    # 1. Explicit red flags / scams / off-platform / unpaid samples
    for cue, desc in _SCAM_OR_RED_FLAG_CUES:
        if normalize_text(cue) in norm:
            if desc not in risks:
                risks.append(desc)
                severity_points += 3

    # 2. Unrealistic budget vs scope
    if estimate.get("budget_note"):
        risks.append(estimate["budget_note"])
        severity_points += 3

    # 3. Tight / unrealistic deadline
    if estimate.get("days_note"):
        risks.append(estimate["days_note"])
        severity_points += 2
    elif scope_size in ("medium", "large", "enterprise") and any(
        normalize_text(c) in norm for c in _TIGHT_DEADLINE_CUES
    ):
        risks.append("العميل يطلب تسليماً عاجلاً جداً قد يسبب ضغطاً عالياً على الجودة")
        severity_points += 2

    # 4. Vague / under-specified requirements
    clean_body = re.sub(r"\s+", " ", project_text or "").strip()
    if len(clean_body) < 110:
        risks.append("وصف المشروع قصير أو غامض — يُفضّل تثبيت المتطلبات والمخرجات كتابياً قبل البدء")
        severity_points += 1
    elif any(k in norm for k in ("تفاصيل علي الخاص", "التفاصيل علي الخاص", "اشرحلك علي الخاص", "details in dm")):
        risks.append("تفاصيل المشروع غير مذكورة بالكامل ومؤجلة للمراسلة الخاصة")
        severity_points += 1

    # 5. Enterprise/large scope warning
    if scope_size == "enterprise":
        risks.append("حجم المشروع ضخم جداً — يُنصح بتقسيمه إلى مراحل (Milestones) واضحة")
        severity_points += 2
    elif scope_size == "large":
        risks.append("المشروع كبير نسبياً — تأكد من تحديد نطاق التسليم وحدود التعديلات")
        severity_points += 1

    # 6. High competition cue
    m_bids = re.search(r"(\d{2,3})\s*(?:عرض|عروض|proposals?|bids?)", project_text or "", re.IGNORECASE)
    if m_bids and int(m_bids.group(1)) >= 25:
        risks.append(f"منافسة مرتفعة ({m_bids.group(1)} عرض حتى الآن)")
        severity_points += 1

    if severity_points >= 4:
        level, label_ar = "high", "🔴 عالية"
    elif severity_points >= 2:
        level, label_ar = "medium", "🟡 متوسطة"
    else:
        level, label_ar = "low", "🟢 منخفضة"

    return {
        "level": level,
        "label_ar": label_ar,
        "risks": risks[:4],
    }


# ---------------------------------------------------------------------------
# 6. Skills Profile + Anti-Fabrication Validator
# ---------------------------------------------------------------------------

def extract_proposal_fields(fields_json: str) -> dict:
    """Extract proposal text, proposed cost, and proposed days from `fields_json`."""
    proposal_text = ""
    proposed_cost = ""
    proposed_days = ""
    try:
        parsed = json.loads(fields_json or "[]")
        if isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                target = str(item.get("label") or item.get("target") or item.get("name") or "").lower()
                val = str(item.get("value") or "").strip()
                if not val:
                    continue
                if any(k in target for k in ("cost", "price", "budget", "amount", "salary")):
                    proposed_cost = val
                elif any(k in target for k in ("period", "duration", "days", "deadline")):
                    proposed_days = val
                elif any(k in target for k in ("detail", "desc", "proposal", "cover", "message", "body", "content", "textarea", "contenteditable")) or len(val) > len(proposal_text):
                    if len(val) > len(proposal_text):
                        proposal_text = val
    except Exception:
        pass
    return {
        "proposal_text": proposal_text,
        "proposed_cost": proposed_cost,
        "proposed_days": proposed_days,
    }


def validate_proposal_against_profile(
    proposal_text: str,
    profile: dict,
    project_text: str = "",
    proposed_cost: str = "",
    proposed_days: str = "",
    estimate: dict | None = None,
) -> dict:
    """Strict anti-fabrication & quality validator for drafted job proposals.

    Blocks:
    - Unreplaced placeholders (`[رابط معرض أعمالك]`, `[Your Name]`, `example.com`)
    - Fabricated portfolio/external URLs not present in the user's real profile
    - Fabricated skills claimed as personal expertise when missing from the user's verified profile
    - Exaggerated/unverified years of experience or fake massive project counts
    - Empty/spammy proposals (< 45 chars)
    """
    blocking: list[str] = []
    warnings: list[str] = []
    prop = (proposal_text or "").strip()

    if prop and len(prop) < 45:
        blocking.append("نص العرض قصير جداً وعام — يجب كتابة عرض مخصص يوضح فهمك لتفاصيل المشروع وخطة التنفيذ.")

    # 1. Unreplaced placeholders
    for pat in _PLACEHOLDER_PATTERNS:
        m = pat.search(prop)
        if m:
            blocking.append(f"العرض يحتوي على نص تجريبي غير مستبدل ({m.group(0)}) — احذفه أو استبدله ببيانات المستخدم الحقيقية.")
            break

    # 2. Fabricated external URLs not in user's profile or project page
    profile_urls = set(profile.get("portfolio_urls") or [])
    project_urls = {u.rstrip(".,;:!)").lower() for u in _URL_RE.findall(project_text or "")}
    allowed_hosts = {
        (urlparse(u).netloc or "").lower().removeprefix("www.")
        for u in (profile_urls | project_urls)
        if urlparse(u).netloc
    }
    for found_u in _URL_RE.findall(prop):
        clean_u = found_u.rstrip(".,;:!)").lower()
        found_host = (urlparse(clean_u).netloc or "").lower().removeprefix("www.")
        if clean_u not in profile_urls and clean_u not in project_urls and found_host not in allowed_hosts:
            blocking.append(f"رابط خارجي غير موثّق في ملف المستخدم ({found_u}) — ممنوع اختلاق روابط بورتفوليو أو أعمال غير حقيقية.")
            break

    if profile.get("has_profile"):
        known_skills: set[str] = set(profile.get("known_skills") or set())
        # 3. Check for fabricated skills claimed in first-person sentences
        fabricated_skills: list[str] = []
        sentences = re.split(r"[\n.!؟?،,]+", prop)
        for sent in sentences:
            s_norm = normalize_text(sent)
            if not s_norm:
                continue
            has_claim_verb = any(normalize_text(c) in s_norm for c in _EXPERIENCE_CLAIM_CUES)
            if not has_claim_verb:
                continue
            sent_skills = extract_skills_from_text(sent)
            for sk in sorted(sent_skills):
                if sk not in known_skills and sk not in fabricated_skills:
                    fabricated_skills.append(sk)
        if fabricated_skills:
            blocking.append(
                f"ادّعاء مهارات غير موجودة في ملفك الحقيقي ({', '.join(fabricated_skills[:4])}) — ممنوع اختلاق خبرات غير حقيقية."
            )

        # 4. Exaggerated years of experience
        claimed_years = _extract_max_years(prop)
        prof_years = profile.get("max_years")
        if claimed_years is not None:
            if prof_years is not None and claimed_years > prof_years + 1:
                blocking.append(
                    f"العرض يدّعي {claimed_years} سنوات خبرة بينما المسجل في ملفك {prof_years} سنوات فقط."
                )
            elif prof_years is None and (claimed_years >= 3 or profile.get("is_student")):
                blocking.append(
                    f"العرض يدّعي {claimed_years} سنوات خبرة غير موثّقة في ملفك — احذف هذا الادّعاء واذكر مهاراتك الفعلية فقط."
                )

        # 5. Fabricated massive past-project counts (e.g. "نفذت أكثر من 50 مشروع")
        m_cnt = _HUGE_COUNT_CLAIM_RE.search(prop)
        if m_cnt:
            cnt_val = int(m_cnt.group(1))
            if cnt_val >= 10 and str(cnt_val) not in (profile.get("raw_text") or ""):
                blocking.append(
                    f"العرض يدّعي تنفيذ {cnt_val}+ مشروع/عميل غير موثّق في ملفك — ممنوع اختلاق أرقام أو خبرات سابقة."
                )
    else:
        warnings.append("ملفك الذكي (/profile) غير مكتمل بعد — يُنصح بإضافة مهاراتك الحقيقية لتفعيل المطابقة الدقيقة.")

    # 6. Validate proposed cost & days against stated budget / sanity bounds
    if proposed_cost:
        num_c = re.search(r"\d+(?:\.\d+)?", proposed_cost)
        if num_c:
            c_val = float(num_c.group(0))
            if c_val <= 0:
                blocking.append("قيمة العرض غير صالحة (يجب أن تكون أكبر من صفر).")
            elif estimate and estimate.get("stated_budget"):
                sb = estimate["stated_budget"]
                if c_val < float(sb["min"]) * 0.8:
                    warnings.append(f"السعر المقترح ({proposed_cost}) أقل من الحد الأدنى المعلن ({sb['min']}) وقد يرفضه الموقع.")
                elif c_val > float(sb["max"]) * 1.5:
                    warnings.append(f"السعر المقترح ({proposed_cost}) أعلى بكثير من ميزانية العميل المعلنة ({sb['max']}).")

    if proposed_days:
        num_d = re.search(r"\d+", proposed_days)
        if num_d:
            d_val = int(num_d.group(0))
            if d_val <= 0:
                blocking.append("مدة التنفيذ غير صالحة (يجب أن تكون يوماً واحداً على الأقل).")
            elif estimate and estimate.get("scope_size") in ("large", "enterprise") and d_val <= 2:
                warnings.append(f"مدة التنفيذ المقترحة ({d_val} يوم) قصيرة جداً لحجم المشروع ({estimate['scope_ar']}).")

    return {
        "ok": len(blocking) == 0,
        "blocking_issues": blocking,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 7. Unified Evaluation Pipeline (Read-Time + Pre-Confirm Gate)
# ---------------------------------------------------------------------------

async def evaluate_project_for_user(
    user_id: int,
    url: str,
    project_text: str,
    project_title: str = "",
) -> dict:
    """Run Matcher + Risk Analyzer + Estimator + Duplicate Check for a job/project."""
    profile = await load_user_skills_profile(user_id)
    dup = await check_duplicate_application(user_id, url) if url else None
    full_text = f"{project_title}\n{project_text}".strip()
    scope_size = classify_project_scope(full_text)
    stated_budget, stated_duration = parse_stated_budget_and_duration(full_text)
    estimate = estimate_project_price_and_duration(full_text, scope_size, stated_budget, stated_duration)
    match = match_project_to_skills(full_text, profile)
    risk = analyze_project_risks(full_text, scope_size, stated_budget, stated_duration, estimate)

    return {
        "url": url,
        "canonical_key": canonicalize_project_key(url, user_id=user_id) if url else "",
        "project_title": project_title,
        "duplicate": dup,
        "profile": profile,
        "match": match,
        "risk": risk,
        "estimate": estimate,
    }


def format_evaluation_for_agent(ev: dict) -> str:
    """Compact deterministic assessment injected into tool output when reading a job page."""
    lines = ["--- JOB_APPLICATION_ANALYSIS (MANDATORY RULES) ---"]
    dup = ev.get("duplicate")
    if dup:
        lines.append(
            f"DUPLICATE_WARNING: ALREADY APPLIED to this project on {dup.get('applied_at', '')} "
            f"(cost={dup.get('proposed_cost', '-')}, days={dup.get('proposed_days', '-')}). "
            "DO NOT apply again — tell the user they already applied!"
        )
    m = ev["match"]
    r = ev["risk"]
    est = ev["estimate"]
    prof = ev["profile"]

    lines.append(f"PROJECT_MATCH: {m['label_ar']}")
    if m["matched_skills"]:
        lines.append(f"- Matched real skills: {', '.join(m['matched_skills'])}")
    if m["missing_skills"]:
        lines.append(f"- Missing skills (NEVER claim these!): {', '.join(m['missing_skills'])}")
    lines.append(f"SCOPE_AND_RISK: Size={est['scope_ar']} | Risk={r['label_ar']}")
    if r["risks"]:
        for rk in r["risks"]:
            lines.append(f"- Risk flag: {rk}")
    lines.append(
        f"PRICE_AND_TIME_ESTIMATE: {est['summary_ar']} "
        f"(Recommended: {est['recommended_cost']} {est['currency']}, {est['recommended_days']} days)"
    )
    if prof.get("has_profile"):
        known = ", ".join(sorted(prof["known_skills"])) or prof.get("smart_profile", {}).get("skills", "")
        lines.append(f"VERIFIED_USER_SKILLS_ONLY: {known}")
        if prof.get("portfolio_urls"):
            lines.append(f"VERIFIED_PORTFOLIO_URLS: {', '.join(prof['portfolio_urls'][:3])}")
    else:
        lines.append("VERIFIED_USER_SKILLS_ONLY: (Profile empty — do NOT invent years of experience, fake clients, or fake portfolio links!)")
    lines.append(
        "STRICT RULE: Only apply if suitable (or warn the user clearly if match is weak / risk is high). "
        "NEVER fabricate skills, years of experience, or portfolio links not in VERIFIED_USER_SKILLS_ONLY. "
        "Present your evaluation to the user in ARABIC whenever the user wrote in Arabic (never switch to English just because tool metadata is in English)."
    )
    return "\n".join(lines)


def render_job_assessment_html(assessment: dict) -> str:
    """Render a clean, scannable HTML summary block inside the Telegram Confirmation Card."""
    if not assessment:
        return ""
    lines = ["📊 <b>تقييم المشروع قبل التقديم:</b>"]
    match_lbl = str(assessment.get("match_label") or "").strip()
    if match_lbl:
        matched = assessment.get("matched_skills") or []
        missing = assessment.get("missing_skills") or []
        m_extra = f" ({', '.join(matched[:4])})" if matched else ""
        lines.append(f"• التوافق مع مهاراتك: <b>{_html.escape(match_lbl)}</b>{_html.escape(m_extra)}")
        if missing:
            lines.append(f"• مهارات غير مسجلة بملفك: {_html.escape(', '.join(missing[:4]))}")
    scope_ar = str(assessment.get("scope_ar") or "").strip()
    risk_lbl = str(assessment.get("risk_label") or "").strip()
    if scope_ar or risk_lbl:
        lines.append(f"• الحجم والمخاطر: <b>{_html.escape(scope_ar)}</b> • مخاطرة <b>{_html.escape(risk_lbl)}</b>")
    for rk in (assessment.get("risks") or [])[:2]:
        lines.append(f"  ⚠️ {_html.escape(str(rk))}")
    est_sum = str(assessment.get("estimate_summary") or "").strip()
    if est_sum:
        lines.append(f"• التقدير العادل: {_html.escape(est_sum)}")
    for w in (assessment.get("warnings") or [])[:2]:
        lines.append(f"  ℹ️ {_html.escape(str(w))}")
    if assessment.get("honesty_verified"):
        lines.append("• التحقق من الصدق: ✅ متوافق مع مهاراتك الحقيقية بدون خبرات مختلقة")
    return "\n".join(lines)


async def run_pre_apply_gates(
    user_id: int,
    url: str,
    fields_json: str,
    click_text: str,
) -> tuple[bool, str, dict]:
    """Enforce ALL pre-submission gates for freelance/job applications.

    Returns `(allowed, block_message_if_blocked, job_metadata_for_payload)`.
    Gates enforced in strict order:
    1. Duplicate Prevention Gate (SQLite `job_applications`)
    2. Workflow Gate (must have read the project page first!)
    3. Project Matcher + Risk Analyzer + Estimator (on the real read project content)
    4. Skills Profile + Anti-Fabrication Validation (blocks invented skills/years/links/placeholders)
    """
    if not is_job_listing_url(url, fields_json=fields_json, click_text=click_text):
        return True, "", {}

    clean_url = sanitize_and_repair_url(url, user_id=user_id)
    short_u = format_short_display_url(clean_url)

    # Gate 1: Duplicate Prevention (persistent across ALL chats & restarts!)
    dup = await check_duplicate_application(user_id, clean_url)
    if dup:
        applied_at = str(dup.get("applied_at") or "")[:16]
        prev_cost = str(dup.get("proposed_cost") or "").strip()
        cost_part = f" بقيمة {prev_cost}" if prev_cost else ""
        return (
            False,
            f"DUPLICATE_APPLICATION_BLOCKED: You ALREADY submitted an application to this exact project "
            f"({short_u}) on {applied_at}{cost_part}. Duplicate applications are permanently blocked. "
            "Inform the user clearly in Arabic that they already applied to this project and offer to find another suitable project.",
            {},
        )

    # Gate 2: Workflow Gate — MUST read full project details BEFORE applying!
    snapshot = get_read_page_snapshot(user_id, clean_url)
    if not snapshot or len((snapshot.get("text") or "").strip()) < 25:
        return (
            False,
            f"WORKFLOW_GATE_BLOCKED: You MUST read the full project/job page details FIRST via "
            f"`browse_website_via_phone(url='{clean_url}', mode='read')` BEFORE drafting or submitting an application! "
            "Read the full description, budget, duration, and requirements now so Project Matcher, Risk Analyzer, "
            "and Estimator can verify fit, then call `mode='edit'`.",
            {},
        )

    project_text = str(snapshot.get("text") or "")
    project_title = str(snapshot.get("title") or "")

    # Gate 3: Evaluate Project (Matcher + Risk Analyzer + Estimator)
    ev = await evaluate_project_for_user(user_id, clean_url, project_text, project_title=project_title)

    # Gate 4: Validate Proposal against Real Skills Profile (Anti-Fabrication!)
    extracted = extract_proposal_fields(fields_json)
    val = validate_proposal_against_profile(
        proposal_text=extracted["proposal_text"],
        profile=ev["profile"],
        project_text=project_text,
        proposed_cost=extracted["proposed_cost"],
        proposed_days=extracted["proposed_days"],
        estimate=ev["estimate"],
    )
    if not val["ok"]:
        issues_str = "\n".join(f"- {iss}" for iss in val["blocking_issues"])
        known = ", ".join(sorted(ev["profile"].get("known_skills") or set())) or "none listed yet"
        return (
            False,
            "PROPOSAL_VALIDATION_FAILED: The drafted proposal violated the Anti-Fabrication / Quality Guard:\n"
            f"{issues_str}\n"
            f"User's ONLY verified skills: {known}.\n"
            "Rewrite the proposal honestly using ONLY the user's real skills/profile (no fabricated years, skills, links, or placeholders), "
            "and call `browse_website_via_phone(mode='edit', ...)` again.",
            {},
        )

    assessment = {
        "project_title": project_title,
        "canonical_key": ev["canonical_key"],
        "match_score": ev["match"]["score"] if ev["match"]["score"] is not None else 0,
        "match_label": ev["match"]["label_ar"],
        "matched_skills": ev["match"]["matched_skills"],
        "missing_skills": ev["match"]["missing_skills"],
        "scope_ar": ev["estimate"]["scope_ar"],
        "risk_level": ev["risk"]["level"],
        "risk_label": ev["risk"]["label_ar"],
        "risks": ev["risk"]["risks"],
        "estimate_summary": ev["estimate"]["summary_ar"],
        "proposed_cost": extracted["proposed_cost"],
        "proposed_days": extracted["proposed_days"],
        "warnings": val["warnings"],
        "honesty_verified": bool(ev["profile"].get("has_profile")),
    }
    return True, "", {"job_apply": True, "job_assessment": assessment}


# ---------------------------------------------------------------------------
# 8. Agent Tools (`evaluate_job_opportunity` + `list_applied_jobs`)
# ---------------------------------------------------------------------------

def build_job_apply_agent_tools(user_id: int, _mark) -> list:
    async def evaluate_job_opportunity(url: str = "", project_description: str = "") -> str:
        """Analyze any freelance project or job opportunity BEFORE applying:
        checks Duplicate Prevention history, Project Matcher score against the user's real skills profile,
        Risk Analyzer (scope size + red flags), and Fair Price & Duration Estimator."""
        _mark("evaluate_job_opportunity", url=url[:100])
        clean_url = sanitize_and_repair_url(url, user_id=user_id) if url.strip() else ""
        text_to_eval = (project_description or "").strip()
        title = ""
        if clean_url:
            snap = get_read_page_snapshot(user_id, clean_url)
            if snap:
                title = str(snap.get("title") or "")
                if not text_to_eval:
                    text_to_eval = str(snap.get("text") or "")
        if not text_to_eval and clean_url:
            return (
                f"WORKFLOW_GATE_BLOCKED: Read the full job page first via "
                f"`browse_website_via_phone(url='{clean_url}', mode='read')` or `read_webpage(url='{clean_url}')` "
                "so I can analyze its exact requirements, risks, and budget."
            )
        ev = await evaluate_project_for_user(user_id, clean_url, text_to_eval, project_title=title)
        return format_evaluation_for_agent(ev)

    async def list_applied_jobs(limit: int = 15) -> str:
        """Show the user's persistent history of jobs/projects they already applied to (across all chats)."""
        _mark("list_applied_jobs", limit=limit)
        apps = await get_user_applied_jobs(user_id, limit=limit)
        if not apps:
            return "لا توجد تقديمات مسجلة في سجل التقديمات حتى الآن."
        lines = [f"📋 سجل تقديماتك المسجلة ({len(apps)}):"]
        for idx, a in enumerate(apps, 1):
            short_u = format_short_display_url(a.get("url") or "")
            title = a.get("project_title") or short_u
            cost = f" • {a['proposed_cost']}" if a.get("proposed_cost") else ""
            days = f" • {a['proposed_days']} يوم" if a.get("proposed_days") else ""
            dt = str(a.get("applied_at") or "")[:10]
            ref_part = f" ({short_u})" if short_u and short_u != title else ""
            lines.append(f"{idx}. {title}{ref_part}{cost}{days} — {dt}")
        return "\n".join(lines)

    return [evaluate_job_opportunity, list_applied_jobs]
