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

__all__ = ['annotations', 'asyncio', '_html', 'json', 're', 'urlparse', 'backup_db_snapshot', 'get_db', 'build_canonical_short_url', 'format_short_display_url', 'get_read_page_snapshot', 'sanitize_and_repair_url', 'normalize_text', '_JOB_DOMAINS', '_JOB_PATH_SEGMENTS', '_APPLY_BUTTON_CUES', '_SKILL_CATALOG', '_SHORT_ASCII_ALIASES', '_ENTERPRISE_SCOPE_CUES', '_LARGE_SCOPE_CUES', '_MEDIUM_SCOPE_CUES', '_SCAM_OR_RED_FLAG_CUES', '_TIGHT_DEADLINE_CUES', '_PLACEHOLDER_PATTERNS', '_YEARS_CLAIM_RE', '_HUGE_COUNT_CLAIM_RE', '_EXPERIENCE_CLAIM_CUES', '_URL_RE']
