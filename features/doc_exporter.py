"""Official Document Exporter: builds real RTL Excel (.xlsx) spreadsheets with SUM formulas
and properly shaped RTL Arabic PDF (.pdf) reports."""
from datetime import datetime, timedelta
import io
from pathlib import Path
from aiogram.types import BufferedInputFile

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    from fpdf import FPDF
except ImportError:  # pragma: no cover - installed in production
    arabic_reshaper = None  # type: ignore[assignment]
    get_display = None  # type: ignore[assignment]
    FPDF = None  # type: ignore[assignment]

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:  # pragma: no cover - installed in production
    Workbook = Alignment = Border = Font = PatternFill = Side = get_column_letter = None  # type: ignore[assignment]

from core.db import get_db

_ARABIC_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)


def _shape_ar(text: str) -> str:
    """Shape connected Arabic glyphs and apply BiDi visual order for clean PDF rendering."""
    if not text:
        return ""
    lines = []
    for raw_line in str(text).splitlines():
        if not raw_line.strip():
            lines.append("")
            continue
        reshaped = arabic_reshaper.reshape(raw_line)
        lines.append(get_display(reshaped))
    return "\n".join(lines)


def build_excel_workbook_bytes(
    title: str,
    headers: list[str],
    rows: list[list],
    sum_col_index: int | None = None,
) -> bytes:
    """Generate a formatted RTL .xlsx workbook in memory, optionally adding an Excel =SUM() row."""
    wb = Workbook()
    ws = wb.active
    ws.title = (title[:28] or "تقرير").replace("/", "-")
    ws.views.sheetView[0].rightToLeft = True

    thin = Side(border_style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="1A73E8")
    header_font = Font(bold=True, color="FFFFFF", size=12)
    total_fill = PatternFill("solid", fgColor="EFF6FF")
    total_font = Font(bold=True, color="1E3A8A", size=12)

    # Title banner
    col_span = max(2, len(headers))
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=col_span)
    tcell = ws.cell(row=1, column=1, value=title)
    tcell.font = Font(bold=True, size=14, color="111827")
    tcell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    # Header row
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=3, column=c_idx, value=str(h))
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    ws.row_dimensions[3].height = 24

    # Data rows
    start_data_row = 4
    for r_offset, row_vals in enumerate(rows):
        r_num = start_data_row + r_offset
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=r_num, column=c_idx, value=val)
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border

    # Optional =SUM() formula row
    if sum_col_index is not None and rows and 1 <= sum_col_index <= len(headers):
        end_data_row = start_data_row + len(rows) - 1
        tot_row = end_data_row + 1
        lbl_col = 1 if sum_col_index > 1 else min(2, len(headers))
        ws.cell(row=tot_row, column=lbl_col, value="الإجمالي").font = total_font
        ws.cell(row=tot_row, column=lbl_col).fill = total_fill
        ws.cell(row=tot_row, column=lbl_col).alignment = Alignment(horizontal="center")

        col_let = get_column_letter(sum_col_index)
        sum_cell = ws.cell(
            row=tot_row,
            column=sum_col_index,
            value=f"=SUM({col_let}{start_data_row}:{col_let}{end_data_row})",
        )
        sum_cell.font = total_font
        sum_cell.fill = total_fill
        sum_cell.number_format = "#,##0.00"
        sum_cell.alignment = Alignment(horizontal="center")
        sum_cell.border = border

    # Auto-fit column widths
    for c_idx in range(1, len(headers) + 1):
        col_let = get_column_letter(c_idx)
        max_len = max(
            (len(str(ws.cell(row=r, column=c_idx).value or "")) for r in range(3, ws.max_row + 1)),
            default=12,
        )
        ws.column_dimensions[col_let].width = max(14, min(max_len + 6, 45))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_arabic_pdf_bytes(title: str, sections: list[str]) -> bytes:
    """Generate a clean RTL Arabic/English PDF document in memory."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    font_path = next((p for p in _ARABIC_FONT_CANDIDATES if Path(p).exists()), None)
    if font_path:
        pdf.add_font("ArFont", "", font_path)
        pdf.set_font("ArFont", size=16)
    else:
        pdf.set_font("Helvetica", size=16)

    pdf.set_text_color(26, 115, 232)
    pdf.set_x(15)
    pdf.multi_cell(180, 10, _shape_ar(title), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_draw_color(209, 213, 219)
    pdf.line(15, pdf.get_y(), 195, pdf.get_y())
    pdf.ln(5)

    if font_path:
        pdf.set_font("ArFont", size=11)
    pdf.set_text_color(31, 41, 55)

    for sec in sections:
        for line in str(sec).splitlines():
            clean = line.strip()
            if not clean:
                pdf.ln(3)
                continue
            is_ar = any("\u0600" <= ch <= "\u06FF" for ch in clean)
            rendered = _shape_ar(clean) if is_ar else clean
            pdf.set_x(15)
            pdf.multi_cell(180, 7, rendered, align="R" if is_ar else "L", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    return bytes(pdf.output())


async def export_user_expenses_excel(user_id: int, days: int = 30) -> BufferedInputFile | None:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT spent_at, category, amount, currency, note
            FROM expenses
            WHERE user_id = ? AND spent_at >= ?
            ORDER BY spent_at DESC, id DESC
            """,
            (user_id, cutoff),
        )
    ).fetchall()
    if not rows:
        return None

    table_rows = [
        [r["spent_at"], r["category"], float(r["amount"]), r["currency"], r["note"] or "-"]
        for r in rows
    ]
    xlsx_bytes = build_excel_workbook_bytes(
        title=f"كشف مصاريف آخر {days} يوم — اعملي",
        headers=["التاريخ", "البند / الجهة", "المبلغ", "العملة", "ملاحظات"],
        rows=table_rows,
        sum_col_index=3,
    )
    return BufferedInputFile(xlsx_bytes, filename=f"expenses_{days}d.xlsx")


async def export_user_expenses_pdf(user_id: int, days: int = 30) -> BufferedInputFile | None:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT spent_at, category, amount, currency, note
            FROM expenses
            WHERE user_id = ? AND spent_at >= ?
            ORDER BY spent_at DESC, id DESC
            """,
            (user_id, cutoff),
        )
    ).fetchall()
    if not rows:
        return None

    total = sum(float(r["amount"]) for r in rows)
    lines = [f"إجمالي العمليات: {len(rows)} عملية | الإجمالي التقريبي: {total:,.2f}\n"]
    for r in rows:
        note = f" ({r['note']})" if r["note"] else ""
        lines.append(f"• {r['spent_at']} | {r['category']} : {float(r['amount']):,.2f} {r['currency']}{note}")

    pdf_bytes = build_arabic_pdf_bytes(f"تقرير المصروفات (آخر {days} يوم)", ["\n".join(lines)])
    return BufferedInputFile(pdf_bytes, filename=f"expenses_{days}d.pdf")
