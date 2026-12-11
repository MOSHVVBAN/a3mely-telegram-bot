"""Fast Parallel Article-Body Extractor, Context-Aware Follow-Up Detector, & Anti-Speculation Guard.

Turns shallow 1-line RSS/search snippets into ChatGPT/Perplexity-grade full-article factual grounding
across ALL real-world domains (sports scorers/lineups, prices/specs, politics/decisions, tech releases,
movies, breaking news, and elliptical follow-up questions like "مين جاب الاجوان" or "سعره كام").
"""
from __future__ import annotations

import concurrent.futures
import html as _html
import ipaddress
import re
import socket
import urllib.parse
import urllib.request
from typing import Any

_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar-EG,ar;q=0.9,en-US;q=0.8,en;q=0.7",
}

_SKIP_ARTICLE_HOSTS: tuple[str, ...] = (
    "youtube.com", "youtu.be", "facebook.com", "instagram.com", "tiktok.com",
    "x.com", "twitter.com", "news.google.com", "bing.com", "wikipedia.org",
)

_JS_OR_BOILERPLATE_CUES: tuple[str, ...] = (
    "!function(", "function(", "document.createelement", "window.", "var ", "const ",
    "addeventlistener", "cookie", "privacy policy", "سياسة الخصوصية", "جميع الحقوق محفوظة",
    "اشترك في النشرة", "تابعنا على", "اقرأ أيضاً", "اقرأ أيضا", "مواضيع ذات صلة",
)

_FOLLOWUP_FACT_CUES: tuple[str, ...] = (
    "مين جاب", "مين سجل", "الاجوان", "الاهداف", "هداف", "التشكيل", "التشكيله", "تشكيل",
    "امتي", "متي", "الميعاد", "الموعد", "القناه الناقله", "القنوات الناقله", "الملعب", "الحكم",
    "سعره", "سعرها", "بكام", "كام جنيه", "كام دولار", "مواصفاته", "مواصفاتها", "عيوبه", "مميزاته",
    "ايه التفاصيل", "اي التفاصيل", "التفاصيل", "تفاصيل", "حصل ازاي", "ازاي حصل", "ليه حصل", "السبب",
    "مين السبب", "مين عمل", "مين قال", "مين فاز", "مين كسب", "مين خسر", "مين المخرج", "مين البطل",
    "نزل امتي", "هينزل امتي", "متاح فين", "فين دلوقتي", "ايه اللي حصل", "اي اللي حصل",
    "who scored", "goalscorers", "lineup", "what happened", "how much", "specs", "details", "why did",
)

_SPECULATION_OR_MISSING_CUES: tuple[str, ...] = (
    "لم تسرد", "لم تذكر", "لم يذكر", "لم ترد تفاصيل", "لا تتوفر تفاصيل", "غير متوفرة", "غير متوفره",
    "مفيش تفاصيل", "مافيش تفاصيل", "لم يتم ذكر", "لم تتوفر", "غير مذكورة", "غير مذكوره",
    "غالبا ما", "وغالبا", "في الاغلب", "عاده ما", "وعاده", "يرجح ان", "من المرجح",
    "not explicitly mentioned", "not listed in the available", "usually scored by", "most likely",
)

_PERSONAL_HISTORY_CUES: tuple[str, ...] = (
    "فكرني", "منبه", "مهامي", "مصاريفي", "امتحاناتي", "كويزاتي", "موبايلي", "ملفاتي", "رادار",
    "تذكير", "ملاحظه", "خزنه", "pdf", "excel", "cv",
)


def _norm(text: str) -> str:
    s = (text or "").strip().lower()
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[\u064b-\u065f\u0670]", "", s)
    return " ".join(s.split())


def _is_safe_public_article_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        if any(skip in host for skip in _SKIP_ARTICLE_HOSTS):
            return False
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


def extract_clean_article_paragraphs(raw_html: str, query: str = "", max_chars: int = 1150) -> str:
    """Extract clean, high-signal article body paragraphs from HTML, stripping scripts, nav, and ads."""
    if not raw_html:
        return ""
    # Strip script/style/nav/header/footer/aside/form blocks before scanning <p> tags
    cleaned = re.sub(
        r"(?is)<(script|style|noscript|svg|nav|header|footer|aside|form|iframe)[^>]*>.*?</\1>",
        " ",
        raw_html[:350_000],
    )
    raw_ps = re.findall(r"(?is)<p[^>]*>(.*?)</p>", cleaned)
    q_tokens = {w for w in re.findall(r"[\u0600-\u06FFA-Za-z0-9]{3,}", _norm(query)) if len(w) >= 3}

    paragraphs: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for idx, p_html in enumerate(raw_ps):
        # Also remove any inline leftover script snippets inside malformed <p> tags
        txt = _html.unescape(re.sub(r"<[^>]+>", " ", p_html))
        txt = re.sub(r"https?://t\.co/\S+", "", txt)
        txt = " ".join(txt.split()).strip()
        if len(txt) < 38 or len(txt) > 900:
            continue
        low_t = txt.lower()
        if any(cue in low_t for cue in _JS_OR_BOILERPLATE_CUES):
            continue
        # Reject lines that look like minified code or navigation bars with excessive punctuation/braces
        if txt.count("{") >= 2 or txt.count(";") >= 4:
            continue
        key = _norm(txt)[:80]
        if key in seen:
            continue
        seen.add(key)

        norm_p = _norm(txt)
        score = sum(2 for tok in q_tokens if tok in norm_p)
        # Boost concrete factual paragraphs (minutes, numbers, scores, dates, quotes)
        if re.search(r"\d+", txt):
            score += 2
        if any(w in norm_p for w in ("الدقيقه", "هدف", "سجل", "احرز", "سعر", "جنيه", "دولار", "اعلن", "قرر", "تشكيل")):
            score += 2
        paragraphs.append((idx, score, txt))

    if not paragraphs:
        return ""

    # Keep the best-scoring factual paragraphs AND lead context, restored in natural reading order
    lead = paragraphs[:2]
    rest_top = sorted(paragraphs[2:], key=lambda x: (-x[1], x[0]))[:8]
    chosen = sorted({p[0]: p for p in (lead + rest_top)}.values(), key=lambda x: x[0])

    out_parts: list[str] = []
    total = 0
    for _idx, _sc, txt in chosen:
        if total + len(txt) + 1 > max_chars and out_parts:
            break
        out_parts.append(txt)
        total += len(txt) + 1
    return "\n".join(out_parts)[:max_chars].strip()


def _fetch_single_article_excerpt_sync(url: str, query: str, timeout: float = 4.5) -> str:
    if not _is_safe_public_article_url(url):
        return ""
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if ctype and ("text/html" not in ctype and "xhtml" not in ctype):
                return ""
            raw = resp.read(280_000).decode("utf-8", errors="replace")
        return extract_clean_article_paragraphs(raw, query=query, max_chars=1100)
    except Exception:
        return ""


def enrich_hits_with_article_excerpts_sync(
    hits: list[dict[str, str]],
    query: str,
    *,
    max_articles: int = 3,
    timeout: float = 4.5,
) -> list[dict[str, str]]:
    """Concurrently read the top 2-3 article bodies (~1s total) so `web_search` gets full facts, not 1-line RSS teasers."""
    if not hits:
        return hits
    targets: list[tuple[int, str]] = []
    for idx, h in enumerate(hits):
        href = str(h.get("href") or "").strip()
        if not href or h.get("excerpt"):
            continue
        if _is_safe_public_article_url(href):
            targets.append((idx, href))
        if len(targets) >= max_articles:
            break
    if not targets:
        return hits

    enriched = [dict(h) for h in hits]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
        fut_map = {
            pool.submit(_fetch_single_article_excerpt_sync, url, query, timeout): idx
            for idx, url in targets
        }
        try:
            for fut in concurrent.futures.as_completed(fut_map, timeout=timeout + 1.5):
                idx = fut_map[fut]
                try:
                    excerpt = fut.result()
                    if excerpt and len(excerpt) > len(enriched[idx].get("body", "")):
                        enriched[idx]["excerpt"] = excerpt
                except Exception:
                    continue
        except concurrent.futures.TimeoutError:
            pass
    return enriched


def is_factual_followup_question(user_message: str, recent_history: list[dict[str, Any]] | None) -> bool:
    """Detect short context-dependent factual follow-ups (e.g. 'مين جاب الاجوان', 'سعره كام', 'ايه التفاصيل')."""
    norm = _norm(user_message)
    if not norm or len(norm) > 120:
        return False
    if any(p in norm for p in _PERSONAL_HISTORY_CUES):
        return False
    has_followup_cue = any(cue in norm for cue in _FOLLOWUP_FACT_CUES)
    if not has_followup_cue:
        return False
    # Stand-alone strong detail questions (like "مين جاب الاجوان") OR follow-ups after a non-personal turn
    if any(k in norm for k in ("مين جاب", "مين سجل", "الاجوان", "الاهداف", "التشكيل", "who scored", "goalscorers")):
        return True
    if not recent_history:
        return False
    last_msgs = " ".join(str(m.get("content") or "")[:240] for m in recent_history[-4:])
    last_norm = _norm(last_msgs)
    if any(p in last_norm for p in _PERSONAL_HISTORY_CUES):
        return False
    return bool(last_norm)


_CTX_STOP_WORDS_RE = re.compile(
    r"\b(?:كام|بكام|ايه|اي|ما|مين|من|فين|امتي|متي|ليه|ازاي|كيف|هل|هو|هي|ده|دي|دلوقتي|حاليا|النهارده|اليوم|"
    r"ممكن|قولي|عايز|عاوز|اعرف|ماتش|في|ف|عن|علي|الي|ل|الجديد|احدث|اخر|اخبار|الاخبار)\b",
    re.IGNORECASE,
)


def build_contextual_search_query(user_message: str, recent_history: list[dict[str, Any]] | None) -> str:
    """Merge a short elliptical follow-up ('مين جاب الاجوان') with crisp subject keywords from recent history."""
    msg = (user_message or "").strip()
    if not msg:
        return ""
    words = msg.split()
    if len(words) >= 7 or not recent_history:
        return msg[:180]
    # Find the most recent substantive user message (excluding the current one)
    prev_subject = ""
    for m in reversed(recent_history[-4:]):
        if m.get("role") == "user":
            cand = str(m.get("content") or "").strip()
            if cand and _norm(cand) != _norm(msg) and len(cand) >= 6:
                prev_subject = cand[:110]
                break
    if not prev_subject:
        return msg[:180]
    # Strip conversational Egyptian question fillers ('كام كام', 'ماتش', 'ايه', etc.) while preserving clean Arabic spelling
    kept_tokens = [
        tok for tok in prev_subject.split()
        if tok and not _CTX_STOP_WORDS_RE.fullmatch(_norm(tok))
    ]
    clean_subject = " ".join(kept_tokens[:4]) or prev_subject[:80]

    norm_msg = _norm(msg)
    if any(k in norm_msg for k in ("مين جاب الاجوان", "مين جاب الاهداف", "الاجوان", "مسجلي الاهداف")):
        extra = "أهداف"
    elif any(k in norm_msg for k in ("تشكيل", "التشكيل", "التشكيله")):
        extra = "تشكيل"
    elif any(k in norm_msg for k in ("سعره", "سعرها", "بكام")):
        extra = "سعر"
    elif any(k in norm_msg for k in ("مواصفاته", "مواصفاتها")):
        extra = "مواصفات"
    else:
        extra = " ".join(_CTX_STOP_WORDS_RE.sub(" ", norm_msg).split())[:60] or msg[:60]
    return f"{clean_subject} {extra}".strip()[:160]


def detect_speculative_missing_fact_reply(reply_text: str) -> bool:
    """Return True if the assistant gave up on a live detail OR padded with stale 'غالباً' speculation."""
    if not reply_text or reply_text.strip() == "__SILENT__":
        return False
    norm = _norm(reply_text)
    return any(cue in norm for cue in _SPECULATION_OR_MISSING_CUES)
