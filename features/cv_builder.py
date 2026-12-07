"""Modular Classic Harvard/Overleaf ATS-Friendly CV PDF Builder (Pure Black Serif Typography)."""
import asyncio
import json
import os
from aiogram import Bot
from aiogram.types import BufferedInputFile
from fpdf import FPDF

SERIF_FONTS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"),
)
ARABIC_FONTS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= c <= "\u06FF" for c in (text or ""))


def _prep(text: str, use_unicode: bool) -> str:
    txt = str(text or "").strip()
    if not use_unicode:
        txt = txt.replace("•", "-").replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
        return txt.encode("latin-1", "ignore").decode("latin-1")
    if not _has_arabic(txt):
        return txt
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display

        return get_display(arabic_reshaper.reshape(txt))
    except Exception:
        return txt


def build_ats_cv_pdf_bytes(spec: dict) -> bytes:
    """Render a classic black-and-white Harvard/Overleaf ATS single-column A4 PDF resume."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(16, 14, 16)
    pdf.add_page()

    full_name = str(spec.get("full_name") or "Candidate Name").strip()
    is_ar = _has_arabic(full_name + str(spec.get("summary") or ""))

    fam = "Times"
    use_unicode = False
    candidates = ARABIC_FONTS if is_ar else SERIF_FONTS
    for reg_path, bold_path in candidates:
        if os.path.exists(reg_path):
            pdf.add_font("CVFont", "", reg_path)
            pdf.add_font("CVFont", "B", bold_path if os.path.exists(bold_path) else reg_path)
            fam = "CVFont"
            use_unicode = True
            break

    w = pdf.epw
    align = "R" if is_ar else "L"
    bullet_ch = "• " if use_unicode else "- "

    def _line(txt: str, h: float, size: float, style: str = "", al: str | None = None, indent: float = 0.0) -> None:
        clean = _prep(txt, use_unicode)
        if not clean:
            return
        pdf.set_x(pdf.l_margin + indent)
        pdf.set_font(fam, style, size)
        pdf.set_text_color(0, 0, 0)
        pdf.multi_cell(w - indent, h, clean, align=al or align)

    def _split_row(left_txt: str, right_txt: str, size: float = 10.0) -> None:
        l_clean = _prep(left_txt, use_unicode)
        r_clean = _prep(right_txt, use_unicode)
        pdf.set_x(pdf.l_margin)
        pdf.set_font(fam, "B", size)
        pdf.set_text_color(0, 0, 0)
        if r_clean:
            lw = pdf.get_string_width(l_clean)
            rw = pdf.get_string_width(r_clean) + 4
            if lw + rw + 3 <= w:
                pdf.cell(w - rw, 6, l_clean, align=align)
                pdf.cell(rw, 6, r_clean, align="L" if is_ar else "R", ln=1)
            else:
                pdf.multi_cell(w, 5.5, l_clean, align=align)
                pdf.set_x(pdf.l_margin)
                pdf.set_font(fam, "B", size - 0.5)
                pdf.cell(w, 5, r_clean, align="L" if is_ar else "R", ln=1)
        else:
            pdf.multi_cell(w, 6, l_clean, align=align)

    def _section(title: str) -> None:
        pdf.ln(3.5)
        _line(title, 6, 11.5, "B", align)
        y = pdf.get_y() + 0.5
        pdf.set_draw_color(30, 30, 30)
        pdf.set_line_width(0.35)
        pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
        pdf.ln(3)

    # Header: Classic Centered Bold Name + Contact Bar
    _line(full_name, 10, 21, "B", "C")
    contact_parts = [
        str(spec.get(k) or "").strip()
        for k in ("email", "phone", "location", "linkedin", "github")
        if str(spec.get(k) or "").strip()
    ]
    if contact_parts:
        _line(" | ".join(contact_parts), 6, 10, "", "C")
    pdf.ln(2)

    # 1. PROFILE / SUMMARY
    summary = str(spec.get("summary") or "").strip()
    if summary:
        _section("الملخص المهني" if is_ar else "PROFILE")
        _line(summary, 5.5, 10.5)

    # 2. EDUCATION
    edus = spec.get("education") or []
    if edus:
        _section("التعليم" if is_ar else "EDUCATION")
        for ed in edus[:4]:
            if isinstance(ed, dict):
                if ed.get("school"):
                    _line(str(ed["school"]), 5.5, 10.5, "B")
                if ed.get("degree"):
                    _line(str(ed["degree"]), 5.5, 10.5)
                if ed.get("gpa"):
                    _line(f"GPA: {ed['gpa']}", 5.5, 10.5)
                if ed.get("year"):
                    _line(str(ed["year"]), 5.5, 10.5)
            else:
                _line(str(ed), 5.5, 10.5)
            pdf.ln(1.5)

    # 3. EXPERIENCE / TRAINING & CERTIFICATIONS
    exps = spec.get("experience") or []
    if exps:
        _section("الخبرات والتدريب" if is_ar else "EXPERIENCE & TRAINING")
        for item in exps[:8]:
            if isinstance(item, dict):
                title = " | ".join(p for p in (str(item.get("company") or "").strip(), str(item.get("role") or "").strip()) if p)
                _split_row(title, str(item.get("period") or "").strip())
                for b in (item.get("bullets") or [])[:6]:
                    _line(f"{bullet_ch}{str(b).strip()}", 5.5, 10.5, indent=4.0)
            else:
                _line(f"{bullet_ch}{str(item).strip()}", 5.5, 10.5, indent=4.0)
            pdf.ln(2)

    # 4. PROJECTS
    projects = spec.get("projects") or []
    if projects:
        _section("المشاريع" if is_ar else "PROJECTS")
        for pr in projects[:6]:
            if isinstance(pr, dict):
                _split_row(str(pr.get("name") or "").strip(), str(pr.get("links") or "").strip())
                bullets = pr.get("bullets") or ([pr["description"]] if pr.get("description") else [])
                for b in bullets[:6]:
                    _line(f"{bullet_ch}{str(b).strip()}", 5.5, 10.5, indent=4.0)
            else:
                _line(f"{bullet_ch}{str(pr).strip()}", 5.5, 10.5, indent=4.0)
            pdf.ln(2)

    # 5. SKILLS (grouped bullet lines)
    skills = [str(s).strip() for s in (spec.get("skills") or []) if str(s).strip()]
    if skills:
        _section("المهارات" if is_ar else "SKILLS")
        for s in skills[:10]:
            _line(f"{bullet_ch}{s}", 5.5, 10.5, indent=4.0)

    # 6. LANGUAGES
    langs = [str(l).strip() for l in (spec.get("languages") or []) if str(l).strip()]
    if langs:
        _section("اللغات" if is_ar else "LANGUAGES")
        _line(" | ".join(langs), 5.5, 10.5)

    return bytes(pdf.output())


def build_cv_agent_tools(bot: Bot | None, chat_id: int, _mark) -> list:
    async def generate_ats_cv_pdf(cv_json: str) -> str:
        """Generate a classic Harvard/Overleaf black-and-white ATS PDF resume and send it to Telegram!
        IMPORTANT: Preserve EVERY section the user gave (education with GPA & year, training/experience with date & 3+ bullets, projects with 3+ bullets, grouped skills like 'Programming: Python, Java').
        `cv_json` schema:
        {"full_name": "...", "email": "...", "phone": "...", "linkedin": "...", "github": "...", "location": "...",
         "summary": "...",
         "education": [{"school": "...", "degree": "...", "gpa": "...", "year": "Expected Graduation: 2029"}],
         "experience": [{"company": "...", "role": "...", "period": "Aug 2026 - Sep 2026", "bullets": ["...", "..."]}],
         "projects": [{"name": "Project | Subtitle", "links": "GITHUB  DEMO", "bullets": ["...", "...", "..."]}],
         "skills": ["Programming: Python, Java", "Data Science & ML: ..."], "languages": ["..."]}"""
        _mark("generate_ats_cv_pdf")
        try:
            spec = json.loads(cv_json)
            if not isinstance(spec, dict):
                return "Error: cv_json must be a JSON object."
        except Exception as exc:
            return f"Error parsing cv_json: {exc}"
        try:
            raw_pdf = await asyncio.to_thread(build_ats_cv_pdf_bytes, spec)
            if bot is not None:
                first_n = str(spec.get("full_name") or "").strip().split()[0] if spec.get("full_name") else ""
                who = f" يا {first_n}" if first_n else ""
                safe_name = "".join(c if c.isalnum() or c in "_-" else "_" for c in (spec.get("full_name") or "ATS_CV"))[:30]
                doc = BufferedInputFile(raw_pdf, filename=f"{safe_name}_ATS_CV.pdf")
                await bot.send_document(
                    chat_id=chat_id,
                    document=doc,
                    caption=f"تم إنشاء الـ ATS CV الاحترافي بنجاح{who}! 📄✨\n\nبالتوفيق دايماً، ولو محتاج أي تعديل أو إضافة أنا معاك! 💪🚀",
                )
            return "__CV_SENT_NO_EXTRA_MSG__"
        except Exception as exc:
            return f"PDF generation error: {exc}"

    return [generate_ats_cv_pdf]
