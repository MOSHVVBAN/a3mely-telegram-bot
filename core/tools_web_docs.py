"""Web search/reading, Google Workspace (Meet/Gmail), Price Hunter/Watchdog, Quizzes, and PDF/Excel export tools."""
import asyncio
import ipaddress
import json
import re
import socket
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import BufferedInputFile

try:
    import requests
    from bs4 import BeautifulSoup
    from ddgs import DDGS
except ImportError:  # pragma: no cover - installed in production
    requests = BeautifulSoup = DDGS = None  # type: ignore[assignment]

from core.action_confirm import create_pending_confirmation
from core.calendar_ics import build_gmail_keyboard, build_meet_keyboard
from core.google_workspace import (
    create_google_calendar_or_meet_event,
    fetch_unread_gmail_summary,
    get_valid_google_access_token,
)
from core.moderation import contains_profanity
from core.web_session_memory import record_browsed_output

_WEB_SEMAPHORE = asyncio.Semaphore(20)

_SESSION_SENSITIVE_DOMAINS = (
    "fiverr.com",
    "upwork.com",
    "mostaql.com",
    "khamsat.com",
    "kafiil.com",
    "nafezly.com",
    "linkedin.com",
    "wuzzuf.net",
)


_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def _build_descriptive_filename(title: str, ext: str) -> str:
    clean_ext = (ext or "pdf").lstrip(".").lower()
    raw = _UNSAFE_FILENAME_RE.sub(" ", (title or "").strip())
    raw = re.sub(r"\s+", "_", raw).strip("._-")
    if not raw or raw.lower() in ("a3mely", "document", "مستند_اعملي", "مستند"):
        raw = "تقرير_منظم" if clean_ext == "pdf" else "جدول_بيانات"
    return f"{raw[:60]}.{clean_ext}"


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Only valid public http:// and https:// URLs are allowed."
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, "Access to private or internal network addresses is blocked."
    except Exception:
        return False, "Could not resolve hostname."
    return True, ""


def _sync_web_search(query: str, max_results: int = 6, today_str: str = "") -> str:
    from features.live_search_engines import format_grounded_search_results

    try:
        from features.deep_research import live_web_search_structured_sync

        hits = live_web_search_structured_sync(query, max_results=max_results, enrich_articles=True)
    except Exception:
        hits = []
    return format_grounded_search_results(query, hits, today_str=today_str)


def _sync_read_webpage(url: str) -> str:
    safe, reason = _is_safe_public_url(url)
    if not safe:
        return f"Blocked URL: {reason}"
    low_host = (urlparse(url.strip()).hostname or "").lower()
    if any(dom in low_host for dom in _SESSION_SENSITIVE_DOMAINS):
        return (
            f"USE_PHONE_BROWSER_SESSION: {url.strip()} requires the user's paired Android phone session/cookies/IP. "
            "Call `browse_website_via_phone(url=..., mode='read')` instead of cloud `read_webpage`."
        )
    resp = requests.get(
        url.strip(),
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        },
        timeout=8,
        allow_redirects=False,
    )
    if resp.is_redirect or resp.is_permanent_redirect:
        loc = resp.headers.get("Location", "")
        safe_redirect, reason_r = _is_safe_public_url(loc)
        if not safe_redirect:
            return f"Blocked redirect URL: {reason_r}"
        resp = requests.get(loc, headers={"User-Agent": "Mozilla/5.0"}, timeout=8, allow_redirects=False)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text[:250_000], "html.parser")
    base_url = getattr(resp, "url", None) or url.strip()
    # Extract high-value content/listing links BEFORE decomposing layout tags
    prio_links: list[str] = []
    rest_links: list[str] = []
    seen_urls: set[str] = set()
    for a_tag in soup.find_all("a", href=True):
        href = str(a_tag.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, href)
        low_u = abs_url.lower()
        if not low_u.startswith(("http://", "https://")) or abs_url in seen_urls:
            continue
        if any(bad in low_u for bad in ("/login", "/register", "/privacy", "/terms", "/cookies")):
            continue
        lbl = " ".join(a_tag.get_text(" ", strip=True).split())[:90]
        if len(lbl) < 2:
            continue
        seen_urls.add(abs_url)
        entry = f"{lbl} -> {abs_url}"
        if any(
            seg in low_u
            for seg in ("/project", "/job", "/apply", "/bid", "/offer", "/service", "/gig", "/vacancy", "/career", "/opportunity", "/product", "/item", "/listing")
        ) or len(lbl) >= 16:
            if len(prio_links) < 30:
                prio_links.append(entry)
        elif len(rest_links) < 12:
            rest_links.append(entry)

    for tag in soup(["script", "style", "noscript", "svg", "footer", "nav", "header"]):
        tag.decompose()
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = "\n".join(
        line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()
    )
    content = f"URL: {base_url}\nTitle: {title}\n\n{text[:3200]}" if title else f"URL: {base_url}\n\n{text[:3200]}"
    all_links = prio_links + rest_links
    if not prio_links and resp.text:
        try:
            from core.self_healing_dom import extract_listings_self_healing_sync

            healed = extract_listings_self_healing_sync(resp.text, base_url, limit=10)
            if healed:
                healed_entries = [f"{it['title']} -> {it['url']}" for it in healed]
                all_links = healed_entries + [ln for ln in all_links if ln not in healed_entries]
        except Exception:
            pass
    if all_links:
        content += "\n\nLINKS:\n" + "\n".join(all_links[:35])
    return content[:5200] if content else "Page loaded, but no readable text was found."


def build_web_and_doc_tools(
    bot: Bot,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    _mark,
    user_message: str = "",
) -> list:
    _sent_doc_formats: set[str] = set()
    async def web_search(query: str) -> str:
        """Search the live internet (dated Bing News RSS + DDGS + Google News + Live Wikipedia) for news, current teams/transfers, prices, leaders, tech releases, or ANY real-world facts! ALWAYS call this before answering time-sensitive questions."""
        _mark("web_search", query=query[:80])
        if contains_profanity(query):
            return "Blocked: unsafe search query."
        async with _WEB_SEMAPHORE:
            try:
                today_str = datetime.now(tz).strftime("%Y-%m-%d")
                out = await asyncio.to_thread(_sync_web_search, query[:200], 6, today_str)
                if out.startswith("LIVE_SEARCH_EMPTY"):
                    # Zero-stall paired-phone live search fallback when cloud engines are completely unreachable
                    try:
                        from urllib.parse import quote_plus
                        from features.live_search_engines import clean_search_query
                        from phone.android_bridge import get_paired_device
                        import phone.android_tools as _at

                        dev = await get_paired_device(user_id)
                        if dev:
                            cq = clean_search_query(query[:140])
                            ok_p, p_out = await _at.send_command_to_phone(
                                user_id,
                                "web_read",
                                {"url": f"https://www.bing.com/news/search?q={quote_plus(cq)}"},
                                timeout_sec=18.0,
                            )
                            if ok_p and p_out and len(p_out.strip()) > 60:
                                out = (
                                    f"LIVE WEB SEARCH RESULTS via Paired Phone Browser (Fetched {today_str} — TRUST OVER OLD TRAINING MEMORY):\n\n"
                                    + p_out[:3600]
                                )
                    except Exception:
                        pass
                record_browsed_output(user_id, "", out)
                return out
            except Exception as e:
                return f"LIVE_SEARCH_EMPTY: Search temporarily unavailable ({e}). DO NOT guess current facts from outdated training memory."

    async def read_webpage(url: str) -> str:
        """Fetch and read the text content AND clickable LINKS of any public HTTP/HTTPS webpage or article URL."""
        _mark("read_webpage", url=url[:100])
        if contains_profanity(url):
            return "Blocked: unsafe URL."
        async with _WEB_SEMAPHORE:
            try:
                out = await asyncio.to_thread(_sync_read_webpage, url[:500])
                from features.playwright_navigator import is_js_spa_empty_shell, read_and_navigate_with_playwright

                if is_js_spa_empty_shell(out):
                    pw_out = await read_and_navigate_with_playwright(url[:500], user_id=user_id)
                    if pw_out:
                        out = pw_out
                record_browsed_output(user_id, url[:500], out)
                try:
                    from knowledge.semantic_memory_graph import ingest_semantic_memory_event

                    await ingest_semantic_memory_event(
                        user_id=user_id,
                        source_type="link",
                        raw_text=f"رابط ويب: {url[:250]}",
                        assistant_reply=out[:400],
                        ref=url[:300],
                        tz=tz,
                    )
                except Exception:
                    pass
                return out
            except Exception as e:
                return f"Failed to read webpage: {e}"

    async def schedule_google_meet(title: str = "اجتماع Google Meet", datetime_str: str = "") -> str:
        """Create or schedule a Google Meet video meeting (and add to Google Calendar)."""
        _mark("schedule_google_meet", title=title[:80], datetime_str=datetime_str)
        now = datetime.now(tz)
        start_dt = now + timedelta(minutes=10)
        if datetime_str.strip():
            try:
                start_dt = datetime.strptime(datetime_str.strip()[:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
            except ValueError:
                pass
        ev = await create_google_calendar_or_meet_event(user_id, title, start_dt, duration_minutes=45, with_meet=True)
        if ev and ev.get("hangoutLink"):
            return f"Created live Google Meet: {ev['hangoutLink']} (Calendar: {ev.get('htmlLink', '')})"
        if bot is not None:
            await bot.send_message(
                chat_id=chat_id,
                text=f"📹 غرفة واجتماع «{title}» جاهزة بضغطة واحدة:",
                reply_markup=build_meet_keyboard(title, start_dt),
            )
        return "Sent instant Google Meet creation & Google Calendar buttons to user."

    async def send_or_draft_gmail(to_email: str = "", subject: str = "", body: str = "") -> str:
        """Send an email directly via Gmail if OAuth is connected, or send a 1-tap pre-filled Gmail compose button."""
        _mark("send_or_draft_gmail", subject=subject[:80])
        if to_email and subject and await get_valid_google_access_token(user_id):
            from core.action_confirm import execute_action_directly

            payload = {"to_email": to_email, "subject": subject, "body": body}
            _, result_msg = await execute_action_directly(user_id, "send_gmail", payload)
            return result_msg
        if bot is not None:
            await bot.send_message(
                chat_id=chat_id,
                text="📧 مسودة الإيميل جاهزة للإرسال عبر Gmail بضغطة واحدة:",
                reply_markup=build_gmail_keyboard(to=to_email, subject=subject, body=body),
            )
        return "Sent pre-filled 1-tap Gmail compose button to user."

    async def check_unread_gmail() -> str:
        """Check recent unread emails in the user's connected Gmail inbox."""
        _mark("check_unread_gmail")
        msgs = await fetch_unread_gmail_summary(user_id, max_results=5)
        if msgs is None:
            return "User has not linked direct Google OAuth yet. Tell them they can use /google."
        if not msgs:
            return "No unread emails in Gmail."
        return "\n".join(f"- From {m['from']} | {m['subject']}: {m['snippet']}" for m in msgs)

    async def monitor_webpage_or_price(
        url: str = "",
        label: str = "",
        target_keyword: str = "",
        product_name: str = "",
        target_max_price: float = 0.0,
        watch_mode: str = "general",
        auto_apply: bool = False,
    ) -> str:
        """Monitor a product price, webpage event/condition, or job page every 15 minutes in the background!
        Provide EITHER `url` OR `product_name` (if monitoring a product price without URL, searches Egyptian stores automatically).
- `target_max_price`: alert ONLY when price drops to or below this amount (e.g. 40000).
- `target_keyword`: alert ONLY when this specific word/event/condition appears on the page (e.g. 'متوفر الآن', 'Python').
- `watch_mode`: 'general', 'price', 'event', or 'job' (runs 8-gate evaluation on job pages; set `auto_apply=True` to submit automatically when strong & safe without asking)."""
        _mark(
            "monitor_webpage_or_price",
            url=url[:100],
            product_name=product_name[:80],
            target_keyword=target_keyword[:60],
            target_max_price=target_max_price,
            watch_mode=watch_mode,
        )
        from features.price_watchdog import add_watch_item, add_watch_item_by_name

        max_p = float(target_max_price) if target_max_price and float(target_max_price) > 0 else None
        if url.strip():
            _, msg = await add_watch_item(
                user_id,
                chat_id,
                url,
                label=label,
                target_keyword=target_keyword,
                target_max_price=max_p,
                watch_mode=watch_mode,
                auto_apply=bool(auto_apply),
            )
            return msg
        if (watch_mode or "").lower() == "job":
            from features.freelance_radar import _detect_platforms_from_text, subscribe_radar

            hint_txt = f"{target_keyword} {label} {product_name}"
            plats = _detect_platforms_from_text(hint_txt.lower(), hint_txt)
            await subscribe_radar(
                user_id,
                chat_id,
                keywords=target_keyword or label or product_name,
                platforms=plats,
                auto_apply=bool(auto_apply),
            )
            scope = "جميع المواقع والمنصات المناسبة" if plats == "all" else plats
            return f"✅ تم تفعيل رادار الفرص والوظائف الذكي على ({scope}) بالـ 8 بوابات" + (
                " مع التقديم التلقائي بدون رجوع إليك!" if auto_apply else "!"
            )
        _, msg = await add_watch_item_by_name(
            user_id,
            chat_id,
            product_name or label,
            target_keyword=target_keyword,
            target_max_price=max_p,
        )
        return msg

    async def compare_product_prices_egypt(product_name: str) -> str:
        """Compare live prices for any product across top Egyptian stores (Amazon.eg, Noon, B.TECH, Jumia, 2B, Dream2000) sorted cheapest first!"""
        _mark("compare_product_prices_egypt", product_name=product_name[:80])
        from features.price_hunter import hunt_best_egypt_price
        return await hunt_best_egypt_price(product_name)

    async def create_interactive_telegram_quiz(quiz_json: str) -> str:
        """Send real clickable Telegram Quiz Polls (with green/red instant grading & explanations) based on any PDF, lecture, link, or topic!
        Pass `quiz_json` as a JSON array string of objects:
        `[{"question": "...", "options": ["A", "B", "C", "D"], "correct_index": 0, "explanation": "..."}]`."""
        _mark("create_interactive_telegram_quiz")
        from features.quiz_maker import send_interactive_quiz_polls
        try:
            parsed = json.loads(quiz_json)
            if isinstance(parsed, dict) and "questions" in parsed:
                parsed = parsed["questions"]
            if not isinstance(parsed, list):
                return "Error: quiz_json must be a JSON array of question objects."
        except Exception as exc:
            return f"Error parsing quiz_json: {exc}"
        return await send_interactive_quiz_polls(bot, chat_id, parsed)

    async def generate_excel_or_pdf_file(
        file_format: str,
        title: str,
        content_or_table_json: str = "",
        export_user_expenses: bool = False,
        use_recent_user_text: bool = False,
    ) -> str:
        """Create and send a REAL `.xlsx` Excel spreadsheet (with =SUM formulas), `.docx` Word document (Arabic RTL styled), or multi-page RTL+LTR `.pdf` document!
- Set `export_user_expenses=True` to export the user's logged expenses report (`file_format='xlsx'` or `'pdf'`).
- Set `use_recent_user_text=True` when the user wants their recently pasted lecture/text turned into a PDF so 100% of their original content is preserved verbatim across all pages!
- Otherwise:
  - For `file_format='docx'` (or `'word'`): pass rich, well-researched, comprehensive Markdown text (`#`, `##`, `###`, `- ` ONE bullet per line, `**bold**`) in `content_or_table_json` — write thorough multi-section content (NOT a tiny 5-line summary!).
  - For `file_format='pdf'`: pass rich, thorough, well-structured report/summary text in `content_or_table_json` (NEVER cram multiple `•` bullets onto one line; put every `- ` bullet on its own line!). For ANY schedule, comparison, or tabular data (e.g. exam schedules, products, prices), ALWAYS format it as a clean Markdown table (`| Col1 | Col2 | Col3 |` with `|---|---|---|` header) so it renders as a real styled grid!
    - **REAL UML / ERD / DFD / Flowchart Diagrams ARE SUPPORTED!** You can draw real diagrams (Use Case, Class, Sequence, Activity, State, Component, Deployment, ERD, DFD, Flowcharts) directly inside any PDF by embedding fenced ```plantuml, ```mermaid, or ```dot code blocks inside `content_or_table_json` — this tool automatically renders them into crisp embedded images inside the PDF! NEVER apologize or say PDFs only support text/tables.
  - For `file_format='xlsx'`: pass JSON string `{"headers": ["Col1", "Col2"], "rows": [["A", 100]], "sum_col": 2}` in `content_or_table_json`."""
        _mark(
            "generate_excel_or_pdf_file",
            file_format=file_format,
            title=title[:80],
            export_user_expenses=export_user_expenses,
            use_recent_user_text=use_recent_user_text,
        )
        from core.message_coalescer import get_recent_long_user_text, is_pdf_export_request
        from features.doc_exporter import (
            build_arabic_pdf_bytes,
            build_excel_workbook_bytes,
            export_user_expenses_excel,
            export_user_expenses_pdf,
        )
        from features.rich_pdf_maker import build_full_lecture_pdf_bytes

        fmt = file_format.strip().lower()
        if fmt in ("docx", "word", "doc"):
            norm_fmt = "docx"
        elif fmt in ("xlsx", "excel"):
            norm_fmt = "xlsx"
        else:
            norm_fmt = "pdf"
        if norm_fmt in _sent_doc_formats:
            return (
                f"DOCUMENT_ALREADY_SENT_DONE: تم إنشاء وإرسال ملف الـ {norm_fmt.upper()} للمستخدم بالفعل في هذا الدور — "
                "لا تُنشئ نسخة مكررة وتوقف هنا ورد بجملة قصيرة!"
            )
        if norm_fmt == "docx":
            from features.docx_maker import build_docx_bytes

            doc_title = (title or "").strip() or "مستند_A3MELY"
            raw_docx = await asyncio.to_thread(build_docx_bytes, doc_title, content_or_table_json or "")
            if bot is not None:
                docx_name = _build_descriptive_filename(doc_title, "docx")
                doc = BufferedInputFile(raw_docx, filename=docx_name)
                await bot.send_document(chat_id=chat_id, document=doc, caption=doc_title)
            _sent_doc_formats.add("docx")
            return "Word (.docx) document generated and sent!"
        if export_user_expenses:
            doc = (
                await export_user_expenses_excel(user_id, 30)
                if fmt in ("xlsx", "excel")
                else await export_user_expenses_pdf(user_id, 30)
            )
            if not doc:
                return "User has no recorded expenses in the last 30 days."
            if bot is not None:
                await bot.send_document(chat_id=chat_id, document=doc, caption=f"📊 {title or 'تقرير المصاريف'}")
            return "Expense report file sent to user!"

        if fmt in ("xlsx", "excel"):
            try:
                spec = json.loads(content_or_table_json)
                headers = spec.get("headers", ["البند", "القيمة"])
                rows = spec.get("rows", [])
                sum_col = spec.get("sum_col")
            except Exception as exc:
                return f"Invalid JSON for Excel table: {exc}"
            sheet_title = (title or "").strip() or "جدول_بيانات"
            raw = await asyncio.to_thread(build_excel_workbook_bytes, sheet_title, headers, rows, sum_col)
            if bot is not None:
                xlsx_name = _build_descriptive_filename(sheet_title, "xlsx")
                doc = BufferedInputFile(raw, filename=xlsx_name)
                await bot.send_document(chat_id=chat_id, document=doc, caption=f"📊 {sheet_title}")
            _sent_doc_formats.add("xlsx")
            return "Excel (.xlsx) file generated and sent!"

        body_text = (content_or_table_json or "").strip()
        recent_long = get_recent_long_user_text(user_id)

        # Anti-amnesia guard: if an active PDF exists and the user asked to remove a section
        # or rewrite in their style/Egyptian Arabic, NEVER let a short stub replace the full PDF!
        from core.message_coalescer import is_pdf_transform_or_edit_request
        from features.pdf_editor import (
            edit_document_with_instruction,
            get_active_pdf_doc,
            save_active_pdf_doc,
        )

        active_doc = get_active_pdf_doc(user_id)
        if active_doc and is_pdf_transform_or_edit_request(user_message):
            src_len = len(active_doc["content"])
            if src_len >= 500 and len(body_text) < int(src_len * 0.55):
                low_um = (user_message or "").lower()
                if any(k in low_um for k in ("شيل", "احذف", "امسح", "الغي", "remove", "delete")):
                    return await edit_or_rewrite_recent_pdf(
                        action="remove_section",
                        instruction=user_message,
                        target_snippet=user_message,
                        new_title=active_doc["title"],
                    )
                if any(
                    k in low_um
                    for k in ("بطريقتي", "بطريقتى", "باسلوبي", "بأسلوبي", "بالمصري", "بالمصرى", "بالعامية", "بالعاميه", "مصري", "مصرى", "rewrite", "egyptian")
                ):
                    return await edit_or_rewrite_recent_pdf(
                        action="rewrite_style",
                        instruction=user_message,
                        new_title=active_doc["title"],
                    )

        # Anti-stub protection: NEVER send a tiny 1-page stub when the user just pasted a long lecture!
        if recent_long and (
            use_recent_user_text
            or (len(body_text) < min(900, int(len(recent_long) * 0.6)) and is_pdf_export_request(user_message))
        ):
            if body_text and len(body_text) >= 120 and body_text not in recent_long:
                body_text = f"{recent_long}\n\n---\n\n{body_text}"
            else:
                body_text = recent_long

        from features.diagram_renderer import get_last_diagram_report, has_diagram_blocks, inspect_pdf_bytes

        resolved_title = (title or "").strip() or "مستند اعملي"
        raw_pdf: bytes | None = None
        has_explicit_diagrams = has_diagram_blocks(body_text)
        get_last_diagram_report(reset=True)
        is_new_editorial_pdf = (
            not use_recent_user_text
            and not export_user_expenses
            and not has_explicit_diagrams
            and not is_pdf_transform_or_edit_request(user_message)
            and len(body_text) < 4000
        )
        if is_new_editorial_pdf:
            from features.publication_pdf_builder import build_editorial_pdf_bytes

            raw_pdf = await build_editorial_pdf_bytes(
                title=resolved_title,
                user_request=user_message or resolved_title,
                draft_text=body_text,
            )
        if not raw_pdf:
            try:
                raw_pdf, resolved_title = await build_full_lecture_pdf_bytes(
                    body_text,
                    title=title or None,
                    allow_ai_structuring=bool(not has_explicit_diagrams and (use_recent_user_text or len(body_text) >= 1200)),
                )
            except Exception:
                raw_pdf = await asyncio.to_thread(build_arabic_pdf_bytes, resolved_title, [body_text])

        pdf_name = _build_descriptive_filename(resolved_title, "pdf")
        save_active_pdf_doc(user_id, body_text, title=resolved_title, filename=pdf_name)
        if bot is not None:
            doc = BufferedInputFile(raw_pdf, filename=pdf_name)
            await bot.send_document(chat_id=chat_id, document=doc, caption=f"📄 {resolved_title}")
        _sent_doc_formats.add("pdf")
        pdf_meta = inspect_pdf_bytes(raw_pdf)
        diag_rep = get_last_diagram_report(reset=True)
        diag_note = f", {diag_rep.to_summary()}" if diag_rep and diag_rep.total_blocks else ""
        return f"PDF (.pdf) file generated and sent! (Pages: {pdf_meta['pages']}, Size: {pdf_meta['size_kb']} KB{diag_note})"

    async def edit_or_rewrite_recent_pdf(
        action: str,
        instruction: str,
        target_snippet: str = "",
        new_title: str = "",
    ) -> str:
        """Edit, surgically remove a section from, or rewrite the ENTIRE recently generated PDF document
        stored in server memory WITHOUT forgetting or truncating the rest of the PDF!
- `action`:
  - `'remove_section'` — remove ONLY the section/part specified in `target_snippet` while keeping 100% of all other sections intact (handles Arabic PDF copy-paste ligature typos like 'العالقة'/'األوامر').
  - `'rewrite_style'` — rewrite 100% of the PDF content in the requested style (e.g. Egyptian Arabic / 'بطريقتي' / 'بالمصري') while keeping all headings & technical English terms.
  - `'add_section'` — append a new structured section to the existing full PDF.
  - `'edit'` — apply a targeted modification while preserving the rest of the PDF.
- `instruction`: User's editing or style instruction (e.g. 'اكتب الكلام بالعامية المصرية بطريقتي' or adding/fixing ```plantuml / ```mermaid UML, ERD, DFD, Flowchart diagrams — automatically rendered as crisp embedded diagrams!).
- `target_snippet`: The exact or approximate heading/text of the part to remove or edit."""
        _mark(
            "edit_or_rewrite_recent_pdf",
            action=action,
            instruction=instruction[:90],
            target_snippet=target_snippet[:90],
        )
        from knowledge.style_learner import get_user_style
        from features.doc_exporter import build_arabic_pdf_bytes
        from features.pdf_editor import (
            edit_document_with_instruction,
            get_active_pdf_doc,
            save_active_pdf_doc,
        )
        from features.rich_pdf_maker import build_full_lecture_pdf_bytes

        active_doc = get_active_pdf_doc(user_id)
        if not active_doc:
            return "NO_ACTIVE_PDF: مفيش ملف PDF حديث محفوظ في الجلسة حالياً. ابعت النص أو الملف الأول عشان أقدر أعدلهولك."

        style_hint = ""
        try:
            st = await get_user_style(user_id)
            style_hint = f"dialect={st.get('dialect', 'ar_eg')}, tone={st.get('tone', 'friendly_egyptian')}, slang={st.get('slang_level', 'natural')}"
        except Exception:
            pass

        updated_text, ok, status_note = await edit_document_with_instruction(
            active_doc["content"],
            action=action,
            instruction=instruction,
            target_snippet=target_snippet,
            user_style_hint=style_hint,
        )
        if not ok or not updated_text.strip():
            return f"PDF_EDIT_FAILED: {status_note}"

        resolved_title = (new_title or "").strip() or active_doc["title"]
        out_filename = (
            _build_descriptive_filename(resolved_title, "pdf")
            if new_title.strip() or not active_doc.get("filename") or active_doc.get("filename") in ("a3mely_document.pdf", "A3MELY_Lecture.pdf")
            else active_doc["filename"]
        )
        from features.diagram_renderer import get_last_diagram_report, inspect_pdf_bytes

        get_last_diagram_report(reset=True)
        # allow_ai_structuring=False guarantees our Egyptian rewrite / surgical deletion / diagram code is NOT overwritten!
        try:
            raw_pdf, resolved_title = await build_full_lecture_pdf_bytes(
                updated_text,
                title=resolved_title,
                allow_ai_structuring=False,
            )
        except Exception:
            raw_pdf = await asyncio.to_thread(build_arabic_pdf_bytes, resolved_title, [updated_text])

        save_active_pdf_doc(user_id, updated_text, title=resolved_title, filename=out_filename)
        if bot is not None:
            doc = BufferedInputFile(raw_pdf, filename=out_filename)
            await bot.send_document(
                chat_id=chat_id,
                document=doc,
                caption=f"📄 {resolved_title}\n{status_note} ✅",
            )
        pdf_meta = inspect_pdf_bytes(raw_pdf)
        diag_rep = get_last_diagram_report(reset=True)
        diag_note = f", {diag_rep.to_summary()}" if diag_rep and diag_rep.total_blocks else ""
        return (
            f"PDF_UPDATED_AND_SENT: {status_note} "
            f"(Pages: {pdf_meta['pages']}, Size: {pdf_meta['size_kb']} KB{diag_note}, "
            f"preserved {len(updated_text):,} chars from {len(active_doc['content']):,} chars)"
        )

    return [
        schedule_google_meet,
        send_or_draft_gmail,
        check_unread_gmail,
        monitor_webpage_or_price,
        compare_product_prices_egypt,
        create_interactive_telegram_quiz,
        generate_excel_or_pdf_file,
        edit_or_rewrite_recent_pdf,
        web_search,
        read_webpage,
    ]
