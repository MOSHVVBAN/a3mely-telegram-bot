"""Modular Formal Letters & Cover Letter PDF Builder (Classic Black Serif Typography, EN & AR)."""
import asyncio
import json
import os
from datetime import datetime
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


def _has_ar(text: str) -> bool:
    return any("\u0600" <= c <= "\u06FF" for c in (text or ""))


def _prep(text: str, use_uni: bool) -> str:
    txt = str(text or "").strip()
    if not use_uni:
        txt = txt.replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
        return txt.encode("latin-1", "ignore").decode("latin-1")
    if not _has_ar(txt):
        return txt
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display

        return get_display(arabic_reshaper.reshape(txt))
    except Exception:
        return txt


def build_formal_letter_pdf_bytes(spec: dict) -> bytes:
    """Render a crisp, executive formal letter / Cover Letter A4 PDF."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(20, 18, 20)
    pdf.add_page()

    body_text = str(spec.get("body") or "").strip()
    sender_name = str(spec.get("sender_name") or "").strip()
    is_ar = _has_ar(body_text + sender_name)

    fam = "Times"
    use_uni = False
    for reg, bold in (ARABIC_FONTS if is_ar else SERIF_FONTS):
        if os.path.exists(reg):
            pdf.add_font("LFont", "", reg)
            pdf.add_font("LFont", "B", bold if os.path.exists(bold) else reg)
            fam = "LFont"
            use_uni = True
            break

    w = pdf.epw
    align = "R" if is_ar else "L"

    def _p(txt: str, h: float = 6.0, size: float = 11.0, style: str = "", al: str | None = None) -> None:
        clean = _prep(txt, use_uni)
        if not clean:
            return
        pdf.set_x(pdf.l_margin)
        pdf.set_font(fam, style, size)
        pdf.set_text_color(0, 0, 0)
        pdf.multi_cell(w, h, clean, align=al or align)

    # Sender Header
    if sender_name:
        _p(sender_name, 8, 16, "B", align)
    contact = str(spec.get("sender_contact") or "").strip()
    if contact:
        _p(contact, 5.5, 9.5, "", align)
    y = pdf.get_y() + 2
    pdf.set_draw_color(40, 40, 40)
    pdf.set_line_width(0.35)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(6)

    # Date & Recipient
    date_str = str(spec.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
    _p(date_str, 5.5, 10, "", align)
    pdf.ln(2)
    recipient = str(spec.get("recipient") or "").strip()
    if recipient:
        _p(recipient, 5.5, 10.5, "B", align)
        pdf.ln(2)

    # Subject
    subject = str(spec.get("subject") or "").strip()
    if subject:
        prefix = "الموضوع: " if is_ar else "Subject: "
        _p(f"{prefix}{subject}", 6, 11, "B", align)
        pdf.ln(3)

    # Salutation + Body Paragraphs
    sal = str(spec.get("salutation") or "").strip()
    if sal:
        _p(sal, 6, 11, "", align)
        pdf.ln(2)

    for para in body_text.split("\n\n"):
        p_clean = para.strip()
        if p_clean:
            _p(p_clean, 6, 11, "", align)
            pdf.ln(3)

    # Closing & Signature
    closing = str(spec.get("closing") or ("مع خالص التقدير والاحترام،" if is_ar else "Sincerely,")).strip()
    pdf.ln(2)
    _p(closing, 6, 11, "", align)
    if sender_name:
        pdf.ln(2)
        _p(sender_name, 6, 11, "B", align)

    return bytes(pdf.output())


def build_formal_letter_agent_tools(bot: Bot | None, chat_id: int, _mark) -> list:
    async def generate_formal_letter_pdf(letter_json: str) -> str:
        """Generate and send an executive formal letter or Cover Letter PDF directly into Telegram chat!
        Use for: Cover Letters, Resignation Letters, Leave Requests, Official Emails/Complaints (Arabic or English).
        `letter_json` schema:
        {"letter_type": "Cover_Letter", "sender_name": "...", "sender_contact": "email | phone",
         "date": "2026-12-06", "recipient": "Hiring Manager, Company Name", "subject": "...",
         "salutation": "Dear Hiring Manager,", "body": "Paragraph 1...\\n\\nParagraph 2...",
         "closing": "Sincerely,"}"""
        _mark("generate_formal_letter_pdf")
        try:
            spec = json.loads(letter_json)
            if not isinstance(spec, dict):
                return "Error: letter_json must be a JSON object."
        except Exception as exc:
            return f"Error parsing letter_json: {exc}"
        try:
            raw_pdf = await asyncio.to_thread(build_formal_letter_pdf_bytes, spec)
            if bot is not None:
                ltype = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(spec.get("letter_type") or "Formal_Letter"))[:28]
                doc = BufferedInputFile(raw_pdf, filename=f"A3MELY_{ltype}.pdf")
                await bot.send_document(
                    chat_id=chat_id,
                    document=doc,
                    caption="📄 اتفضل الخطاب الرسمي بتاعك منسق وجاهز للإرسال فوراً! بالتوفيق 🚀",
                )
            return "__CV_SENT_NO_EXTRA_MSG__"
        except Exception as exc:
            return f"Letter PDF error: {exc}"

    return [generate_formal_letter_pdf]
