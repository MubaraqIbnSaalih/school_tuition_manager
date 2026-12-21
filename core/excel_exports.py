from decimal import Decimal
from io import BytesIO
import os

from django.conf import settings
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ZERO = Decimal("0.00")

# Default neutral/theme palette (overridden dynamically per school where applicable)
DEFAULT_PRIMARY_HEX = "1F5E34"
DEFAULT_SECONDARY_HEX = "E06016"
SLATE_DARK_HEX = "0F172A"

SECTION_FILL = PatternFill("solid", fgColor="E2E8F0")
ZEBRA_FILL = PatternFill("solid", fgColor="F8FAFC")
TOTAL_FILL = PatternFill("solid", fgColor="ECFDF5")
DANGER_TOTAL_FILL = PatternFill("solid", fgColor="FEF2F2")
ROLLOVER_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
KPI_LABEL_FILL = PatternFill("solid", fgColor="F1F5F9")

WHITE_BOLD = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=15, bold=True, color="FFFFFF")
SUBTITLE_FONT = Font(name="Calibri", size=10, italic=True, color="F1F5F9")
BODY_FONT = Font(name="Calibri", size=10, bold=False, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
SUCCESS_BOLD = Font(name="Calibri", size=10, bold=True, color="047857")
DANGER_BOLD = Font(name="Calibri", size=10, bold=True, color="B91C1C")
KPI_VALUE_FONT = Font(name="Calibri", size=12, bold=True, color="0F172A")
FOOTER_FONT = Font(name="Calibri", size=8, italic=True, color="64748B")

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_DARK = Side(border_style="medium", color="0F172A")
DOUBLE_BOTTOM = Side(border_style="double", color="0F172A")

CELL_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
TOTAL_BORDER = Border(top=THIN_GRAY, bottom=DOUBLE_BOTTOM, left=THIN_GRAY, right=THIN_GRAY)
HEADER_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_DARK, bottom=MED_DARK)

NAIRA_FMT = "₦#,##0.00"
INT_FMT = "#,##0"


def _clean_hex(hex_color: str | None, fallback: str) -> str:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) == 6 and all(c in "0123456789abcdefABCDEF" for c in cleaned):
        return cleaned.upper()
    return fallback


def _darken_hex(hex_6: str, factor: float = 0.72) -> str:
    r = max(0, min(255, int(int(hex_6[0:2], 16) * factor)))
    g = max(0, min(255, int(int(hex_6[2:4], 16) * factor)))
    b = max(0, min(255, int(int(hex_6[4:6], 16) * factor)))
    return f"{r:02X}{g:02X}{b:02X}"


def _school_fills(school) -> tuple[PatternFill, PatternFill]:
    primary_hex = _clean_hex(getattr(school, "primary_color", None), DEFAULT_PRIMARY_HEX)
    banner_dark_hex = _darken_hex(primary_hex, factor=0.68)
    return (
        PatternFill("solid", fgColor=banner_dark_hex),
        PatternFill("solid", fgColor=primary_hex),
    )


def _to_float(val):
    if val is None:
        return 0.0
    if isinstance(val, Decimal):
        return float(val)
    return float(val)


def _find_static_image(filename: str) -> str | None:
    candidates = [
        os.path.join(settings.BASE_DIR, "static", "images", filename),
        os.path.join(settings.BASE_DIR, "core", "static", "images", filename),
        os.path.join(getattr(settings, "STATIC_ROOT", "") or "", "images", filename),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def _resolve_school_logo_path(school) -> str | None:
    if school and getattr(school, "logo", None):
        try:
            if school.logo.path and os.path.exists(school.logo.path):
                return school.logo.path
        except Exception:
            pass

    school_name = (getattr(school, "name", "") or "").lower()
    if "matrix bolt" in school_name:
        crest = _find_static_image("matrix_bolt_college_crest.png")
        if crest:
            return crest

    return _find_static_image("tams_logo.png")


def _attach_excel_logo(ws, school, cell_ref: str = "A1", max_box_px: int = 44):
    logo_path = _resolve_school_logo_path(school)
    if not logo_path:
        return
    try:
        img = XLImage(logo_path)
        orig_w = float(getattr(img, "width", 0) or max_box_px)
        orig_h = float(getattr(img, "height", 0) or max_box_px)
        if orig_w > 0 and orig_h > 0:
            scale = min(max_box_px / orig_w, max_box_px / orig_h)
            img.width = max(1, int(round(orig_w * scale)))
            img.height = max(1, int(round(orig_h * scale)))
        else:
            img.width = max_box_px
            img.height = max_box_px
        ws.add_image(img, cell_ref)
    except Exception:
        pass


def _apply_banner(ws, max_col: int, title: str, school_name: str, subtitle: str, school=None):
    end_col_letter = get_column_letter(max_col)
    dark_fill, primary_fill = _school_fills(school)

    ws.merge_cells(f"A1:{end_col_letter}1")
    ws["A1"] = f"{school_name.upper()} — {title.upper()}"
    ws["A1"].font = TITLE_FONT
    ws["A1"].fill = dark_fill
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=7)
    ws.row_dimensions[1].height = 36

    ws.merge_cells(f"A2:{end_col_letter}2")
    generated_str = timezone.localtime(timezone.now()).strftime("%d %b %Y, %I:%M %p")
    ws["A2"] = f"{subtitle}   |   Generated: {generated_str}"
    ws["A2"].font = SUBTITLE_FONT
    ws["A2"].fill = primary_fill
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=7)
    ws.row_dimensions[2].height = 20
    ws.row_dimensions[3].height = 8

    _attach_excel_logo(ws, school, cell_ref="A1", max_box_px=46)


def _add_kpi_strip(ws, kpis: list[tuple[str, object, str | None]]):
    """Add a clean 2-row summary strip (labels on row 4, values on row 5)."""
    label_row = 4
    val_row = 5
    ws.row_dimensions[label_row].height = 18
    ws.row_dimensions[val_row].height = 22

    for idx, (label, value, num_fmt) in enumerate(kpis, start=1):
        lbl_cell = ws.cell(row=label_row, column=idx, value=label.upper())
        lbl_cell.font = Font(name="Calibri", size=8, bold=True, color="475569")
        lbl_cell.fill = KPI_LABEL_FILL
        lbl_cell.alignment = Alignment(horizontal="center", vertical="center")
        lbl_cell.border = CELL_BORDER

        val_cell = ws.cell(row=val_row, column=idx)
        if num_fmt in (NAIRA_FMT, INT_FMT):
            val_cell.value = _to_float(value)
        else:
            val_cell.value = value
        if num_fmt:
            val_cell.number_format = num_fmt
        val_cell.font = KPI_VALUE_FONT
        val_cell.alignment = Alignment(horizontal="center", vertical="center")
        val_cell.border = CELL_BORDER

    ws.row_dimensions[6].height = 10


def _finalize_sheet(ws, min_width: int = 12, max_width: int = 44):
    footer_row = ws.max_row + 2
    end_col_letter = get_column_letter(max(1, ws.max_column))
    ws.merge_cells(f"A{footer_row}:{end_col_letter}{footer_row}")
    footer_cell = ws.cell(
        row=footer_row,
        column=1,
        value="TAMS — Tuition & Academic Management for Schools  |  Created by Matrix Bolt Technologies",
    )
    footer_cell.font = FOOTER_FONT
    footer_cell.alignment = Alignment(horizontal="right", vertical="center")
    ws.row_dimensions[footer_row].height = 16

    ws.views.sheetView[0].showGridLines = True
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        longest = min_width
        for row_idx in range(4, ws.max_row):
            cell = ws.cell(row=row_idx, column=col_idx)
            if cell.coordinate in ws.merged_cells:
                continue
            val = cell.value
            if val is None:
                continue
            for line in str(val).splitlines():
                display_line = (
                    f"₦{_to_float(val):,.2f}"
                    if (cell.number_format == NAIRA_FMT and isinstance(val, (int, float)))
                    else line
                )
                longest = max(longest, len(display_line) + 4)
        ws.column_dimensions[col_letter].width = min(max_width, longest)


def _workbook_to_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _safe_sheet_title(base_name: str, used_titles: set) -> str:
    invalid_chars = set('[]:*?/\\')
    cleaned = "".join(ch for ch in (base_name or "Class") if ch not in invalid_chars).strip()
    if not cleaned:
        cleaned = "Class"
    candidate = cleaned[:31]
    counter = 2
    while candidate.lower() in used_titles:
        suffix = f" ({counter})"
        candidate = f"{cleaned[: 31 - len(suffix)]}{suffix}"
        counter += 1
    used_titles.add(candidate.lower())
    return candidate


def _style_data_table(
    ws,
    start_row: int,
    headers: list,
    rows: list,
    currency_cols: set = None,
    school=None,
):
    currency_cols = currency_cols or set()
    header_fill, _ = _school_fills(school)
    header_font = Font(name="Calibri", color="FFFFFF", bold=True, size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=h_text)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="right" if col_idx in currency_cols else "left",
            vertical="center",
            wrap_text=True,
        )
    ws.row_dimensions[start_row].height = 24

    for offset, r_data in enumerate(rows):
        row_num = start_row + 1 + offset
        is_rollover_row = bool(r_data.get("_has_rollover"))
        row_fill = ROLLOVER_FILL if is_rollover_row else (zebra_fill if offset % 2 == 1 else None)

        values = r_data["values"]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.border = CELL_BORDER
            cell.font = Font(
                name="Calibri",
                size=10,
                bold=(col_idx in currency_cols and col_idx == len(values)),
                color="92400E" if (is_rollover_row and col_idx == len(values)) else "0F172A",
            )
            if row_fill:
                cell.fill = row_fill
            if col_idx in currency_cols and isinstance(val, (int, float, Decimal)):
                cell.number_format = NAIRA_FMT
                cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[row_num].height = 22

    return start_row + 1 + len(rows)


def build_debtors_workbook(school, grouped_sections: list, filters_summary: str = "") -> bytes:
    """Multi-sheet debtors workbook: Sheet 1 = Cumulative, Sheets 2..N = One sheet per class."""
    wb = Workbook()
    used_titles = set()

    ws_cum = wb.active
    ws_cum.title = _safe_sheet_title("Cumulative", used_titles)

    school_name = school.name if school else "School Financial Report"
    _apply_banner(
        ws_cum,
        max_col=8,
        title="Debtors Report (Cumulative)",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary or 'All'}",
        school=school,
    )

    total_debt = sum((sec.get("total_balance", ZERO) for sec in grouped_sections), ZERO)
    total_rolled = sum((sec.get("rolled_over_total", ZERO) for sec in grouped_sections), ZERO)
    all_debtors = [d for sec in grouped_sections for d in sec.get("debtors", [])]
    rolled_students_cnt = sum((1 for d in all_debtors if d.get("has_rolled_over_debt")), 0)

    _add_kpi_strip(
        ws_cum,
        [
            ("Total Owing Students", len(all_debtors), INT_FMT),
            ("Students w/ Rollover", rolled_students_cnt, INT_FMT),
            ("Rolled-Over Debt", total_rolled, NAIRA_FMT),
            ("Total Outstanding", total_debt, NAIRA_FMT),
        ],
    )

    ws_cum["A7"] = "Summary by Class"
    ws_cum["A7"].font = Font(name="Calibri", bold=True, size=11, color="0F172A")

    summary_headers = [
        "Class",
        "Owing Students",
        "Students w/ Rollover",
        "Rolled-Over Debt (₦)",
        "Class Total Debt (₦)",
    ]
    summary_rows = []
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else sec.get("class_name", "Unassigned")
        sec_debtors = sec.get("debtors", [])
        sec_rolled_cnt = sum((1 for d in sec_debtors if d.get("has_rolled_over_debt")), 0)
        sec_rolled_amt = sec.get("rolled_over_total", ZERO)
        sec_total = sec.get("total_balance", ZERO)
        summary_rows.append(
            {
                "_has_rollover": sec_rolled_amt > 0,
                "values": [
                    cls_name,
                    len(sec_debtors),
                    sec_rolled_cnt,
                    float(sec_rolled_amt),
                    float(sec_total),
                ],
            }
        )

    next_row = _style_data_table(
        ws_cum,
        start_row=8,
        headers=summary_headers,
        rows=summary_rows,
        currency_cols={4, 5},
        school=school,
    )

    master_title_row = next_row + 2
    ws_cum.cell(row=master_title_row, column=1, value="All Owing Students (Cumulative)").font = Font(
        name="Calibri", bold=True, size=11, color="0F172A"
    )

    master_headers = [
        "Class",
        "Adm. No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Rollover Status",
        "Unpaid Items",
        "Balance Due (₦)",
    ]
    master_rows = []
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else sec.get("class_name", "Unassigned")
        for item in sec.get("debtors", []):
            st = item["student"]
            full_name = " ".join(part for part in [st.first_name, st.middle_name, st.last_name] if part)
            guardian = getattr(st, "guardian", None)
            has_roll = bool(item.get("has_rolled_over_debt"))
            roll_amt = item.get("rolled_over_amount", ZERO)
            roll_note = f"Yes (₦{roll_amt:,.2f} rolled over)" if has_roll else "No"
            items_text = "; ".join(
                f"{u['fee'].category.name} ({u['fee'].term.name}): ₦{u['balance']:,.2f}"
                + (" [Rolled Over]" if u.get("is_rollover") else "")
                for u in item.get("unpaid_items", [])
            )
            master_rows.append(
                {
                    "_has_rollover": has_roll,
                    "values": [
                        cls_name,
                        st.admission_number,
                        full_name,
                        guardian.name if guardian else item.get("guardian_name", "—"),
                        guardian.phone_number
                        if (guardian and guardian.phone_number)
                        else item.get("guardian_phone", "—"),
                        roll_note,
                        items_text,
                        float(item["balance"]),
                    ],
                }
            )

    _style_data_table(
        ws_cum,
        start_row=master_title_row + 1,
        headers=master_headers,
        rows=master_rows,
        currency_cols={8},
        school=school,
    )
    _finalize_sheet(ws_cum)

    class_headers = [
        "Adm. No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Rollover Status",
        "Unpaid Items",
        "Balance Due (₦)",
    ]
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else sec.get("class_name", "Unassigned")
        ws_cls = wb.create_sheet(title=_safe_sheet_title(cls_name, used_titles))

        _apply_banner(
            ws_cls,
            max_col=7,
            title=f"{cls_name} Debtors",
            school_name=school_name,
            subtitle=(
                f"Filters: {filters_summary or 'All'} | "
                f"Class Total Debt: ₦{sec.get('total_balance', ZERO):,.2f}"
            ),
            school=school,
        )

        cls_rows = []
        for item in sec.get("debtors", []):
            st = item["student"]
            full_name = " ".join(part for part in [st.first_name, st.middle_name, st.last_name] if part)
            guardian = getattr(st, "guardian", None)
            has_roll = bool(item.get("has_rolled_over_debt"))
            roll_amt = item.get("rolled_over_amount", ZERO)
            roll_note = f"Yes (₦{roll_amt:,.2f} rolled over)" if has_roll else "No"
            items_text = "; ".join(
                f"{u['fee'].category.name} ({u['fee'].term.name}): ₦{u['balance']:,.2f}"
                + (" [Rolled Over]" if u.get("is_rollover") else "")
                for u in item.get("unpaid_items", [])
            )
            cls_rows.append(
                {
                    "_has_rollover": has_roll,
                    "values": [
                        st.admission_number,
                        full_name,
                        guardian.name if guardian else item.get("guardian_name", "—"),
                        guardian.phone_number
                        if (guardian and guardian.phone_number)
                        else item.get("guardian_phone", "—"),
                        roll_note,
                        items_text,
                        float(item["balance"]),
                    ],
                }
            )

        _style_data_table(
            ws_cls,
            start_row=4,
            headers=class_headers,
            rows=cls_rows,
            currency_cols={7},
            school=school,
        )
        _finalize_sheet(ws_cls)

    return _workbook_to_bytes(wb)


def build_class_report_workbook(
    school,
    class_level,
    students: list,
    expected: Decimal,
    collected: Decimal,
    outstanding: Decimal,
    rate: float,
    filters_summary: str,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet_title(class_level.name, set())
    _, primary_fill = _school_fills(school)

    school_name = school.name if school else "TAMS School"
    _apply_banner(
        ws,
        max_col=8,
        title=f"{class_level.name} Financial Report",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary}",
        school=school,
    )
    _add_kpi_strip(
        ws,
        [
            ("Students Listed", len(students), INT_FMT),
            ("Net Expected", expected, NAIRA_FMT),
            ("Total Collected", collected, NAIRA_FMT),
            ("Total Outstanding", outstanding, NAIRA_FMT),
            ("Collection Rate", _to_float(rate) / 100.0, "0.0%"),
            ("Class", class_level.name, None),
            ("Currency", "NGN (₦)", None),
            ("Status", "Active Ledger", None),
        ],
    )

    headers = [
        "Admission No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Net Owed",
        "Total Paid",
        "Balance",
        "Status",
    ]
    header_row = 7
    ws.row_dimensions[header_row].height = 23
    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_text)
        cell.font = WHITE_BOLD
        cell.fill = primary_fill
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="right" if col_idx in (5, 6, 7) else ("center" if col_idx == 8 else "left"),
            vertical="center",
        )

    curr = header_row + 1
    for idx, st in enumerate(students):
        ws.row_dimensions[curr].height = 20
        fill = ZEBRA_FILL if idx % 2 == 1 else None
        guardian = getattr(st, "guardian", None)
        row_vals = [
            st.admission_number,
            f"{st.first_name} {st.last_name}",
            guardian.name if guardian else "—",
            guardian.phone_number if guardian and guardian.phone_number else "—",
            _to_float(getattr(st, "total_owed", ZERO)),
            _to_float(getattr(st, "total_paid", ZERO)),
            _to_float(getattr(st, "balance", ZERO)),
            getattr(st, "status", "—"),
        ]
        for col_idx, val in enumerate(row_vals, start=1):
            c = ws.cell(row=curr, column=col_idx, value=val)
            c.border = CELL_BORDER
            if fill:
                c.fill = fill
            if col_idx in (5, 6, 7):
                c.number_format = NAIRA_FMT
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.font = (
                    SUCCESS_BOLD if col_idx == 6 else (DANGER_BOLD if col_idx == 7 else BODY_FONT)
                )
            elif col_idx == 8:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = BOLD_FONT
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = BOLD_FONT if col_idx == 2 else BODY_FONT
        curr += 1

    ws.row_dimensions[curr].height = 24
    ws.merge_cells(start_row=curr, start_column=1, end_row=curr, end_column=4)
    tot_lbl = ws.cell(row=curr, column=1, value=f"{class_level.name} TOTALS")
    tot_lbl.font = BOLD_FONT
    tot_lbl.alignment = Alignment(horizontal="right", vertical="center")

    for col_idx, amt, fnt in [
        (5, _to_float(expected), BOLD_FONT),
        (6, _to_float(collected), SUCCESS_BOLD),
        (7, _to_float(outstanding), DANGER_BOLD),
    ]:
        c = ws.cell(row=curr, column=col_idx, value=amt)
        c.number_format = NAIRA_FMT
        c.font = fnt
        c.alignment = Alignment(horizontal="right", vertical="center")

    ws.cell(row=curr, column=8, value=f"{_to_float(rate):.1f}%").alignment = Alignment(
        horizontal="center", vertical="center"
    )
    ws.cell(row=curr, column=8).font = BOLD_FONT

    for c_i in range(1, 9):
        ws.cell(row=curr, column=c_i).fill = TOTAL_FILL
        ws.cell(row=curr, column=c_i).border = TOTAL_BORDER

    _finalize_sheet(ws)
    return _workbook_to_bytes(wb)


def build_payments_workbook(school, payment_rows: list[dict], filters_summary: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Payment Audit Log"
    _, primary_fill = _school_fills(school)

    school_name = school.name if school else "TAMS School"
    active_total = sum(
        (_to_float(r["payment"].amount) for r in payment_rows if r["payment"].status == "ACTIVE"),
        0.0,
    )

    _apply_banner(
        ws,
        max_col=13,
        title="Payment Audit Log",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary}",
        school=school,
    )
    _add_kpi_strip(
        ws,
        [
            ("Records Shown", len(payment_rows), INT_FMT),
            ("Active Collections", active_total, NAIRA_FMT),
            ("Currency", "NGN (₦)", None),
            ("Audit Trail", "Included", None),
        ],
    )

    headers = [
        "Reference",
        "Date & Time",
        "Guardian / Payer",
        "Students",
        "Method",
        "Bank Account",
        "Status",
        "Amount",
        "Allocated",
        "Recorded By",
        "Voided By",
        "Voided At (local time)",
        "Void Reason",
    ]
    header_row = 7
    ws.row_dimensions[header_row].height = 23
    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_text)
        cell.font = WHITE_BOLD
        cell.fill = primary_fill
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="right" if col_idx in (8, 9) else ("center" if col_idx == 7 else "left"),
            vertical="center",
        )

    curr = header_row + 1
    for idx, item in enumerate(payment_rows):
        p = item["payment"]
        ws.row_dimensions[curr].height = 20
        fill = ZEBRA_FILL if idx % 2 == 1 else None
        payer = p.payer_name or (p.guardian.name if p.guardian else "—")
        dt_str = timezone.localtime(p.payment_datetime).strftime("%Y-%m-%d %H:%M")

        vals = [
            p.reference_number,
            dt_str,
            payer,
            item.get("students_str", "—"),
            p.get_payment_method_display(),
            str(p.bank_account) if p.bank_account else "—",
            p.status,
            _to_float(p.amount),
            _to_float(item.get("allocated", ZERO)),
            p.recorded_by.username if p.recorded_by else "System",
            p.voided_by.username if p.voided_by else "",
            timezone.localtime(p.voided_at).strftime("%Y-%m-%d %H:%M:%S %Z")
            if p.voided_at else ("Time unavailable" if p.status == "VOID" else ""),
            p.void_reason or "",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=curr, column=col_idx, value=val)
            if isinstance(val, str):
                c.data_type = "s"  # Export user-entered text literally.
            c.border = CELL_BORDER
            if fill:
                c.fill = fill
            if col_idx in (8, 9):
                c.number_format = NAIRA_FMT
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.font = SUCCESS_BOLD if col_idx == 9 else BOLD_FONT
            elif col_idx == 7:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = DANGER_BOLD if val == "VOID" else SUCCESS_BOLD
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = BOLD_FONT if col_idx == 1 else BODY_FONT
        curr += 1

    ws.row_dimensions[curr].height = 24
    ws.merge_cells(start_row=curr, start_column=1, end_row=curr, end_column=7)
    lbl = ws.cell(row=curr, column=1, value="TOTAL ACTIVE PAYMENTS")
    lbl.font = BOLD_FONT
    lbl.alignment = Alignment(horizontal="right", vertical="center")

    tot_c = ws.cell(row=curr, column=8, value=active_total)
    tot_c.number_format = NAIRA_FMT
    tot_c.font = SUCCESS_BOLD
    tot_c.alignment = Alignment(horizontal="right", vertical="center")

    for c_i in range(1, len(headers) + 1):
        ws.cell(row=curr, column=c_i).fill = TOTAL_FILL
        ws.cell(row=curr, column=c_i).border = TOTAL_BORDER

    _finalize_sheet(ws)
    return _workbook_to_bytes(wb)


def build_ss1_placement_workbook(
    school,
    placement_data: dict,
    filters_summary: str = "",
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet_title("SS1 Stream Placement", set())
    _, primary_fill = _school_fills(school)

    school_name = school.name if school else "TAMS School"
    term_obj = placement_data.get("term")
    term_label = str(term_obj) if term_obj else "JSS 3 Third Term"
    show_cgpa = getattr(school, "show_cgpa_on_reports", True) if school else True

    _apply_banner(
        ws,
        max_col=7,
        title="JSS 3 to SS 1 Stream Placement Advisory",
        school_name=school_name,
        subtitle=f"Term: {term_label}   |   Filters: {filters_summary or 'All JSS 3 Students'}",
        school=school,
    )

    _add_kpi_strip(
        ws,
        [
            ("Students Listed", placement_data.get("filtered_count", 0), INT_FMT),
            ("Total JSS 3 Cohort", placement_data.get("total_count", 0), INT_FMT),
            ("% vs GPA Mismatches", placement_data.get("mismatch_count", 0), INT_FMT),
            ("Reference Term", term_label, None),
            ("Scale", "5.00 GPA", None),
            ("Tracks", "Science / Commercial / Arts", None),
            ("Status", "Placement Ready", None),
        ],
    )

    headers = [
        "Adm. No.",
        "Student Name",
        "JSS 3 Class",
        "3rd Term Avg (%)",
        "Term GPA" if not show_cgpa else "3rd Term GPA / CGPA",
        "GPA vs. Percentage Summary",
        "Recommended SS 1 Track",
    ]
    header_row = 7
    ws.row_dimensions[header_row].height = 24
    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_text)
        cell.font = WHITE_BOLD
        cell.fill = primary_fill
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="center" if col_idx in (4, 5) else "left",
            vertical="center",
            wrap_text=True,
        )

    curr = header_row + 1
    for idx, row in enumerate(placement_data.get("rows", [])):
        st = row["student"]
        full_name = " ".join(part for part in [st.first_name, st.middle_name, st.last_name] if part)
        is_mismatch = bool(row.get("is_mismatch"))
        fill = ROLLOVER_FILL if is_mismatch else (ZEBRA_FILL if idx % 2 == 1 else None)
        gpa_display = (
            f"{row['term_gpa']} / {row['cgpa']}" if show_cgpa else f"{row['term_gpa']}"
        )

        vals = [
            st.admission_number,
            full_name,
            row["class_level"].name if row.get("class_level") else "—",
            f"{row['percentage']}%",
            gpa_display,
            row["statement"],
            row["recommended_track"],
        ]
        ws.row_dimensions[curr].height = 28
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=curr, column=col_idx, value=val)
            c.border = CELL_BORDER
            if fill:
                c.fill = fill
            c.alignment = Alignment(
                horizontal="center" if col_idx in (4, 5) else "left",
                vertical="center",
                wrap_text=True,
            )
            if col_idx in (2, 7):
                c.font = BOLD_FONT
            elif col_idx == 5 and is_mismatch:
                c.font = DANGER_BOLD
            else:
                c.font = BODY_FONT
        curr += 1

    _finalize_sheet(ws, min_width=14, max_width=52)
    return _workbook_to_bytes(wb)